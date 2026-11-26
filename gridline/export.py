"""Run every analysis and write results for the README and the web page.

    python -m gridline.export

Writes results/summary.json (headline numbers) and web/elliott.json (the
hour-by-hour replay that the map plays back).
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from . import forecast, load, model, replay, weather
from .geo import MAP_POS, NAMES
from .load import PROCESSED, ROOT

START, END = "2022-12-21 06:00", "2022-12-26 05:00"  # Dec 21 01:00 to Dec 26 00:00 ET
FORECAST_KIND = "linear"  # chosen over the rule winner; see results/forecast_comparison.json "decision"


def _forecast_accuracy(bal: pd.DataFrame, gl: pd.DataFrame) -> dict:
    m = bal.merge(gl, on=["ba", "utc"])
    m = m[(m.utc >= "2022-03-01") & (m.demand > 0)]
    ape = lambda f, a: (np.abs(f - a) / a)
    g = m.dropna(subset=["gl_fcst", "demand"]).groupby("ba").apply(
        lambda x: ape(x.gl_fcst, x.demand).median(), include_groups=False)
    o = m.dropna(subset=["fcst", "demand"]).groupby("ba").apply(
        lambda x: ape(x.fcst, x.demand).median(), include_groups=False)
    return {"gridline_median_error_pct": round(100 * g.median(), 1),
            "operator_median_error_pct": round(100 * o.median(), 1),
            "period": "2022-03-01 to 2022-12-31"}


def main() -> None:
    bal, wx = load.balance(), weather.weather()
    gl = forecast.build(bal, wx, "2022-01-01", "2022-12-31 23:00", kind=FORECAST_KIND)
    gl.to_parquet(PROCESSED / "gl_forecast.parquet", index=False)

    summary: dict = {"forecast_accuracy": _forecast_accuracy(bal, gl)}

    runs = {}
    for name, kw in {
        "gridline": dict(mode="gridline"),
        "gridline_no_cold_derate": dict(mode="gridline", cold_derate=False),
        "operator_forecast": dict(mode="operator"),
    }.items():
        res, tx = replay.run("2022-12-18", "2022-12-28", **kw)
        runs[name] = (res, tx)
        summary[f"elliott_{name}"] = replay.evaluate_event(res).replace({np.nan: None}).to_dict("records")

    for bias in (3.0, 5.0):
        f = forecast.build(bal, wx, "2022-12-01", "2022-12-31 23:00", temp_bias_f=bias, kind=FORECAST_KIND)
        res, _ = replay.run("2022-12-18", "2022-12-28", "gridline", fcst_df=f, temp_bias_f=bias)
        summary[f"elliott_temps_{int(bias)}F_too_warm"] = (
            replay.evaluate_event(res).replace({np.nan: None}).to_dict("records"))

    year, _ = replay.run("2022-01-01", "2022-12-31 23:00", "gridline")
    summary["year_2022_red_alerts_outside_elliott"] = replay.false_alarm_rate(year)
    d = replay.daily(year)
    ciso = d[(d.ba == "CISO") & (d.status == "red")].day.dt.strftime("%Y-%m-%d").tolist()
    summary["california_red_days_2022"] = ciso

    # How the supply estimate trades catches against alarms.
    sens = []
    for q in (0.80, 0.90, 0.95, 0.99, 1.0):
        cap_q = model.capability(bal, q)
        ev_q, _ = replay.run("2022-12-18", "2022-12-28", "gridline", cap_df=cap_q)
        yr_q, _ = replay.run("2022-01-01", "2022-12-31 23:00", "gridline", cap_df=cap_q)
        sens.append({"percentile": q, "elliott_flagged": int(replay.evaluate_event(ev_q).flagged_red.sum()),
                     "red_rate_pct": replay.false_alarm_rate(yr_q)["red_rate_pct"]})
    summary["supply_percentile_tradeoff"] = sens

    # Was the cold-adjusted supply estimate right? Compare it with what each
    # region actually produced on Dec 23-24 (production is a floor on what was
    # available, so actual > estimate means the estimate was too low).
    ev, _ = replay.run("2022-12-23", "2022-12-24 23:00", "gridline")
    act = bal[(bal.utc >= "2022-12-23") & (bal.utc < "2022-12-25")].groupby("ba").netgen.max()
    summary["supply_estimate_vs_actual_dec23_24"] = {
        b: {"estimate_mw": int(ev[ev.ba == b].capability.min()), "actual_max_mw": int(act[b]),
            "actual_over_estimate": round(float(act[b] / ev[ev.ba == b].capability.min()), 2)}
        for b in ["TVA", "DUK", "CPLE", "LGEE", "SC", "SCEG", "SOCO", "PJM", "MISO"]}

    res, tx = runs["gridline"]
    w = res[res.status == "red"]
    w = w[w.ba.isin(replay.ELLIOTT_SHED) & (w.utc >= "2022-12-23") & (w.utc < "2022-12-25 06:00")]
    summary["fragile_help"] = {
        "red_hours_at_shedding_bas": int(len(w)),
        "of_which_donor_blind_check_says_covered": int((w.naive_covered >= w.need - 0.01 * w.fcst).sum()),
    }
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "summary.json").write_text(json.dumps(summary, indent=2, default=str))

    # ---- web replay payload
    r = res[(res.utc >= START) & (res.utc <= END)].copy()
    t = tx[(tx.utc >= START) & (tx.utc <= END)]
    hours = sorted(r.utc.unique())
    bas = sorted(set(r.ba) | set(t.src) | set(t.dst))
    code = {"green": 0, "yellow": 1, "red": 2}
    frames = []
    for h in hours:
        rh = r[r.utc == h].set_index("ba")
        th = t[t.utc == h]
        frames.append({
            "t": pd.Timestamp(h).isoformat(),
            "s": {b: [code[x.status], round(x.fcst), round(x.capability), round(x.need),
                      round(x.covered), round(x.naive_covered)] for b, x in rh.iterrows()},
            "x": [[a, b, round(mw)] for a, b, mw in zip(th.src, th.dst, th.mw) if mw >= 20],
        })
    external = set(pd.read_parquet(PROCESSED / "external_supply.parquet").src)
    edges = pd.read_parquet(PROCESSED / "line_limits.parquet")
    edges = edges[edges.day == edges.day.max()]
    links = sorted({tuple(sorted((a, b))) for a, b in zip(edges.src, edges.dst)
                    if a in MAP_POS and b in MAP_POS})
    payload = {
        "bas": [{"id": b, "name": NAMES.get(b, b), "lat": MAP_POS[b][0], "lon": MAP_POS[b][1],
                 "kind": "external" if b in external else ("served" if b in set(r.ba) else "generator")}
                for b in sorted(set(bas) | {x for l in links for x in l}) if b in MAP_POS],
        "links": [list(l) for l in links],
        "frames": frames,
        "events": replay.ELLIOTT_SHED,
        "summary": summary,
    }
    (ROOT / "web" / "elliott.json").write_text(json.dumps(payload, separators=(",", ":"), default=str))
    print(json.dumps(summary, indent=2, default=str)[:3000])


if __name__ == "__main__":
    main()
