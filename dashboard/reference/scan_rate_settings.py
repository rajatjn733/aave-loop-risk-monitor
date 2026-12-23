"""Read WETH's Aave v3 interest-rate settings at the end of each day, by RPC.

Writes reference/weth_rate_settings_daily.csv, used by validate.py to check q_rate_strategy.
Uses the end-of-day blocks in backtest/data/processed/daily.csv, from 31 Dec 2023.
    ../../.venv/bin/python scan_rate_settings.py      (about 10 minutes on free RPCs)

Older (v1) strategy contracts expose their settings as ray getters; newer (v2) ones answer
getInterestRateDataBps(asset) in basis points. Both are reported here in percent.
"""
import csv, json, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
from eth_abi import encode
from eth_utils import keccak

HERE = Path(__file__).parent
DAILY = HERE.parents[1] / "backtest/data/processed/daily.csv"
OUT = HERE / "weth_rate_settings_daily.csv"
RPCS = ["https://eth.drpc.org", "https://eth-mainnet.public.blastapi.io"]
POOL = "0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2"
WETH = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"
STRATEGY_FIELD = 11  # interestRateStrategyAddress in getReserveData's ReserveData struct


def call(to, sig, args=(), types=(), block="latest"):
    data = "0x" + (keccak(text=sig)[:4] + encode(list(types), list(args))).hex()
    for i in range(12):
        try:
            r = requests.post(RPCS[i % len(RPCS)], timeout=60, json={
                "jsonrpc": "2.0", "id": 1, "method": "eth_call",
                "params": [{"to": to, "data": data}, block]}).json()
            if "result" in r:
                return r["result"]
            if "revert" in json.dumps(r).lower() or "execution" in json.dumps(r).lower():
                return "0x"  # function not on this contract
        except requests.RequestException:
            pass
        time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"RPC failed: {to} {sig} {block}")


def words(h):
    h = h[2:]
    return [int(h[i:i + 64], 16) for i in range(0, len(h), 64)]


def settings(day, block):
    b = hex(block)
    reserve = words(call(POOL, "getReserveData(address)", [WETH], ["address"], b))
    strategy = "0x" + hex(reserve[STRATEGY_FIELD])[2:].rjust(40, "0")
    v2 = call(strategy, "getInterestRateDataBps(address)", [WETH], ["address"], b)
    if len(v2) > 2:
        kink, base, s1, s2 = (x / 100 for x in words(v2)[:4])
        kind = "v2"
    else:
        get = lambda sig: round(words(call(strategy, sig, block=b))[0] / 1e25, 4)
        kink, base, s1, s2 = (get("OPTIMAL_USAGE_RATIO()"), get("getBaseVariableBorrowRate()"),
                              get("getVariableRateSlope1()"), get("getVariableRateSlope2()"))
        kind = "v1"
    return day, block, strategy, kind, kink, base, s1, s2


def main():
    rows = [r for r in csv.DictReader(open(DAILY)) if r["date"] >= "2023-12-31"]
    with ThreadPoolExecutor(3) as ex:
        out = list(ex.map(lambda r: settings(r["date"], int(r["block"])), rows))
    with open(OUT, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "block", "strategy", "kind", "kink", "base", "slope1", "slope2"])
        w.writerows(out)
    print(f"wrote {len(out)} days to {OUT}")


if __name__ == "__main__":
    main()
