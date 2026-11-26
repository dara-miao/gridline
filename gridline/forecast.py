"""Gridline's own day-ahead demand forecast, built only from public data.

Why our own: EIA publishes each operator's day-ahead forecast only at about
11:00 a.m. ET *on the day it applies to*. To warn the public a day early, we
need a forecast we can make the day before.

Model: one linear regression per BA, refit monthly on the trailing 365 days.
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


def build(bal: pd.DataFrame, wx: pd.DataFrame, start: str, end: str,
          temp_bias_f: float = 0.0, kind: str = "linear") -> pd.DataFrame:
    rows = []
    for ba in WEATHER_POINTS:
        d = bal[bal.ba == ba].set_index("utc")["demand"].sort_index()
        t = wx[wx.ba == ba].set_index("utc")["temp_f"].sort_index()
        if d.dropna().empty:
            continue
        f = forecast_ba(d, t, ba, start, end, temp_bias_f, kind)
        rows.append(pd.DataFrame({"ba": ba, "utc": f.index, "gl_fcst": f.values}))
    return pd.concat(rows, ignore_index=True)
