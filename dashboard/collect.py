"""Collect daily on-chain data for the dashboard, from free public RPCs.

    python collect.py [--start 2023-12-24] [--end YYYY-MM-DD]

--end defaults to the last complete UTC day. Safe to stop and rerun: finished days are
skipped, so the daily job only fetches new days.

A row for day D is read at the last block before 00:00 UTC of D+1, as in the backtest.
Every read is made from two providers, so build.py can check they agree.

Each day takes two Multicall3 reads:
1. Market read: WETH reserve data (borrow rate, borrow index, rate-strategy address),
   total aWETH and WETH debt, and stETH per wstETH.
2. Rate-settings read on that day's strategy contract. Newer (v2) contracts answer
   getInterestRateDataBps(WETH) in basis points; older (v1) ones have fixed getters in ray.
   Both are asked in one Multicall3 with failures allowed, and the one that answers is kept.
"""
import argparse, json, sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from eth_abi import decode, encode
from eth_utils import keccak

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "backtest"))
from collect_data import (A_WETH, DEBT_WETH, MULTICALL, POOL, PROVIDERS, WETH, WSTETH,  # noqa: E402
                          Rpc, call, day_end, last_block_before, load, run)

RAW = HERE / "data/raw"
BACKTEST_BLOCKS = HERE.parent / "backtest/data/raw/blocks.jsonl"
START = date(2023, 12, 24)  # 7-day windows complete on 1 Jan 2024
RESERVE_FIELDS = 15  # getReserveData returns a 15-word struct
F_BORROW_RATE, F_STRATEGY = 4, 11  # currentVariableBorrowRate, interestRateStrategyAddress

MARKET = {
    "block_ts": (MULTICALL, call("getCurrentBlockTimestamp()")),
    "weth_reserve": (POOL, call("getReserveData(address)", WETH)),
    "weth_borrow_index": (POOL, call("getReserveNormalizedVariableDebt(address)", WETH)),
    "aweth_supply": (A_WETH, call("totalSupply()")),
    "weth_debt": (DEBT_WETH, call("totalSupply()")),
    "steth_per_wsteth": (WSTETH, call("stEthPerToken()")),
}
V1_GETTERS = ["OPTIMAL_USAGE_RATIO()", "getBaseVariableBorrowRate()",
              "getVariableRateSlope1()", "getVariableRateSlope2()"]


def multicall_data(targets):
    """Calldata for Multicall3.aggregate3 with failures allowed."""
    return "0x" + (keccak(text="aggregate3((address,bool,bytes)[])")[:4]
                   + encode(["(address,bool,bytes)[]"], [[(t, True, d) for t, d in targets]])).hex()


def multicall_results(hexdata):
    return [(ok, raw) for ok, raw in decode(["(bool,bytes)[]"], bytes.fromhex(hexdata[2:]))[0]]


def word(raw, i=0):
    return int.from_bytes(raw[32 * i:32 * (i + 1)], "big")


MARKET_DATA = multicall_data(MARKET.values())


def strategy_data(strategy):
    targets = [(strategy, call("getInterestRateDataBps(address)", WETH))]
    targets += [(strategy, call(sig)) for sig in V1_GETTERS]
    return multicall_data(targets)


def decode_settings(results):
    """Rate settings in basis points: (kind, kink, base, slope1, slope2)."""
    ok, raw = results[0]
    if ok and len(raw) >= 128:
        return ("v2", *(word(raw, i) for i in range(4)))
    if all(ok and len(raw) >= 32 for ok, raw in results[1:]):
        return ("v1", *(round(word(raw) / 1e23) for _, raw in results[1:]))  # ray to bps
    raise ValueError("strategy answered neither v2 nor v1 getters")


