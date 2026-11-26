"""Load EIA-930 six-month bulk CSVs into two tidy tables.

balance:      one row per (ba, utc hour): demand forecast, demand, net generation,
              total interchange. All values in MW (= MWh over the hour).
interchange:  one row per (ba, neighbor, utc hour): MW flowing from `ba` to
              `neighbor`. EIA convention: positive = export out of `ba`.

Times are UTC "end of hour" timestamps, as EIA publishes them.
"""
from __future__ import annotations

import glob
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
PROCESSED = ROOT / "data" / "processed"

_TIME_FMT = "%m/%d/%Y %I:%M:%S %p"


def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s.astype(str).str.replace(",", ""), errors="coerce")


def load_balance_csv(path: str | Path) -> pd.DataFrame:
    cols = {
        "Balancing Authority": "ba",
        "Region": "region",
        "UTC Time at End of Hour": "utc",
        "Demand Forecast (MW)": "fcst",
        # EIA's "Adjusted" columns have obvious reporting errors cleaned up.
        "Demand (MW) (Adjusted)": "demand",
        "Net Generation (MW) (Adjusted)": "netgen",
        "Total Interchange (MW) (Adjusted)": "interchange",
    }
    df = pd.read_csv(path, usecols=list(cols), dtype=str).rename(columns=cols)
    df["utc"] = pd.to_datetime(df["utc"], format=_TIME_FMT)
    for c in ("fcst", "demand", "netgen", "interchange"):
        df[c] = _num(df[c])
    return df


def load_interchange_csv(path: str | Path) -> pd.DataFrame:
    cols = {
        "Balancing Authority": "ba",
        "Directly Interconnected Balancing Authority": "neighbor",
        "UTC Time at End of Hour": "utc",
        "Interchange (MW)": "mw",
    }
    df = pd.read_csv(path, usecols=list(cols), dtype=str).rename(columns=cols)
    df["utc"] = pd.to_datetime(df["utc"], format=_TIME_FMT)
    df["mw"] = _num(df["mw"])
    return df.dropna(subset=["mw"])


def build(raw_dir: Path = RAW, out_dir: Path = PROCESSED) -> None:
    """Parse every raw file once and cache as parquet."""
    out_dir.mkdir(parents=True, exist_ok=True)
    bal = pd.concat(
        [load_balance_csv(p) for p in sorted(glob.glob(str(raw_dir / "EIA930_BALANCE_*.csv")))]
    )
    ix = pd.concat(
        [load_interchange_csv(p) for p in sorted(glob.glob(str(raw_dir / "EIA930_INTERCHANGE_*.csv")))]
    )
    bal = bal.drop_duplicates(["ba", "utc"]).sort_values(["ba", "utc"])
    ix = ix.drop_duplicates(["ba", "neighbor", "utc"]).sort_values(["ba", "neighbor", "utc"])
    bal.to_parquet(out_dir / "balance.parquet", index=False)
    ix.to_parquet(out_dir / "interchange.parquet", index=False)
    print(f"balance: {len(bal):,} rows, {bal.ba.nunique()} BAs, {bal.utc.min()} .. {bal.utc.max()}")
    print(f"interchange: {len(ix):,} rows")


def balance() -> pd.DataFrame:
    return pd.read_parquet(PROCESSED / "balance.parquet")


def interchange() -> pd.DataFrame:
    return pd.read_parquet(PROCESSED / "interchange.parquet")


if __name__ == "__main__":
    build()
