"""Replay history hour by hour, as if Gridline had been running live.

For each target day D, the outlook is "issued" the day before and uses only:
  - a demand forecast for D (Gridline's weather model, or the operator's own),
  - capability and line limits estimated from data published by then.

Outputs per BA-hour: status, need, reliable help, donor-blind help, transfers.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from . import model
from .load import PROCESSED, ROOT

EASTERN = pd.Timedelta(hours=-5)  # EST; the event is in December, no DST

# Ground truth: firm load shed during Winter Storm Elliott (FERC/NERC report).
ELLIOTT_SHED = {
    "TVA": {"days": ["2022-12-23", "2022-12-24"], "start_utc": "2022-12-23 16:31",
            "note": "~8 hours total, up to 3,000 MW. First shed 10:31 a.m. CT Dec 23"},
    "DUK": {"days": ["2022-12-24"], "start_utc": "2022-12-24 11:30",
            "note": "Duke Carolinas + Progress: 3 hours, up to 1,900 MW combined, from ~6:30 a.m. ET Dec 24"},
    "CPLE": {"days": ["2022-12-24"], "start_utc": "2022-12-24 11:30",
             "note": "See DUK (combined figure)"},
    "LGEE": {"days": ["2022-12-23", "2022-12-24"], "start_utc": None,
             "note": "~4 hours, up to 300 MW"},
    "SC": {"days": ["2022-12-24"], "start_utc": None, "note": "86 MW for 9 minutes"},
    "SCEG": {"days": ["2022-12-24"], "start_utc": None, "note": "94 MW for 17 minutes"},
}


# Winter Storm Uri, Feb 2021 (FERC-NERC report). Start time published only for ERCOT.
URI_SHED = {
    "ERCO": {"days": ["2021-02-15", "2021-02-16", "2021-02-17", "2021-02-18"], "start_utc": "2021-02-15 07:25",
             "note": "Up to 20,000 MW, nearly three days. First shed 1:25 a.m. CT Feb 15"},
    "SWPP": {"days": ["2021-02-15", "2021-02-16"], "start_utc": None, "note": "About 5 hours total, up to 2,700 MW"},
    "MISO": {"days": ["2021-02-15", "2021-02-16"], "start_utc": None, "note": "MISO South, over 2 hours, up to 700 MW"},
}


def _issue_time(utc: pd.Series, mode: str) -> pd.Series:
    """When the outlook for this hour would have been public.

    gridline: issued 12:00 ET the day before (after the day-1 weather forecast).
    operator: EIA posts the operator's forecast ~11:00 ET on the day itself.
    """
    eastern_day = (utc + EASTERN).dt.floor("D")
    if mode == "gridline":
        return eastern_day - pd.Timedelta(hours=12) - EASTERN  # noon ET, day before
    return eastern_day + pd.Timedelta(hours=11) - EASTERN


def daily_low(temp_bias_f: float = 0.0) -> dict:
    """Day's low temperature per (UTC day, BA): the input to the cold derate."""
    wx = pd.read_parquet(PROCESSED / "weather.parquet")
    wx["day"] = wx.utc.dt.floor("D")
    lows = wx.groupby(["day", "ba"]).temp_f.min() + temp_bias_f
    return lows.to_dict()


