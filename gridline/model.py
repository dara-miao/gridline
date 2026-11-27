"""Strain scoring and the transfer planner.

All quantities are MW for one hour in one balancing authority (BA).

Definitions
-----------
capability   Estimated own supply: the 99th percentile of daily peak net
             generation over the trailing 365 days. EIA-930 has no capacity
             column, so this is "what the BA has recently shown it can
             produce". Using a percentile, not the max, ignores bad data spikes.
line limit   Estimated limit on how much one BA can send another: the 99th
             percentile of daily peak observed flow in that direction, trailing
             365 days. Real limits are physical; this is a conservative proxy.
reserve      Safety margin a BA should keep above forecast demand (default 10%).
need         fcst * (1 + reserve) - capability. Power a BA must import to hold
             its reserve. <= 0 means self-sufficient.
spare        capability - fcst * (1 + reserve), for a donor. Only spare a donor
             can give *while keeping its own reserve* counts as reliable.
naive spare  capability - fcst. What a check that ignores the donor's own
             safety margin would count. The gap between the two is "fragile"
             help: power that is likely to be withdrawn under stress.

Status for each BA-hour
-----------------------
green   need <= 0
yellow  need > 0 but reliable neighbor help covers it
red     need not covered by reliable help (uncovered > 1% of demand)
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy.optimize import linprog

RESERVE = 0.10
RED_TOL = 0.01  # ignore uncovered amounts below 1% of forecast demand
LAG_DAYS = 2  # interchange data publishes with a 2-day lag; be conservative

# Cold-weather derate (v1 only; off by default since v2, kept for comparison).
# Checked against Elliott, it cut supply far more than what happened in the
# regions that shed load. In extreme cold, plants fail together (frozen gas
# supply, frozen instruments, fuel-handling problems), so "what this BA has
# shown it can produce" overstates what it will have. Calibrated BEFORE looking
# at Elliott, from the January 2014 Polar Vortex, when ~22% of PJM's capacity
# (about 40 GW) was forced out with temperatures near 0 F. We model zero
# extra outages at or above 20 F, rising linearly to 22% at 0 F, capped at 30%.
DERATE_START_F = 20.0
DERATE_AT_0F = 0.22
DERATE_CAP = 0.30


def cold_derate(tmin_f: float) -> float:
    """Fraction of capability expected to be unavailable, given the day's low."""
    if tmin_f != tmin_f or tmin_f >= DERATE_START_F:  # NaN or mild
        return 0.0
    return min(DERATE_CAP, DERATE_AT_0F * (DERATE_START_F - tmin_f) / DERATE_START_F)


# ---------------------------------------------------------------- estimates
def capability(bal: pd.DataFrame, q: float = 0.99) -> pd.DataFrame:
    """Daily capability estimate per BA, using only data known by that day.

    q is the percentile of daily peaks over the trailing year (1.0 = the max).
    """
    g = bal.dropna(subset=["netgen"]).copy()
    g["day"] = g["utc"].dt.floor("D")
    daily = g.groupby(["ba", "day"])["netgen"].max().reset_index()
    out = []
    for ba, d in daily.groupby("ba"):
        s = d.set_index("day")["netgen"].asfreq("D")
        roll = s.rolling("365D", min_periods=120)
        cap = (roll.max() if q >= 1 else roll.quantile(q)).shift(LAG_DAYS)
        out.append(pd.DataFrame({"ba": ba, "day": cap.index, "capability": cap.values}))
    return pd.concat(out, ignore_index=True).dropna()


def directed_flows(ix: pd.DataFrame) -> pd.DataFrame:
    """Hourly MW flowing src -> dst, merging both BAs' reports."""
    a = ix.rename(columns={"ba": "src", "neighbor": "dst"})
    b = ix.rename(columns={"ba": "dst", "neighbor": "src"}).assign(mw=lambda x: -x.mw)
    f = pd.concat([a, b]).groupby(["src", "dst", "utc"])["mw"].mean().reset_index()
    f["mw"] = f["mw"].clip(lower=0)
    return f


def line_limits(ix: pd.DataFrame) -> pd.DataFrame:
    f = directed_flows(ix)
    f["day"] = f["utc"].dt.floor("D")
    daily = f.groupby(["src", "dst", "day"])["mw"].max().reset_index()
    out = []
    for (s, d), g in daily.groupby(["src", "dst"]):
        x = g.set_index("day")["mw"].asfreq("D")
        lim = x.rolling("365D", min_periods=60).quantile(0.99).shift(LAG_DAYS)
        out.append(pd.DataFrame({"src": s, "dst": d, "day": lim.index, "limit": lim.values}))
    out = pd.concat(out, ignore_index=True).dropna()
    return out[out["limit"] > 1]


