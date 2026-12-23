import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import build_dataset as b
from collect_data import day_end
from datetime import date


def raw(day, **kw):
    cfg = str(1 << 58 | 100 << 80 | 200 << 116)
    return {"date": day, "block": 1, "block_ts": str(day_end(date.fromisoformat(day)) - 1),
            "steth_per_wsteth": str(12 * 10**17), "weth_borrow_index": str(10**27),
            "wsteth_supply_index": str(10**27), "oracle_wsteth": "1200", "oracle_weth": "1000",
            "oracle_source": "1", "config_wsteth": cfg, "config_weth": cfg,
            "emode1": {"ltv": 9000, "lt": 9300, "bonus": 10100, "label": ""},
            "awsteth_supply": str(50 * 10**18), "aweth_supply": str(80 * 10**18),
            "weth_debt": str(40 * 10**18), "uni_sqrt_price": str(2**96), "uni_liquidity": "0",
            "curve_dy": str(9 * 10**17), "curve_fee": "1000000000", **kw}


def test_transform():
    r = b.transform(raw("2023-02-01"), 20 * 10**9)
    assert r["steth_eth"] == pytest.approx(1.0)      # 0.9 quote with a 10% fee removed
    assert r["market_price"] == pytest.approx(1.2)
    assert r["oracle_vs_rate"] == pytest.approx(0)
    assert r["uniswap_price"] is None                # no liquidity, so price is stale
    assert (r["wsteth_supply_room"], r["weth_borrow_room"]) == (150, 60)
    assert r["liquidation_bonus"] == pytest.approx(0.01)
    assert r["weth_borrow_open"] == 1 and r["base_fee_gwei"] == 20


def run_check(a, other=None):
    rows = [b.transform(r, 1) for r in a]
    m = {r["date"]: r for r in a}
    return b.check(rows, m, other or m)


def test_clean_data_passes():
    assert run_check([raw("2023-02-01"), raw("2023-02-02")]) == ([], [])


@pytest.mark.parametrize("second,text", [
    (raw("2023-02-03"), "missing"),
    (raw("2023-02-02", weth_borrow_index=str(10**26)), "borrow_index fell"),
    (raw("2023-02-02", block_ts="1"), "before midnight")])
def test_bad_data_is_an_error(second, text):
    assert any(text in e for e in run_check([raw("2023-02-01"), second])[0])


def test_provider_disagreement_is_an_error():
    a = [raw("2023-02-01")]
    assert "disagree" in run_check(a, {"2023-02-01": raw("2023-02-01", oracle_weth="999")})[0][0]


def test_staking_drop_is_a_warning():
    err, warn = run_check([raw("2023-02-01"), raw("2023-02-02", steth_per_wsteth=str(11 * 10**17))])
    assert not err and any("slashing" in w for w in warn)