def run(start: str, end: str, mode: str = "gridline", reserve: float = model.RESERVE,
        fcst_df: pd.DataFrame | None = None, cold_derate: bool = False,
        temp_bias_f: float = 0.0, cap_df: pd.DataFrame | None = None,
        use_high: bool = False) -> tuple[pd.DataFrame, pd.DataFrame]:
    """use_high: plan against the high end of the demand range (gl_hi) instead of
    the expected value. Only meaningful for forecasts that carry a range."""
    bal = pd.read_parquet(PROCESSED / "balance.parquet")
    lows = daily_low(temp_bias_f) if cold_derate else {}
    cap = cap_df if cap_df is not None else pd.read_parquet(PROCESSED / "capability.parquet")
    lim = pd.read_parquet(PROCESSED / "line_limits.parquet")
    ext = pd.read_parquet(PROCESSED / "external_supply.parquet")
    # Imports from Canada/Mexico: a donor whose spare is its typical delivery.
    lim = pd.concat([lim[~lim.src.isin(set(ext.src))], ext], ignore_index=True)
    ext_cap = ext.groupby(["day", "src"]).limit.sum()
    if mode == "gridline":
        f = fcst_df if fcst_df is not None else pd.read_parquet(PROCESSED / "gl_forecast.parquet")
        col = "gl_hi" if use_high and "gl_hi" in f.columns else "gl_fcst"
        f = f[["ba", "utc", col]].rename(columns={col: "f"})
    else:
        f = bal[["ba", "utc", "fcst"]].rename(columns={"fcst": "f"})
    f = f[(f.utc >= start) & (f.utc <= end)].dropna()
    f = f[f.f > 0]
    f["day"] = f.utc.dt.floor("D")
    cap_by_day = {d: g.set_index("ba").capability.to_dict() for d, g in cap.groupby("day")}
    for (d, src), v in ext_cap.items():
        cap_by_day.setdefault(d, {})[src] = v
    lim_by_day = {d: {(r.src, r.dst): r.limit for r in g.itertuples()} for d, g in lim.groupby("day")}
    gen_only = (set(cap.ba) - set(bal.dropna(subset=["fcst"]).ba)) | set(ext.src)

    rows, xfers = [], []
    for utc, g in f.groupby("utc"):
        day = utc.floor("D")
        c = cap_by_day.get(day, {})
        fc = {b: v for b, v in zip(g.ba, g.f) if b in c}
        cap_h = {b: c[b] * (1 - model.cold_derate(lows.get((day, b), float("nan"))))
                 for b in list(fc) + [x for x in gen_only if x in c]}
        r = model.assess_hour(fc, cap_h, lim_by_day.get(day, {}), reserve)
        for b in fc:
            rows.append((b, utc, fc[b], cap_h[b], r.need[b], r.covered.get(b, 0.0),
                         r.naive_covered.get(b, 0.0), r.status[b]))
        xfers += [(utc, s, d, mw) for s, d, mw in r.transfers]
    res = pd.DataFrame(rows, columns=["ba", "utc", "fcst", "capability", "need",
                                      "covered", "naive_covered", "status"])
    res["uncovered"] = (res.need - res.covered).clip(lower=0)
    res["issued"] = _issue_time(res.utc, mode)
    tx = pd.DataFrame(xfers, columns=["utc", "src", "dst", "mw"])
    return res, tx


def daily(res: pd.DataFrame) -> pd.DataFrame:
    """Worst status per BA per Eastern-time day."""
    order = {"green": 0, "yellow": 1, "red": 2}
    r = res.assign(day=(res.utc + EASTERN).dt.floor("D"), lvl=res.status.map(order))
    g = r.groupby(["ba", "day"])
    out = g.agg(lvl=("lvl", "max"), red_hours=("lvl", lambda x: int((x == 2).sum())),
                max_uncovered=("uncovered", "max"), issued=("issued", "min")).reset_index()
    out["status"] = out.lvl.map({v: k for k, v in order.items()})
    return out.drop(columns="lvl")


def evaluate_event(res: pd.DataFrame, events: dict | None = None) -> pd.DataFrame:
    """Did each BA that shed load get a red outlook, and how early?"""
    rows = []
    for ba, ev in (events or ELLIOTT_SHED).items():
        r = res[(res.ba == ba) & (res.status == "red")]
        days = [pd.Timestamp(d) for d in ev["days"]]
        in_window = r[(r.utc + EASTERN).dt.floor("D").isin(days)]
        hit = not in_window.empty
        lead = None
        if hit and ev["start_utc"]:
            first_alert = in_window.issued.min()
            lead = (pd.Timestamp(ev["start_utc"]) - first_alert).total_seconds() / 3600
        rows.append({"ba": ba, "flagged_red": hit, "red_hours": len(in_window),
                     "warning_hours_before_shed": None if lead is None else round(lead, 1),
                     "max_uncovered_mw": round(in_window.uncovered.max(), 0) if hit else 0})
    return pd.DataFrame(rows)


def false_alarm_rate(res: pd.DataFrame, exclude_days: tuple[str, str] = ("2022-12-22", "2022-12-27")) -> dict:
    d = daily(res)
    lo, hi = pd.Timestamp(exclude_days[0]), pd.Timestamp(exclude_days[1])
    normal = d[(d.day < lo) | (d.day > hi)]
    red = normal[normal.status == "red"]
    return {
        "ba_days": int(len(normal)),
        "red_ba_days": int(len(red)),
        "red_rate_pct": round(100 * len(red) / max(len(normal), 1), 2),
        "red_by_ba": red.groupby("ba").size().sort_values(ascending=False).to_dict(),
    }


if __name__ == "__main__":
    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    for mode, derate in (("gridline", False), ("gridline", True), ("operator", True)):
        res, tx = run("2022-12-18", "2022-12-28", mode, cold_derate=derate)
        print(f"\n== Elliott, {mode} forecast, cold derate={derate} ==")
        if not derate:
            continue
        print(evaluate_event(res).to_string(index=False))
        res.to_parquet(PROCESSED / f"replay_{mode}.parquet", index=False)
        tx.to_parquet(PROCESSED / f"transfers_{mode}.parquet", index=False)