def external_supply(ix: pd.DataFrame, reporting: set[str]) -> pd.DataFrame:
    """Typical imports from neighbors that don't report to EIA (Canada, Mexico).

    Hydro-Quebec, Ontario, Manitoba etc. never appear as BAs in EIA-930, so we
    can't score their own strain. We assume they keep delivering their
    *typical* amount: the trailing-365-day median of daily average flow into
    each U.S. BA. Not their maximum: they face the same weather.
    """
    f = directed_flows(ix)
    f = f[~f.src.isin(reporting) & f.dst.isin(reporting)].copy()
    f["day"] = f["utc"].dt.floor("D")
    daily = f.groupby(["src", "dst", "day"])["mw"].mean().reset_index()
    out = []
    for (s, d), g in daily.groupby(["src", "dst"]):
        x = g.set_index("day")["mw"].asfreq("D")
        typ = x.rolling("365D", min_periods=60).median().shift(LAG_DAYS)
        out.append(pd.DataFrame({"src": s, "dst": d, "day": typ.index, "limit": typ.values}))
    out = pd.concat(out, ignore_index=True).dropna()
    return out[out["limit"] > 1]


# ---------------------------------------------------------------- planner
@dataclass
class HourResult:
    status: dict[str, str]
    need: dict[str, float]
    covered: dict[str, float]  # reliable help planned
    naive_covered: dict[str, float]  # help a donor-blind check would count
    transfers: list[tuple[str, str, float]] = field(default_factory=list)


def allocate(
    need: dict[str, float], spare: dict[str, float], limits: dict[tuple[str, str], float]
) -> tuple[dict[str, float], list[tuple[str, str, float]]]:
    """Split donor spare across BAs in need, all at once (one linear program).

    maximize   total MW delivered
    subject to each donor gives at most its spare,
               each receiver gets at most its need,
               each connection carries at most its limit.
    Solving everyone together is what stops two BAs from both counting on
    the same neighbor's spare power.
    """
    edges = [
        (s, r, lim)
        for (s, r), lim in limits.items()
        if need.get(r, 0) > 0 and spare.get(s, 0) > 0 and lim > 0
    ]
    covered = {r: 0.0 for r in need if need[r] > 0}
    if not edges:
        return covered, []
    n = len(edges)
    donors = sorted({e[0] for e in edges})
    recvs = sorted({e[1] for e in edges})
    A, b = [], []
    for d in donors:
        A.append([1.0 if e[0] == d else 0.0 for e in edges]); b.append(spare[d])
    for r in recvs:
        A.append([1.0 if e[1] == r else 0.0 for e in edges]); b.append(need[r])
    res = linprog(
        c=-np.ones(n), A_ub=np.array(A), b_ub=np.array(b),
        bounds=[(0, e[2]) for e in edges], method="highs",
    )
    x = res.x if res.success else np.zeros(n)
    transfers = []
    for (s, r, _), v in zip(edges, x):
        if v > 0.5:
            covered[r] += v
            transfers.append((s, r, float(v)))
    return covered, transfers


def assess_hour(
    fcst: dict[str, float],
    cap: dict[str, float],
    limits: dict[tuple[str, str], float],
    reserve: float = RESERVE,
) -> HourResult:
    need = {b: fcst[b] * (1 + reserve) - cap[b] for b in fcst if b in cap}
    spare = {b: -v for b, v in need.items() if v < 0}
    naive = {b: cap[b] - fcst[b] for b in need if cap[b] - fcst[b] > 0}
    # generation-only BAs: no customers, all capability is spare
    for b, c in cap.items():
        if b not in fcst:
            spare[b] = naive[b] = c
    covered, transfers = allocate(need, spare, limits)
    naive_cov, _ = allocate(need, naive, limits)
    status = {}
    for b, n in need.items():
        if n <= 0:
            status[b] = "green"
        elif n - covered.get(b, 0) > RED_TOL * fcst[b]:
            status[b] = "red"
        else:
            status[b] = "yellow"
    return HourResult(status, need, covered, naive_cov, transfers)
