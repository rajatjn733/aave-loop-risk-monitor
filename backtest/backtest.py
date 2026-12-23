"""Daily backtest of a wstETH/WETH loop on Aave v3. Rules: strategy_spec.md.

    python backtest.py     # sanity run of every strategy on the full sample

Units are ETH and wstETH. Each day's order of events:
  1. interest accrues on collateral and debt
  2. liquidation check at the oracle price
  3. trade decided yesterday is executed at today's prices
  4. signals for tomorrow are computed from data up to today
"""
import csv, math
from dataclasses import dataclass, replace
from pathlib import Path

DATA = Path(__file__).parent / "data/processed/daily.csv"
EPS = 1e-9


@dataclass(frozen=True)
class Costs:
    swap: float = 0.0005        # fee and slippage, share of amount traded
    flash: float = 0.0005       # flash loan fee, share of amount borrowed
    gas_units: float = 1_000_000


@dataclass(frozen=True)
class Strategy:
    name: str
    target: float               # leverage, collateral / equity at oracle price
    band: float = 0.05          # rebalance when leverage drifts this far, relative
    carry_rule: bool = False
    window: int = 7             # days averaged for the carry signal
    confirm: int = 3            # consecutive days needed to switch
    reenter: float = 0.0025     # carry needed to go back to target


def load(path=DATA):
    rows = []
    for r in csv.DictReader(open(path)):
        rows.append({k: (v if k in ("date", "oracle_source") else
                         None if v == "" else float(v)) for k, v in r.items()})
    return rows


# ---------- position maths ----------

def leverage(c, d, po):
    return c * po / (c * po - d)


def lever_up(c, d, target, po, pm, k, f):
    """Flash-borrow x WETH, swap to wstETH, deposit; debt becomes d + x(1+f).

    x solves (L-1) c' po = L d', the condition for leverage L at oracle price.
    """
    a = (1 - k) / pm
    x = ((target - 1) * c * po - target * d) / (target * (1 + f) - (target - 1) * a * po)
    return max(0.0, x), a


def lever_down(c, d, target, po, pm, k, f):
    """Flash-repay z WETH, withdraw and sell z(1+f)/(pm(1-k)) wstETH."""
    q = (1 + f) / (pm * (1 - k))
    if target <= 1 + EPS:
        return d, q
    z = ((target - 1) * c * po - target * d) / ((target - 1) * q * po - target)
    return min(d, max(0.0, z)), q


def carry(days, t, w):
    """Annualised staking yield minus borrow cost over the last w days."""
    if t < w:
        return None
    a, b = days[t - w], days[t]
    s = math.log(b["staking_rate"] / a["staking_rate"])
    r = math.log(b["borrow_index"] / a["borrow_index"])
    return (s - r) * 365 / w


def max_leverage(day):
    return 1 / (1 - day["emode_ltv"])


def can_open(day, target):
    if target <= 1 + EPS:
        return bool(day["wsteth_supply_open"])
    return max_leverage(day) >= target - EPS and bool(day["weth_borrow_open"] and day["wsteth_supply_open"])


# ---------- simulation ----------

