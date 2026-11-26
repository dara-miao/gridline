# Gridline

A day-ahead grid-stress outlook for U.S. power regions, built only from public data and tested against Winter Storm Elliott (December 2022).

Grid operators have detailed control-room tools. The people who would act on a day of warning usually don't get one: hospitals checking backup generators, people on home oxygen or dialysis, water utilities whose pumps stop when the power does, and cities opening warming centers. Gridline asks the question those people need answered, once a day for every region:

> Tomorrow, can this region cover its demand plus a safety margin, counting only the neighbor help that will really be there?

## Results on Winter Storm Elliott

Six balancing authorities (BAs) cut power to customers on December 23–24, 2022 (FERC–NERC report). Gridline replayed the storm using only data that was public by noon Eastern the day before each hour.

| Region | Red outlook? | Warning before first outage |
|---|---|---|
| TVA (Tennessee Valley Authority) | Yes | **23.5 h** |
| Duke Energy Carolinas | Yes | **18.5 h** |
| Duke Energy Progress East | Yes | **18.5 h** |
| LG&E and KU (Kentucky) | Yes | start time not published |
| Santee Cooper (SC) | Yes | start time not published |
| Dominion Energy South Carolina | **No** (shed 94 MW for 17 min) | n/a |

**Read this before quoting the 5 of 6.** The red alerts depend on the cold-weather cut to supply (step 3 below), and in most of these regions that cut was too strong. Comparing our cold-adjusted supply estimate with what each region actually produced on Dec 23–24:

| Region | Our supply estimate | Actually produced | Actual ÷ estimate |
|---|---|---|---|
| TVA | 22,107 MW | 28,039 MW | 1.27 |
| Duke Energy Carolinas | 17,563 MW | 21,516 MW | 1.23 |
| Duke Energy Progress East | 11,513 MW | 11,627 MW | 1.01 |
| LG&E and KU | 4,836 MW | 6,955 MW | 1.44 |
| Santee Cooper | 3,417 MW | 3,986 MW | 1.17 |
| Dominion SC | 4,855 MW | 4,817 MW | 0.99 |
| Southern Co. (neighbor) | 45,938 MW | 44,126 MW | 0.96 |
| PJM (neighbor) | 118,107 MW | 136,841 MW | 1.16 |
| MISO (neighbor) | 91,925 MW | 109,888 MW | 1.20 |

What a region produces is a floor on what it had available, so a ratio above 1 means our estimate was too low. TVA's plants mostly held up. What actually happened there is that demand came in about 2,000 MW above forecast while its neighbors had little to spare. So the warning was right partly for the wrong reason, and the model's 7,800 MW shortfall for TVA is well above the 3,000 MW TVA actually shed. The idea that plants fail together in deep cold is sound (PJM and MISO did lose large amounts of generation), but one curve for every region overstates it for the Southeast's own fleets. Treat 5 of 6 as an encouraging first result, not a validated one.

For comparison:

- **Operators' own forecast, as EIA publishes it:** EIA posts each operator's day-ahead forecast around 11:00 a.m. ET *on the day it applies to*. Run through the same model, it gives TVA **0.5 h** of public warning and Duke **none**, since the alert would appear after the outage started.
- **Without the cold-weather adjustment:** **0 of 6** flagged. A "what has this region shown it can produce" view rated every one of them as covered by neighbors. This is the same blind spot as NERC's pre-storm assessment, which did not flag TVA or Duke.
- **Neighbor reliability:** in **40 of 78** red hours at these regions, a check that ignores donors' own safety margins would have called the region covered.
- **False alarms:** across all of 2022 outside Elliott, **1.6%** of region-days went red. Some of those were real: California is red on exactly **Aug 31 to Sep 9, 2022**, the record heat wave in which CAISO declared its highest-level energy emergency. Others were noise (see Limitations).
- **Weather-forecast error:** if every temperature input is 3 °F too warm, TVA and LG&E stay red but Duke, Duke Progress and Santee Cooper drop to yellow. At 5 °F, TVA still keeps its 23.5 h warning.

