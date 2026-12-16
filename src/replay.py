"""Additional tests of the evening gap and an optional two-hour operations check."""
from pathlib import Path
import json
import numpy as np
import pandas as pd
from .prepare import CODES, read_month, require
from .risk import FULL, INPUTS, evaluate, fit, predict, schedules, sigmoid, score_flight

HISTORY = ['origin_n','origin_late','origin_slow','carrier_n','carrier_late','carrier_slow']
REVIEW = .30
BATCH_SEED = 42


def pair_on_date(root='.'):
    """Compare flights on the same date, carrier and route. Resample calendar weeks."""
    rows = []
    for month in range(1,13):
        keys = CODES+['day_of_year']
        part = read_month(month,root,keys+['scheduled_departure','delayed','cancelled'],decode=False)
        hour = part.scheduled_departure//60
        morning = hour.between(6,9)
        evening = hour.between(17,20)
        part = part.loc[morning|evening].copy()
        part['period'] = np.where(morning.loc[part.index],'am','pm')
        groups = part.groupby(keys+['period']).agg(
            completed=('delayed','count'), scheduled=('cancelled','size'),
            late=('delayed','sum'), cancelled=('cancelled','sum')).unstack('period')
        for numerator,denominator in [('late','completed'),('cancelled','scheduled')]:
            counts = groups[denominator].fillna(0)
            weight = counts.min(axis=1)
            valid = weight>0
            weight = weight[valid]
            values = groups[numerator].loc[valid].div(counts.loc[valid]).mul(weight,axis=0)
            values['weight'] = weight
            values['pairs'] = 1
            by_day = values.groupby(level='day_of_year').sum().reset_index()
            by_day['month'], by_day['outcome'] = month,numerator
            rows.append(by_day)
    dates = pd.concat(rows,ignore_index=True)
    result = []
    for outcome,block in dates.groupby('outcome'):
        for month in range(13):
            part = block if month==0 else block[block.month==month]
            a,b = [100*part[k].sum()/part.weight.sum() for k in ['am','pm']]
            result.append([outcome,month,int(part.pairs.sum()),int(part.weight.sum()),a,b,b-a])
    by_month = pd.DataFrame(result,columns=['outcome','month','pairs','weight','am_pct','pm_pct','gap_pp'])
    # Keep nearby dates together. The last block contains the remainder of the year.
    for outcome,block in dates.groupby('outcome'):
        weeks = block.groupby((block.day_of_year-1)//7)[['am','pm','weight']].sum().to_numpy()
        draw = np.random.default_rng(BATCH_SEED).integers(0,len(weeks),size=(3000,len(weeks)))
        totals = weeks[draw].sum(axis=1)
        interval = np.percentile(100*(totals[:,1]-totals[:,0])/totals[:,2],[2.5,97.5])
        annual = (by_month.month==0)&(by_month.outcome==outcome)
        by_month.loc[annual,['low_pp','high_pp']] = interval
    by_month.to_csv(Path(root)/'outputs/same_day_pairs.csv',index=False)
    return by_month


def previous_counts(times, groups, status):
    """Aggregate schedules in [T-315, T-165) within each group, across midnight.

    Status at +15 and +30 is already observable before T-135 for every
    contributor. T is the current schedule and the decision happens at T-120.
    Sorting on schedule only keeps this independent of eventual completion.
    """
    # Calendar minutes occupy less than one million positions for this one-year file.
    base = groups.astype('int64')*1000000 + times
    order = np.argsort(base,kind='stable')
    sorted_base = base[order]
    start = np.searchsorted(sorted_base,base-315,side='left')
    stop = np.searchsorted(sorted_base,base-165,side='left')
    values = [(stop-start).astype('int32')]
    for flag in status:
        cumulative = np.r_[0,np.cumsum(flag[order],dtype=np.int32)]
        values.append((cumulative[stop]-cumulative[start]).astype('int32'))
    return values


def earlier_flights(events):
    """Build independent history features from a schedule and a replay of gate events.

    An absent departure event by a deadline is counted as overdue, regardless
    of its eventual status. No cancellation code, destination outcome or
    target-flight movement is passed to the risk function.
    """
    timeline = (events.day_of_year.astype('int32')-1)*1440+events.scheduled_departure
    clock = events.departure_delay.to_numpy()
    # A flight without a gate event by the deadline also includes non-departures.
    indicators = [np.isnan(clock)|(clock>=deadline) for deadline in (15,30)]
    origin = events.origin_airport.to_numpy('int32')
    carrier = origin*100+events.airline.to_numpy('int32')
    values = []
    for group in (origin,carrier):
        values.extend(previous_counts(timeline.to_numpy(),group,indicators))
    return pd.DataFrame(dict(zip(HISTORY,values)))


def history_month(month,root='.'):
    """Use the previous date for midnight departures. Retain flights with no local history."""
    cols = ['origin_airport','airline','day_of_year','scheduled_departure','departure_delay','departure_time']
    now = read_month(month,root,cols,decode=False)
    previous = read_month(month-1,root,cols,decode=False)
    both = pd.concat([previous[previous.day_of_year==previous.day_of_year.max()],now],ignore_index=True)
    # The single inconsistent departure clock is unusable as an event.
    diff = (both.departure_time-both.scheduled_departure-both.departure_delay)%1440
    both.loc[diff.notna()&diff.ne(0),'departure_delay'] = np.nan
    return earlier_flights(both).iloc[-len(now):].reset_index(drop=True)


def design_matrix(probabilities, counts):
    """Smooth noisy small groups, then allow the schedule effect to vary with local pressure."""
    score = np.log(probabilities/(1-probabilities))
    n,late,slow,cn,clate,cslow = counts[HISTORY].to_numpy(dtype=float).T
    # Weak priors equal 4 hypothetical flights. Same-carrier estimates shrink to the airport.
    delay = (late+4*.18)/(n+4)
    severe = (slow+4*.10)/(n+4)
    within = (clate+4*delay)/(cn+4)
    long_wait = (cslow+4*severe)/(cn+4)
    return np.column_stack([np.ones(len(n)),score,delay,severe,within,long_wait,
                            np.log1p(n),np.log1p(cn),score*delay,delay**2,within**2])


def fit_update(probability, counts, label):
    """Fit a small ridge logistic update to out-of-time July–October scores."""
    known = np.isfinite(label)
    x = design_matrix(probability[known],counts.loc[known])
    target = label[known].astype(float)
    coef = np.zeros(x.shape[1])
    coef[1] = 1
    penalty = np.diag([0]+[10]*(x.shape[1]-1))
    for iteration in range(15):
        p = sigmoid(x@coef)
        gradient = x.T@(target-p)-penalty@coef
        curvature = (x.T*(p*(1-p)))@x+penalty
        step = np.linalg.solve(curvature,gradient)
        coef += step
        if np.max(np.abs(step))<1e-7:
            break
    require(np.max(np.abs(step))<1e-5,'Updater did not converge')
    return coef


def updated_risk(probability, counts, coefficients):
    """Fall back to the schedule score when there are no earlier flights at the origin."""
    risk = sigmoid(design_matrix(probability,counts)@np.asarray(coefficients))
    return np.where(counts.origin_n.to_numpy()>0,risk,probability)


def review_flight(model, coefficients, date, airline, origin, destination, departure, miles,
                  origin_counts=None, carrier_counts=None):
    """Use (scheduled, overdue 15+, overdue 30+) at the origin and for that carrier there."""
    schedule = score_flight(model,date,airline,origin,destination,departure,miles)
    if origin_counts is None and carrier_counts is None:
        return schedule
    require(origin_counts is not None and carrier_counts is not None,'Supply both groups or neither')
    for triple in [origin_counts,carrier_counts]:
        require(len(triple)==3 and all(isinstance(v,(int,np.integer)) for v in triple)
                and triple[0]>=triple[1]>=triple[2]>=0,'Check the nested counts')
    other = np.array(origin_counts)-np.array(carrier_counts)
    require(other[0]>=other[1]>=other[2]>=0,'The subset must also reconcile')
    counts = pd.DataFrame([[*origin_counts,*carrier_counts]],columns=HISTORY)
    return float(updated_risk(np.array([schedule]),counts,coefficients)[0])


def check_timing():
    """Boundary test, overnight carry and invariance to target and future gate information."""
    sample = pd.DataFrame(dict(origin_airport=[1]*8+[2],airline=[0]*9,day_of_year=[1]*6+[2]*3,
        scheduled_departure=[1184,1185,1250,1300,1334,1335,60,80,60],
        departure_delay=[50,14,15,30,np.nan,90,120,0,20]))
    # T=1500. Exactly four earlier schedules qualify. The end is exclusive.
    before = earlier_flights(sample)
    require(before.iloc[6].tolist()==[4,3,2,4,3,2],'History boundaries')
    sample.loc[5:,'departure_delay'] = -20
    require(earlier_flights(sample).iloc[6].equals(before.iloc[6]),'A future event changed the score')
    require(before.iloc[8].sum()==0,'Airport separation')
    return 'Passed timing, midnight, airport and target-isolation tests.'


def backtest(root='.', early_model=None):
    """Evaluate a fixed 30% review rule without ranking against later updates in the day."""
    root = Path(root)
    out = root/'outputs'
    check_timing()
    if early_model is None:
        early_model = fit(schedules(range(1,7),root),FULL)
    training = schedules(range(7,11),root)
    history = pd.concat([history_month(m,root) for m in range(7,11)],ignore_index=True)
    coef = fit_update(predict(training,early_model),history,training.delayed.to_numpy())
    del early_model,training,history
    saved = dict(coefficients=coef.tolist(),review_at=REVIEW,
                 lead_minutes=120,feed_lag=15,prior_window=[315,165])
    (out/'update.json').write_text(json.dumps(saved,indent=2))
    schedule_model = json.loads((out/'risk_model.json').read_text())
    final = schedules([11,12],root)
    hist = pd.concat([history_month(m,root) for m in (11,12)],ignore_index=True)
    base = predict(final,schedule_model)
    live = updated_risk(base,hist,coef)
    rows = []
    known = final.delayed.notna().to_numpy()
    grades = final.delayed.to_numpy()
    segments = []
    for method,risk in [('Schedule',base),('Two hours',live)]:
        for period,keep in [('Nov-Dec',np.ones(len(final),bool)),('November',final.month.eq(11).to_numpy()),
                            ('December',final.month.eq(12).to_numpy())]:
            for cutoff in ([.2,.3,.4,.5] if period=='Nov-Dec' else [REVIEW]):
                result = evaluate(final.loc[keep],risk[keep],risk[keep]>=cutoff,method,period)
                rows.append(dict(threshold=cutoff,**result))
        for band in ['All','ORD','LGA','ATL','DFW','LAX','No history']:
            if band=='All':
                group = known
            elif band=='No history':
                group = known & hist.origin_n.eq(0).to_numpy()
            else:
                idx = schedule_model['books']['origin_airport'].index(band)
                group = known & final.origin_airport.eq(idx).to_numpy()
            alerts = (risk>=REVIEW)&group
            hit = int((alerts & (grades==1)).sum())
            segments.append([method,band,int(group.sum()),int(alerts.sum()),hit,hit/grades[group].sum(),
                             hit/alerts.sum() if alerts.any() else np.nan,risk[group].mean(),grades[group].mean()])
    summary = pd.DataFrame(rows)
    summary.to_csv(out/'review_performance.csv',index=False)
    # A local trial needs staffing estimates, especially on exceptional days.
    ord_code = schedule_model['books']['origin_airport'].index('ORD')
    chicago = final.origin_airport.eq(ord_code).to_numpy()
    staffing = pd.DataFrame({'day':final.day_of_year,'scheduled':chicago.astype(int),
        'flags':(chicago & (live>=REVIEW)).astype(int),
        'hits':(chicago & (live>=REVIEW) & (grades==1)).astype(int),
        'false':(chicago & (live>=REVIEW) & (grades==0)).astype(int),
        'ungraded':(chicago & (live>=REVIEW) & ~known).astype(int)}).groupby('day').sum()
    staffing['staff_hours_90s'] = staffing['flags']*90/3600
    staffing.to_csv(out/'ord_staffing.csv')
    reliability = pd.DataFrame({'month':final.month,'label':grades,'risk':live}).dropna()
    reliability['band'] = pd.cut(reliability.risk,[0,.1,.2,.3,.4,.5,.6,.7,.8,.9,1],right=False)
    reliability.groupby(['month','band'],observed=True).agg(
        n=('risk','size'),predicted=('risk','mean'),actual=('label','mean')).to_csv(out/'review_calibration.csv')
    pd.DataFrame(segments,columns=['method','origin','completed','graded_flags','caught','recall',
                'precision','mean_risk','observed']).to_csv(out/'airport_checks.csv',index=False)
    # Paired date-level resampling acknowledges common shocks on the same operating day.
    daily = pd.DataFrame({'day':final.day_of_year,'late':np.nan_to_num(grades),
               'gain':(live>=REVIEW).astype(int)-(base>=REVIEW).astype(int),
               'delta_brier':(grades-base)**2-(grades-live)**2,'graded':known,
               'review':(live>=REVIEW).astype(int),'schedule':(base>=REVIEW).astype(int)})
    daily['extra'] = daily.gain*daily.late
    daily = daily.groupby('day').sum()
    daily.to_csv(out/'review_daily.csv')
    matrix = daily[['extra','late','delta_brier','graded']].to_numpy()
    rng = np.random.default_rng(BATCH_SEED)
    starts = rng.integers(0,len(matrix),size=(3000,9))
    idx = ((starts[:,:,None]+np.arange(7))%len(matrix)).reshape(3000,-1)[:,:len(matrix)]
    sample = matrix[idx].sum(axis=1)
    intervals = pd.DataFrame({'percentile':[2.5,50,97.5],
                  'recall_gain_pp':np.percentile(100*sample[:,0]/sample[:,1],[2.5,50,97.5]),
                  'brier_reduction':np.percentile(sample[:,2]/sample[:,3],[2.5,50,97.5])})
    intervals.to_csv(out/'review_intervals.csv',index=False)
    require(np.all((live>0)&(live<1)),'Risk outside probability range')
    require(np.allclose(live[hist.origin_n==0],base[hist.origin_n==0]),'Missing fallback')
    require((summary.tp+summary.fn==summary.late).all() and
            (summary.tp+summary.fp+summary.ungraded==summary.all_flags).all(),'Review counts')
    return summary,coef