def simulate(days, s, costs=Costs(), equity=100.0, start=0):
    """Return one record per day from the first day the target is allowed."""
    t0 = next((t for t in range(start, len(days)) if can_open(days[t], s.target)), None)
    if t0 is None:
        return []
    k, f = costs.swap, costs.flash
    gas_eth = lambda day: costs.gas_units * day["base_fee_gwei"] * 1e-9

    c = d = 0.0
    cash = equity
    mode, streak = "on", 0          # carry rule: "on" = at target, "off" = at 1x
    pending = s.target              # leverage to trade to today, or None
    paid = trades = 0
    out = []
    for t in range(t0, len(days)):
        day, prev = days[t], days[t - 1]
        po, pm = day["oracle_price"], day["market_price"]
        traded = liquidated = False

        if t > t0 and mode != "liquidated":                       # 1. accrue
            c *= day["supply_index"] / prev["supply_index"]
            d *= day["borrow_index"] / prev["borrow_index"]

        if d > 0 and c * po * day["emode_threshold"] / d < 1:     # 2. liquidate
            seized = min(c, d * (1 + day["liquidation_bonus"]) / po)
            cash += (c - seized) * pm * (1 - k)
            paid += seized * po - d
            c = d = 0.0
            mode, pending, liquidated = "liquidated", None, True

        if pending is not None and mode != "liquidated":         # 3. trade
            before = c * pm - d
            if t == t0:                                          # buy with the cash
                c, cash = cash * (1 - k) / pm, 0.0
            lev = leverage(c, d, po) if c else 1.0
            goal = pending
            if goal > lev + EPS and day["weth_borrow_open"] and day["wsteth_supply_open"]:
                x, a = lever_up(c, d, min(goal, max_leverage(day)), po, pm, k, f)
                if day["weth_borrow_room"] is not None:
                    x = min(x, max(0.0, day["weth_borrow_room"]) / (1 + f))
                if day["wsteth_supply_room"] is not None:
                    x = min(x, max(0.0, day["wsteth_supply_room"]) / a)
                c, d = c + x * a, d + x * (1 + f)
                traded = x > 0
            elif goal < lev - EPS:
                z, q = lever_down(c, d, goal, po, pm, k, f)
                c, d = c - z * q, d - z
                traded = z > 0
            if traded or t == t0:
                cash -= gas_eth(day)
                trades += 1
                paid += before + (equity if t == t0 else 0) - (c * pm - d) + gas_eth(day)
            pending = None

        if mode != "liquidated" and s.carry_rule:                # 4. signals
            cr = carry(days, t, s.window)
            if cr is not None:
                switch = cr < 0 if mode == "on" else cr > s.reenter
                streak = streak + 1 if switch else 0
                if streak >= s.confirm:
                    mode, streak = ("off" if mode == "on" else "on"), 0
                    pending = s.target if mode == "on" else 1.0
        if mode != "liquidated" and pending is None and d > 0:
            goal = s.target if mode == "on" else 1.0
            if abs(leverage(c, d, po) / goal - 1) > s.band:
                pending = goal

        exit_cost = (c * pm * k + d * f + gas_eth(day)) if c else 0.0
        out.append({
            "date": day["date"], "collateral": c, "debt": d, "cash": cash,
            "leverage": leverage(c, d, po) if c else 0.0,
            "health_factor": c * po * day["emode_threshold"] / d if d else None,
            "oracle_equity": c * po - d + cash,
            "market_equity": c * pm - d + cash,
            "exit_equity": c * pm - d + cash - exit_cost,
            "mode": mode, "traded": traded, "liquidated": liquidated,
            "costs_paid": paid, "trades": trades,
        })
    return out


def summary(rec, equity=100.0):
    if not rec:
        return None
    years = (len(rec) - 1) / 365
    m = [r["market_equity"] for r in rec]
    peak, dd = m[0], 0.0
    for x in m:
        peak = max(peak, x)
        dd = max(dd, 1 - x / peak)
    hf = [r["health_factor"] for r in rec if r["health_factor"]]
    return {"start": rec[0]["date"], "end": rec[-1]["date"],
            "net_apy": (rec[-1]["exit_equity"] / equity) ** (1 / years) - 1,
            "max_drawdown": dd, "min_health_factor": min(hf) if hf else None,
            "trades": rec[-1]["trades"], "costs_paid": rec[-1]["costs_paid"],
            "liquidated": any(r["liquidated"] for r in rec),
            "days_at_1x": sum(r["mode"] == "off" for r in rec)}


STRATEGIES = [Strategy("hold", 1.0)] + [
    Strategy(f"{rule}_{L:g}x", L, carry_rule=rule == "carry")
    for rule in ("fixed", "carry") for L in (2, 3, 5, 8, 10)]

if __name__ == "__main__":
    days = load()
    print(f"{'strategy':<11}{'start':>12}{'net APY':>9}{'max DD':>8}{'min HF':>8}"
          f"{'trades':>7}{'costs':>7}{'1x days':>8}")
    for s in STRATEGIES:
        m = summary(simulate(days, s))
        hf = f"{m['min_health_factor']:.3f}" if m["min_health_factor"] else "-"
        print(f"{s.name:<11}{m['start']:>12}{m['net_apy']:>9.2%}{m['max_drawdown']:>8.2%}"
              f"{hf:>8}{m['trades']:>7}{m['costs_paid']:>7.2f}{m['days_at_1x']:>8}"
              + ("  LIQUIDATED" if m["liquidated"] else ""))
