import math, sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import build  # noqa: E402


def raw(day, block, debt=80, supplied=100, rate=0.02, index=1.0, steth=1.2, kink=9200, s2=1000):
    return {"date": day, "block": block, "aweth_supply": str(int(supplied * 1e18)),
            "weth_debt": str(int(debt * 1e18)), "weth_borrow_rate": str(int(rate * 1e27)),
            "weth_borrow_index": str(int(index * 1e27)), "steth_per_wsteth": str(int(steth * 1e18)),
            "strategy": "0xabc", "kink_bps": kink, "base_bps": 0, "slope1_bps": 210, "slope2_bps": s2}


def series(n, s=0.03, b=0.02, start="2024-01-01"):
    """n days with constant continuous staking yield s and borrow cost b."""
    from datetime import date, timedelta
    d0 = date.fromisoformat(start)
    return [build.transform(raw((d0 + timedelta(i)).isoformat(), 100 + i,
                                index=math.exp(b * i / 365), steth=1.2 * math.exp(s * i / 365)))
            for i in range(n)]


def test_transform_units():
    r = build.transform(raw("2024-01-01", 1, debt=80, supplied=100, rate=0.025, kink=9200))
    assert r["utilisation_pct"] == pytest.approx(80)
    assert r["borrow_rate_pct"] == pytest.approx(2.5)
    assert r["kink_pct"] == 92 and r["slope1_pct"] == 2.1


def test_carry_matches_constant_rates():
    rows = build.add_carry(series(20, s=0.03, b=0.02))
    assert rows[6]["carry_pct"] is None
    assert rows[7]["staking_yield_pct"] == pytest.approx(3.0, abs=1e-6)
    assert rows[7]["borrow_cost_pct"] == pytest.approx(2.0, abs=1e-6)
    assert rows[-1]["carry_pct"] == pytest.approx(1.0, abs=1e-6)


def test_carry_streak():
    rows = [{"carry_pct": v} for v in (None, 0.5, -0.1, -0.2, 0.3, 0.1, 0.2)]
    assert build.carry_streak(rows) == ("positive", 3)
    assert build.carry_streak(rows[:4]) == ("negative", 2)


def test_carry_by_year_first_to_last_day():
    rows = series(400, s=0.03, b=0.025)
    y = build.carry_by_year(rows)
    assert [x["year"] for x in y] == ["2024", "2025"]
    assert y[0]["first_day"] == "2024-01-01" and y[0]["last_day"] == "2024-12-31"
    assert y[0]["carry_pct"] == pytest.approx(0.5, abs=1e-6)


def test_leverage_table():
    rows = build.add_carry(series(40, s=0.03, b=0.02))
    t = {x["leverage"]: x for x in build.leverage_table(rows)}
    assert t[1]["return_7d_pct"] == pytest.approx(3.0, abs=1e-6)
    assert t[5]["return_7d_pct"] == pytest.approx(5 * 3 - 4 * 2, abs=1e-6)
    assert t[10]["return_30d_pct"] == pytest.approx(10 * 3 - 9 * 2, abs=1e-6)


def test_rate_changes():
    rows = [build.transform(raw(f"2024-01-0{i}", i, s2=s2)) for i, s2 in ((1, 8000), (2, 8000), (3, 300))]
    ch = build.rate_changes(rows)
    assert [c["date"] for c in ch] == ["2024-01-01", "2024-01-03"]
    assert ch[1]["rate_at_full_use_pct"] == pytest.approx(0 + 2.1 + 3.0)


def test_check_catches_problems():
    a = {d: raw(d, i) for i, d in enumerate(["2024-01-01", "2024-01-02", "2024-01-04"], 1)}
    b = {d: dict(r) for d, r in a.items()}
    b["2024-01-02"]["weth_debt"] = "1"
    err, _ = build.check(a, b)
    assert any("disagree" in e for e in err)
    assert any("missing" in e for e in err)


def test_check_falling_index_is_error_falling_staking_is_warning():
    a = {"2024-01-01": raw("2024-01-01", 1, index=1.01, steth=1.21),
         "2024-01-02": raw("2024-01-02", 2, index=1.00, steth=1.20)}
    err, warn = build.check(a, a)
    assert any("borrow index fell" in e for e in err)
    assert any("staking rate fell" in w for w in warn)


def test_clean_data_passes():
    a = {r: raw(r, i, index=1 + i / 1000, steth=1.2 + i / 1000)
         for i, r in enumerate(["2024-01-01", "2024-01-02", "2024-01-03"], 1)}
    assert build.check(a, a) == ([], [])
