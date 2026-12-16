# Cleaning log

The input contains 5,819,079 flight schedules, 14 airlines and 322 airports. All schedules are retained. The primary metric uses 5,714,008 measurable arrivals. The remaining 89,884 cancellations and 15,187 diversions stay in the schedule totals.

| Check or issue | Treatment | Effect in this file |
|---|---|---|
| Schema, types and dates | Read in 150,000-row chunks, require all 31 fields, parse dates and verify ISO weekdays. Validate integer fields and storage bounds before casting. | One year, 12 months, all dates and weekdays valid. |
| Duplicate schedules | Test date, airline, flight number, both airports and scheduled departure together across chunk boundaries. A repeated full row would also repeat this key. | Zero duplicate keys. No deletions. |
| Lookup cardinality | Require unique nonblank IATA codes. Use codebooks and validated many-to-one joins for names. | All 14 airlines and both airport endpoints resolve. No row multiplication. |
| October changes identifier format | Map both five-digit endpoints through [the crosswalk](reference/airport_ids.csv). Preserve the source of each mapping. | Recovered 486,165 flights, or 972,330 endpoint values. A direct IATA-only join would miss 8.35% of the year. |
| Crosswalk uncertainty | Match 289 IDs to the geographic reference. Infer the other 18 from route partners and distances. Check directed endpoints plus distance against other months without using delay labels. | 307 distinct IDs map to 307 codes. Three October flights have no repeated route-distance triple outside October (LAX to SNA, BGR to EWR, GPT to VPS). Retain and flag for review. |
| Coordinates | Validate latitude and longitude ranges. Keep ECP, PBG and UST despite missing coordinates. Use reported distance. | Three missing pairs, 5,008 scheduled departures retained. |
| Missing tail numbers | Leave missing. All belong to cancellations. Aircraft identification is excluded from the model. | 14,721 blanks, no missing tails on completions. |
| Scheduled duration | Leave missing. Never impute a planned duration from actual elapsed time. | Six blanks, five cancelled and one diverted. |
| Departure time and delay | Preserve blank movements. A recorded gate departure alone cannot prove a completed flight. | 86,153 blanks in each column, all cancelled. Another 3,731 cancellations have a recorded departure. |
| Taxi and wheels | Check nonnegative durations. Do not infer movement after a cancellation or diversion. | 89,047 blanks each in taxi-out and wheels-off. 92,513 each in wheels-on, taxi-in and arrival time, comprising 89,884 cancellations and 2,629 diversions. |
| Elapsed time, air time and arrival delay | Keep missing records for cancellation analysis. Do not create a zero-delay label. | 105,071 blanks in each column, exactly the non-completions. No other unlabelled arrivals. |
| Delay threshold and outliers | Use arrival delay >= 15 including exactly 15. Keep negative values and genuine disruption tails. Avoid clock subtraction across time zones. | 1,063,439 delayed and 4,650,569 below cutoff. Arrival delays range from -87 to 1,971 minutes. |
| Numeric clocks | Check minutes 00 to 59. Convert HHMM to minutes after midnight, allowing 2400 as midnight. The scheduled date is retained. Do not assume a date for actual arrival. | 5,703 values of 2400 across six columns. No other invalid clocks. |
| Status and possible values | Require binary, mutually exclusive outcome flags, different endpoints, positive distance and valid flight numbers. Test negative and zero durations. | Zero conflicting flags, zero invalid distances and zero nonpositive recorded durations. |
| Timing disagreements | Retain reported values and flag both exceptions. NK 1012 on 24 Dec was cancelled. Its departure clock implies 179 minutes, while its delay says 1. F9 1360 on 4 July shows -20 on arrival, while the duration identity implies -22. | Neither changes an arrival label. The first has no graded outcome. The second was early either way. Taxi plus air time agrees with recorded elapsed time wherever both exist. |
| Cancellation reason | Keep null for non-cancellations. Decode A carrier, B weather, C national aviation system and D security. | 5,729,195 structural blanks. All 89,884 cancellations have a valid code. |
| Cause attribution | Leave all five fields blank where they do not apply. Sum only recorded minutes and verify each delayed row against its arrival delay. | 4,755,640 blanks per cause. All 1,063,439 delayed rows reconcile, with 62,651,867 minutes. |
| Airline coverage | Keep observed carrier-month pairs only. | 162 of 168 possible combinations. US has no records from July through December. |
| Arithmetic checks | Widen stored counts before computing percentages. Test all published group rates against their numerator and denominator. | 7,822 grouped rows checked. Undefined averages and rates remain missing. |

## Evidence and limits

[Column audit](outputs/column_audit.csv) covers every raw field in all three files. [Nulls by outcome](outputs/missing_by_status.csv) separates missing values from those that do not apply. [Checks](outputs/checks.json) records clock exceptions, outcome reconciliation and conversion counts. Input hashes identify the exact source files used.

The [USA Airport Geographic Information table](https://gist.github.com/Echo226/c2fba4e7edf964ccfcfa8de919aaad98) supplies the numeric ID and airport code pairs marked geographic_lookup. The 18 route_mileage rows are inferred, so a future production version should replace them with a dated official crosswalk. The mapping is fixed before fitting and never uses arrival performance.

The [Bureau of Transportation Statistics reporting directive, sections VIII–IX](https://www.bts.gov/topics/airlines-and-airports/number-22-technical-directive-time-reporting-effective-jan-1-2013) describes cancellation categories and the treatment of late and diverted flights. The [BTS explanation of late aircraft](https://www.transtats.bts.gov/AircraftDelay/mainpage.aspx) explains why the original cause of a knock-on delay cannot always be identified. The 2015 schedules and dimension tables come from the three course files. No transaction or passenger data are present.
