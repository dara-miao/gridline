"""Compare the original approach with the demand-range approach on two storms.

    python -m gridline.evaluate      (writes results/evaluation.json)

Configurations
  v1_cold_cut   original: one-year linear forecast, supply cut in deep cold
  v2_expected   new forecast (4 years, cold tail), expected demand, no supply cut
  v2_high       new forecast, plan against the high end of demand, no supply cut
  v2_high_cut   v2_high plus the old supply cut, for reference

Tested on Winter Storm Uri (Feb 2021) and Winter Storm Elliott (Dec 2022),
plus how often each goes red on ordinary days in 2021 and 2022.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from . import estimates, forecast, load, replay, weather
from .load import PROCESSED, ROOT

ELLIOTT_WIN = ("2022-12-18", "2022-12-28")
URI_WIN = ("2021-02-10", "2021-02-21")


def peak_miss(m: pd.DataFrame, bas: list[str], lo: str, hi: str) -> dict:
    w = m[m.ba.isin(bas) & (m.utc >= lo) & (m.utc < hi)]
    out = {}
    for b, g in w.groupby("ba"):
        pk = g.loc[g.demand.idxmax()]
        out[b] = {"actual_peak": int(pk.demand),
                  "expected_miss_pct": round(100 * (g.gl_fcst.max() - pk.demand) / pk.demand, 1),
                  "high_end_miss_pct": round(100 * (g.gl_hi.max() - pk.demand) / pk.demand, 1)}
    return out


def typical_error(m: pd.DataFrame) -> float:
    per = (np.abs(m.gl_fcst - m.demand) / m.demand).groupby(m.ba).median()
    return round(100 * per.median(), 2)


def main() -> dict:
    estimates.build()
    bal, wx = load.balance(), weather.weather()
    actual = bal[bal.demand > 0][["ba", "utc", "demand"]]
    fc = {k: forecast.build(bal, wx, "2021-01-01", "2022-12-31 23:00", kind=k) for k in ("linear", "linear_v2")}
    for k, f in fc.items():
        f.to_parquet(PROCESSED / f"forecast_{k}.parquet", index=False)

    out: dict = {"forecast": {}}
    storm = ((actual.utc >= "2021-02-08") & (actual.utc < "2021-02-22")) | (actual.utc >= "2022-12-15")
    for k, f in fc.items():
        m = actual.merge(f, on=["ba", "utc"]).dropna()
        ordinary = m[(m.utc >= "2022-03-01") & (m.utc <= "2022-11-30 23:00")]
        calm = m[~storm.reindex(m.index, fill_value=False) & (m.utc >= "2021-03-01") & (m.utc < "2022-12-15")]
        out["forecast"][k] = {
            "typical_error_mar_nov_2022_pct": typical_error(ordinary),
            "share_of_hours_demand_above_high_end_pct": round(100 * (calm.demand > calm.gl_hi).mean(), 1),
            "elliott_peaks": peak_miss(m, list(replay.ELLIOTT_SHED) + ["SOCO", "PJM", "MISO"], "2022-12-22", "2022-12-26"),
            "uri_peaks": peak_miss(m, ["SWPP", "MISO", "TVA", "SOCO", "AECI"], "2021-02-12", "2021-02-20"),
        }

    configs = {
        "v1_cold_cut": dict(fcst_df=fc["linear"], cold_derate=True),
        "v2_expected": dict(fcst_df=fc["linear_v2"], cold_derate=False),
        "v2_high": dict(fcst_df=fc["linear_v2"], cold_derate=False, use_high=True),
        "v2_high_cut": dict(fcst_df=fc["linear_v2"], cold_derate=True, use_high=True),
    }
    out["replay"] = {}
    for name, kw in configs.items():
        r = {}
        for ev_name, win, events in (("elliott", ELLIOTT_WIN, replay.ELLIOTT_SHED), ("uri", URI_WIN, replay.URI_SHED)):
            res, _ = replay.run(win[0], win[1], "gridline", **kw)
            r[ev_name] = replay.evaluate_event(res, events).replace({np.nan: None}).to_dict("records")
            if ev_name == "elliott":
                res.to_parquet(PROCESSED / f"replay_elliott_{name}.parquet", index=False)
        yr22, _ = replay.run("2022-01-01", "2022-12-31 23:00", "gridline", **kw)
        yr21, _ = replay.run("2021-03-01", "2021-12-31 23:00", "gridline", **kw)
        r["red_rate_2022_pct"] = replay.false_alarm_rate(yr22)["red_rate_pct"]
        r["red_rate_mar_dec_2021_pct"] = replay.false_alarm_rate(yr21, ("2099-01-01", "2099-01-02"))["red_rate_pct"]
        d = replay.daily(yr22)
        r["california_red_days_2022"] = d[(d.ba == "CISO") & (d.status == "red")].day.dt.strftime("%m-%d").tolist()
        out["replay"][name] = r
        print(name, json.dumps({k: v for k, v in r.items() if k != "california_red_days_2022"}, default=str)[:900])

    # Right-for-the-right-reason check at TVA, Dec 23-24, under the v2_high configuration.
    res = pd.read_parquet(PROCESSED / "replay_elliott_v2_high.parquet")
    w = res[(res.utc >= "2022-12-23") & (res.utc < "2022-12-25")]
    act = bal[(bal.utc >= "2022-12-23") & (bal.utc < "2022-12-25")]
    out["tva_check_v2_high"] = {
        "supply_estimate_mw": int(w[w.ba == "TVA"].capability.min()),
        "actual_max_generation_mw": int(act[act.ba == "TVA"].netgen.max()),
        "planned_demand_high_end_max_mw": int(w[w.ba == "TVA"].fcst.max()),
        "actual_max_demand_mw": int(act[act.ba == "TVA"].demand.max()),
        "max_uncovered_mw": int(w[w.ba == "TVA"].uncovered.max()),
        "actual_max_load_shed_mw": 3000,
    }
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "evaluation.json").write_text(json.dumps(out, indent=2, default=str))
    print(json.dumps(out["forecast"], indent=1)[:2500])
    print(out["tva_check_v2_high"])
    return out


if __name__ == "__main__":
    main()
