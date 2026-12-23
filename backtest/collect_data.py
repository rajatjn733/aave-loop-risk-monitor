"""Collect daily on-chain data for the wstETH/WETH loop backtest.

Free public endpoints, no API key. Safe to stop and rerun: finished days are skipped.
    python collect_data.py [--start 2023-01-27] [--end 2026-11-30] [--out data/raw]

A row for day D is read at the last block before 00:00 UTC of D+1. Every read is
made from two providers, so build_dataset.py can compare them.
"""
import argparse, json, random, statistics, threading, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests
from eth_abi import decode, encode
from eth_utils import keccak

PROVIDERS = {"drpc": "https://eth.drpc.org",
             "blast": "https://eth-mainnet.public.blastapi.io"}
WORKERS = 3  # per provider; keep low, these are shared free endpoints

WSTETH = "0x7f39C581F595B53c5cb19bD0b3f8dA6c935E2Ca0"
WETH = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"
POOL = "0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2"
ORACLE = "0x54586bE62E3c3580375aE3723C145253060Ca0C2"
UNI_POOL = "0x109830a1AAaD605BbF02a9dFA7B0B92EC2FB7dAa"  # wstETH/WETH 0.01%
CURVE = "0xDC24316b9AE028F1497c275EB9192a3Ea0f67022"     # ETH/stETH
A_WSTETH = "0x0B925eD163218f6662a35e0f0371Ac234f9E9371"
A_WETH = "0x4d5F47FA6A74757f35C14fD3a6Ef8E3C9BC514E8"
DEBT_WETH = "0xeA51d7853EEFb32b6ee06b1C12E6dcCA88Be0fFE"
MULTICALL = "0xcA11bde05977b3631167028862bE2a173976CA11"


def call(sig, *args):
    types = sig[sig.index("(") + 1:-1]
    return keccak(text=sig)[:4] + (encode(types.split(","), args) if types else b"")


# name -> (contract, calldata). Each returns one 32-byte word except emode1.
READS = {
    "block_ts": (MULTICALL, call("getCurrentBlockTimestamp()")),
    "steth_per_wsteth": (WSTETH, call("stEthPerToken()")),
    "weth_borrow_index": (POOL, call("getReserveNormalizedVariableDebt(address)", WETH)),
    "wsteth_supply_index": (POOL, call("getReserveNormalizedIncome(address)", WSTETH)),
    "oracle_wsteth": (ORACLE, call("getAssetPrice(address)", WSTETH)),
    "oracle_weth": (ORACLE, call("getAssetPrice(address)", WETH)),
    "oracle_source": (ORACLE, call("getSourceOfAsset(address)", WSTETH)),
    "config_wsteth": (POOL, call("getConfiguration(address)", WSTETH)),
    "config_weth": (POOL, call("getConfiguration(address)", WETH)),
    "emode1": (POOL, call("getEModeCategoryData(uint8)", 1)),
    "emode1_collateral": (POOL, call("getEModeCategoryCollateralBitmap(uint8)", 1)),
    "emode1_borrowable": (POOL, call("getEModeCategoryBorrowableBitmap(uint8)", 1)),
    "awsteth_supply": (A_WSTETH, call("totalSupply()")),
    "aweth_supply": (A_WETH, call("totalSupply()")),
    "weth_debt": (DEBT_WETH, call("totalSupply()")),
    "uni_sqrt_price": (UNI_POOL, call("slot0()")),
    "uni_liquidity": (UNI_POOL, call("liquidity()")),
    "curve_dy": (CURVE, call("get_dy(int128,int128,uint256)", 1, 0, 10**18)),
    "curve_fee": (CURVE, call("fee()")),
}
MULTICALL_DATA = "0x" + (keccak(text="aggregate3((address,bool,bytes)[])")[:4]
    + encode(["(address,bool,bytes)[]"], [[(t, True, d) for t, d in READS.values()]])).hex()


def decode_reads(hexdata):
    """Integers as strings, so JSON keeps full precision; None if a call failed."""
    out = {}
    results = decode(["(bool,bytes)[]"], bytes.fromhex(hexdata[2:]))[0]
    for name, (ok, raw) in zip(READS, results, strict=True):
        if not ok or len(raw) < 32:
            out[name] = None
        elif name == "emode1":
            ltv, lt, bonus, _, label = decode(["(uint16,uint16,uint16,address,string)"], raw)[0]
            out[name] = {"ltv": ltv, "lt": lt, "bonus": bonus, "label": label}
        else:
            out[name] = str(int.from_bytes(raw[:32], "big"))
    return out


class Rpc:
    def __init__(self, name):
        self.name, self.url, self.local = name, PROVIDERS[name], threading.local()

    def __call__(self, method, params, tries=8):
        if not hasattr(self.local, "s"):
            self.local.s = requests.Session()
        err = None
        for i in range(tries):
            try:
                r = self.local.s.post(self.url, timeout=25, json={
                    "jsonrpc": "2.0", "id": 1, "method": method, "params": params})
                body = r.json()
                if body.get("result") is not None:
                    return body["result"]
                err = body.get("error", body)
            except (requests.RequestException, ValueError) as e:
                err = e
            time.sleep(min(30, 0.5 * 2**i) * random.uniform(0.7, 1.3))
        raise RuntimeError(f"{self.name} {method} failed after {tries} tries: {str(err)[:200]}")

    def timestamp(self, n):
        return int(self("eth_getBlockByNumber", [hex(n), False])["timestamp"], 16)


