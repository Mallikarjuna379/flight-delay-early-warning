"""Reconcile published metrics to counts, including cells with no completed flights."""
from pathlib import Path
import json
import numpy as np
import pandas as pd
from .prepare import CAUSES, read_month, clock_minutes, require
from .analysis import GROUPS
from .risk import predict, score_flight, schedules, daily_flags


def verify(root='.'):
    """Check calendar boundaries, denominators, delay minutes, forecast isolation and saved scores."""
    root = Path(root)
    out = root/'outputs'
    checks = json.loads((out/'checks.json').read_text())
    totals = {key:checks[key] for key in ['scheduled','cancelled','diverted','completed','delayed']}
    require(totals==dict(scheduled=5819079,cancelled=89884,diverted=15187,completed=5714008,
                         delayed=1063439),'Unexpected source version')
    require(clock_minutes(pd.Series([5,1159,2400])).tolist()==[5,719,0],'Clock conversion')
    try:
        clock_minutes(pd.Series([1261]))
    except ValueError:
        pass
    else:
        raise AssertionError('Invalid time accepted')
    row_count = 0
    for key in GROUPS:
        table = pd.read_csv(out/(key+'.csv'))
        row_count += len(table)
        for field,total in totals.items():
            require(table[field].sum()==total, key+' '+field)
        require((table.scheduled==table.completed+table.cancelled+table.diverted).all(),key+' status')
        for metric,top,bottom,factor in [('delay_pct','delayed','completed',100),
                                        ('cancel_pct','cancelled','scheduled',100),
                                        ('mean_late_min','late_minutes','delayed',1)]:
            expected = table[top].astype(float)/table[bottom].replace(0,np.nan)*factor
            np.testing.assert_allclose(table[metric],expected,rtol=0,atol=1e-7,equal_nan=True)
    carrier = pd.read_csv(out/'airline.csv').set_index('airline')
    causes = pd.read_csv(out/'causes_airline.csv').set_index('airline')
    np.testing.assert_array_equal(causes[CAUSES].sum(axis=1),carrier.late_minutes)
    np.testing.assert_allclose(causes[[k+'_pct' for k in CAUSES]].sum(axis=1),100)
    require(pd.read_csv(out/'cancellations.csv').flights.sum()==totals['cancelled'],'Reasons')
    for month in range(1,13):
        data = read_month(month,root,['arrival_delay','delayed','cancelled','diverted','month'])
        require(data.month.eq(month).all(),'Partition')
        known = (data.cancelled+data.diverted)==0
        require(data.delayed.notna().equals(known),'Missing label')
        require(data.delayed[known].eq(data.arrival_delay[known].ge(15)).all(),'Threshold')
    scores = pd.read_csv(out/'performance.csv')
    require((scores.tp+scores.fp+scores.fn+scores.tn==scores.completed).all(),'Confusion counts')
    require((scores.tp+scores.fp+scores.ungraded==scores.all_flags).all(),'Non-completions')
    model = json.loads((out/'risk_model.json').read_text())
    sample = schedules([11],root).iloc[:100].copy()
    before = predict(sample,model)
    sample['delayed'] = 1
    sample['arrival_delay'] = 10000
    np.testing.assert_array_equal(before,predict(sample,model))
    require(((before>0)&(before<1)).all(),'Risk range')
    pair = read_month(11,root,['airline','origin_airport','destination_airport',
                               'scheduled_departure','distance','day']).iloc[0]
    time = int(pair.scheduled_departure)
    forecast = score_flight(model,f'2015-11-{int(pair.day):02}',pair.airline,pair.origin_airport,
                            pair.destination_airport,f'{time//60:02}:{time%60:02}',int(pair.distance))
    np.testing.assert_allclose(forecast,before[0])
    require(daily_flags(np.repeat([1,2],10),np.ones(20)).sum()==4,'Budget')
    return f'Passed. Verified 12 partitions, {row_count:,} KPI rows, cause totals, error counts and scoring parity.'
