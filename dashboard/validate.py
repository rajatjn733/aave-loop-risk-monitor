"""Check the dashboard's numbers against the backtest's data, on the days they share.

    python validate.py

Reads data/processed/daily.csv (made by build.py) and compares it with
backtest/data/processed/daily.csv and reference/weth_rate_settings_daily.csv.
Exits with status 1 if a check fails or if no days overlap.

The backtest stops on 30 Nov 2026, so this checks the history; new days are covered by
build.py's own checks. Both datasets read the same blocks, so values should match exactly
apart from float rounding. Limits:
- WETH utilisation within 0.001 percentage points
- WETH borrow index and stETH per wstETH within 1e-9 (relative)
- rate settings equal to the separate daily RPC reads in the reference file
- yearly carry for each full year within 0.001 percentage points
"""
import csv, math, sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).parent
DASH = HERE / "data/processed/daily.csv"
BACKTEST = HERE.parent / "backtest/data/processed/daily.csv"
RATES = HERE / "reference/weth_rate_settings_daily.csv"


def rows(path):
    return {r["date"]: r for r in csv.DictReader(open(path))}


def main():
    dash, bt, ref = rows(DASH), rows(BACKTEST), rows(RATES)
    common = sorted(set(dash) & set(bt))
    if not common:
        sys.exit("No overlapping days with the backtest.")
    results = []

    def check(name, gaps, limit, unit=""):
        worst = max(gaps)
        results.append(worst[0] <= limit)
        print(f"{'PASS' if worst[0] <= limit else 'FAIL'} {name}: worst gap {worst[0]:.3g}{unit} "
              f"on {worst[1]} (limit {limit}{unit}), {len(gaps)} days")

    check("WETH utilisation",
          [(abs(float(dash[d]["utilisation_pct"]) - 100 * float(bt[d]["weth_utilisation"])), d)
           for d in common], 0.001, "pp")
    check("WETH borrow index",
          [(abs(float(dash[d]["borrow_index"]) / float(bt[d]["borrow_index"]) - 1), d)
           for d in common], 1e-9)
    check("stETH per wstETH",
          [(abs(float(dash[d]["staking_rate"]) / float(bt[d]["staking_rate"]) - 1), d)
           for d in common], 1e-9)

    keys = (("kink_pct", "kink"), ("base_pct", "base"), ("slope1_pct", "slope1"), ("slope2_pct", "slope2"))
    shared = sorted(set(dash) & set(ref))
    bad = [d for d in shared if any(abs(float(dash[d][a]) - float(ref[d][b])) > 1e-9 for a, b in keys)]
    results.append(not bad)
    print(f"{'FAIL' if bad else 'PASS'} WETH rate settings: {len(bad)} of {len(shared)} days differ"
          + (f", first {bad[0]}" if bad else ""))

    for y in sorted({d[:4] for d in common}):
        days = [d for d in common if d.startswith(y)]
        if not (days[0].endswith("01-01") and days[-1].endswith("12-31")):
            continue  # full years only: the backtest's 2026 stops on 30 Nov

        def carry(src):
            a, b = src[days[0]], src[days[-1]]
            n = (date.fromisoformat(days[-1]) - date.fromisoformat(days[0])).days
            s = math.log(float(b["staking_rate"]) / float(a["staking_rate"]))
            c = math.log(float(b["borrow_index"]) / float(a["borrow_index"]))
            return (s - c) * 365 / n * 100
        check(f"carry {y} ({carry(dash):.3f}% vs backtest {carry(bt):.3f}%)",
              [(abs(carry(dash) - carry(bt)), y)], 0.001, "pp")

    print(f"\nAll {len(results)} checks passed." if all(results)
          else f"\n{results.count(False)} of {len(results)} checks failed.")
    sys.exit(0 if all(results) else 1)


if __name__ == "__main__":
    main()
