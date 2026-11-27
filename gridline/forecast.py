"""Gridline's own day-ahead demand forecast, built only from public data.

Why our own: EIA publishes each operator's day-ahead forecast only at about
11:00 a.m. ET *on the day it applies to*. To warn the public a day early, we
need a forecast we can make the day before.

Two versions live here:

v1 ("linear"): one linear regression per BA, refit monthly on the trailing 365 days.
v2 ("linear_v2", used): trained on up to 4 years, models demand relative to the
region's recent average so growth doesn't distort older years, adds a cold-tail
term below 20 F, and returns a range (expected and high end). Built after
diagnosing why v1 ran low in Winter Storm Elliott: the storm was 10-16 F colder
than anything in v1's one-year training window for the Southeast.

v1 details:
    demand ~ hour-of-day + weekend + holiday
             + heating degrees + cooling degrees (this hour and trailing 24h)
Linear in degrees on purpose: heating load grows roughly linearly as it gets
colder, and a linear model will extrapolate to record cold, where a tree
model would flatline at the training-set maximum.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from pandas.tseries.holiday import USFederalHolidayCalendar

from .geo import WEATHER_POINTS

BASE_F = 65.0  # balance point: below it buildings heat, above it they cool


def features(temp: pd.Series, ba: str) -> pd.DataFrame:
    """temp: hourly temperature (deg F) indexed by UTC end-of-hour timestamps."""
    lon = WEATHER_POINTS[ba][0][1]
    offset = int(round(lon / 15.0))  # rough local standard time
    local = temp.index + pd.Timedelta(hours=offset)
    t = temp.values
    hdd = np.maximum(0.0, BASE_F - t)
    cdd = np.maximum(0.0, t - BASE_F)
    t24 = temp.rolling(24, min_periods=1).mean().values
    hol = USFederalHolidayCalendar().holidays(local.min(), local.max())
    X = pd.DataFrame(index=temp.index)
    for h in range(24):
        X[f"h{h}"] = (local.hour == h).astype(float)
    X["weekend"] = (local.dayofweek >= 5).astype(float)
    X["holiday"] = local.normalize().isin(hol).astype(float)
    X["hdd"] = hdd
    X["cdd"] = cdd
    X["hdd24"] = np.maximum(0.0, BASE_F - t24)
    X["cdd24"] = np.maximum(0.0, t24 - BASE_F)
    return X


def fit(X: pd.DataFrame, y: pd.Series, ridge: float = 1.0) -> np.ndarray:
    ok = y.notna() & X.notna().all(axis=1)
    A, b = X[ok].values, y[ok].values
    return np.linalg.solve(A.T @ A + ridge * np.eye(A.shape[1]), A.T @ b)


KINDS = {
    "linear_v2": "Linear v2: 4 years, growth-adjusted, cold-tail term, with a range",
    "linear": "Linear regression on weather and calendar (original)",
    "linear_recent": "Linear regression, plus demand and temperature 48 hours earlier",
    "trees": "Gradient-boosted trees on weather and calendar",
    "trees_recent": "Gradient-boosted trees, plus demand and temperature 48 hours earlier",
    "last_week": "Baseline: same hour one week earlier",
}


def design(temp: pd.Series, demand: pd.Series, ba: str, kind: str, bias: float = 0.0) -> pd.DataFrame:
    """Inputs for one model kind. `bias` shifts only the target-day temperature;
    values from 48 hours earlier are already observed, so they are left alone."""
    X = features(temp + bias, ba)
    if kind.startswith("trees"):
        X["temp"] = (temp + bias).values
    if kind.endswith("_recent"):
        # 48 h before any hour of tomorrow is already published by noon today.
        back = X.index - pd.Timedelta(hours=48)
        X["demand_48h_ago"] = demand.reindex(back).values
        t_back = temp.reindex(back).values
        X["hdd_48h_ago"] = np.maximum(0.0, BASE_F - t_back)
        X["cdd_48h_ago"] = np.maximum(0.0, t_back - BASE_F)
    return X


def forecast_ba(
    demand: pd.Series, temp: pd.Series, ba: str, start: str, end: str,
    temp_bias_f: float = 0.0, kind: str = "linear",
) -> pd.Series:
    """Day-ahead forecast for every hour in [start, end].

    For each calendar month the model is trained only on data that ended at
    least 2 days before that month started, so it never sees the future.
    `temp_bias_f` shifts the *input* temperatures for the forecast period, to
    test how sensitive results are to weather-forecast error.
    """
    if kind == "last_week":
        idx = temp.loc[start:end].index
        return pd.Series(demand.reindex(idx - pd.Timedelta(days=7)).values, index=idx)
    X_all = design(temp, demand, ba, kind)
    X_pred = design(temp, demand, ba, kind, temp_bias_f) if temp_bias_f else X_all
    out = []
    for m0 in pd.date_range(pd.Timestamp(start).to_period("M").to_timestamp(), end, freq="MS"):
        m1 = m0 + pd.offsets.MonthBegin(1)
        train_end = m0 - pd.Timedelta(days=2)
        train_idx = demand.loc[train_end - pd.Timedelta(days=365) : train_end].index
        Xt, yt = X_all.reindex(train_idx), demand.loc[train_idx]
        ok = yt.notna() & Xt.notna().all(axis=1)
        if ok.sum() < 24 * 120:
            continue
        Xp = X_pred.loc[(X_pred.index >= m0) & (X_pred.index < m1)]
        if kind.startswith("trees"):
            from sklearn.ensemble import HistGradientBoostingRegressor
            m = HistGradientBoostingRegressor(max_iter=300, learning_rate=0.06, random_state=0)
            m.fit(Xt[ok].values, yt[ok].values)
            pred = m.predict(Xp.values)
        else:
            pred = Xp.values @ fit(Xt, yt)
        out.append(pd.Series(pred, index=Xp.index))
    if not out:
        return pd.Series(dtype=float)
    return pd.concat(out).loc[start:end]


# ------------------------------------------------------------------ v2
COLD_TAIL_F = 20.0   # below this, heat pumps switch to resistance backup heat
MAX_YEARS = 4        # training history
BAND_Q = 0.90        # high end of the range: training hours where demand ran
                     # this far above the model happened 1 hour in 10
V2_TAIL = "pooled"   # chosen by compare_v2.py on cold hours, Elliott held out


def demand_level(demand: pd.Series, index: pd.DatetimeIndex) -> pd.Series:
    """Trailing-365-day average demand, as known 2 days later, at each hour of `index`."""
    daily = demand.resample("D").mean()
    lvl = daily.rolling("365D", min_periods=120).mean().shift(2)
    return pd.Series(lvl.reindex(index.floor("D")).values, index=index)


def _prep(demand: pd.Series, temp: pd.Series, ba: str, bias: float, local_tail: bool) -> dict:
    def X_for(t):
        X = features(t, ba)
        if local_tail:
            X["cold_tail"] = np.maximum(0.0, COLD_TAIL_F - t.values)
            X["cold_tail24"] = np.maximum(0.0, COLD_TAIL_F - t.rolling(24, min_periods=1).mean().values)
        return X
    lvl = demand_level(demand, temp.index)
    return {
        "X": X_for(temp), "Xp": X_for(temp + bias) if bias else None, "lvl": lvl,
        "rel": demand.reindex(temp.index) / lvl,
        "tail": pd.Series(np.maximum(0.0, COLD_TAIL_F - temp.values), index=temp.index),
        "tail_p": pd.Series(np.maximum(0.0, COLD_TAIL_F - (temp + bias).values), index=temp.index),
        "cold": temp < 32, "cold_p": (temp + bias) < 32,
    }


def _fit_month(P: dict, m0: pd.Timestamp) -> dict | None:
    """Fit on the 4 years ending 2 days before month m0 (no peeking)."""
    train_end = m0 - pd.Timedelta(days=2)
    tr = P["rel"].loc[train_end - pd.DateOffset(years=MAX_YEARS) : train_end].dropna()
    Xt = P["X"].reindex(tr.index)
    ok = Xt.notna().all(axis=1).values
    if ok.sum() < 24 * 300:
        return None
    idx = tr.index[ok]
    coef = fit(Xt[ok], tr[ok])
    fitted = Xt[ok].values @ coef
    return {"coef": coef, "idx": idx, "y": tr[ok].values, "fitted": fitted,
            "c": P["tail"].reindex(idx).values, "cold": P["cold"].reindex(idx).values}


def build_v2(bal: pd.DataFrame, wx: pd.DataFrame, start: str, end: str,
             temp_bias_f: float = 0.0, tail: str = V2_TAIL) -> pd.DataFrame:
    """Expected (gl_fcst) and high-end (gl_hi) demand for every BA-hour.

    tail = "none":   4-year, growth-adjusted linear model, no cold-tail term
           "local":  each region learns its own extra slope below 20 F
           "pooled": one extra slope below 20 F, learned from all regions'
                     training data together (relative to each region's size)
    """
    preps = {}
    for ba in WEATHER_POINTS:
        d = bal[bal.ba == ba].set_index("utc")["demand"].sort_index()
        t = wx[wx.ba == ba].set_index("utc")["temp_f"].sort_index()
        if d.dropna().empty or t.empty:
            continue
        preps[ba] = _prep(d, t, ba, temp_bias_f, tail == "local")
    rows = []
    for m0 in pd.date_range(pd.Timestamp(start).to_period("M").to_timestamp(), end, freq="MS"):
        m1 = m0 + pd.offsets.MonthBegin(1)
        fits = {ba: f for ba, P in preps.items() if (f := _fit_month(P, m0)) is not None}
        k = 0.0
        if tail == "pooled":
            num = sum(float(((f["y"] - f["fitted"]) * f["c"]).sum()) for f in fits.values())
            den = sum(float((f["c"] ** 2).sum()) for f in fits.values())
            k = max(0.0, num / den) if den > 0 else 0.0
        for ba, f in fits.items():
            P = preps[ba]
            fit_all = f["fitted"] + k * f["c"]
            resid = (f["y"] - fit_all) / fit_all
            q_cold = np.quantile(resid[f["cold"]], BAND_Q) if f["cold"].sum() > 200 else np.quantile(resid, BAND_Q)
            q_other = np.quantile(resid[~f["cold"]], BAND_Q)
            Xsrc = P["Xp"] if P["Xp"] is not None else P["X"]
            Xp = Xsrc.loc[(Xsrc.index >= m0) & (Xsrc.index < m1)]
            lvl = P["lvl"].loc[m0:m1].dropna()
            if Xp.empty or lvl.empty:
                continue
            rel = Xp.values @ f["coef"] + k * P["tail_p"].reindex(Xp.index).values
            exp = rel * lvl.iloc[0]
            q = np.where(P["cold_p"].reindex(Xp.index).values, q_cold, q_other)
            rows.append(pd.DataFrame({"ba": ba, "utc": Xp.index, "gl_fcst": exp, "gl_hi": exp * (1 + q), "tail_k": k}))
    out = pd.concat(rows, ignore_index=True)
    return out[(out.utc >= start) & (out.utc <= end)]


def build(bal: pd.DataFrame, wx: pd.DataFrame, start: str, end: str,
          temp_bias_f: float = 0.0, kind: str = "linear") -> pd.DataFrame:
    """Forecast table: ba, utc, gl_fcst (expected) and gl_hi (high end; equals
    gl_fcst for kinds without a range). kind "linear_v2" or "linear_v2:<tail>"."""
    if kind.startswith("linear_v2"):
        return build_v2(bal, wx, start, end, temp_bias_f, kind.split(":")[1] if ":" in kind else V2_TAIL)
    rows = []
    for ba in WEATHER_POINTS:
        d = bal[bal.ba == ba].set_index("utc")["demand"].sort_index()
        t = wx[wx.ba == ba].set_index("utc")["temp_f"].sort_index()
        if d.dropna().empty:
            continue
        f = forecast_ba(d, t, ba, start, end, temp_bias_f, kind)
        rows.append(pd.DataFrame({"ba": ba, "utc": f.index, "gl_fcst": f.values, "gl_hi": f.values}))
    return pd.concat(rows, ignore_index=True)


# ------------------------------------------------------------------ planning
RARE_SUPPORT_HOURS = 24  # weather seen for less than a day in training = rare


def plan(bal: pd.DataFrame, wx: pd.DataFrame, start: str, end: str, temp_bias_f: float = 0.0) -> pd.DataFrame:
    """The demand Gridline plans against.

    Expected demand from the v2 forecast, except in rare weather, where the
    high end is used instead. Rare means the training window (same 4 years the
    model learned from) has fewer than RARE_SUPPORT_HOURS hours at this
    temperature or colder (or at this temperature or hotter). This came from
    diagnosing Elliott: forecasts failed when the cold was outside what the
    model had learned from.
    Columns: ba, utc, gl_fcst (planned), gl_expected, gl_hi, rare.
    """
    f = build_v2(bal, wx, start, end, temp_bias_f)
    parts = []
    for ba, g in f.groupby("ba"):
        w = wx[wx.ba == ba].set_index("utc").temp_f.sort_index()
        g = g.copy()
        g["m0"] = g.utc.dt.to_period("M").dt.to_timestamp()
        for m0, gm in g.groupby("m0"):
            te = m0 - pd.Timedelta(days=2)
            tr = np.sort(w.loc[te - pd.DateOffset(years=MAX_YEARS): te].dropna().values)
            t = w.reindex(gm.utc).values + temp_bias_f
            support = np.minimum(np.searchsorted(tr, t, side="right"), len(tr) - np.searchsorted(tr, t, side="left"))
            parts.append(gm.assign(rare=support < RARE_SUPPORT_HOURS))
    out = pd.concat(parts).drop(columns=["m0"])
    out["gl_expected"] = out.gl_fcst
    out["gl_fcst"] = np.where(out.rare, out.gl_hi, out.gl_expected)
    return out[["ba", "utc", "gl_fcst", "gl_expected", "gl_hi", "rare"]]
