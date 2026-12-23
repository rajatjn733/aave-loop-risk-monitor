import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import stress as st
from test_backtest import days


def test_depeg_window_and_ramp():
    d = st.depeg(days(20), 5, 0.05, oracle=True, ramp=5, length=7)
    assert d[4]["market_price"] == 1.0 and d[12]["market_price"] == 1.0
    assert d[5]["oracle_price"] == pytest.approx(0.99) and d[9]["oracle_price"] == pytest.approx(0.95)
    assert st.depeg(days(20), 5, 0.05)[5]["oracle_price"] == 1.0


def test_borrow_spike_then_normal_growth():
    base = days(40, borrow=0.02)
    d = st.borrow_spike(base, 10, 0.20, 7)
    assert d[9] == base[9]
    assert math.log(d[16]["borrow_index"] / d[9]["borrow_index"]) * 365 / 7 == pytest.approx(0.20)
    assert d[30]["borrow_index"] / d[29]["borrow_index"] == pytest.approx(base[30]["borrow_index"] / base[29]["borrow_index"])


def test_slashing_is_permanent_and_hits_all_prices():
    d = st.slashing(days(20), 5, 0.03)
    for k in ("staking_rate", "oracle_price", "market_price"):
        assert d[19][k] == pytest.approx(days(20)[19][k] * 0.97)


def test_input_not_modified():
    base = days(20)
    st.depeg(base, 5, 0.05, oracle=True)
    assert base == days(20)
