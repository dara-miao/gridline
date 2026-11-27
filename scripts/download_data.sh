#!/usr/bin/env bash
# Download EIA-930 six-month bulk files (no API key needed).
set -euo pipefail
cd "$(dirname "$0")/../data/raw" 2>/dev/null || { mkdir -p "$(dirname "$0")/../data/raw"; cd "$(dirname "$0")/../data/raw"; }
BASE=https://www.eia.gov/electricity/gridmonitor/sixMonthFiles
for period in 2018_Jan_Jun 2018_Jul_Dec 2019_Jan_Jun 2019_Jul_Dec 2020_Jan_Jun 2020_Jul_Dec 2021_Jan_Jun 2021_Jul_Dec 2022_Jan_Jun 2022_Jul_Dec; do
  for kind in BALANCE INTERCHANGE; do
    f="EIA930_${kind}_${period}.csv"
    [ -s "$f" ] && { echo "have $f"; continue; }
    echo "downloading $f"; curl -fsSL -o "$f" "$BASE/$f"
  done
done