All numbers are reproduced by `python -m gridline.export` into `results/summary.json`.

**Interactive replay:** `web/index.html` (serve the `web/` folder over HTTP). The map plays the storm hour by hour. Click a region to see its numbers, proposed transfers, and Approve / Override buttons for the operator workflow.

## How it works

Units are MW for one hour in one BA throughout.

1. **Data.** [EIA-930](https://www.eia.gov/electricity/930-content/about.html) hourly demand, operator forecast, net generation and flows between every pair of connected BAs (64 BAs, July 2021 to December 2022). Hourly temperature from [Open-Meteo](https://open-meteo.com/) (ERA5 reanalysis) for 1 to 5 load centers per BA.
2. **Demand forecast** (`gridline/forecast.py`). One linear regression per BA: hour of day, weekend, holiday, and heating and cooling degrees, for this hour and the trailing 24 h. Refit monthly on the trailing 365 days, never on the month it predicts. For TVA it learns about +205 MW for each degree below 65 °F, plus +67 MW per degree of the 24-hour average, and −1,082 MW on weekends. Typical error is 5.9% (March–December 2022) versus 2.9% for operators' forecasts. That gap is the price of having a forecast a day earlier. How it was chosen is described under "Choosing the forecast" below.
3. **Own supply** (`gridline/model.py`). EIA-930 has no capacity column, so capability is the 99th percentile of daily peak net generation over the trailing year, which is about the 4th-highest day: what the BA has recently shown it can produce. A percentile rather than the maximum keeps one bad data point from inflating it. Real capacity is usually higher, since regions are rarely pushed to their limit. It is then **cut for cold**, because plants fail together in extreme cold. The cut is 0% at or above 20 °F, rising linearly to 22% at 0 °F and capped at 30%. The curve was set from the January 2014 Polar Vortex (about 22% of PJM capacity forced out near 0 °F), before looking at Elliott.
4. **Connection limits.** The 99th percentile of the daily peak flow observed in each direction between two BAs, over the trailing year. Imports from Canada and Mexico, whose operators don't report to EIA, are assumed to continue at their *typical* (median) level.
5. **Need and spare.** `need = forecast x 1.10 - own supply`. A donor's reliable spare is `own supply - its forecast x 1.10`: it only gives what it can spare while keeping its own margin.
6. **Transfer plan.** One linear program per hour across all BAs (scipy/HiGHS) maximizes MW delivered, subject to donor spare, receiver need and connection limits. Solving everything together is what stops two regions from counting on the same neighbor's spare power.
7. **Status.** Green means self-sufficient. Yellow means the need is covered by reliable help. Red means it is not covered, with more than 1% of demand uncovered.

## Choosing the forecast

Before running anything, I fixed the rule: the model with the lowest typical error from March to November 2022 wins, with December (Elliott) excluded from the choice. Five candidates, all trained and tested the same way (`python -m gridline.compare_forecasts`, results in `results/forecast_comparison.json`):

| Model | Error, Mar–Nov | Error, Elliott regions Dec 22–25 | TVA storm peak |
|---|---|---|---|
| Gradient-boosted trees + demand 48 h earlier | **3.6%** | 6.3% | 17% too low |
| Gradient-boosted trees | 4.1% | 7.4% | 18% too low |
| Linear + demand 48 h earlier | 4.5% | 8.2% | 10% too low |
| **Linear (used)** | 5.8% | 8.2% | **6% too low** |
| Same hour last week (baseline) | 6.8% | 20.6% | 32% too low |
| *Operators' own forecasts, for reference* | *2.9%* | | |

The rule picks the tree model. Run through the full replay, it catches the same 5 of 6 regions with the same warning times, but it **goes red on 4.3% of ordinary 2022 region-days versus 1.6%** for the linear model, and it badly underpredicts storm peaks because a tree model can't predict above the highest demand it has seen. Average accuracy turned out to be the wrong yardstick for a warning tool, so **Gridline keeps the linear model, overriding the pre-set rule**. The main reason, the alarm rate, comes from the non-Elliott part of 2022. Switching is one line: `FORECAST_KIND` in `gridline/export.py`.

## Choosing the supply estimate

Estimating supply lower catches more events but raises more alarms. Rerunning everything with different percentiles (`supply_percentile_tradeoff` in `results/summary.json`):

| Supply estimate | Elliott regions flagged | Ordinary 2022 region-days red |
|---|---|---|
| 80th percentile | 6 of 6 | 17.0% |
| 90th percentile | 6 of 6 | 9.0% |
| 95th percentile | 5 of 6 | 5.0% |
| **99th percentile (used)** | **5 of 6** | **1.6%** |
| Maximum | 2 of 6 | 0.8% |

A warning that fires one day in six gets ignored. The 99th percentile was chosen beforehand, for the bad-data reason above. Picking a row from this table after seeing Elliott would be tuning to the test.

## Cost

The outlook runs **once a day** on hourly data: about 1,300 small linear programs, a few seconds of CPU. There is no need for 5-minute polling. The public warning is about tomorrow, not the next five minutes.

## Run it

```bash
pip install -r requirements.txt
./scripts/download_data.sh        # ~440 MB of EIA-930 bulk CSVs, no API key
python -m gridline.load           # parse to parquet
python -m gridline.weather        # fetch temperatures (Open-Meteo, no key)
python -m gridline.estimates      # capability, connection limits, Canada/Mexico imports
python -m gridline.compare_forecasts  # optional, ~15 min: forecast model comparison
python -m gridline.export         # all analyses -> results/summary.json, web/elliott.json
python -m pytest -q
cd web && python -m http.server   # open http://localhost:8000
```

## Limitations

- **Capability is a proxy.** It doesn't know about planned maintenance, new plants, or retirements. Regions with fast demand growth (Texas, El Paso, Idaho) go red on many summer days that passed without outages. ERCOT accounts for 50 of the 311 red region-days in 2022.
- **The cold adjustment is one curve for everyone, and it was too strong for most regions that shed load** (see the table under Results). It drives the red alerts, so it is the weakest link. Fitting it per region needs more historical cold events, held out from testing.
- **Weather inputs are reanalysis** (what the weather actually was), standing in for the day-ahead forecast. The sensitivity test above bounds the effect. A live version would use NWS forecasts.
- **Help only comes from direct neighbors.** Power routed through a third region (A to B to C) isn't modeled, and neither is power-flow physics.
- **Operators already see much more.** This is not a replacement for control-room tools. It is a public, early signal for everyone outside the control room.

## Next steps

- A live daily outlook: NWS forecast in, map and alerts out, plus a plain-language "what to do" note for hospitals, water utilities and residents.
- More events: Winter Storm Uri (February 2021), the 2014 Polar Vortex, and summer heat waves. Fit regional cold curves only on events before each test.
- Model the demand surprise directly: in Elliott, TVA's demand ran above every forecast. A forecast range ("likely 31 GW, could reach 34 GW") would capture that more honestly than cutting supply.
- Use the same engine for the transmission debate: how much shortfall would a bigger connection between two regions have covered across past events?

## Layout

```
gridline/load.py       EIA-930 CSV -> tidy tables
gridline/weather.py    hourly temperature per BA
gridline/forecast.py   day-ahead demand forecast from weather (several model kinds)
gridline/compare_forecasts.py  forecast model comparison
gridline/model.py      capability, connection limits, cold adjustment, transfer LP, status
gridline/replay.py     hour-by-hour replay, evaluation against reported outages
gridline/export.py     all analyses + web payload
tests/                 unit tests for the planner and forecast leakage
web/index.html         interactive replay
```
