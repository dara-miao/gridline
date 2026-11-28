# Gridline

A day-ahead shortage warning system for U.S. grid control rooms, built only from public data and tested against Winter Storm Elliott (December 2022) and Winter Storm Uri (February 2021).

The users are operators in a national grid operator's control room. The same people watch the grid live and plan ahead, and today they have no way to see strain coming: they react after a blackout hits. Gridline gives them a warning the day before, for every region, and a plan they can act on:

> Tomorrow, can this region cover its demand plus a safety margin, counting only the neighbor help that will really be there? If not, what should we import, from whom, and by when?

## Demo

**https://dara-miao.github.io/gridline/**

A control-room screen set inside the real storm. A short guided tour runs on first visit (replay it with the **Tour** button).

- **Scenario bar:** six real moments of Elliott (storm forecast, warning day, morning of, TVA blackout, Duke blackout, aftermath), with what was happening and the temperature at each.
- **Map:** every region as **Normal**, **Tight** (relies on imports) or **Shortage**, with blackouts marked once they happen.
- **Shortage warnings:** largest first, with when strain starts and the time left to act.
- **Warning card:** why, then need, available and gap. Numbered actions: approve or decline each import before its deadline (power takes an hour to arrive), declines need a reason, and the remaining gap is escalated. Everything is logged.
- **Aftermath:** when each region was warned compared with when its power went out, plus a summary of your decisions.

To try it: open **Warning day**, approve MISO, decline PJM, escalate the gap, then open **Aftermath**.

## Results

### Winter Storm Elliott

Six balancing authorities (BAs) cut power to customers on December 23–24, 2022 (FERC–NERC report). Gridline replayed the storm using only data public by noon Eastern the day before each hour.

| Region | Warned? | Warning before first outage |
|---|---|---|
| TVA (Tennessee Valley Authority) | Yes | **23.5 h** |
| Duke Energy Carolinas | Yes | **18.5 h** |
| Duke Energy Progress East | Yes | **18.5 h** |
| LG&E and KU (Kentucky) | Yes | start time not published |
| Santee Cooper (SC) | Yes | start time not published |
| Dominion Energy South Carolina | Yes | start time not published |

It warned **for the right reason**. Supply estimates match what regions actually produced, and planned demand sits just above what actually happened:

| Region | Supply estimate | Actually produced | Planned demand | Actual demand | Estimated shortfall | Actually shed |
|---|---|---|---|---|---|---|
| TVA | 27,633 | 28,039 | 35,480 | 33,225 | 6,907 | 3,000 |
| Duke Carolinas | 20,311 | 21,516 | 21,338 | 20,879 | 1,385 | 1,900 with Duke Progress |
| Duke Progress East | 12,162 | 11,627 | 12,671 | 12,808 | 1,740 | (above) |
| LG&E and KU | 6,778 | 6,955 | 7,718 | 7,544 | 665 | 300 |
| Santee Cooper | 3,486 | 3,986 | 5,555 | 5,342 | 2,322 | 86 |
| Dominion SC | 5,044 | 4,817 | 4,845 | 4,756 | 224 | 94 |

All MW. The shortfalls are overstated: operators had emergency resources the public data doesn't show.

### Winter Storm Uri

ERCOT, SPP and MISO cut power in February 2021. Gridline warned **ERCOT 14.4 h** before its first outage and **missed SPP and MISO**. Uri was mainly a supply failure: plants and gas supply froze. Gridline v2 doesn't try to predict plant failures (see "What changed").

### Ordinary days

A shortage warning on **2.2%** of region-days in 2022 outside Elliott, and 2.1% in March–December 2021. Across about 65 regions, that's roughly one or two warnings a day nationally, so the queue ranks them by size. Some are real: California shows a shortage on **Aug 31 to Sep 9, 2022**, the record heat wave in which CAISO declared its highest-level energy emergency.

### Other comparisons (Elliott)

