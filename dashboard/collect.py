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

Panel 4 also fetches Aave's LiquidationCall events with wstETH as collateral, day by day
(blocks after the previous day's end-of-day block, up to this day's), from two log
providers: MEV Blocker (10,000 blocks per request) and Tenderly (1,500). Most free RPCs
allow 100 blocks or fewer. The debt tokens' symbols and decimals are read once and saved.
"""
import argparse, json, sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from eth_abi import decode, encode
from eth_utils import keccak

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "backtest"))
import positions  # noqa: E402
from collect_data import (A_WETH, DEBT_WETH, MULTICALL, POOL, PROVIDERS, WETH, WSTETH,  # noqa: E402
                          Rpc, call, day_end, last_block_before, load, run)

RAW = HERE / "data/raw"
LOG_PROVIDERS = {"mevblocker": ("https://rpc.mevblocker.io", 10_000),
                 "tenderly": ("https://gateway.tenderly.co/public/mainnet", 1_500)}
LOGS_FROM = date(2024, 1, 1)
LIQUIDATION = "0x" + keccak(text="LiquidationCall(address,address,address,uint256,uint256,address,bool)").hex()
WSTETH_TOPIC = "0x" + WSTETH[2:].lower().rjust(64, "0")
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


class LogRpc(Rpc):
    """The backtest's RPC client, pointed at a log provider, with its block-range limit."""

    def __init__(self, name):
        super().__init__("drpc")  # sets up the session store; name and url replaced below
        self.name, (self.url, self.max_range) = name, LOG_PROVIDERS[name]


def address(word_hex):
    return "0x" + word_hex[-40:].lower()


def decode_liquidation(log):
    d = log["data"][2:]
    w = [d[i:i + 64] for i in range(0, len(d), 64)]
    return {
        "block": int(log["blockNumber"], 16),
        "tx": log["transactionHash"],
        "log_index": int(log["logIndex"], 16),
        "collateral_asset": address(log["topics"][1]),
        "debt_asset": address(log["topics"][2]),
        "user": address(log["topics"][3]),
        "debt_to_cover": str(int(w[0], 16)),
        "collateral_amount": str(int(w[1], 16)),
        "liquidator": address(w[2]),
        "receive_atoken": bool(int(w[3], 16)),
    }


def liquidations(rpc, first, last):
    """wstETH-collateral liquidations in blocks first..last, split to the provider's limit."""
    out = []
    for lo in range(first, last + 1, rpc.max_range):
        hi = min(last, lo + rpc.max_range - 1)
        logs = rpc("eth_getLogs", [{"address": POOL, "fromBlock": hex(lo), "toBlock": hex(hi),
                                    "topics": [LIQUIDATION, WSTETH_TOPIC]}])
        out += [decode_liquidation(x) for x in logs if not x.get("removed")]
    return sorted(out, key=lambda x: (x["block"], x["log_index"]))


def save_tokens(rpc, assets):
    """Symbol and decimals of each debt token, read once into tokens.json."""
    path = RAW / "tokens.json"
    tokens = json.loads(path.read_text()) if path.exists() else {}
    for a in sorted(set(assets) - set(tokens)):
        sym = rpc("eth_call", [{"to": a, "data": "0x" + call("symbol()").hex()}, "latest"])
        dec = rpc("eth_call", [{"to": a, "data": "0x" + call("decimals()").hex()}, "latest"])
        tokens[a] = {"symbol": decode(["string"], bytes.fromhex(sym[2:]))[0],
                     "decimals": int(dec, 16)}
    path.write_text(json.dumps(tokens, indent=1, sort_keys=True) + "\n")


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


def position_inputs():
    """End-of-day blocks and (staking rate, WETH borrow index) per day, for panel 3."""
    reads, blocks = load(RAW / "reads_drpc.jsonl"), load(RAW / "blocks.jsonl")
    days = {d: blocks[d]["block"] for d in sorted(blocks) if d in reads}
    values = {d: (int(reads[d]["steth_per_wsteth"]) / 1e18, int(reads[d]["weth_borrow_index"]) / 1e27)
              for d in days}
    return days, values


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--start", type=date.fromisoformat, default=START)
    p.add_argument("--end", type=date.fromisoformat)
    p.add_argument("--rebuild-positions", action="store_true",
                   help="recompute panel 3's daily figures from the local event cache, then stop")
    a = p.parse_args()
    rpcs = [Rpc(n) for n in PROVIDERS]
    if a.rebuild_positions:
        positions.rebuild_daily(*position_inputs(), rpcs[0])
        return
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

    # Panel 4: each day covers the blocks after the previous day's end-of-day block.
    log_days = [d for d in ready if d >= LOGS_FROM and (d - timedelta(1)).isoformat() in blocks]
    span = lambda d: (blocks[(d - timedelta(1)).isoformat()]["block"] + 1, blocks[d.isoformat()]["block"])

    def liq(rpc, d):
        first, last = span(d)
        return {"from_block": first, "to_block": last, "events": liquidations(rpc, first, last)}

    log_rpcs = [LogRpc(n) for n in LOG_PROVIDERS]
    with ThreadPoolExecutor(len(log_rpcs)) as ex:
        jobs = [ex.submit(run, log_days, RAW / f"liquidations_{r.name}.jsonl", liq, [r]) for r in log_rpcs]
        results = [j.result() for j in jobs]
    for done, f in results:
        failed += f
    assets = {e["debt_asset"] for done, _ in results for row in done.values() for e in row["events"]}
    save_tokens(rpcs[0], assets | {WETH.lower()})

    if failed:
        raise SystemExit(f"{len(failed)} items failed; rerun to retry only those")

    # Panel 3: replay balance events up to the last day, then check against the contracts.
    # MEV Blocker first (10,000 blocks per request); Tenderly if it refuses or fails.
    try:
        rpc = LogRpc("mevblocker")
        positions.run(rpc, rpcs[0], *position_inputs(), step=rpc.max_range)
    except RuntimeError as e:
        print(f"positions: MEV Blocker failed ({str(e)[:120]}); retrying with Tenderly")
        rpc = LogRpc("tenderly")
        positions.run(rpc, rpcs[0], *position_inputs(), step=rpc.max_range)
    print(f"collected {days[0]} to {days[-1]}")


if __name__ == "__main__":
    main()
