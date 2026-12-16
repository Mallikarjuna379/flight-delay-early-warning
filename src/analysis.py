"""Aggregate before adding percentages. No averages of monthly rates."""
import numpy as np
import pandas as pd
from pathlib import Path
from .prepare import read_month, CAUSES, CODES

GROUPS = {'airline_month':['airline','month'], 'airport':['origin_airport'],
          'carrier_airport':['airline','origin_airport'], 'route':['origin_airport','destination_airport'],
          'airline':['airline'], 'month':['month'], 'weekday':['day_of_week'],
          'hour':['hour'], 'distance':['miles'], 'day':['day_of_year'], 'origin_period':['origin_airport','period']}
DISTANCES = ['1-499','500-999','1000-1499','1500-1999','2000+']


def rates(table):
    """Apply the completion and schedule denominators to counts from the same stratum."""
    # Counts originate in compact int16 flags. Widen before multiplying by 100.
    table = table.astype('int64')
    table['delay_pct'] = 100 * table.delayed / table.completed.replace(0,np.nan)
    table['cancel_pct'] = 100 * table.cancelled / table.scheduled
    table['mean_late_min'] = table.late_minutes / table.delayed.replace(0,np.nan)
    return table


def matched_comparison(data):
    """Compare morning and evening in common carrier-route-month-weekday cells."""
    keys = ['airline','origin_airport','destination_airport','month','day_of_week']
    pooled = []
    for period in ['morning','evening']:
        pooled.append(data.xs(period,level='period').groupby(level=keys,observed=True).sum())
    both = pooled[0].join(pooled[1],how='inner',lsuffix='_am',rsuffix='_pm')
    rows = []
    for event,base in [('delayed','completed'),('cancelled','scheduled')]:
        weight = np.minimum(both[base+'_am'],both[base+'_pm'])
        for minimum in [1,3]:
            keep = weight>=minimum
            subset, weights = both.loc[keep], weight[keep]
            result = [np.average(subset[event+s]/subset[base+s],weights=weights)*100 for s in ['_am','_pm']]
            rows.append([event,minimum,len(subset),weights.sum(),*result,result[1]-result[0]])
    return pd.DataFrame(rows,columns=['event','min_each','cells','weight','morning_pct','evening_pct','gap_pp'])


def analyse(root='.'):
    """Create the KPI tables, cause mix, recovery funnel and matched comparisons."""
    root = Path(root)
    out = root/'outputs'
    groups = {name:[] for name in GROUPS}
    slices, by_cause, reasons, recovery = [], [], [], []
    fields = CODES + CAUSES + ['month','day_of_year','day_of_week','scheduled_departure',
              'distance','departure_delay','arrival_delay','delayed','cancelled','diverted','cancellation_reason']
    totals = ['scheduled','completed','delayed','cancelled','diverted','late_minutes']
    for month in range(1,13):
        frame = read_month(month,root,fields)
        frame['cancelled'] = frame.cancelled.astype('int64')
        frame['diverted'] = frame.diverted.astype('int64')
        frame['scheduled'] = 1
        frame['hour'] = frame.scheduled_departure//60
        frame['period'] = np.select([frame.hour.between(6,9),frame.hour.between(17,20)],
                                     ['morning','evening'],'other')
        frame['miles'] = pd.cut(frame.distance,[0,500,1000,1500,2000,np.inf],
                                right=False,labels=DISTANCES)
        frame['completed'] = frame.delayed.notna().astype(int)
        frame['delayed'] = frame.delayed.fillna(0).astype(int)
        frame['late_minutes'] = frame.arrival_delay.where(frame.delayed==1,0).astype('int64')
        for name,keys in GROUPS.items():
            groups[name].append(frame.groupby(keys,observed=True)[totals].sum())
        strata = CODES + ['month','day_of_week','period']
        slices.append(frame.loc[frame.period!='other'].groupby(strata,observed=True)[totals[:4]].sum())
        late = frame[frame.delayed==1].copy()
        late[CAUSES] = late[CAUSES].astype('int64')
        by_cause.append(late.groupby(['airline','period'],observed=True)[CAUSES].sum())
        reasons.append(frame.groupby(['month','cancellation_reason']).size().rename('flights'))
        flown = frame.loc[(frame.completed==1)&frame.departure_delay.notna()].copy()
        flown['dep_band'] = pd.cut(flown.departure_delay,[-np.inf,15,30,60,120,np.inf],
                                   labels=['under 15','15-29','30-59','60-119','120+'],right=False)
        flown['gained'] = (flown.arrival_delay<flown.departure_delay).astype(int)
        flown['net_min'] = (flown.departure_delay-flown.arrival_delay).astype('int64')
        recovery.append(flown.groupby('dep_band',observed=True)[['completed','delayed','gained','net_min']].sum())
    tables = {}
    for name,parts in groups.items():
        total = pd.concat(parts).groupby(level=GROUPS[name],observed=True).sum()
        tables[name] = rates(total).reset_index()
    for field,file in [('airline','airlines'),('origin_airport','airports'),('destination_airport','airports')]:
        dim = pd.read_csv(root/f'data/clean/{file}.csv').set_index('iata_code')
        for name,keys in GROUPS.items():
            if field in keys:
                label = 'airline' if file=='airlines' else 'airport'
                tables[name] = tables[name].join(dim[[label]].rename(columns={label:field+'_name'}),
                                                 on=field,validate='many_to_one')
    causes = pd.concat(by_cause)
    for dimension in ['airline','period']:
        data = causes.groupby(level=dimension,observed=True).sum()
        share = data.div(data.sum(axis=1),axis=0)*100
        tables['causes_'+dimension] = data.join(share.add_suffix('_pct')).reset_index()
    tables['cancellations'] = pd.concat(reasons).reset_index()
    tables['recovery'] = pd.concat(recovery).groupby(level=0,observed=True).sum().reset_index()
    tables['matched'] = matched_comparison(pd.concat(slices))
    for name,table in tables.items():
        table.to_csv(out/(name+'.csv'),index=False,float_format='%.8f')
    return tables
