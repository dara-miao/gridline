"""Hourly temperature per BA from the Open-Meteo archive (ERA5 reanalysis, free, no key).

Reanalysis is what the weather *actually was*. A live system would use the
day-ahead weather forecast instead; see README "Assumptions" for how we test
sensitivity to forecast error.
"""
from __future__ import annotations

import json
import time
import urllib.request

import pandas as pd

from .geo import WEATHER_POINTS
from .load import PROCESSED

URL = "https://archive-api.open-meteo.com/v1/archive"


def _fetch(points: list[tuple[float, float]], start: str, end: str) -> list[dict]:
    lat = ",".join(f"{p[0]:.2f}" for p in points)
    lon = ",".join(f"{p[1]:.2f}" for p in points)
    q = (
        f"{URL}?latitude={lat}&longitude={lon}&start_date={start}&end_date={end}"
        "&hourly=temperature_2m&temperature_unit=fahrenheit&timezone=UTC"
    )
    for attempt in range(4):
        try:
            with urllib.request.urlopen(q, timeout=120) as r:
                data = json.load(r)
            return data if isinstance(data, list) else [data]
        except Exception:  # network hiccup or rate limit: back off and retry
            if attempt == 3:
                raise
            time.sleep(5 * 2**attempt)
    return []


def build(start: str = "2021-06-25", end: str = "2023-01-01") -> pd.DataFrame:
    points = sorted({p for pts in WEATHER_POINTS.values() for p in pts})
    temps: dict[tuple[float, float], pd.Series] = {}
    for i in range(0, len(points), 10):
        chunk = points[i : i + 10]
        for p, d in zip(chunk, _fetch(chunk, start, end)):
            idx = pd.to_datetime(d["hourly"]["time"])
            temps[p] = pd.Series(d["hourly"]["temperature_2m"], index=idx, dtype=float)
        time.sleep(1)
    rows = []
    for ba, pts in WEATHER_POINTS.items():
        s = pd.concat([temps[p] for p in pts], axis=1).mean(axis=1)
        rows.append(pd.DataFrame({"ba": ba, "utc": s.index, "temp_f": s.values}))
    out = pd.concat(rows, ignore_index=True)
    PROCESSED.mkdir(parents=True, exist_ok=True)
    out.to_parquet(PROCESSED / "weather.parquet", index=False)
    print(f"weather: {len(out):,} rows for {out.ba.nunique()} BAs")
    return out


def weather() -> pd.DataFrame:
    return pd.read_parquet(PROCESSED / "weather.parquet")


if __name__ == "__main__":
    build()
