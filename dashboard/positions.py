"""Panel 3: per-address wstETH collateral and WETH debt on Aave v3, by replaying events.

Balances on Aave are "scaled": the stored number times the reserve's index gives the
current amount. Each event carries the index, so replaying every event from the market's
launch rebuilds every address's scaled balance exactly:
    Mint(caller, onBehalfOf, value, balanceIncrease, index): +rayDiv(value - balanceIncrease, index)
    Burn(from, target, value, balanceIncrease, index):       -rayDiv(value + balanceIncrease, index)
    BalanceTransfer(from, to, value, index):                  value is already scaled (aTokens only)
(Checked against scaledTotalSupply() on 23 Dec 2026 for aWETH and the WETH debt token.)
E-mode comes from the Pool's UserEModeSet(user, categoryId).

The replay state (every address's scaled balances, the last block applied) is saved to
data/raw/positions_state.json, one address per line, so daily runs only apply new events.
Before saving, the state is checked against the contracts: scaledTotalSupply() of both
tokens, and scaledBalanceOf() of the largest holders. The state is not saved if a check fails.
"""
import json
from datetime import date
from pathlib import Path

from eth_abi import decode, encode
from eth_utils import keccak

HERE = Path(__file__).parent
STATE = HERE / "data/raw/positions_state.json"
DAILY = HERE / "data/raw/concentration.jsonl"
CACHE = HERE / "data/cache/position_logs.jsonl"   # not committed

POOL = "0x87870bca3f3fd6335c3f4ce8392d69350b4fa4e2"
A_WSTETH = "0x0b925ed163218f6662a35e0f0371ac234f9e9371"
DEBT_WETH = "0xea51d7853eefb32b6ee06b1c12e6dcca88be0ffe"
MULTICALL = "0xca11bde05977b3631167028862be2a173976ca11"
START_BLOCK = 16_290_000          # before the market's first event (launched 27 Jan 2023)
METRICS_FROM = "2024-01-01"
RAY = 10 ** 27

topic = lambda sig: "0x" + keccak(text=sig).hex()
MINT = topic("Mint(address,address,uint256,uint256,uint256)")
BURN = topic("Burn(address,address,uint256,uint256,uint256)")
TRANSFER = topic("BalanceTransfer(address,address,uint256,uint256)")
EMODE = topic("UserEModeSet(address,uint8)")
TOKEN_KEY = {A_WSTETH: "coll", DEBT_WETH: "debt"}


