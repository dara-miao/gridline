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
2. **Demand forecast** (`gridline/forecast.py`). One linear regression per BA: hour of day, weekend, holiday, and heating and cooling degrees, for this hour and the trailing 24 h. Refit monthly on the trailing 365 days, never on the month it predicts. The model is linear in degrees on purpose, so it can extrapolate to record cold. A tree model would flatline at the training maximum. Typical error is 5.9% versus 2.9% for operators' forecasts. That gap is the price of having a forecast a day earlier.
3. **Own supply** (`gridline/model.py`). EIA-930 has no capacity column, so capability is the 99th percentile of daily peak net generation over the trailing year: what the BA has recently shown it can produce. It is then **cut for cold**, because plants fail together in extreme cold. The cut is 0% at or above 20 °F, rising linearly to 22% at 0 °F and capped at 30%. The curve was set from the January 2014 Polar Vortex (about 22% of PJM capacity forced out near 0 °F), before looking at Elliott.
4. **Connection limits.** The 99th percentile of the daily peak flow observed in each direction between two BAs, over the trailing year. Imports from Canada and Mexico, whose operators don't report to EIA, are assumed to continue at their *typical* (median) level.
5. **Need and spare.** `need = forecast x 1.10 - own supply`. A donor's reliable spare is `own supply - its forecast x 1.10`: it only gives what it can spare while keeping its own margin.
6. **Transfer plan.** One linear program per hour across all BAs (scipy/HiGHS) maximizes MW delivered, subject to donor spare, receiver need and connection limits. Solving everything together is what stops two regions from counting on the same neighbor's spare power.
7. **Status.** Green means self-sufficient. Yellow means the need is covered by reliable help. Red means it is not covered, with more than 1% of demand uncovered.

The outlook runs **once a day** on hourly data: about 1,300 small linear programs, a few seconds of CPU. There is no need for 5-minute polling. The public warning is about tomorrow, not the next five minutes.

## Run it

```bash
pip install -r requirements.txt
./scripts/download_data.sh        # ~440 MB of EIA-930 bulk CSVs, no API key
python -m gridline.load           # parse to parquet
python -m gridline.weather        # fetch temperatures (Open-Meteo, no key)
python -m gridline.estimates      # capability, connection limits, Canada/Mexico imports
python -m gridline.export         # all analyses -> results/summary.json, web/elliott.json
python -m pytest -q
cd web && python -m http.server   # open http://localhost:8000
```

## Limitations

- **Capability is a proxy.** It doesn't know about planned maintenance, new plants, or retirements. Regions with fast demand growth (Texas, El Paso, Idaho) go red on many summer days that passed without outages. ERCOT accounts for 50 of the 311 red region-days in 2022.
- **The cold adjustment is one curve for everyone.** Southeastern plants are less winterized than northern ones, so a regional curve would be more accurate. It would need more historical events to fit honestly.
- **Weather inputs are reanalysis** (what the weather actually was), standing in for the day-ahead forecast. The sensitivity test above bounds the effect. A live version would use NWS forecasts.
- **Help only comes from direct neighbors.** Power routed through a third region (A to B to C) isn't modeled, and neither is power-flow physics.
- **Operators already see much more.** This is not a replacement for control-room tools. It is a public, early signal for everyone outside the control room.

## Next steps

- A live daily outlook: NWS forecast in, map and alerts out, plus a plain-language "what to do" note for hospitals, water utilities and residents.
- More events: Winter Storm Uri (February 2021), the 2014 Polar Vortex, and summer heat waves. Fit regional cold curves only on events before each test.
- Use the same engine for the transmission debate: how much shortfall would a bigger connection between two regions have covered across past events?

## Layout

```
gridline/load.py       EIA-930 CSV -> tidy tables
gridline/weather.py    hourly temperature per BA
gridline/forecast.py   day-ahead demand forecast from weather
gridline/model.py      capability, connection limits, cold adjustment, transfer LP, status
gridline/replay.py     hour-by-hour replay, evaluation against reported outages
gridline/export.py     all analyses + web payload
tests/                 unit tests for the planner and forecast leakage
web/index.html         interactive replay
```
