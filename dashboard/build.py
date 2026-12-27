"""Turn data/raw into data/processed/*.csv and site/data.json, after the data checks.

    python build.py

Exits with an error if a hard check fails, so a bad day is never published.
Warnings are printed and need a human look.
"""
import csv, json, math, sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "backtest"))
from collect_data import load  # noqa: E402

RAW, OUT, SITE = HERE / "data/raw", HERE / "data/processed", HERE / "site"
SHOW_FROM = "2024-01-01"
WINDOW = 7                       # days, as in the backtest's carry rule
LEVERAGE = (1, 2, 3, 5, 8, 10)   # as in the backtest
CURVE_DATES = ("2024-01-01", "2025-01-01", "2026-04-20")  # plus the latest day
RAY, WAD = 1e27, 1e18
UTILISATION_MAX = 100.1  # %, see check()


def transform(r):
    supplied, debt = int(r["aweth_supply"]) / WAD, int(r["weth_debt"]) / WAD
    return {
        "date": r["date"],
        "block": r["block"],
        "utilisation_pct": 100 * debt / supplied,
        "borrow_rate_pct": 100 * int(r["weth_borrow_rate"]) / RAY,
        "kink_pct": r["kink_bps"] / 100,
        "base_pct": r["base_bps"] / 100,
        "slope1_pct": r["slope1_bps"] / 100,
        "slope2_pct": r["slope2_bps"] / 100,
        "strategy": r["strategy"],
        "weth_supplied": supplied,
        "weth_borrowed": debt,
        "staking_rate": int(r["steth_per_wsteth"]) / WAD,
        "borrow_index": int(r["weth_borrow_index"]) / RAY,
    }


def check(rows_a, rows_b):
    """Return (errors, warnings) for the raw reads of the two providers."""
    err, warn = [], []
    if set(rows_a) != set(rows_b):
        only = sorted(set(rows_a) ^ set(rows_b))
        err.append(f"{len(only)} days read by only one provider, e.g. {only[:5]}")
    differ = [d for d in sorted(set(rows_a) & set(rows_b)) if rows_a[d] != rows_b[d]]
    if differ:
        err.append(f"providers disagree on {len(differ)} days, e.g. {differ[:5]}")
    days = sorted(set(rows_a) & set(rows_b))
    if not days:
        return err + ["no data"], warn
    d0, d1 = date.fromisoformat(days[0]), date.fromisoformat(days[-1])
    missing = [x for i in range((d1 - d0).days + 1)
               if (x := (d0 + timedelta(i)).isoformat()) not in rows_a]
    if missing:
        err.append(f"{len(missing)} missing days, e.g. {missing[:5]}")
    rows = [transform(rows_a[d]) for d in days]
    for p, q in zip(rows, rows[1:]):
        if q["borrow_index"] < p["borrow_index"]:
            err.append(f"borrow index fell on {q['date']}")
        if q["staking_rate"] < p["staking_rate"]:
            warn.append(f"staking rate fell on {q['date']} (possible slashing): check before publishing")
        if q["block"] <= p["block"]:
            err.append(f"blocks out of order on {q['date']}")
    # Debt / aWETH can sit just above 100%: the treasury's share of interest is added to the
    # aWETH supply only from time to time. On 25 Apr 2026 it read 100.016%, and exactly 100%
    # once the unminted share (getReserveData accruedToTreasury) is counted. The backtest uses
    # the same definition, so it is kept, with room for this effect.
    for r in rows:
        if not 0 <= r["utilisation_pct"] <= UTILISATION_MAX:
            err.append(f"utilisation {r['utilisation_pct']:.2f}% on {r['date']}")
        if not 1 <= r["kink_pct"] <= 100:
            err.append(f"kink {r['kink_pct']}% on {r['date']}")
    return err, warn


def add_carry(rows, w=WINDOW):
    """7-day staking yield, borrow cost and carry in % a year, as backtest.carry()."""
    for t, r in enumerate(rows):
        if t < w:
            r["staking_yield_pct"] = r["borrow_cost_pct"] = r["carry_pct"] = None
            continue
        a = rows[t - w]
        s = math.log(r["staking_rate"] / a["staking_rate"]) * 365 / w * 100
        b = math.log(r["borrow_index"] / a["borrow_index"]) * 365 / w * 100
        r["staking_yield_pct"], r["borrow_cost_pct"], r["carry_pct"] = s, b, s - b
    return rows


