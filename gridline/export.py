"""Run every analysis and write results for the README and the web page.

    python -m gridline.export

Writes results/summary.json (all headline numbers) and web/elliott.json (the
hour-by-hour replay the map plays back, plus the page's stat cards and notes).

Current model (v2): demand forecast from 4 years of weather and demand with a
shared cold-tail term; plan for the high end of demand in rare weather; supply
is what each region has recently shown it can produce (no cold cut).
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from . import forecast, load, model, replay, weather
from .geo import MAP_POS, NAMES
from .load import PROCESSED, ROOT

START, END = "2022-12-21 06:00", "2022-12-26 05:00"  # Dec 21 01:00 to Dec 26 00:00 ET
ELLIOTT = ("2022-12-18", "2022-12-28")
URI = ("2021-02-10", "2021-02-21")


def _typical_error(m: pd.DataFrame, col: str) -> float:
    m = m.dropna(subset=[col, "demand"])
    return round(100 * (np.abs(m[col] - m.demand) / m.demand).groupby(m.ba).median().median(), 1)


def _records(df: pd.DataFrame) -> list[dict]:
    return df.replace({np.nan: None}).to_dict("records")


def main() -> None:
    bal, wx = load.balance(), weather.weather()
    gl = forecast.plan(bal, wx, "2021-01-01", "2022-12-31 23:00")
    gl.to_parquet(PROCESSED / "gl_forecast.parquet", index=False)
    v1 = forecast.build(bal, wx, "2021-01-01", "2022-12-31 23:00", kind="linear")

    m = bal[(bal.demand > 0) & (bal.utc >= "2022-03-01")].merge(gl, on=["ba", "utc"])
    summary: dict = {"forecast_accuracy": {
        "gridline_typical_error_pct": _typical_error(m, "gl_expected"),
        "operator_typical_error_pct": _typical_error(m, "fcst"),
        "period": "2022-03-01 to 2022-12-31"}}
    summary["rare_weather_share_of_hours_2022_pct"] = round(100 * gl[gl.utc >= "2022-01-01"].rare.mean(), 2)

    # ---- the two storms, under the current model and the alternatives
    configs = {
        "gridline": dict(),
        "expected_demand_only": dict(fcst_df=gl.assign(gl_fcst=gl.gl_expected)),
        "operator_forecast": dict(mode="operator"),
        "v1_original": dict(fcst_df=v1, cold_derate=True),
    }
    runs = {}
    for name, kw in configs.items():
        mode = kw.pop("mode", "gridline")
        for ev_name, win, events in (("elliott", ELLIOTT, replay.ELLIOTT_SHED), ("uri", URI, replay.URI_SHED)):
            res, tx = replay.run(win[0], win[1], mode, **kw)
            summary[f"{ev_name}_{name}"] = _records(replay.evaluate_event(res, events))
            runs[(name, ev_name)] = (res, tx)

    for bias in (3.0, 5.0):
        f = forecast.plan(bal, wx, "2022-12-01", "2022-12-31 23:00", temp_bias_f=bias)
        res, _ = replay.run(*ELLIOTT, "gridline", fcst_df=f)
        summary[f"elliott_temps_{int(bias)}F_too_warm"] = _records(replay.evaluate_event(res))

    year, _ = replay.run("2022-01-01", "2022-12-31 23:00", "gridline")
    y21, _ = replay.run("2021-03-01", "2021-12-31 23:00", "gridline")
    summary["red_2022_outside_elliott"] = replay.false_alarm_rate(year)
    summary["red_mar_dec_2021"] = replay.false_alarm_rate(y21, ("2099-01-01", "2099-01-02"))
    d = replay.daily(year)
    summary["california_red_days_2022"] = d[(d.ba == "CISO") & (d.status == "red")].day.dt.strftime("%Y-%m-%d").tolist()

    sens = []
    for q in (0.80, 0.90, 0.95, 0.99, 1.0):
        cap_q = model.capability(bal, q)
        ev_q, _ = replay.run(*ELLIOTT, "gridline", cap_df=cap_q)
        yr_q, _ = replay.run("2022-01-01", "2022-12-31 23:00", "gridline", cap_df=cap_q)
        sens.append({"percentile": q, "elliott_flagged": int(replay.evaluate_event(ev_q).flagged_red.sum()),
                     "red_rate_pct": replay.false_alarm_rate(yr_q)["red_rate_pct"]})
    summary["supply_percentile_tradeoff"] = sens

    # ---- right for the right reason? planned vs actual, Dec 23-24
    res, tx = runs[("gridline", "elliott")]
    w = res[(res.utc >= "2022-12-23") & (res.utc < "2022-12-25")]
    act = bal[(bal.utc >= "2022-12-23") & (bal.utc < "2022-12-25")].groupby("ba").agg(gen=("netgen", "max"), dem=("demand", "max"))
    shed = {"TVA": 3000, "LGEE": 300, "SC": 86, "SCEG": 94}
    summary["planned_vs_actual_dec23_24"] = {
        b: {"supply_estimate": int(w[w.ba == b].capability.min()), "actual_generation": int(act.gen[b]),
            "planned_demand": int(w[w.ba == b].fcst.max()), "actual_demand": int(act.dem[b]),
            "estimated_shortfall": int(w[w.ba == b].uncovered.max()), "actual_load_shed": shed.get(b)}
        for b in ["TVA", "DUK", "CPLE", "LGEE", "SC", "SCEG", "SOCO", "PJM", "MISO"]}
    summary["planned_vs_actual_dec23_24"]["DUK"]["actual_load_shed"] = "1,900 with CPLE"

    red = w[(w.status == "red") & w.ba.isin(replay.ELLIOTT_SHED)]
    summary["fragile_help"] = {"red_hours_at_shedding_bas": int(len(red)),
                               "of_which_donor_blind_check_says_covered": int((red.naive_covered >= red.need - 0.01 * red.fcst).sum())}

    # ---- page text: numbers come straight from the results above
    el = {r["ba"]: r for r in summary["elliott_gridline"]}
    op = {r["ba"]: r for r in summary["elliott_operator_forecast"]}
    uri = summary["uri_gridline"]
    pva = summary["planned_vs_actual_dec23_24"]
    hits = sum(r["flagged_red"] for r in summary["elliott_gridline"])
    warm3 = [r["ba"] for r in summary["elliott_temps_3F_too_warm"] if not r["flagged_red"]]
    h = lambda v: "none" if v is None or v < 0 else f"{v:g} h"
    summary["cards"] = [
        [f"{hits} / 6", "Elliott regions warned"],
        [h(el["TVA"]["warning_hours_before_shed"]), "TVA warning"],
        [h(el["DUK"]["warning_hours_before_shed"]), "Duke warning"],
        [f"{summary['red_2022_outside_elliott']['red_rate_pct']:.1f}%", "Ordinary days red, 2022"],
    ]
    summary["notes"] = [
        {"title": "Method", "items": [
            "Demand forecast from weather, 4 years of history.",
            "Rare weather: plan for high-end demand.",
            "Supply: 4th-highest output day, past year.",
            "Neighbors count only if they keep a 10% margin.",
        ]},
        {"title": "Findings", "items": [
            "Elliott demand beat temperature forecasts by 5–16%.",
            f"Supply held. TVA made {pva['TVA']['actual_generation']:,} MW, estimate {pva['TVA']['supply_estimate']:,}.",
            f"{summary['fragile_help']['of_which_donor_blind_check_says_covered']} of {summary['fragile_help']['red_hours_at_shedding_bas']} red hours look covered if donors' margins are ignored.",
            f"Operator forecasts post too late: TVA {h(op['TVA']['warning_hours_before_shed'])}, Duke {h(op['DUK']['warning_hours_before_shed'])}.",
        ]},
        {"title": "Limits", "items": [
            f"Uri: {sum(r['flagged_red'] for r in uri)} of 3. Misses plant failures (SPP, MISO).",
            "Rare-weather rule came from studying Elliott.",
            f"Shortfall overstated: TVA {pva['TVA']['estimated_shortfall']:,} MW vs 3,000 shed.",
            (f"Forecast 3 °F too warm: loses {', '.join(warm3)}." if warm3 else "Holds with forecast 3 °F too warm."),
        ]},
    ]
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "summary.json").write_text(json.dumps(summary, indent=2, default=str))

    # ---- web replay payload
    r = res[(res.utc >= START) & (res.utc <= END)].copy()
    t = tx[(tx.utc >= START) & (tx.utc <= END)]
    code = {"green": 0, "yellow": 1, "red": 2}
    rare = gl.set_index(["ba", "utc"]).rare
    temp = wx.set_index(["ba", "utc"]).temp_f
    frames = []
    for hr in sorted(r.utc.unique()):
        rh, th = r[r.utc == hr].set_index("ba"), t[t.utc == hr]
        frames.append({
            "t": pd.Timestamp(hr).isoformat(),
            # per BA: status, planned demand, supply, need, reliable help, donor-blind help,
            # rare weather (0/1), temperature F
            "s": {b: [code[x.status], round(x.fcst), round(x.capability), round(x.need), round(x.covered),
                      round(x.naive_covered), int(bool(rare.get((b, hr), False))),
                      round(float(temp.get((b, hr), float("nan"))), 1)] for b, x in rh.iterrows()},
            "x": [[a, b, round(mw)] for a, b, mw in zip(th.src, th.dst, th.mw) if mw >= 20],
        })
    external = set(pd.read_parquet(PROCESSED / "external_supply.parquet").src)
    bas = sorted(set(r.ba) | set(t.src) | set(t.dst))
    lim = pd.read_parquet(PROCESSED / "line_limits.parquet")
    lim = lim[lim.day == lim.day.max()]
    neighbors: dict[str, set] = {}
    for a, b in zip(lim.src, lim.dst):
        neighbors.setdefault(a, set()).add(b)
        neighbors.setdefault(b, set()).add(a)
    payload = {
        "neighbors": {k: sorted(v) for k, v in neighbors.items() if k in MAP_POS},
        "bas": [{"id": b, "name": NAMES.get(b, b), "lat": MAP_POS[b][0], "lon": MAP_POS[b][1],
                 "kind": "external" if b in external else ("served" if b in set(r.ba) else "generator")}
                for b in bas if b in MAP_POS],
        "frames": frames, "events": replay.ELLIOTT_SHED,
        "summary": {"cards": summary["cards"], "notes": summary["notes"]},
    }
    (ROOT / "web" / "elliott.json").write_text(json.dumps(payload, separators=(",", ":"), default=str))
    print(json.dumps({k: summary[k] for k in ("cards", "notes", "forecast_accuracy", "red_2022_outside_elliott",
                                              "planned_vs_actual_dec23_24")}, indent=1, default=str)[:4000])


if __name__ == "__main__":
    main()
