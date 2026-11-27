"""Choose the cold-weather treatment for the v2 forecast.

Rule, fixed before running: lowest typical error on cold hours (below 20 F)
from Jan 2021 to Nov 2022. That window includes Winter Storm Uri. Winter
Storm Elliott (Dec 2022) is held out and only reported afterwards.

    python -m gridline.compare_v2   (writes results/v2_comparison.json)
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from . import forecast, load, weather
from .load import ROOT

CANDIDATES = {"v1 (1 year)": "linear", "v2, no cold tail": "linear_v2:none",
              "v2, own cold tail per region": "linear_v2:local", "v2, shared cold tail": "linear_v2:pooled"}


def err(m: pd.DataFrame) -> float:
    per = (np.abs(m.gl_fcst - m.demand) / m.demand).groupby(m.ba).median()
    return round(100 * per.median(), 2)


def peaks(m: pd.DataFrame, bas: list[str], lo: str, hi: str) -> dict:
    w = m[m.ba.isin(bas) & (m.utc >= lo) & (m.utc < hi)]
    return {b: round(100 * (g.gl_fcst.max() - g.demand.max()) / g.demand.max(), 1) for b, g in w.groupby("ba")}


def main() -> dict:
    bal, wx = load.balance(), weather.weather()
    act = bal[bal.demand > 0][["ba", "utc", "demand"]].merge(wx, on=["ba", "utc"])
    rows = []
    for name, kind in CANDIDATES.items():
        f = forecast.build(bal, wx, "2021-01-01", "2022-12-31 23:00", kind=kind)
        m = act.merge(f, on=["ba", "utc"]).dropna(subset=["gl_fcst"])
        sel = m[(m.utc < "2022-12-01")]
        rows.append({
            "model": name, "kind": kind,
            "cold_hours_error_pct": err(sel[sel.temp_f < 20]),
            "all_hours_error_pct": err(sel),
            "uri_peak_miss_pct": peaks(m, ["SWPP", "MISO", "TVA", "SOCO", "AECI"], "2021-02-12", "2021-02-20"),
            "elliott_peak_miss_pct": peaks(m, ["TVA", "DUK", "CPLE", "LGEE", "SC", "SCEG", "PJM", "MISO", "SOCO"], "2022-12-22", "2022-12-26"),
            "shared_tail_coefficient_dec2022": float(f[f.utc >= "2022-12-01"].tail_k.iloc[0]) if "tail_k" in f else None,
        })
        print(rows[-1]["model"], rows[-1]["cold_hours_error_pct"], rows[-1]["all_hours_error_pct"], flush=True)
    winner = min(rows, key=lambda r: r["cold_hours_error_pct"])
    out = {"rule": "lowest error on hours below 20 F, Jan 2021 - Nov 2022 (Elliott held out)",
           "winner": winner["kind"], "candidates": rows}
    (ROOT / "results" / "v2_comparison.json").write_text(json.dumps(out, indent=2))
    for r in rows:
        print(r["model"], "| uri", r["uri_peak_miss_pct"], "| elliott", r["elliott_peak_miss_pct"])
    print("winner:", winner["model"])
    return out


if __name__ == "__main__":
    main()
