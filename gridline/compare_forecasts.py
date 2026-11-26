"""Compare candidate day-ahead demand forecasts.

Decision rule, fixed before running: the winner is the model with the lowest
typical error from March to November 2022. December (Winter Storm Elliott) is
excluded from the choice so the storm can't influence which model we use.
It is reported separately afterwards.

    python -m gridline.compare_forecasts
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

from . import forecast, load, weather
from .load import ROOT

CHOOSE = ("2022-03-01", "2022-11-30 23:00")
STORM = ("2022-12-22", "2022-12-26")
STORM_BAS = ["TVA", "DUK", "CPLE", "LGEE", "SC", "SCEG"]


def typical_error(m: pd.DataFrame, col: str) -> float:
    """Median over BAs of each BA's median absolute % error."""
    m = m.dropna(subset=[col, "demand"])
    per_ba = (np.abs(m[col] - m.demand) / m.demand).groupby(m.ba).median()
    return round(100 * per_ba.median(), 2)


def main() -> dict:
    bal, wx = load.balance(), weather.weather()
    actual = bal[bal.demand > 0][["ba", "utc", "demand", "fcst"]]
    rows, storm_peaks = [], {}
    for kind, label in forecast.KINDS.items():
        f = forecast.build(bal, wx, "2022-03-01", "2022-12-31 23:00", kind=kind)
        m = actual.merge(f, on=["ba", "utc"])
        choose = m[(m.utc >= CHOOSE[0]) & (m.utc <= CHOOSE[1])]
        storm = m[(m.utc >= STORM[0]) & (m.utc < STORM[1]) & m.ba.isin(STORM_BAS)]
        # Peak demand at storm regions: how far below the real peak was the forecast?
        pk = storm.groupby("ba").agg(actual=("demand", "max"), forecast=("gl_fcst", "max"))
        storm_peaks[kind] = {b: {"actual": int(r.actual), "forecast": int(r.forecast),
                                 "miss_pct": round(100 * (r.forecast - r.actual) / r.actual, 1)}
                             for b, r in pk.iterrows()}
        rows.append({"kind": kind, "model": label,
                     "error_mar_nov_pct": typical_error(choose, "gl_fcst"),
                     "error_elliott_regions_dec22_25_pct": typical_error(storm, "gl_fcst"),
                     "tva_peak_miss_pct": storm_peaks[kind]["TVA"]["miss_pct"]})
    ops = actual[(actual.utc >= CHOOSE[0]) & (actual.utc <= CHOOSE[1])]
    table = pd.DataFrame(rows).sort_values("error_mar_nov_pct")
    out = {"rule": "lowest error Mar-Nov 2022 wins; December excluded from the choice",
           "winner": table.iloc[0]["kind"],
           "operator_forecast_error_mar_nov_pct": typical_error(ops, "fcst"),
           "table": table.to_dict("records"), "storm_peaks": storm_peaks}
    (ROOT / "results").mkdir(exist_ok=True)
    (ROOT / "results" / "forecast_comparison.json").write_text(json.dumps(out, indent=2))
    print(table.to_string(index=False))
    print("operator forecast error Mar-Nov:", out["operator_forecast_error_mar_nov_pct"], "%")
    print("winner:", out["winner"])
    return out


if __name__ == "__main__":
    main()
