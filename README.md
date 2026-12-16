# Which flights deserve an early warning?

## 1. What problem does this solve?

This project helps a trip planner decide which flights to check before departure for a possible arrival delay of at least 15 minutes.

## 2. What is the business impact?

In a replay of November and December 2015, reviewing one in five schedules each day caught **51,366 of 167,343 delayed flights (30.70%)**. Checking only the riskiest departure hours caught 43,344 at the same capacity. The extra 8,022 correct flags would cover about **481,320 additional passenger journeys a month**, assuming 120 passengers per flight and full reach. Total potential monthly reach on correctly flagged flights is 51,366 × 120 ÷ 2 = 3,081,960 journeys.

There is a cost to that coverage. Of 185,643 flagged flights with a comparable arrival, 134,277 arrived below the cutoff. That is **72.33% false alarms**. Another 3,771 flags were cancelled or diverted. Passenger counts, notification delivery and savings are unknown. The 20% review limit is a planning assumption.

## 3. What did I do?

I reconciled the flight records with two lookup tables, recovered the October airport codes and compared mornings and evenings within similar schedules. I tested two regularised logistic models in date order. The selected model uses only the scheduled hour, weekday, airline, endpoints, distance band and combinations of those fields. I compared it with a historical hour rule and a constant probability baseline. I kept November and December for the final test.

## 4. What are the key findings?

- **Risk and workload differ.** Spirit had the highest annual delay rate (29.71%). Southwest handled the most late arrivals (236,626).
- **The evening gap remained.** Within comparable airline, route, month and weekday groups, the rate rose from 11.33% in the morning to 25.74% in the evening.
- **The cause depends on the outcome.** A late incoming aircraft accounted for 39.84% of delay minutes. Weather accounted for 54.35% of cancellations.
- **Some lost time can be recovered.** Among departures at least 15 minutes late, 69.85% gained time but only 20.91% finished below the delay cutoff.
- **An accurate ranking is easier than an accurate warning.** The model beat the hour rule on all 61 test dates, yet the highest-scoring tenth averaged 35.46% predicted versus 30.12% observed.

## 5. What should someone do about it?

Start with a four-week internal trial on current schedules. Ask the Chicago O’Hare desk to check inbound rotations and the LaGuardia team to watch cancellations separately. Keep the same daily workload for the comparison group. Check false alerts, misses, extra late flights found per day and calibration by airport. Require live evidence before sending passenger warnings. Refit and validate on newer records before deployment.

---

## Explore the work

| File | Purpose |
|---|---|
| [NL_FlightDelays.pdf](NL_FlightDelays.pdf) | Eleven-page decision report |
| [NL_FlightDelays.ipynb](NL_FlightDelays.ipynb) | Executed walkthrough with charts, code and checks |
| [FlightDesk.html](FlightDesk.html) | Download and open locally to explore airline trends, score an example and change review capacity |
| [CLEANING_LOG.md](CLEANING_LOG.md) | Issues, treatments, counts and references |
| [src](src) | Preparation, tables, risk scoring and automated checks |
| [data/clean](data/clean) | Twelve compressed monthly partitions and codebooks |
| [outputs](outputs) | All summaries, audits, test results and a fitted JSON model |

## Reproduce the results

The notebook is self-contained. In Colab, upload the source files to the working folder and run all cells. For a local run use Python 3.11 and run the commands below from the project root. The reference run used NumPy 2.2.0, pandas 2.2.3 and Matplotlib 3.9.3. No external prediction API or GPU is needed.

```bash
python -m pip install -r requirements.txt
python run.py --clean
python -c "from src.checks import verify; print(verify())"
python score.py 2015-11-12 UA ORD DEN 19:00 888
```

The example gives 41.2% conditional arrival risk. Try 07:00 on the same illustrative schedule. The model estimates risk if a flight completes. It cannot forecast whether a flight will be cancelled.

To rebuild from scratch, place the course files airlines.csv, airports.csv and flights.zip (or flights.csv) inside data/raw and run `python run.py`. The ZIP should contain a single flights.csv. The raw files are excluded. The checks are specific to this 2015 release. See [input fingerprints](outputs/input_hashes.json).

### Read one clean month

```python
from src.prepare import read_month
flights = read_month(10)
print(flights.head())
flights.to_csv("october_clean.csv", index=False)
```

Each row is one schedule. The reader restores nulls and decodes airline and airport codes. The six local clock fields use minutes after midnight (07:30 = 450). Delay and duration columns are minutes, distance is in miles and Monday is 1. The original 31 fields are retained with lower-case names, plus day_of_year and delayed. A missing delayed label means cancelled or diverted. Do not fill it with zero. The on-disk integer sentinel is -32768. Empty byte strings represent missing text. No pickle loading is required.

### How to check the analysis

- [Primary metric](outputs/airline_month.csv) gives delayed / completed × 100 for each airline and month. The file has 162 observed combinations. US has no rows after June. Annual rates use pooled counts.
- [Carrier and origin](outputs/carrier_airport.csv) gives cancellation rate and average minutes late among delayed flights. [Cause shares](outputs/causes_airline.csv) use minutes rather than flight counts.
- [Matched results](outputs/matched.csv) use the smaller count in each matched group on both sides. For delay the weight uses completions. For cancellations it uses all schedules.
- [Performance](outputs/performance.csv) includes the full confusion counts. ROC AUC evaluates ranking. Brier score is mean squared probability error. The [calibration table](outputs/calibration.csv) compares forecast and observed rates by score tenth. The [bootstrap](outputs/day_bootstrap.csv) resamples 61 whole days 3,000 times using seed 42. Adjacent dates may share disruptions, so the interval is descriptive.
- The model selects main effects or interactions by September–October AUC. After refitting on January–October, the model and hour rule rank all next-day schedules before seeing outcomes. The budget is rounded down each day and ties are broken with a fixed seed. Conditional rates use only flights with an observed target. The fixed penalties and six update passes are documented in [risk.py](src/risk.py). An unseen route falls back to known effects. Invalid codes are rejected.
- Use the calendar split to assess drift. November’s mean forecast was 18.57% versus 15.26% observed. December’s was 18.63% versus 20.60%. These data cover one historical year and cannot establish present-day reliability.