def read_day(rpc, n):
    res = multicall_results(rpc("eth_call", [{"to": MULTICALL, "data": MARKET_DATA}, hex(n)]))
    failed = [name for name, (ok, _) in zip(MARKET, res) if not ok]
    if failed:
        raise ValueError(f"calls failed: {failed}")
    r = dict(zip(MARKET, (raw for _, raw in res)))
    if len(r["weth_reserve"]) < 32 * RESERVE_FIELDS:
        raise ValueError("short getReserveData answer")
    strategy = f"0x{word(r['weth_reserve'], F_STRATEGY):040x}"
    kind, kink, base, s1, s2 = decode_settings(multicall_results(
        rpc("eth_call", [{"to": MULTICALL, "data": strategy_data(strategy)}, hex(n)])))
    # Integers as strings, so JSON keeps full precision.
    return {
        "block": n,
        "block_ts": str(word(r["block_ts"])),
        "weth_borrow_rate": str(word(r["weth_reserve"], F_BORROW_RATE)),
        "weth_borrow_index": str(word(r["weth_borrow_index"])),
        "aweth_supply": str(word(r["aweth_supply"])),
        "weth_debt": str(word(r["weth_debt"])),
        "steth_per_wsteth": str(word(r["steth_per_wsteth"])),
        "strategy": strategy, "strategy_kind": kind,
        "kink_bps": kink, "base_bps": base, "slope1_bps": s1, "slope2_bps": s2,
    }


def seed_blocks(path, days):
    """Copy end-of-day blocks the backtest already found, to skip searching for them."""
    if not BACKTEST_BLOCKS.exists():
        return
    have = load(path)
    wanted = {d.isoformat() for d in days} - set(have)
    rows = [r for d, r in sorted(load(BACKTEST_BLOCKS).items()) if d in wanted]
    if rows:
        text = path.read_text() if path.exists() else ""
        if text and not text.endswith("\n"):
            text += "\n"
        path.write_text(text + "".join(json.dumps(r) + "\n" for r in rows))
        print(f"blocks.jsonl: copied {len(rows)} days from the backtest")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--start", type=date.fromisoformat, default=START)
    p.add_argument("--end", type=date.fromisoformat)
    a = p.parse_args()
    rpcs = [Rpc(n) for n in PROVIDERS]
    head = int(rpcs[0]("eth_blockNumber", []), 16)
    head_ts = rpcs[0].timestamp(head)
    last_complete = datetime.fromtimestamp(head_ts, timezone.utc).date() - timedelta(1)
    end = min(a.end or last_complete, last_complete)
    days = [a.start + timedelta(i) for i in range((end - a.start).days + 1)]
    RAW.mkdir(parents=True, exist_ok=True)
    blocks_path = RAW / "blocks.jsonl"
    seed_blocks(blocks_path, days)

    known = [(day_end(date.fromisoformat(d)), r["block"]) for d, r in load(blocks_path).items()]
    known += [(1680911891, 17000000), (head_ts, head)]

    def find_block(rpc, d):
        t = day_end(d)
        pts = sorted(known)
        i = min(max(1, sum(x[0] <= t for x in pts)), len(pts) - 1)
        (t0, b0), (t1, b1) = pts[i - 1], pts[i]
        guess = min(head - 1, round(b0 + (t - t0) * (b1 - b0) / (t1 - t0)))
        return {"block": last_block_before(t, guess, rpc.timestamp)}

    blocks, failed = run(days, blocks_path, find_block, rpcs)
    ready = [d for d in days if d.isoformat() in blocks]
    read = lambda rpc, d: read_day(rpc, blocks[d.isoformat()]["block"])
    with ThreadPoolExecutor(len(rpcs)) as ex:
        jobs = [ex.submit(run, ready, RAW / f"reads_{r.name}.jsonl", read, [r]) for r in rpcs]
        for j in jobs:
            failed += j.result()[1]
    if failed:
        raise SystemExit(f"{len(failed)} items failed; rerun to retry only those")
    print(f"collected {days[0]} to {days[-1]}")


if __name__ == "__main__":
    main()
