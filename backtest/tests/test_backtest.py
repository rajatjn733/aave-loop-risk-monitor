import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import backtest as bt

NOCOST = bt.Costs(0, 0, 0)


def days(n, staking=0.03, borrow=0.02, price=1.0, **over):
    """Synthetic market: constant yields; `over` maps field -> {day: value}."""
    out = []
    for t in range(n):
        r = {"date": f"d{t:04d}", "staking_rate": math.exp(staking * t / 365),
             "borrow_index": math.exp(borrow * t / 365), "supply_index": 1.0,
             "oracle_price": price, "market_price": price, "emode_ltv": 0.93,
             "emode_threshold": 0.95, "liquidation_bonus": 0.01, "weth_borrow_open": 1,
             "wsteth_supply_open": 1, "weth_borrow_room": None, "wsteth_supply_room": None,
             "base_fee_gwei": 10.0}
        for k, v in over.items():
            if t in v:
                r[k] = v[t]
        out.append(r)
    return out


@pytest.mark.parametrize("target", [2, 5, 10])
@pytest.mark.parametrize("k,f", [(0, 0), (0.001, 0.0005)])
def test_trades_hit_target(target, k, f):
    c, d = 1.0, 0.2
    x, a = bt.lever_up(c, d, target, 1.1, 1.09, k, f)
    assert bt.leverage(c + x * a, d + x * (1 + f), 1.1) == pytest.approx(target)
    c, d = c + x * a, d + x * (1 + f)
    z, q = bt.lever_down(c, d, target / 2 + 0.5, 1.1, 1.09, k, f)
    assert bt.leverage(c - z * q, d - z, 1.1) == pytest.approx(target / 2 + 0.5)


def test_hold_matches_buying_wsteth():
    costs = bt.Costs(0.001, 0.0005, 1_000_000)
    dd = days(50, supply_index={t: 1 + t * 1e-5 for t in range(50)},
              market_price={t: 1.0 + 0.001 * math.sin(t) for t in range(50)})
    rec = bt.simulate(dd, bt.Strategy("hold", 1.0), costs)
    units = 100 * (1 - 0.001) / dd[0]["market_price"] * dd[-1]["supply_index"]
    gas = 1e6 * 10 * 1e-9
    assert rec[-1]["market_equity"] == pytest.approx(units * dd[-1]["market_price"] - gas)
    assert rec[-1]["trades"] == 1 and rec[-1]["debt"] == 0


def test_leveraged_return_matches_formula():
    """No costs, flat price: equity grows at about L*s - (L-1)*b."""
    rec = bt.simulate(days(366, staking=0.0, borrow=0.02,
                           supply_index={t: math.exp(0.03 * t / 365) for t in range(366)}),
                      bt.Strategy("x", 5.0, band=1e-6), NOCOST)
    assert math.log(rec[-1]["market_equity"] / 100) == pytest.approx(5 * 0.03 - 4 * 0.02, abs=2e-4)


def test_liquidation_when_oracle_falls():
    dd = days(10, oracle_price={t: 0.9 for t in range(5, 10)})
    rec = bt.simulate(dd, bt.Strategy("x", 10.0), NOCOST)
    hit = [r for r in rec if r["liquidated"]]
    assert len(hit) == 1 and hit[0]["date"] == "d0005"
    assert rec[-1]["debt"] == 0 and rec[-1]["collateral"] == 0
    assert rec[-1]["market_equity"] == rec[5]["market_equity"]  # nothing happens after


def test_market_depeg_hits_equity_not_health():
    rec = bt.simulate(days(5, market_price={3: 0.95}), bt.Strategy("x", 5.0), NOCOST)
    assert not any(r["liquidated"] for r in rec)
    assert rec[3]["market_equity"] < 100 * (1 - 5 * 0.05) + 1


def test_future_data_does_not_change_the_past():
    a = days(60, borrow=0.01)
    b = days(60, borrow=0.01, oracle_price={t: 0.97 for t in range(40, 60)},
             borrow_index={t: 2.0 for t in range(40, 60)})
    for s in (bt.Strategy("x", 8.0), bt.Strategy("c", 8.0, carry_rule=True)):
        assert bt.simulate(a, s)[:40] == bt.simulate(b, s)[:40]


def test_carry_rule_switches_after_confirmation_and_trades_next_day():
    # borrow cost jumps above staking from day 20
    bi, x = {}, 1.0
    for t in range(1, 80):
        x *= math.exp((0.02 if t < 20 else 0.08) / 365)
        bi[t] = x
    rec = bt.simulate(days(80, staking=0.03, borrow_index=bi), bt.Strategy("c", 5.0, carry_rule=True))
    first_off = next(t for t, r in enumerate(rec) if r["mode"] == "off")
    sig = [bt.carry(days(80, staking=0.03, borrow_index=bi), t, 7) for t in range(80)]
    first_neg = next(t for t, v in enumerate(sig) if v is not None and v < 0)
    assert first_off == first_neg + 2                  # 3rd negative day
    assert rec[first_off]["debt"] > 0                   # decided, not yet traded
    assert rec[first_off + 1]["debt"] == 0             # traded the next day


def test_no_new_borrowing_while_frozen():
    dd = days(30, borrow=0.0, weth_borrow_open={t: 0 for t in range(1, 30)},
              supply_index={t: 1 + t * 0.01 for t in range(30)})  # leverage drifts down
    rec = bt.simulate(dd, bt.Strategy("x", 5.0), NOCOST)
    assert rec[-1]["trades"] == 1 and rec[-1]["leverage"] < 5 * 0.95


def test_start_waits_until_leverage_allowed():
    dd = days(10, emode_ltv={t: 0.85 for t in range(4)})
    assert bt.simulate(dd, bt.Strategy("x", 10.0))[0]["date"] == "d0004"
    assert bt.simulate(dd, bt.Strategy("x", 5.0))[0]["date"] == "d0000"


def test_borrow_cap_limits_size():
    dd = days(5, weth_borrow_room={t: 100.0 for t in range(5)})
    rec = bt.simulate(dd, bt.Strategy("x", 5.0), NOCOST)
    assert rec[0]["debt"] == pytest.approx(100.0) and rec[0]["leverage"] < 5
