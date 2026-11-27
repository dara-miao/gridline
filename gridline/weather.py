"""Hourly temperature per BA from Meteostat weather-station records (free, no key).

Meteostat republishes NOAA airport and weather-station observations. For each
city in `geo.WEATHER_POINTS` we take the nearest station whose hourly record
covers 2018-2022, convert to deg F, fill gaps of up to 3 hours, and average the
cities for each BA. Data: Meteostat (meteostat.net), CC BY-NC 4.0.

These are observed temperatures, standing in for the day-ahead weather
forecast a live system would use; see README for the sensitivity test.
"""
from __future__ import annotations

import gzip
import io
import json
import math
import time
import urllib.request

import pandas as pd

from .geo import WEATHER_POINTS
from .load import PROCESSED, RAW

BULK = "https://bulk.meteostat.net/v2"
CACHE = RAW / "meteostat"
START, END = "2017-12-25", "2023-01-01"
MAX_KM = 80


def _get(url: str) -> bytes:
    for attempt in range(5):
        try:
            with urllib.request.urlopen(url, timeout=180) as r:
                return r.read()
        except Exception:
            if attempt == 4:
                raise
            time.sleep(10 * (attempt + 1))
    return b""


def _km(a: tuple[float, float], b: tuple[float, float]) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def stations() -> list[dict]:
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / "stations.json.gz"
    if not f.exists():
        f.write_bytes(_get(f"{BULK}/stations/lite.json.gz"))
    out = []
    for s in json.load(gzip.open(f)):
        inv = (s.get("inventory") or {}).get("hourly") or {}
        if inv.get("start") and inv["start"] <= START and (inv.get("end") or "") >= END:
            out.append(s)
    return out


def nearest(point: tuple[float, float], candidates: list[dict]) -> tuple[dict, float]:
    loc = lambda s: (s["location"]["latitude"], s["location"]["longitude"])
    best = min(candidates, key=lambda s: _km(point, loc(s)))
    return best, _km(point, loc(best))


def station_temps(sid: str) -> pd.Series:
    f = CACHE / f"{sid}.csv.gz"
    if not f.exists():
        f.write_bytes(_get(f"{BULK}/hourly/{sid}.csv.gz"))
        time.sleep(0.5)
    df = pd.read_csv(io.BytesIO(gzip.decompress(f.read_bytes())), header=None, usecols=[0, 1, 2],
                     names=["date", "hour", "temp_c"])
    # Meteostat times are UTC hour-start; EIA uses hour-end, so shift by +1 h.
    t = pd.to_datetime(df.date) + pd.to_timedelta(df.hour + 1, unit="h")
    s = pd.Series(df.temp_c.values * 9 / 5 + 32, index=t).sort_index()
    s = s[~s.index.duplicated()].loc[START:END]
    return s.reindex(pd.date_range(START, END, freq="h")).interpolate(limit=3, limit_area="inside")


def build() -> pd.DataFrame:
    cands = stations()
    chosen: dict[tuple[float, float], str] = {}
    for pts in WEATHER_POINTS.values():
        for p in pts:
            if p not in chosen:
                s, km = nearest(p, cands)
                if km > MAX_KM:
                    raise RuntimeError(f"no station within {MAX_KM} km of {p}")
                chosen[p] = s["id"]
    temps = {sid: station_temps(sid) for sid in sorted(set(chosen.values()))}
    rows = []
    for ba, pts in WEATHER_POINTS.items():
        s = pd.concat([temps[chosen[p]] for p in pts], axis=1).mean(axis=1)
        rows.append(pd.DataFrame({"ba": ba, "utc": s.index, "temp_f": s.values}))
    out = pd.concat(rows, ignore_index=True).dropna()
    out.to_parquet(PROCESSED / "weather.parquet", index=False)
    pd.Series({f"{p[0]},{p[1]}": sid for p, sid in chosen.items()}).rename("station").to_csv(
        PROCESSED / "weather_stations.csv")
    print(f"weather: {len(out):,} rows, {out.ba.nunique()} BAs, {len(temps)} stations")
    return out


def weather() -> pd.DataFrame:
    return pd.read_parquet(PROCESSED / "weather.parquet")


if __name__ == "__main__":
    build()