- **Operators' own forecasts, as EIA publishes them,** arrive around 11 a.m. ET *on the day they apply to*. Through the same model, they give no advance warning for TVA or Duke.
- **Expected demand only (no range):** 0 of 6 warned. Planning for the high end in rare weather is what catches it.
- **Donor safety margins:** 22 of 55 shortage hours at these regions would look covered if donors could drop below their own 10% margin.
- **Weather-forecast error:** with temperatures 3 °F too warm, Duke Progress, LG&E and Dominion SC drop out. At 5 °F, TVA and Santee Cooper remain.

All numbers: `python -m gridline.export` → `results/summary.json`.

## What changed, and why

The first version (v1) also flagged 5 of 6 Elliott regions, but checking *why* showed it was partly wrong. It cut every region's supply by about 20% in deep cold, assuming plants fail together. In fact, most regions that shed load produced more than v1 assumed. TVA produced 28,039 MW against v1's 22,107.

**Diagnosis.** Across all regions and all of 2022, the forecast showed no systematic error in cold weather. At Elliott's peak it ran 5–16% low. The difference: Elliott was 10–16 °F colder than anything in the one year of history v1 trained on for TVA, Duke, LG&E and Southern Co. (TVA: coldest training hour 17.5 °F, Elliott low 1.8 °F). The model had to guess how demand behaves in cold it had never seen, and a straight line guessed low. Heat pumps, common in the Southeast, switch to resistance backup heat in deep cold, so demand climbs faster than linearly. New England, which wasn't pushed past its experience, didn't shed load.

**Fix (v2):**

1. **Four years of history instead of one**, with demand measured relative to each region's recent average so growth doesn't distort older years.
2. **A cold-tail term:** extra demand per degree below 20 °F, learned from all regions together. Learned per region it was unstable and overshot TVA's Uri peak by 45%.
3. **A demand range.** In rare weather (fewer than 24 training hours at that temperature or more extreme), plan for the high end, the level demand exceeded the model by only 1 hour in 10 in training. That's 0.4% of hours in 2022.
4. **No supply cut.** Supply is what each region has recently shown it can produce.

**How it was tested.** Model choices were made on data from before Elliott, with Elliott held out. The choices are recorded in `results/forecast_comparison.json` and `results/v2_comparison.json`, including two cases where my pre-set rule picked a model I then rejected, with the reason. The "rare weather" idea itself came from studying Elliott, so Elliott is not a fully independent test. Uri and the ordinary-day warning rates are.

| | v1 | v2 |
|---|---|---|
| Elliott regions warned | 5 of 6 | **6 of 6** |
| TVA supply estimate (actual 28,039) | 22,107 | **27,633** |
| Uri regions warned | 2 of 3 | 1 of 3 |
| Ordinary days with a warning, 2022 | 1.7% | 2.2% |
| Forecast error, Mar–Nov 2022 | 5.2% | 5.3% |
| Forecast error, hours below 20 °F | 6.7% | **6.0%** |

v2 is right for the right reason on Elliott, but it gave up SPP in Uri, which v1's supply cut caught. Real storms have both causes. A calibrated, region-specific supply-risk term is the main next step.

## How it works

Units are MW for one hour in one BA throughout.