def carry_streak(rows):
    """Days in a row, up to the last row, with the same carry sign: (sign, days)."""
    vals = [r["carry_pct"] for r in rows if r["carry_pct"] is not None]
    if not vals:
        return None, 0
    sign = vals[-1] >= 0
    n = 0
    for v in reversed(vals):
        if (v >= 0) != sign:
            break
        n += 1
    return ("positive" if sign else "negative"), n


def carry_by_year(rows):
    """First day to last day of each year, as in the backtest."""
    out = []
    for y in sorted({r["date"][:4] for r in rows}):
        g = [r for r in rows if r["date"].startswith(y)]
        a, b = g[0], g[-1]
        n = (date.fromisoformat(b["date"]) - date.fromisoformat(a["date"])).days
        if n == 0:
            continue
        s = math.log(b["staking_rate"] / a["staking_rate"]) * 365 / n * 100
        c = math.log(b["borrow_index"] / a["borrow_index"]) * 365 / n * 100
        out.append({"year": y, "first_day": a["date"], "last_day": b["date"],
                    "staking_yield_pct": s, "borrow_cost_pct": c, "carry_pct": s - c})
    return out


def leverage_table(rows, levels=LEVERAGE):
    """Yearly return on equity from carry alone: L x staking yield - (L - 1) x borrow cost."""
    last = rows[-1]
    recent = [r for r in rows[-30:] if r["carry_pct"] is not None]
    s30 = sum(r["staking_yield_pct"] for r in recent) / len(recent)
    b30 = sum(r["borrow_cost_pct"] for r in recent) / len(recent)
    return [{"leverage": L,
             "return_7d_pct": L * last["staking_yield_pct"] - (L - 1) * last["borrow_cost_pct"],
             "return_30d_pct": L * s30 - (L - 1) * b30} for L in levels]


SETTINGS = ("kink_pct", "base_pct", "slope1_pct", "slope2_pct")


def rate_changes(rows):
    """The settings in force on the first day, then every day they changed."""
    out = []
    for i, r in enumerate(rows):
        if i == 0 or any(r[k] != rows[i - 1][k] for k in SETTINGS + ("strategy",)):
            out.append({"date": r["date"], **{k: r[k] for k in SETTINGS},
                        "rate_at_kink_pct": r["base_pct"] + r["slope1_pct"],
                        "rate_at_full_use_pct": r["base_pct"] + r["slope1_pct"] + r["slope2_pct"],
                        "strategy": r["strategy"]})
    return out


WETH = "0xc02aaa39b223fe8d0a0e5c4f27ead9083c756cc2"


def check_liquidations(liq_a, liq_b, reads):
    """Return errors for the two providers' liquidation rows (panel 4)."""
    err = []
    if set(liq_a) != set(liq_b):
        err.append(f"liquidations: {len(set(liq_a) ^ set(liq_b))} days from only one provider")
    differ = [d for d in sorted(set(liq_a) & set(liq_b)) if liq_a[d] != liq_b[d]]
    if differ:
        err.append(f"liquidations: providers disagree on {len(differ)} days, e.g. {differ[:5]}")
    days = sorted(liq_a)
    for d in days:
        if d not in reads:
            err.append(f"liquidations on {d} but no daily read")
        elif liq_a[d]["to_block"] != reads[d]["block"]:
            err.append(f"liquidations on {d} end at block {liq_a[d]['to_block']}, not the day's block")
    for p, q in zip(days, days[1:]):
        if liq_a[q]["from_block"] != liq_a[p]["to_block"] + 1:
            err.append(f"liquidations: gap or overlap in blocks between {p} and {q}")
    wanted = [d for d in reads if d >= SHOW_FROM]
    missing = sorted(set(wanted) - set(days))
    if missing:
        err.append(f"liquidations: {len(missing)} days not collected, e.g. {missing[:5]}")
    return err


def liquidation_events(liq, staking_rate, tokens):
    """One row per liquidation, collateral valued in ETH at that day's staking rate."""
    out = []
    for d in sorted(liq):
        for e in liq[d]["events"]:
            t = tokens[e["debt_asset"]]
            wst = int(e["collateral_amount"]) / WAD
            out.append({"date": d, "block": e["block"], "tx": e["tx"], "user": e["user"],
                        "debt_symbol": t["symbol"], "loop": e["debt_asset"] == WETH,
                        "debt_repaid": int(e["debt_to_cover"]) / 10 ** t["decimals"],
                        "collateral_wsteth": wst, "collateral_eth": wst * staking_rate[d],
                        "liquidator": e["liquidator"]})
    return out