def last_block_before(target, guess, timestamp):
    """Last block with timestamp < target. Slots are 12s but some are missed.

    Jumps by the time difference, keeping bounds so it cannot bounce across a gap.
    """
    lo, hi, n = -1, None, max(0, guess)  # ts(lo) < target <= ts(hi)
    for i in range(80):
        ts = timestamp(n)
        if ts < target:
            lo, nxt = n, n + max(1, (target - 1 - ts) // 12)
        else:
            hi, nxt = n, n - max(1, (ts - target) // 12)
        if hi is not None:
            if hi - lo == 1:
                return lo
            if i > 8:
                nxt = (lo + hi) // 2
            nxt = min(nxt, hi - 1)
        n = max(nxt, lo + 1)
    raise RuntimeError(f"block search did not converge for {target}")


def day_end(d):
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp()) + 86400


def load(path):
    if not path.exists():
        return {}
    rows = {}
    for line in path.read_text().splitlines():
        try:
            row = json.loads(line)
            rows[row["date"]] = row
        except (ValueError, KeyError):
            pass  # half-written line from an interrupted run: fetched again
    return rows


def run(days, path, fn, rpcs):
    """Run fn(rpc, day) for unfinished days; only this thread writes the file."""
    done = load(path)
    todo = [d for d in days if d.isoformat() not in done]
    failed = []
    with ThreadPoolExecutor(WORKERS * len(rpcs)) as ex, path.open("a") as f:
        if path.stat().st_size and not path.read_bytes().endswith(b"\n"):
            f.write("\n")
        futs = {ex.submit(fn, rpcs[i % len(rpcs)], d): d for i, d in enumerate(todo)}
        for k, fut in enumerate(as_completed(futs), 1):
            d = futs[fut].isoformat()
            try:
                row = {"date": d, **fut.result()}
            except Exception as e:
                failed.append(d)
                print(f"  {path.name} {d}: {e}", flush=True)
                continue
            done[d] = row
            f.write(json.dumps(row) + "\n")
            f.flush()
            if k % 200 == 0:
                print(f"  {path.name}: {k}/{len(todo)}", flush=True)
    print(f"{path.name}: {len(done)} done, {len(failed)} failed", flush=True)
    return done, failed


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--start", type=date.fromisoformat, default=date(2023, 1, 27))
    p.add_argument("--end", type=date.fromisoformat, default=date(2026, 11, 30))
    p.add_argument("--out", type=Path, default=Path(__file__).parent / "data/raw")
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    days = [a.start + timedelta(i) for i in range((a.end - a.start).days + 1)]
    rpcs = [Rpc(n) for n in PROVIDERS]

    # Exact blocks every 30 days first, so guesses for other days start close.
    head = int(rpcs[0]("eth_blockNumber", []), 16)
    known = [(1680911891, 17000000), (rpcs[0].timestamp(head), head)]

    def find_block(rpc, d):
        t = day_end(d)
        pts = sorted(known)
        i = min(max(1, sum(x[0] <= t for x in pts)), len(pts) - 1)
        (t0, b0), (t1, b1) = pts[i - 1], pts[i]
        guess = min(head - 1, round(b0 + (t - t0) * (b1 - b0) / (t1 - t0)))
        return {"block": last_block_before(t, guess, rpc.timestamp)}

    blocks_path = a.out / "blocks.jsonl"
    anchors, _ = run(sorted({*days[::30], days[-1]}), blocks_path, find_block, rpcs)
    known += [(day_end(date.fromisoformat(d)), r["block"]) for d, r in anchors.items()]
    blocks, failed = run(days, blocks_path, find_block, rpcs)
    ready = [d for d in days if d.isoformat() in blocks]
    block = lambda d: blocks[d.isoformat()]["block"]

    def reads(rpc, d):
        n = block(d)
        return {"block": n, **decode_reads(
            rpc("eth_call", [{"to": MULTICALL, "data": MULTICALL_DATA}, hex(n)]))}

    def gas(rpc, d):
        # Two 1024-block windows (about 08:30-12:00 and 20:30-24:00 UTC).
        fees = []
        for n in (block(d) - 3600, block(d)):
            fees += rpc("eth_feeHistory", [hex(1024), hex(n), []])["baseFeePerGas"][:-1]
        return {"median_base_fee_wei": int(statistics.median(int(x, 16) for x in fees))}

    # The providers are independent, so their full passes run side by side.
    with ThreadPoolExecutor(len(rpcs)) as ex:
        jobs = [ex.submit(run, ready, a.out / f"reads_{r.name}.jsonl", reads, [r]) for r in rpcs]
        for j in jobs:
            failed += j.result()[1]
    failed += run(ready, a.out / "gas.jsonl", gas, rpcs)[1]
    if failed:
        raise SystemExit(f"{len(failed)} items failed; rerun to retry only those")


if __name__ == "__main__":
    main()
