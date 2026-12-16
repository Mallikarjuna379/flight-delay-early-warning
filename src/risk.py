"""Schedule-only arrival risk, out-of-time evaluation and a reusable single-flight scorer."""
from pathlib import Path
import json
import datetime as dt
import numpy as np
import pandas as pd
from .prepare import read_month, CODES, require

INPUTS = CODES + ['day_of_week','scheduled_departure','distance']
MAIN = ['hour','weekday','airline','origin','destination','mileage']
FULL = MAIN + ['route','airline_period','origin_period','destination_period','airline_route']
CAPACITY = .20


def schedules(months, root='.'):
    """Keep evaluation dates and labels separate from the explicit feature list."""
    fields = INPUTS+['delayed','month','day_of_year']
    return pd.concat([read_month(m,root,fields,decode=False) for m in months],ignore_index=True)


def features(frame):
    """Integer group keys avoid a huge one-hot matrix. Airport codes occupy fewer than 1000 slots."""
    carrier, origin, destination, weekday, minutes, miles = [
        frame[k].to_numpy(dtype=np.int32) for k in INPUTS]
    hour = minutes//60
    period = hour//4
    route = origin*1000+destination
    return dict(hour=hour,weekday=weekday,airline=carrier,origin=origin,destination=destination,
                mileage=np.minimum(miles//500,4),route=route,airline_period=carrier*6+period,
                origin_period=origin*6+period,destination_period=destination*6+period,
                airline_route=carrier*1000000+route)


def sigmoid(logits):
    """Map a linear score to the interval (0,1)."""
    return 1/(1+np.exp(-np.clip(logits,-30,30)))


def fit(frame, terms, passes=6):
    """Ridge logistic regression by block Newton updates on mutually exclusive levels.

    For a factor each row has just one level. Its within-block Hessian is diagonal.
    Pool the residual and curvature by level, shrinking rare interactions towards zero.
    """
    known = frame.delayed.notna()
    target = frame.loc[known,'delayed'].to_numpy(dtype=float)
    design = features(frame.loc[known,INPUTS])
    features_by_term, weights, levels = {}, {}, {}
    for term in terms:
        values, indices = np.unique(design[term],return_inverse=True)
        levels[term] = values
        features_by_term[term] = indices.astype('int32')
        weights[term] = np.zeros(len(values))
    del design
    intercept = np.log(target.mean()/(1-target.mean()))
    logits = np.full(len(target),intercept)
    loss_trace = []
    for step in range(passes):
        probability = sigmoid(logits)
        adjustment = (target-probability).sum()/(probability*(1-probability)).sum()
        intercept += adjustment
        logits += adjustment
        for term, group in features_by_term.items():
            probability = sigmoid(logits)
            penalty = 12 if term in MAIN else 50
            gradient = np.bincount(group,weights=target-probability)-penalty*weights[term]
            curvature = np.bincount(group,weights=probability*(1-probability))+penalty
            update = np.clip(gradient/curvature,-1,1)
            weights[term] += update
            logits += update[group]
        loss_trace.append(float(np.mean(np.logaddexp(0,logits)-target*logits)))
    factors = {k:dict(zip(map(str,levels[k]),weights[k].tolist())) for k in terms}
    return dict(intercept=float(intercept),effects=factors,train_rate=float(target.mean()),
                n_fit=len(target),log_loss_trace=loss_trace)


def predict(frame, model):
    """Back off to known main effects for an unseen route or interaction."""
    design = features(frame[INPUTS])
    logits = np.full(len(frame),model['intercept'])
    for term, effects in model['effects'].items():
        lookup = {int(k):v for k,v in effects.items()}
        logits += pd.Series(design[term]).map(lookup).fillna(0).to_numpy()
    return sigmoid(logits)


def score_flight(model, date, airline, origin, destination, departure, miles):
    """Return conditional late-arrival risk from ISO date, IATA codes, HH:MM and route miles."""
    weekday = dt.date.fromisoformat(date).isoweekday()
    clock = dt.time.fromisoformat(departure)
    require(len(departure)==5 and departure[2]==':','Use HH:MM')
    require(0<miles<10000 and origin!=destination,'Check route and miles')
    codes = [model['books'][field].index(value) for field,value in
             zip(CODES,[airline,origin,destination])]
    row = pd.DataFrame([[*codes,weekday,clock.hour*60+clock.minute,miles]],columns=INPUTS)
    return float(predict(row,model)[0])


def daily_flags(days, scores, budget=CAPACITY):
    """Rank the whole day before looking at outcomes. Randomise ties reproducibly."""
    rng = np.random.default_rng(42)
    order = np.lexsort((rng.random(len(days)),-scores,days))
    _, starts, sizes = np.unique(days[order],return_index=True,return_counts=True)
    flags = np.zeros(len(days),dtype=bool)
    for start,size in zip(starts,sizes):
        flags[order[start:start+int(size*budget)]] = True
    return flags


def evaluate(frame, scores, flags, label, period):
    """Count both sorts of error and calculate rank discrimination with average ties."""
    known = frame.delayed.notna().to_numpy()
    actual = frame.delayed.to_numpy()[known].astype(bool)
    risk, alert = scores[known], flags[known]
    tp, fp = int(np.sum(actual & alert)), int(np.sum(~actual & alert))
    fn, tn = int(np.sum(actual & ~alert)), int(np.sum(~actual & ~alert))
    positives = tp+fn
    ranks = pd.Series(risk).rank(method='average').to_numpy()
    auc = (ranks[actual].sum()-positives*(positives+1)/2)/(positives*(tn+fp))
    return dict(period=period,method=label,scheduled=len(frame),completed=len(risk),
                late=positives,all_flags=int(flags.sum()),ungraded=int(flags[~known].sum()),
                tp=tp,fp=fp,fn=fn,tn=tn,recall=tp/positives,precision=tp/(tp+fp) if tp+fp else np.nan,
                false_alarm_share=fp/(tp+fp) if tp+fp else np.nan,false_positive_rate=fp/(fp+tn),
                auc=auc,brier=np.mean((risk-actual)**2),mean_score=risk.mean(),observed=actual.mean())


def experiment(root='.'):
    """Choose complexity on September-October. Freeze the rule before opening November-December."""
    root = Path(root)
    out = root/'outputs'
    train, valid = schedules(range(1,9),root), schedules([9,10],root)
    rows = []
    for label,terms in [('main',MAIN),('interactions',FULL)]:
        candidate = fit(train,terms)
        risks = predict(valid,candidate)
        flags = daily_flags(valid.day_of_year.to_numpy(),risks)
        rows.append(evaluate(valid,risks,flags,label,'validation'))
    chosen = max(rows,key=lambda x:x['auc'])['method']
    combined = pd.concat([train,valid],ignore_index=True)
    del train,valid
    model = fit(combined,FULL if chosen=='interactions' else MAIN)
    model['books'] = json.loads((root/'data/clean/codebooks.json').read_text())
    model['choice'] = chosen
    model['hour_rates'] = (combined.groupby(combined.scheduled_departure//60).delayed.mean()
                           .sort_index().astype(float).tolist())
    (out/'risk_model.json').write_text(json.dumps(model,separators=(',',':')))
    del combined
    test = schedules([11,12],root)
    days = test.day_of_year.to_numpy()
    risk = predict(test,model)
    by_hour = np.array(model['hour_rates'])[test.scheduled_departure.to_numpy()//60]
    flags = daily_flags(days,risk)
    simple = daily_flags(days,by_hour)
    rows.append(evaluate(test,np.full(len(days),model['train_rate']),np.zeros(len(days),bool),'no alerts','test'))
    for name,scores,alerts in [('hour only',by_hour,simple),('model',risk,flags)]:
        for label,take in [('test',np.ones(len(days),bool)),('November',days<=334),('December',days>334)]:
            rows.append(evaluate(test[take],scores[take],alerts[take],name,label))
    for capacity in [.05,.10,.30,.40]:
        rows.append(evaluate(test,risk,daily_flags(days,risk,capacity),f'top {capacity:.0%}','sensitivity'))
    results = pd.DataFrame(rows)
    results.to_csv(out/'performance.csv',index=False)
    scored = test[['day_of_year','month','delayed']].copy()
    scored['score'], scored['flag'], scored['hour_flag'] = risk, flags, simple
    graded = scored.dropna().copy()
    graded['band'] = pd.qcut(graded.score,10,labels=False,duplicates='drop')+1
    calibration = graded.groupby('band').agg(n=('score','size'),predicted=('score','mean'),
                                              observed=('delayed','mean'))
    calibration.to_csv(out/'calibration.csv')
    # Resample whole dates to keep co-occurring disruption together.
    scored['gain'] = scored.delayed.fillna(0) * (flags.astype(int)-simple.astype(int))
    daily = scored.groupby('day_of_year').agg(scheduled=('score','size'),graded=('delayed','count'),
        delayed=('delayed','sum'),forecast=('score','mean'),extra_hits=('gain','sum'))
    daily.to_csv(out/'test_days.csv')
    resamples = np.random.default_rng(42).integers(0,len(daily),size=(3000,len(daily)))
    gains = daily.extra_hits.to_numpy()[resamples].sum(axis=1)/daily.delayed.to_numpy()[resamples].sum(axis=1)
    pd.DataFrame({'percentile':[2.5,50,97.5],'recall_gain_pp':100*np.percentile(gains,[2.5,50,97.5])}).to_csv(
        out/'day_bootstrap.csv',index=False)
    return results,model
