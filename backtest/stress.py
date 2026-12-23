"""Step 5: stress tests. Shocks are injected into the real data, so the backtest's
own rules (liquidation, rebalancing, carry rule) respond to them.

    python stress.py

Each position opens on ENTRY, the shock starts on SHOCK, results run to END and are
compared with the same position without the shock.
"""
import csv, math
from pathlib import Path

import backtest as bt

ENTRY, SHOCK, END = "2026-05-01", "2026-06-01", "2026-08-31"
EVENT = ("2026-04-12", "2026-04-30")
OUT = Path(__file__).parent / "results"
SHOWN = ["fixed_2x", "fixed_3x", "fixed_5x", "fixed_8x", "fixed_10x", "carry_5x", "carry_10x"]


# ---------- shocks: each returns a modified copy of days ----------

def _copy(days):
    return [dict(d) for d in days]


def depeg(days, t, size, oracle=False, ramp=1, length=7):
    """stETH trades `size` below fair value for `length` days, reached over `ramp` days.
    With oracle=True Aave's price falls too (as under a market-price oracle)."""
    out = _copy(days)
    for i in range(length):
        cut = size * min(1, (i + 1) / ramp)
        out[t + i]["market_price"] *= 1 - cut
        if oracle:
            out[t + i]["oracle_price"] *= 1 - cut
    return out


def borrow_spike(days, t, apr, length):
    """WETH borrow rate held at `apr` for `length` days, normal growth afterwards."""
    out = _copy(days)
    for i in range(t, len(out)):
        step = math.exp(apr / 365) if i < t + length else days[i]["borrow_index"] / days[i - 1]["borrow_index"]
        out[i]["borrow_index"] = out[i - 1]["borrow_index"] * step
    return out


def slashing(days, t, size):
    """Lido loses `size` of staked ETH: exchange rate, oracle and market all fall, for good."""
    out = _copy(days)
    for d in out[t:]:
        for k in ("staking_rate", "oracle_price", "market_price"):
            d[k] *= 1 - size
    return out


SCENARIOS = (
    [(f"depeg {s:.0%}, market only", lambda d, t, s=s: depeg(d, t, s)) for s in (0.02, 0.05, 0.08)]
    + [(f"depeg {s:.0%}, oracle too, in 1 day", lambda d, t, s=s: depeg(d, t, s, oracle=True)) for s in (0.02, 0.05, 0.08)]
    + [(f"depeg {s:.0%}, oracle too, over 5 days", lambda d, t, s=s: depeg(d, t, s, oracle=True, ramp=5)) for s in (0.02, 0.05, 0.08)]
    + [(f"borrow {r:.0%} for {n} days", lambda d, t, r=r, n=n: borrow_spike(d, t, r, n))
       for r in (0.05, 0.10, 0.20) for n in (7, 30)]
    + [(f"slashing {s:.1%}", lambda d, t, s=s: slashing(d, t, s)) for s in (0.005, 0.01, 0.03)]
)


def run(days):
    idx = {d["date"]: i for i, d in enumerate(days)}
    t0, ts, te = idx[ENTRY], idx[SHOCK], idx[END]
    base_days = days[:te + 1]
    strategies = [s for s in bt.STRATEGIES if s.name in SHOWN]
    base = {s.name: bt.simulate(base_days, s, start=t0) for s in strategies}
    rows = []
    for name, shock in SCENARIOS:
        shocked = shock(base_days, ts)
        for s in strategies:
            rec, ref = bt.simulate(shocked, s, start=t0), base[s.name]
            worst = min(r["market_equity"] / b["market_equity"] - 1 for r, b in zip(rec, ref))
            hf = [r["health_factor"] for r in rec[ts - t0:] if r["health_factor"]]
            rows.append({"scenario": name, "strategy": s.name,
                         "liquidated": any(r["liquidated"] for r in rec),
                         "min_health_factor": min(hf) if hf else None,
                         "worst_day": worst,
                         "end": rec[-1]["exit_equity"] / ref[-1]["exit_equity"] - 1})
    return rows


def show(rows):
    print(f"Equity change vs no shock, by {END} (worst day in brackets). "
          f"Opened {ENTRY}, shock from {SHOCK}. L = liquidated.\n")
    print(f"  {'scenario':<34}" + "".join(f"{n:>17}" for n in SHOWN))
    for name, _ in SCENARIOS:
        cells = []
        for n in SHOWN:
            r = next(x for x in rows if x["scenario"] == name and x["strategy"] == n)
            cells.append(f"{r['end']:+.1%} ({r['worst_day']:+.1%}){' L' if r['liquidated'] else '  '}")
        print(f"  {name:<34}" + "".join(f"{c:>17}" for c in cells))


def event(days):
    """The April 2026 event, day by day, with the full-sample 10x position."""
    rec = {r["date"]: r for r in bt.simulate(days, next(s for s in bt.STRATEGIES if s.name == "fixed_10x"))}
    print(f"\nApril 2026 event, daily")
    print(f"  {'date':<12}{'stETH/ETH':>10}{'borrow APR':>11}{'utilisation':>12}{'borrow open':>12}"
          f"{'10x HF':>8}{'10x equity':>11}")
    prev = None
    for d in days:
        if EVENT[0] <= d["date"] <= EVENT[1]:
            apr = math.log(d["borrow_index"] / prev["borrow_index"]) * 365
            r = rec[d["date"]]
            print(f"  {d['date']:<12}{d['steth_eth']:>10.4f}{apr:>11.2%}{d['weth_utilisation']:>12.1%}"
                  f"{int(d['weth_borrow_open']):>12}{r['health_factor']:>8.3f}{r['market_equity']:>11.2f}")
        prev = d


def main():
    days = bt.load()
    rows = run(days)
    with (OUT / "stress.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    show(rows)
    event(days)
    print(f"\nwrote {OUT / 'stress.csv'}")


if __name__ == "__main__":
    main()
