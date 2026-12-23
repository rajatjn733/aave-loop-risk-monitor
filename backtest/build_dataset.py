"""Turn data/raw into data/processed/daily.csv and run the data checks.

Exits with an error if a hard check fails. Warnings need a human look.
"""
import argparse, csv, random, sys
from datetime import date, timedelta
from pathlib import Path

import requests

from collect_data import WETH, WSTETH, day_end, load

RAY, WAD = 1e27, 1e18
MARKET_GAP_WARN = 0.005


def config(word):
    """Unpack Aave's reserve configuration bitmap."""
    w = int(word)
    return {"frozen": w >> 57 & 1, "borrow_enabled": w >> 58 & 1, "paused": w >> 60 & 1,
            "borrow_cap": w >> 80 & (1 << 36) - 1, "supply_cap": w >> 116 & (1 << 36) - 1}


def transform(r, base_fee_wei):
    rate = int(r["steth_per_wsteth"]) / WAD
    steth = int(r["curve_dy"]) / WAD / (1 - int(r["curve_fee"]) / 1e10)  # remove pool fee
    oracle = int(r["oracle_wsteth"]) / int(r["oracle_weth"])
    liquid = r["uni_liquidity"] is not None and int(r["uni_liquidity"]) > 0
    w, e, em = config(r["config_wsteth"]), config(r["config_weth"]), r["emode1"]
    return {
        "date": r["date"], "block": r["block"],
        "staking_rate": rate,
        "borrow_index": int(r["weth_borrow_index"]) / RAY,
        "supply_index": int(r["wsteth_supply_index"]) / RAY,
        "oracle_price": oracle,
        "market_price": steth * rate,
        "uniswap_price": (int(r["uni_sqrt_price"]) / 2**96) ** 2 if liquid else None,
        "steth_eth": steth,
        "oracle_vs_rate": oracle / rate - 1,
        "oracle_source": f"0x{int(r['oracle_source']):040x}",
        "emode_ltv": em["ltv"] / 1e4, "emode_threshold": em["lt"] / 1e4,
        "liquidation_bonus": em["bonus"] / 1e4 - 1,
        "weth_borrow_open": int(e["borrow_enabled"] and not e["frozen"] and not e["paused"]),
        "wsteth_supply_open": int(not w["frozen"] and not w["paused"]),
        "wsteth_paused": w["paused"], "weth_paused": e["paused"],
        "wsteth_supply_room": w["supply_cap"] - int(r["awsteth_supply"]) / WAD if w["supply_cap"] else None,
        "weth_borrow_room": e["borrow_cap"] - int(r["weth_debt"]) / WAD if e["borrow_cap"] else None,
        "weth_utilisation": int(r["weth_debt"]) / max(1, int(r["aweth_supply"])),
        "base_fee_gwei": base_fee_wei / 1e9,
    }


def check(rows, raw_a, raw_b):
    """Return (errors, warnings)."""
    err, warn = [], []
    d0, d1 = (date.fromisoformat(rows[i]["date"]) for i in (0, -1))
    have = {r["date"] for r in rows}
    missing = [x for i in range((d1 - d0).days + 1) if (x := (d0 + timedelta(i)).isoformat()) not in have]
    if missing:
        err.append(f"{len(missing)} missing days, e.g. {missing[:5]}")
    differ = [d for d in sorted(have) if raw_a.get(d) != raw_b.get(d)]
    if differ:
        err.append(f"providers disagree on {len(differ)} days, e.g. {differ[:5]}")
    for r in rows:
        late = day_end(date.fromisoformat(r["date"])) - int(raw_a[r["date"]]["block_ts"])
        if not 0 < late <= 120:
            err.append(f"{r['date']}: block is {late}s before midnight")
    for p, r in zip(rows, rows[1:]):
        for k in ("borrow_index", "supply_index"):
            if r[k] < p[k]:
                err.append(f"{r['date']}: {k} fell")
        if r["staking_rate"] < p["staking_rate"]:
            warn.append(f"{r['date']}: staking rate fell (possible slashing)")
        if r["staking_rate"] / p["staking_rate"] - 1 > 0.0005:
            warn.append(f"{r['date']}: staking rate jumped {r['staking_rate']/p['staking_rate']-1:.4%}")
        for k in ("emode_ltv", "emode_threshold", "liquidation_bonus", "oracle_source",
                  "weth_borrow_open", "wsteth_supply_open"):
            if r[k] != p[k]:
                warn.append(f"{r['date']}: {k} changed {p[k]} -> {r[k]}")
    for r in rows:
        u = r["uniswap_price"]
        if u and abs(u / r["market_price"] - 1) > MARKET_GAP_WARN:
            warn.append(f"{r['date']}: Uniswap vs Curve differ {u / r['market_price'] - 1:+.2%}")
        if abs(r["oracle_vs_rate"]) > 0.01:
            warn.append(f"{r['date']}: oracle vs exchange rate {r['oracle_vs_rate']:+.2%}")
    return err, warn


def llama_check(rows, n=10):
    """Compare market price with DefiLlama on n random dates (fixed seed)."""
    print(f"\nDefiLlama comparison on {n} random dates:")
    worst = 0
    for r in sorted(random.Random(0).sample(rows, n), key=lambda r: r["date"]):
        ids = [f"ethereum:{WSTETH}", f"ethereum:{WETH}"]
        url = f"https://coins.llama.fi/prices/historical/{day_end(date.fromisoformat(r['date']))}/{','.join(ids)}"
        c = requests.get(url, timeout=30).json()["coins"]
        gap = c[ids[0]]["price"] / c[ids[1]]["price"] / r["market_price"] - 1
        worst = max(worst, abs(gap))
        print(f"  {r['date']}  {gap:+.3%}")
    print(f"  largest gap {worst:.3%}")


def main():
    here = Path(__file__).parent / "data"
    p = argparse.ArgumentParser()
    p.add_argument("--raw", type=Path, default=here / "raw")
    p.add_argument("--out", type=Path, default=here / "processed/daily.csv")
    a = p.parse_args()
    raw, other = load(a.raw / "reads_drpc.jsonl"), load(a.raw / "reads_blast.jsonl")
    gas = load(a.raw / "gas.jsonl")
    # Start at the first day with both reserves listed and E-mode configured.
    usable = [d for d in sorted(raw) if raw[d]["emode1"] and raw[d]["emode1"]["ltv"]
              and int(raw[d]["weth_borrow_index"] or 0) and int(raw[d]["oracle_wsteth"] or 0)]
    first = usable[0]
    rows = [transform(raw[d], gas[d]["median_base_fee_wei"]) for d in sorted(raw) if d >= first]
    err, warn = check(rows, raw, other)
    print(f"{len(rows)} days, {rows[0]['date']} to {rows[-1]['date']}; "
          f"{len(raw) - len(rows)} earlier days dropped")
    print(f"\n{len(warn)} warnings"); [print("  " + w) for w in warn[:60]]
    print(f"\n{len(err)} errors"); [print("  " + e) for e in err[:30]]
    if err:
        sys.exit(1)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with a.out.open("w", newline="") as f:
        w = csv.DictWriter(f, rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    print(f"\nwrote {a.out}")
    llama_check(rows)


if __name__ == "__main__":
    main()