1. **Data.** [EIA-930](https://www.eia.gov/electricity/930-content/about.html) hourly demand, operator forecast, net generation and flows between connected BAs, 2018–2022. Hourly temperatures from [Meteostat](https://meteostat.net/) weather stations (NOAA observations), the nearest long-record station to 1–5 cities per BA.
2. **Demand forecast** (`gridline/forecast.py`). Per BA: hour of day, weekend, holiday, heating and cooling degrees (this hour and the past 24 h), plus the shared cold-tail term. Refit monthly on the 4 years ending 2 days before the month, never seeing the month it predicts.
3. **Planned demand.** Expected, or the high end in rare weather.
4. **Supply.** 99th percentile of daily peak generation over the trailing year (about the 4th-highest day).
5. **Connection limits.** 99th percentile of daily peak observed flow each way between two BAs. Canada and Mexico, which don't report to EIA, are assumed to send their typical (median) amount.
6. **Need and spare.** `need = planned demand × 1.10 − supply`. A donor gives only what it can spare while keeping its own 10% margin.
7. **Transfer plan.** One linear program per hour across all BAs maximizes MW delivered within donor spare, receiver need and connection limits, so two regions can't count on the same spare power.
8. **Status.** **Normal:** own supply covers demand plus 10%. **Tight:** reliable imports cover the rest. **Shortage:** still short by more than 1% of demand.
9. **Timing.** The outlook is published at noon Eastern for the next day. Each import must be approved an hour before strain starts, because power takes an hour to arrive.

Runs once a day: about 1,300 small linear programs, a few seconds of CPU.

### Supply estimate trade-off

| Supply estimate | Elliott warned | Ordinary 2022 days with a warning |
|---|---|---|
| 80th percentile | 6 of 6 | 17.5% |
| 90th percentile | 6 of 6 | 10.0% |
| 95th percentile | 6 of 6 | 5.8% |
| **99th percentile (used)** | **6 of 6** | **2.2%** |
| Maximum | 3 of 6 | 1.2% |

## Run it

```bash
pip install -r requirements.txt
./scripts/download_data.sh            # EIA-930 bulk CSVs 2018-2022, no API key
python -m gridline.load               # parse to parquet
python -m gridline.weather            # station temperatures (Meteostat, no key)
python -m gridline.estimates          # supply, connection limits, Canada/Mexico imports
python -m gridline.export             # all analyses -> results/summary.json, web/elliott.json
python -m pytest -q
cd web && python -m http.server       # demo at http://localhost:8000
```

Optional: `python -m gridline.compare_v2` (cold-tail choice) and `python -m gridline.evaluate` (v1 vs v2 on both storms).

**Deploy.** Every push to `main` that touches `web/` runs `.github/workflows/pages.yml`, which builds the site with `scripts/build_site.py` and publishes it to GitHub Pages.

## Limitations

- **Plant failures aren't predicted.** v2 misses Uri's SPP and MISO outages, which were supply failures.
- **Shortfalls are overstated.** Operators have emergency imports, demand response and reserves the public data doesn't show.
- **Weather inputs are observations,** standing in for day-ahead forecasts. The 3 °F and 5 °F tests bound the effect.
- **Supply is a proxy** for capacity. Fast-growing regions (Texas, El Paso, Idaho) show shortages on summer days that passed without outages.
- **Help only comes from direct neighbors.** No power-flow physics.

## Next steps

- A supply-risk term fitted per region on past cold events (2014, 2018, 2021), held out from testing.
- A live daily run from NWS forecasts, with alerts pushed to the control room.
- Re-check each morning with the operators' own forecasts (published around 11 a.m.) to confirm or ease the day-ahead warning.
- The same engine for transmission planning: how much shortfall would a bigger connection have covered across past storms?

## Layout

```
gridline/load.py               EIA-930 CSV -> tidy tables
gridline/weather.py            station temperatures per BA
gridline/forecast.py           demand forecasts (v1, v2) and rare-weather planning
gridline/model.py              supply, connection limits, transfer LP, status
gridline/replay.py             hour-by-hour replay, scoring against outages
gridline/export.py             all analyses + demo data
gridline/compare_forecasts.py  v1-era forecast model comparison
gridline/compare_v2.py         cold-tail choice for v2
gridline/evaluate.py           v1 vs v2 on both storms
tests/                         planner, no-peeking and rare-weather tests
web/index.html                 control-room demo (scenario, warnings, actions, tour)
web/elliott.json               hourly replay data for the demo
web/states-10m.json            U.S. state boundaries
scripts/build_site.py          wraps web/ into a standalone site
.github/workflows/pages.yml    deploys the demo to GitHub Pages
```

Data: EIA-930 (U.S. Energy Information Administration); Meteostat (CC BY-NC 4.0); FERC–NERC storm reports; U.S. state boundaries from `us-atlas` (U.S. Census Bureau).