def liquidations_by_month(events, first_day, last_day):
    """Collateral seized (ETH) and counts per month, split into loops (WETH debt) and other debt."""
    months, y, m = [], int(first_day[:4]), int(first_day[5:7])
    while f"{y:04d}-{m:02d}" <= last_day[:7]:
        months.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    out = {k: {"month": k, "loop_eth": 0.0, "other_eth": 0.0, "loop_n": 0, "other_n": 0} for k in months}
    for e in events:
        r = out[e["date"][:7]]
        key = "loop" if e["loop"] else "other"
        r[key + "_eth"] += e["collateral_eth"]
        r[key + "_n"] += 1
    return list(out.values())


def liquidation_summary(events, last_day):
    loops = [e for e in events if e["loop"]]
    cutoff = (date.fromisoformat(last_day) - timedelta(29)).isoformat()
    biggest = lambda es: max(es, key=lambda e: e["collateral_eth"]) if es else None
    s = lambda es: sum(e["collateral_eth"] for e in es)
    return {
        "loop_n": len(loops), "loop_eth": s(loops),
        "other_n": len(events) - len(loops), "other_eth": s(events) - s(loops),
        "loop_largest_eth": biggest(loops)["collateral_eth"] if loops else 0.0,
        "loop_last30_n": sum(e["date"] >= cutoff for e in loops),
        "all_last30_n": sum(e["date"] >= cutoff for e in events),
        "largest": biggest(events),
    }


def check_concentration(conc, read_days):
    """Errors for panel 3's daily rows: every shown day present, shares between 0 and 1."""
    err = []
    wanted = [d for d in read_days if d >= SHOW_FROM]
    missing = sorted(set(wanted) - set(conc))
    if missing:
        err.append(f"concentration: {len(missing)} days missing, e.g. {missing[:5]}")
    for d, r in conc.items():
        for k in ("top10_share", "top50_share", "loop_share_of_weth_debt", "hhi"):
            if not 0 <= r[k] <= 1:
                err.append(f"concentration: {k} = {r[k]} on {d}")
        if r["top10_share"] > r["top50_share"] + 1e-12:
            err.append(f"concentration: top-10 share above top-50 share on {d}")
    if conc and "top" not in conc[max(conc)]:
        err.append("concentration: latest day has no top-20 list")
    return err


def write_csv(path, rows, cols):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def rounded(x, n=4):
    return None if x is None else round(x, n)


