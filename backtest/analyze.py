"""Step 4: run and compare every strategy. Writes results/*.csv and the main chart.

    python analyze.py
"""
import csv, statistics
from dataclasses import replace
from pathlib import Path

import backtest as bt

OUT = Path(__file__).parent / "results"
HOLD_DAYS = 180


def write(name, rows):
    with (OUT / name).open("w", newline="") as f:
        w = csv.DictWriter(f, rows[0].keys())
        w.writeheader()
        w.writerows(rows)


def table(title, rows, cols):
    print(f"\n{title}")
    print("  " + "".join(f"{c:>{w}}" for c, w, _ in cols))
    for r in rows:
        print("  " + "".join(f"{fmt(r[c]):>{w}}" for c, w, fmt in cols))


pct = lambda x: "-" if x is None else f"{x:.2%}"
txt = lambda x: str(x)
num = lambda x: "-" if x is None else f"{x:.3f}"


def full_sample(days):
    rows = []
    for s in bt.STRATEGIES:
        m = bt.summary(bt.simulate(days, s))
        rows.append({"strategy": s.name, "leverage": s.target, "carry_rule": s.carry_rule, **m})
    hold = rows[0]["net_apy"]
    for r in rows:
        r["excess_apy"] = r["net_apy"] - hold
    write("full_sample.csv", rows)
    table("Full sample, 27 Jan 2023 to 30 Nov 2026 (net of entry and exit costs)", rows, [
        ("strategy", 12, txt), ("net_apy", 9, pct), ("excess_apy", 11, pct),
        ("max_drawdown", 13, pct), ("min_health_factor", 18, num), ("trades", 7, txt)])
    return rows


def by_year(days):
    rows = []
    years = sorted({d["date"][:4] for d in days})
    for y in years:
        idx = [i for i, d in enumerate(days) if d["date"][:4] == y]
        part = days[:idx[-1] + 1]
        row = {"year": y, "days": len(idx)}
        for s in bt.STRATEGIES:
            if s.carry_rule and s.target not in (5,):
                continue
            m = bt.summary(bt.simulate(part, s, start=idx[0]))
            row[s.name] = m["net_apy"] if m else None
        rows.append(row)
    write("by_year.csv", rows)
    names = [k for k in rows[0] if k not in ("year", "days")]
    table("By calendar year, each a fresh entry and exit (2023 from 27 Jan, 2026 to 30 Nov)",
          rows, [("year", 6, txt)] + [(n, 11, pct) for n in names])
    return rows


def start_dates(days):
    """Enter on the first day of every month, hold 180 days, exit."""
    starts = [i for i, d in enumerate(days) if d["date"].endswith("-01") and i + HOLD_DAYS < len(days)]
    rows = []
    for i in starts:
        part = days[:i + HOLD_DAYS + 1]
        res = {s.name: bt.summary(bt.simulate(part, s, start=i)) for s in bt.STRATEGIES}
        hold = res["hold"]["net_apy"]
        for s in bt.STRATEGIES:
            m = res[s.name]
            if m and m["start"] == days[i]["date"]:
                rows.append({"entry": days[i]["date"], "strategy": s.name, "net_apy": m["net_apy"],
                             "excess_apy": m["net_apy"] - hold, "max_drawdown": m["max_drawdown"],
                             "min_health_factor": m["min_health_factor"], "liquidated": m["liquidated"]})
    write("start_dates.csv", rows)
    out = []
    for s in bt.STRATEGIES:
        r = [x for x in rows if x["strategy"] == s.name]
        ex = [x["excess_apy"] for x in r]
        out.append({"strategy": s.name, "windows": len(r),
                    "median_apy": statistics.median(x["net_apy"] for x in r),
                    "worst_apy": min(x["net_apy"] for x in r),
                    "beat_hold": sum(e > 0 for e in ex) / len(r) if s.target > 1 else None,
                    "worst_drawdown": max(x["max_drawdown"] for x in r),
                    "liquidations": sum(x["liquidated"] for x in r)})
    write("start_dates_summary.csv", out)
    table(f"Monthly entries held {HOLD_DAYS} days, annualised ({len(starts)} entry dates)", out, [
        ("strategy", 12, txt), ("windows", 8, txt), ("median_apy", 11, pct), ("worst_apy", 10, pct),
        ("beat_hold", 10, pct), ("worst_drawdown", 15, pct), ("liquidations", 13, txt)])
    return out


