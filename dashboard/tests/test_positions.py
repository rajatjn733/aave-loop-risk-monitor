import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import positions as P  # noqa: E402

RAY = P.RAY
A, B = "0xaaa", "0xbbb"


def test_ray_div_half_up_and_sign():
    assert P.ray_div(10, RAY) == 10
    assert P.ray_div(3, 2 * RAY) == 2      # 1.5 rounds up
    assert P.ray_div(-3, 2 * RAY) == -2


def ev(kind, token, a1, value, bi=0, idx=RAY, a2=None, block=1):
    return [block, 0, kind, token, a1, a2, value, bi, idx]


def test_mint_burn_transfer_and_emode():
    s = P.new_state()
    P.apply(s, ev("M", P.A_WSTETH, A, 100 * 10**18, idx=2 * RAY))        # 50 scaled
    P.apply(s, ev("M", P.DEBT_WETH, A, 81 * 10**18, bi=1 * 10**18, idx=RAY))  # interest part ignored
    assert s["coll"][A] == 50 * 10**18 and s["debt"][A] == 80 * 10**18
    P.apply(s, ev("T", P.A_WSTETH, A, 10 * 10**18, a2=B, idx=2 * RAY))  # scaled transfer
    assert s["coll"][A] == 40 * 10**18 and s["coll"][B] == 10 * 10**18
    P.apply(s, ev("B", P.DEBT_WETH, A, 79 * 10**18, bi=1 * 10**18))     # repays all incl. interest
    assert A not in s["debt"]
    P.apply(s, ev("E", P.POOL, A, 1))
    assert s["emode"][A] == 1
    P.apply(s, ev("E", P.POOL, A, 0))
    assert A not in s["emode"]


def test_mint_from_burn_path_reduces_balance():
    # Burn where accrued interest exceeds the amount repaid emits Mint(value = bi - amount)
    s = P.new_state()
    s["debt"][A] = 100
    P.apply(s, ev("M", P.DEBT_WETH, A, 3, bi=5))  # amount repaid = 2
    assert s["debt"][A] == 98


def test_metrics_count_wsteth_backed_debt():
    C, D = "0xccc", "0xddd"
    s = P.new_state()
    s["coll"] = {A: 100 * 10**18, B: 10 * 10**18, C: 5 * 10**18}
    s["debt"] = {A: 90 * 10**18, B: 30 * 10**18, D: 7 * 10**18}  # B is mixed; C, D hold only one side
    s["emode"] = {A: 1}
    m = P.metrics(s, "2024-01-01", 1.0, 1.0)
    assert m["loopers"] == 2 and m["pure_loopers"] == 1
    assert m["loop_debt_eth"] == pytest.approx(100)            # 90 from A + 10 of B's 30
    assert m["pure_loop_debt_eth"] == pytest.approx(90)
    assert m["all_weth_debt_eth"] == pytest.approx(127)
    assert m["loop_share_of_weth_debt"] == pytest.approx(100 / 127)
    assert m["top10_share"] == 1.0
    assert m["hhi"] == pytest.approx(0.9 ** 2 + 0.1 ** 2)
    assert m["emode_counts"] == {"1": 1, "0": 1}


def test_top_positions_mixed_has_no_leverage():
    s = P.new_state()
    s["coll"] = {A: 100 * 10**18, B: 10 * 10**18}
    s["debt"] = {A: 90 * 10**18, B: 30 * 10**18}
    top = P.top_positions(s, 1.0, 1.0)
    assert [t["address"] for t in top] == [A, B]
    assert top[0]["leverage"] == pytest.approx(10) and top[0]["pure"]
    assert top[1]["leverage"] is None and top[1]["loop_debt_eth"] == pytest.approx(10)