def main():
    rows_a, rows_b = load(RAW / "reads_drpc.jsonl"), load(RAW / "reads_blast.jsonl")
    err, warn = check(rows_a, rows_b)
    for m in warn:
        print("WARNING:", m)
    if err:
        for m in err:
            print("ERROR:", m)
        raise SystemExit("data checks failed; nothing written")

    liq_a, liq_b = load(RAW / "liquidations_mevblocker.jsonl"), load(RAW / "liquidations_tenderly.jsonl")
    err = check_liquidations(liq_a, liq_b, rows_a)
    if err:
        for m in err:
            print("ERROR:", m)
        raise SystemExit("data checks failed; nothing written")

    conc = {d: r for d, r in load(RAW / "concentration.jsonl").items() if d in rows_a}
    err = check_concentration(conc, rows_a)
    if err:
        for m in err:
            print("ERROR:", m)
        raise SystemExit("data checks failed; nothing written")

    allrows = add_carry([transform(rows_a[d]) for d in sorted(rows_a)])
    rows = [r for r in allrows if r["date"] >= SHOW_FROM]
    years, lev, changes = carry_by_year(rows), leverage_table(rows), rate_changes(rows)
    sign, streak = carry_streak(rows)
    tokens = json.loads((RAW / "tokens.json").read_text())
    events = liquidation_events(liq_a, {r["date"]: r["staking_rate"] for r in allrows}, tokens)
    monthly = liquidations_by_month(events, rows[0]["date"], rows[-1]["date"])
    liq_sum = liquidation_summary(events, rows[-1]["date"])

    daily_cols = ["date", "block", "utilisation_pct", "borrow_rate_pct", "kink_pct", "base_pct",
                  "slope1_pct", "slope2_pct", "weth_supplied", "weth_borrowed", "staking_rate",
                  "borrow_index", "staking_yield_pct", "borrow_cost_pct", "carry_pct"]
    write_csv(OUT / "daily.csv", rows, daily_cols)
    write_csv(OUT / "rate_changes.csv", changes, list(changes[0]))
    write_csv(OUT / "carry_by_year.csv", years, list(years[0]))
    liq_cols = ["date", "block", "tx", "user", "debt_symbol", "loop", "debt_repaid",
                "collateral_wsteth", "collateral_eth", "liquidator"]
    write_csv(OUT / "liquidations.csv", events, liq_cols)
    write_csv(OUT / "liquidations_monthly.csv", monthly, list(monthly[0]))
    conc_rows = [conc[d] for d in sorted(conc) if d >= SHOW_FROM]
    conc_cols = ["date", "block", "loopers", "pure_loopers", "loop_debt_eth", "pure_loop_debt_eth",
                 "loop_collateral_eth", "all_weth_debt_eth",
                 "all_wsteth_collateral_eth", "loop_share_of_weth_debt", "top10_share", "top50_share",
                 "hhi", "top10_collateral_share", "top50_collateral_share"]
    write_csv(OUT / "concentration_daily.csv", conc_rows, conc_cols)
    top = conc_rows[-1]["top"]
    loop_debt = conc_rows[-1]["loop_debt_eth"]
    for t in top:
        t["share_of_loop_debt"] = t["loop_debt_eth"] / loop_debt
    write_csv(OUT / "top_loopers.csv", top, ["address", "contract", "emode", "pure", "collateral_eth",
                                              "debt_eth", "loop_debt_eth", "leverage", "share_of_loop_debt"])
    write_csv(OUT / "leverage.csv", lev, list(lev[0]))

    by_date = {r["date"]: r for r in rows}
    curves = [{"label": f"Curve on {d}", "date": d, **{k: by_date[d][k] for k in SETTINGS}}
              for d in CURVE_DATES if d in by_date]
    curves.append({"label": "Curve now", "date": rows[-1]["date"],
                   **{k: rows[-1][k] for k in SETTINGS}})
    last = rows[-1]
    data = {
        "data_to": last["date"],
        "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "latest": {
            "utilisation_pct": rounded(last["utilisation_pct"], 2),
            "borrow_rate_pct": rounded(last["borrow_rate_pct"], 2),
            "kink_pct": last["kink_pct"],
            "gap_to_kink_pp": rounded(last["kink_pct"] - last["utilisation_pct"], 2),
            "carry_pct": rounded(last["carry_pct"], 2),
            "carry_sign": sign,
            "carry_streak_days": streak,
        },
        "daily": {k: [rounded(r[k]) if isinstance(r[k], float) or r[k] is None else r[k] for r in rows]
                  for k in ("date", "utilisation_pct", "borrow_rate_pct", "kink_pct",
                            "staking_yield_pct", "borrow_cost_pct", "carry_pct")},
        "curves": curves,
        "rate_changes": [{k: (rounded(v) if isinstance(v, float) else v) for k, v in c.items()}
                         for c in changes],
        "carry_by_year": [{k: (rounded(v) if isinstance(v, float) else v) for k, v in y.items()}
                          for y in years],
        "leverage": [{k: rounded(v) for k, v in x.items()} for x in lev],
        "concentration": {
            "daily": {k: [rounded(r[k], 5) if isinstance(r[k], float) else r[k] for r in conc_rows]
                      for k in ("date", "loopers", "pure_loopers", "top10_share", "top50_share",
                                "loop_share_of_weth_debt", "hhi", "loop_debt_eth")},
            "latest": {k: (rounded(v, 5) if isinstance(v, float) else v)
                       for k, v in conc_rows[-1].items() if k != "top"},
            "top": [{k: (rounded(v, 4) if isinstance(v, float) else v) for k, v in t.items()} for t in top],
        },
        "liquidations": {
            "summary": {k: (rounded(v, 2) if isinstance(v, float) else v)
                        for k, v in liq_sum.items() if k != "largest"},
            "monthly": [{k: (rounded(v, 2) if isinstance(v, float) else v) for k, v in m.items()}
                        for m in monthly],
            "largest": [{k: (rounded(v, 3) if isinstance(v, float) else v) for k, v in e.items()}
                        for e in sorted(events, key=lambda e: -e["collateral_eth"])[:20]],
            "largest_loops": [{k: (rounded(v, 3) if isinstance(v, float) else v) for k, v in e.items()}
                              for e in sorted((e for e in events if e["loop"]),
                                              key=lambda e: -e["collateral_eth"])[:20]],
        },
    }
    (SITE / "data").mkdir(parents=True, exist_ok=True)
    (SITE / "data.json").write_text(json.dumps(data, separators=(",", ":")))
    for f in OUT.glob("*.csv"):  # downloadable from the page
        (SITE / "data" / f.name).write_bytes(f.read_bytes())
    print(f"built {rows[0]['date']} to {last['date']}: {len(rows)} days, "
          f"{len(changes) - 1} rate-setting changes, {len(events)} wstETH liquidations "
          f"({liq_sum['loop_n']} with WETH debt); {len(warn)} warnings")


if __name__ == "__main__":
    main()