def ray_div(a, b):
    """Aave's rayDiv (half up), keeping the sign of a."""
    s = -1 if a < 0 else 1
    return s * ((abs(a) * RAY + b // 2) // b)


def compact(log):
    """[block, log_index, kind, token, addr1, addr2, value, balanceIncrease, index]."""
    t, d = log["topics"], log["data"][2:]
    w = [int(d[i:i + 64], 16) for i in range(0, len(d), 64)]
    a = lambda x: "0x" + x[-40:].lower()
    block, idx, token = int(log["blockNumber"], 16), int(log["logIndex"], 16), log["address"].lower()
    if t[0] == MINT:
        return [block, idx, "M", token, a(t[2]), None, w[0], w[1], w[2]]
    if t[0] == BURN:
        return [block, idx, "B", token, a(t[1]), None, w[0], w[1], w[2]]
    if t[0] == TRANSFER:
        return [block, idx, "T", token, a(t[1]), a(t[2]), w[0], 0, w[1]]
    if t[0] == EMODE:
        return [block, idx, "E", token, a(t[1]), None, w[0], 0, 0]
    return None


def fetch(rpc, lo, hi):
    """Compact logs in blocks lo..hi; halves the range if the provider refuses it."""
    q = {"address": [A_WSTETH, DEBT_WETH, POOL], "fromBlock": hex(lo), "toBlock": hex(hi),
         "topics": [[MINT, BURN, TRANSFER, EMODE]]}
    try:
        logs = rpc("eth_getLogs", [q], tries=4)
    except RuntimeError:
        if hi - lo < 200:
            raise
        mid = (lo + hi) // 2
        return fetch(rpc, lo, mid) + fetch(rpc, mid + 1, hi)
    out = []
    for x in logs:
        if x.get("removed"):
            continue
        token = x["address"].lower()
        if (token == POOL) != (x["topics"][0] == EMODE):
            continue  # e-mode events only from the Pool; balance events only from the two tokens
        c = compact(x)
        if c:
            out.append(c)
    return out


def cached_logs(rpc, first, last, step):
    """Logs for blocks first..last, from the local cache where possible (resumable)."""
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    have = {}
    if CACHE.exists():
        for line in CACHE.read_text().splitlines():
            try:
                r = json.loads(line)
                have[r["from"]] = r
            except ValueError:
                pass
    out, lo = [], first
    with CACHE.open("a") as f:
        while lo <= last:
            r = have.get(lo)
            if r is None or r["to"] > last:
                hi = min(last, lo + step - 1)
                r = {"from": lo, "to": hi, "logs": fetch(rpc, lo, hi)}
                f.write(json.dumps(r) + "\n")
                f.flush()
                if (lo - first) // step % 100 == 0:
                    print(f"  position logs: block {hi:,} of {last:,}", flush=True)
            out += r["logs"]
            lo = r["to"] + 1
    return sorted(out, key=lambda x: (x[0], x[1]))


def new_state():
    return {"block": START_BLOCK - 1, "events": 0, "coll": {}, "debt": {}, "emode": {},
            "coll_index": RAY, "debt_index": RAY}


def load_state():
    if not STATE.exists():
        return new_state()
    s = json.loads(STATE.read_text())
    for k in ("coll", "debt"):
        s[k] = {a: int(v) for a, v in s[k].items()}
    return s


def save_state(s):
    out = dict(s, coll={a: str(v) for a, v in sorted(s["coll"].items())},
               debt={a: str(v) for a, v in sorted(s["debt"].items())},
               emode=dict(sorted(s["emode"].items())))
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(out, indent=0) + "\n")


def apply(s, ev):
    block, _, kind, token, a1, a2, value, bi, idx = ev
    if kind == "E":
        if value:
            s["emode"][a1] = value
        else:
            s["emode"].pop(a1, None)
        return
    key = TOKEN_KEY[token]
    bal = s[key]
    if kind == "M":
        bal[a1] = bal.get(a1, 0) + ray_div(value - bi, idx)
    elif kind == "B":
        bal[a1] = bal.get(a1, 0) - ray_div(value + bi, idx)
    else:  # T: value is scaled
        bal[a1] = bal.get(a1, 0) - value
        bal[a2] = bal.get(a2, 0) + value
    for a in (a1, a2):
        if a is not None and bal.get(a) == 0:
            del bal[a]
    s[key + "_index"] = idx


def loop_positions(s, staking_rate, debt_index):
    """Every address with wstETH collateral and WETH debt, largest wstETH-backed debt first.

    Loop debt is the part of the WETH debt that the wstETH collateral covers:
    min(WETH debt, wstETH value at the exchange rate). An address whose debt is also backed by
    other collateral (weETH, say) counts only for the part its wstETH covers; the rest belongs
    to another trade. Pure wstETH loops (wstETH worth more than the debt) count in full.
    """
    ci = s["coll_index"] / RAY
    rows = []
    for a, d in s["debt"].items():
        c = s["coll"].get(a, 0)
        if c <= 0 or d <= 0:
            continue
        coll_eth, debt_eth = c / 1e18 * ci * staking_rate, d / 1e18 * debt_index
        rows.append({"address": a, "collateral_eth": coll_eth, "debt_eth": debt_eth,
                     "loop_debt_eth": min(coll_eth, debt_eth), "pure": coll_eth > debt_eth,
                     "emode": s["emode"].get(a, 0)})
    rows.sort(key=lambda r: -r["loop_debt_eth"])
    return rows


def metrics(s, day, staking_rate, debt_index):
    """Concentration of wstETH-backed WETH debt at the end of a day."""
    rows = loop_positions(s, staking_rate, debt_index)
    total = sum(r["loop_debt_eth"] for r in rows)
    all_debt = sum(s["debt"].values()) / 1e18 * debt_index
    all_coll = sum(s["coll"].values()) / 1e18 * s["coll_index"] / RAY * staking_rate
    share = lambda n: sum(r["loop_debt_eth"] for r in rows[:n]) / total if total else 0.0
    coll_sorted = sorted((v for v in s["coll"].values() if v > 0), reverse=True)
    coll_share = lambda n: sum(coll_sorted[:n]) / sum(coll_sorted) if coll_sorted else 0.0
    return {
        "date": day,
        "block": s["block"],
        "loopers": len(rows),
        "pure_loopers": sum(r["pure"] for r in rows),
        "loop_debt_eth": total,
        "pure_loop_debt_eth": sum(r["loop_debt_eth"] for r in rows if r["pure"]),
        "loop_collateral_eth": sum(r["collateral_eth"] for r in rows),
        "all_weth_debt_eth": all_debt,
        "all_wsteth_collateral_eth": all_coll,
        "loop_share_of_weth_debt": total / all_debt if all_debt else 0.0,
        "top10_share": share(10),
        "top50_share": share(50),
        "hhi": sum((r["loop_debt_eth"] / total) ** 2 for r in rows) if total else 0.0,
        "top10_collateral_share": coll_share(10),
        "top50_collateral_share": coll_share(50),
        "emode_counts": _count(r["emode"] for r in rows),
    }


def _count(xs):
    out = {}
    for x in xs:
        out[str(x)] = out.get(str(x), 0) + 1
    return out


def top_positions(s, staking_rate, debt_index, n=20):
    """The n largest by wstETH-backed debt. Leverage only for pure loops (None when mixed)."""
    rows = loop_positions(s, staking_rate, debt_index)[:n]
    for r in rows:
        c = r["collateral_eth"]
        r["leverage"] = c / (c - r["debt_eth"]) if r["pure"] else None
    return rows


def rebuild_daily(day_blocks, day_values, flags_rpc):
    """Rewrite concentration.jsonl from the local event cache (after a change of definition).

    Replays to the saved state's block and checks the result equals the saved state, so the
    rebuilt history rests on the same balances that passed the contract checks.
    """
    saved = load_state()
    events = []
    for line in CACHE.read_text().splitlines():
        r = json.loads(line)
        if r["from"] <= saved["block"]:
            events += [e for e in r["logs"] if e[0] <= saved["block"]]
    events = sorted({(e[0], e[1]): e for e in events}.values(), key=lambda x: (x[0], x[1]))
    s, rows, i = new_state(), [], 0
    days = [d for d in sorted(day_blocks) if day_blocks[d] <= saved["block"]]
    for d in days:
        while i < len(events) and events[i][0] <= day_blocks[d]:
            apply(s, events[i])
            i += 1
        s["block"] = day_blocks[d]
        if d >= METRICS_FROM:
            rows.append(metrics(s, d, *day_values[d]))
    for k in ("coll", "debt", "emode"):
        if s[k] != saved[k]:
            raise SystemExit(f"rebuild: replayed {k} differs from the saved state; nothing written")
    tops = top_positions(s, *day_values[days[-1]])
    flags = contract_flags(flags_rpc, [t["address"] for t in tops], s["block"])
    for t in tops:
        t["contract"] = flags[t["address"]]
    rows[-1]["top"] = tops
    DAILY.write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(f"rebuilt {len(rows)} days of concentration figures from {len(events):,} events")


# Checks against the contracts

def _multicall(rpc, calls, block):
    sig = keccak(text="aggregate3((address,bool,bytes)[])")[:4]
    data = "0x" + (sig + encode(["(address,bool,bytes)[]"], [[(t, False, d) for t, d in calls]])).hex()
    res = rpc("eth_call", [{"to": MULTICALL, "data": data}, hex(block)])
    return [int.from_bytes(raw[:32], "big") for _, raw in decode(["(bool,bytes)[]"], bytes.fromhex(res[2:]))[0]]


def _calldata(sig, *addrs):
    return keccak(text=sig)[:4] + (encode(["address"] * len(addrs), list(addrs)) if addrs else b"")


def verify(rpc, s, n=50):
    """Compare replayed scaled balances with the contracts at s['block']. Returns error strings."""
    err = []
    tops = {k: sorted(s[k], key=lambda a: -s[k][a])[:n] for k in ("coll", "debt")}
    tokens = {"coll": A_WSTETH, "debt": DEBT_WETH}
    calls = [(tokens[k], _calldata("scaledTotalSupply()")) for k in ("coll", "debt")]
    for k in ("coll", "debt"):
        calls += [(tokens[k], _calldata("scaledBalanceOf(address)", a)) for a in tops[k]]
    got = _multicall(rpc, calls, s["block"])
    for i, k in enumerate(("coll", "debt")):
        mine, chain = sum(s[k].values()), got[i]
        if abs(mine - chain) > max(10 ** 6, chain // 10 ** 12):
            err.append(f"{k}: replayed scaled total {mine} vs contract {chain}")
    pos = 2
    for k in ("coll", "debt"):
        bad = [a for a, chain in zip(tops[k], got[pos:pos + len(tops[k])])
               if abs(s[k][a] - chain) > max(10 ** 4, chain // 10 ** 12)]
        pos += len(tops[k])
        if bad:
            err.append(f"{k}: {len(bad)} of the top {len(tops[k])} addresses differ, e.g. {bad[0]}")
    return err


def contract_flags(rpc, addresses, block):
    """True where the address has code (a contract), False for a plain wallet."""
    return {a: rpc("eth_getCode", [a, hex(block)]) not in ("0x", "0x0") for a in addresses}


def run(rpc, call_rpc, day_blocks, day_values, step=10_000):
    """Replay up to the last day in day_blocks, appending daily metrics, then verify and save.

    rpc: log provider (eth_getLogs). call_rpc: provider for contract reads.
    day_blocks: {date: end-of-day block}, ascending. day_values: {date: (staking_rate, debt_index)}.
    """
    s = load_state()
    done = set()
    if DAILY.exists():
        done = {json.loads(l)["date"] for l in DAILY.read_text().splitlines() if l.strip()}
    days = [d for d in sorted(day_blocks) if day_blocks[d] > s["block"]]
    if not days:
        print("positions: up to date")
        return
    target = day_blocks[days[-1]]
    events = cached_logs(rpc, s["block"] + 1, target, step)
    rows, i = [], 0
    for d in days:
        end = day_blocks[d]
        while i < len(events) and events[i][0] <= end:
            apply(s, events[i])
            i += 1
        s["block"] = end
        if d >= METRICS_FROM and d not in done:
            rows.append(metrics(s, d, *day_values[d]))
    s["events"] += len(events)
    err = verify(call_rpc, s)
    if err:
        raise SystemExit("positions check failed, state not saved:\n  " + "\n  ".join(err))
    last = days[-1]
    tops = top_positions(s, *day_values[last])
    flags = contract_flags(call_rpc, [t["address"] for t in tops], s["block"])
    for t in tops:
        t["contract"] = flags[t["address"]]
    if rows:
        rows[-1]["top"] = tops
    with DAILY.open("a") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    save_state(s)
    print(f"positions: replayed {len(events):,} events to block {s['block']:,} ({last}); "
          f"checks passed; {len(rows)} new days")