def costs(days):
    cases = [("swap 0.02%", bt.Costs(swap=0.0002)), ("swap 0.05% (base)", bt.Costs()),
             ("swap 0.10%", bt.Costs(swap=0.001)), ("swap 0.20%", bt.Costs(swap=0.002)),
             ("no flash fee", bt.Costs(flash=0.0)), ("gas x0.5", bt.Costs(gas_units=500_000)),
             ("gas x2", bt.Costs(gas_units=2_000_000))]
    fixed = [s for s in bt.STRATEGIES if not s.carry_rule]
    rows = []
    for name, c in cases:
        row = {"case": name}
        for s in fixed:
            row[s.name] = bt.summary(bt.simulate(days, s, c))["net_apy"]
        rows.append(row)
    write("costs.csv", rows)
    table("Cost sensitivity, full sample, net APY", rows,
          [("case", 19, txt)] + [(s.name, 11, pct) for s in fixed])


def chart(rows):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    text, muted, grid = "#191919", "#666666", "#e6e6e6"
    colours = {False: "#257de0", True: "#f47230"}   # palette slots 1 and 2
    fig, ax = plt.subplots(figsize=(8, 5.2), dpi=200)
    hold = rows[0]
    for rule, label in ((False, "Fixed loop"), (True, "Carry rule")):
        pts = [hold] + [r for r in rows if r["carry_rule"] == rule and r["leverage"] > 1]
        x = [r["max_drawdown"] * 100 for r in pts]
        y = [r["net_apy"] * 100 for r in pts]
        ax.plot(x, y, color=colours[rule], lw=2, marker="o", ms=7, label=label,
                markeredgecolor="white", markeredgewidth=1.5, zorder=3)
        for r, xi, yi in zip(pts[1:], x[1:], y[1:]):
            ax.annotate(f"{r['leverage']:g}x", (xi, yi), xytext=(-7, 5) if rule is False else (5, -13),
                        ha="right" if rule is False else "left",
                        textcoords="offset points", fontsize=9, color=text)
    ax.annotate("1x hold", (hold["max_drawdown"] * 100, hold["net_apy"] * 100), xytext=(0, 9),
                ha="center", textcoords="offset points", fontsize=9, color=text)
    ax.set_xlabel("Maximum drawdown, market value (%)", color=muted, fontsize=9)
    ax.set_ylabel("Net APY after costs (%)", color=muted, fontsize=9)
    ax.set_title("wstETH/WETH loop on Aave v3, Jan 2023 to Nov 2026", loc="left",
                 color=text, fontsize=12, pad=12)
    ax.set_xlim(left=0); ax.set_ylim(0, 7.8)
    ax.grid(color=grid, lw=0.8); ax.set_axisbelow(True)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.tick_params(colors=muted, labelsize=8, length=0)
    ax.legend(frameon=False, fontsize=9, labelcolor=text, loc="upper right")
    fig.text(0.01, 0.01, "Source: on-chain data via public RPC. 100 ETH, swap cost 0.05%, "
             "flash fee 0.05%, entry and exit included.", fontsize=7, color=muted)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(OUT / "apy_vs_drawdown.png")


def main():
    OUT.mkdir(exist_ok=True)
    days = bt.load()
    rows = full_sample(days)
    by_year(days)
    start_dates(days)
    costs(days)
    chart(rows)
    print(f"\nwrote {OUT}/")


if __name__ == "__main__":
    main()
