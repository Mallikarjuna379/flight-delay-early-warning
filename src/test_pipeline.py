"""Standalone regression tests. Run python -m unittest discover -s src from the root."""
import json
import unittest
from pathlib import Path
import numpy as np
import pandas as pd
from src.prepare import clock_minutes, read_month
from src.analysis import rates
from src.risk import score_flight, predict, daily_flags, schedules
from src.replay import earlier_flights, check_timing, review_flight, history_month

ROOT = Path(__file__).resolve().parents[1]


class PipelineTests(unittest.TestCase):
    """Protect denominators and decision-time boundaries against future edits."""

    @classmethod
    def setUpClass(cls):
        """Load the exact coefficients used by the command line scorer."""
        cls.model = json.loads((ROOT/'outputs/risk_model.json').read_text())
        cls.update = json.loads((ROOT/'outputs/update.json').read_text())['coefficients']
        cls.schedule = ('2015-11-12','UA','ORD','DEN','19:00',888)

    def test_midnight(self):
        """Midnight rolls to zero and missing times stay missing."""
        actual = clock_minutes(pd.Series([5,2359,2400,np.nan]))
        np.testing.assert_allclose(actual,[5,1439,0,np.nan],equal_nan=True)
        with self.assertRaises(ValueError):
            clock_minutes(pd.Series([2460]))

    def test_zero_denominator_and_narrow_integer(self):
        """An empty group has no rate. Cancellation arithmetic must be widened."""
        raw = pd.DataFrame(dict(scheduled=[1000,1],completed=[500,0],
                cancelled=[500,1],delayed=[100,0],late_minutes=[3000,0]),dtype='int16')
        actual = rates(raw)
        self.assertEqual(actual.cancel_pct.iloc[0],50)
        self.assertTrue(np.isnan(actual.delay_pct.iloc[1]))
        self.assertTrue(np.isnan(actual.mean_late_min.iloc[1]))

    def test_id_crosswalk(self):
        """All numeric identifiers resolve exactly once, including the two island matches."""
        ref = pd.read_csv(ROOT/'reference/airport_ids.csv').set_index('airport_id')
        self.assertEqual((len(ref),ref.index.nunique(),ref.iata.nunique()),(307,307,307))
        self.assertEqual(ref.loc[[12016,14222],'iata'].tolist(),['GUM','PPG'])
        self.assertTrue(set(ref.iata)<=set(self.model['books']['origin_airport']))

    def test_target_is_excluded(self):
        """Changing a target's eventual label or actual times cannot change schedule risk."""
        sample = schedules([12],ROOT).head(40).copy()
        expected = predict(sample,self.model)
        for k in ['delayed','arrival_delay','departure_delay','cancelled','diverted']:
            sample[k] = 999
        np.testing.assert_array_equal(expected,predict(sample,self.model))

    def test_budget_ties(self):
        """Each schedule date is ranked independently, with stable tie handling."""
        days = np.repeat([1,2],[11,29])
        first = daily_flags(days,np.ones(len(days)))
        np.testing.assert_array_equal(first,daily_flags(days,np.ones(len(days))))
        self.assertEqual([int(first[days==i].sum()) for i in [1,2]],[2,5])

    def test_history_boundaries(self):
        """Verify midnight carry, inclusion edges and isolation of the current flight."""
        check_timing()

    def test_independent_history(self):
        """Compare the vectorised window against a direct filter on actual October/November data."""
        cols = ['day_of_year','scheduled_departure','origin_airport','airline','departure_delay']
        previous = read_month(10,ROOT,cols,decode=False)
        current = read_month(11,ROOT,cols,decode=False)
        actual = history_month(11,ROOT)
        events = pd.concat([previous[previous.day_of_year==304],current],ignore_index=True)
        time = events.day_of_year.astype('int64')*1440+events.scheduled_departure
        for i in [0,7,801,7000,10731,50000,95917,320503,len(current)-1]:
            target = current.iloc[i]
            t = int(target.day_of_year)*1440+int(target.scheduled_departure)
            eligible = events[(events.origin_airport==target.origin_airport)&(time>=t-315)&(time<t-165)]
            expected = []
            for group in [eligible,eligible[eligible.airline==target.airline]]:
                delay = group.departure_delay.fillna(np.inf)
                expected.extend([len(group),int((delay>=15).sum()),int((delay>=30).sum())])
            self.assertEqual(actual.iloc[i].tolist(),expected)

    def test_fallback(self):
        """Missing feed or no history returns exactly the unadjusted probability."""
        expected = score_flight(self.model,*self.schedule)
        for counts in [(None,None),((0,0,0),(0,0,0))]:
            self.assertEqual(review_flight(self.model,self.update,*self.schedule,*counts),expected)

    def test_invalid_counts(self):
        """Reject impossible subsets and counts before returning a risk estimate."""
        for counts in [((5,2,8),(2,1,0)),((5,2,0),(4,0,0)),((5,2,1),None)]:
            with self.assertRaises(ValueError):
                review_flight(self.model,self.update,*self.schedule,*counts)

    def test_review_totals(self):
        """Reconcile fixed thresholds, test months, daily gains and desk staffing."""
        perf = pd.read_csv(ROOT/'outputs/review_performance.csv')
        main = perf[perf.threshold==.30]
        for _,samples in main.groupby('method'):
            counts = ['scheduled','completed','late','all_flags','ungraded','tp','fp','tn','fn']
            total = samples[samples.period=='Nov-Dec'][counts].iloc[0]
            np.testing.assert_array_equal(total,samples[samples.period!='Nov-Dec'][counts].sum())
            self.assertEqual(total.tp+total.fp+total.ungraded,total.all_flags)
            self.assertEqual(total.tp+total.fp+total.tn+total.fn,total.completed)
        daily = pd.read_csv(ROOT/'outputs/review_daily.csv')
        self.assertEqual(daily.extra.sum(),6742)
        desk = pd.read_csv(ROOT/'outputs/ord_staffing.csv')
        self.assertTrue((desk['flags']==desk.hits+desk.false+desk.ungraded).all())
        self.assertEqual(int(desk['flags'].sum()),8258)


if __name__=='__main__':
    unittest.main()

