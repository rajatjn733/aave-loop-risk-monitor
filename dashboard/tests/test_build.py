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


# Panel 4: liquidations

USDC = "0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"
TOKENS = {build.WETH: {"symbol": "WETH", "decimals": 18}, USDC: {"symbol": "USDC", "decimals": 6}}


def event(debt_asset, wsteth, debt, block=1):
    return {"block": block, "tx": "0x1", "log_index": 0, "collateral_asset": "0xw",
            "debt_asset": debt_asset, "user": "0xu", "debt_to_cover": str(debt),
            "collateral_amount": str(int(wsteth * 1e18)), "liquidator": "0xl", "receive_atoken": False}


def liq_rows():
    reads = {"2024-01-01": {"block": 100}, "2024-01-02": {"block": 200}, "2024-01-03": {"block": 300}}
    liq = {"2024-01-01": {"from_block": 1, "to_block": 100, "events": []},
           "2024-01-02": {"from_block": 101, "to_block": 200, "events": [event(build.WETH, 2, 10**18)]},
           "2024-01-03": {"from_block": 201, "to_block": 300, "events": [event(USDC, 1, 5 * 10**6)]}}
    return reads, liq


def test_liquidation_checks_pass_on_clean_data():
    reads, liq = liq_rows()
    assert build.check_liquidations(liq, liq, reads) == []


def test_liquidation_checks_catch_gaps_and_disagreement():
    reads, liq = liq_rows()
    other = {d: dict(r) for d, r in liq.items()}
    other["2024-01-03"] = dict(other["2024-01-03"], events=[])
    gappy = {d: dict(r) for d, r in liq.items()}
    gappy["2024-01-03"] = dict(gappy["2024-01-03"], from_block=210)
    assert any("disagree" in e for e in build.check_liquidations(liq, other, reads))
    assert any("gap or overlap" in e for e in build.check_liquidations(gappy, gappy, reads))
    del gappy["2024-01-02"]
    assert any("not collected" in e for e in build.check_liquidations(gappy, gappy, reads))


def test_liquidation_events_value_and_split():
    _, liq = liq_rows()
    ev = build.liquidation_events(liq, {d: 1.2 for d in liq}, TOKENS)
    assert [e["loop"] for e in ev] == [True, False]
    assert ev[0]["collateral_eth"] == pytest.approx(2.4)
    assert ev[1]["debt_repaid"] == pytest.approx(5.0)
    months = build.liquidations_by_month(ev, "2024-01-01", "2024-03-15")
    assert [m["month"] for m in months] == ["2024-01", "2024-02", "2024-03"]
    assert months[0]["loop_eth"] == pytest.approx(2.4) and months[0]["other_n"] == 1
    s = build.liquidation_summary(ev, "2024-01-20")
    assert s["loop_n"] == 1 and s["other_n"] == 1 and s["all_last30_n"] == 2


# Panel 3: concentration

def conc_row(d, t10=0.4, t50=0.7, share=0.5, hhi=0.05, top=True):
    r = {"date": d, "top10_share": t10, "top50_share": t50, "loop_share_of_weth_debt": share, "hhi": hhi}
    if top:
        r["top"] = []
    return r


def test_concentration_checks():
    days = ["2024-01-01", "2024-01-02"]
    good = {d: conc_row(d) for d in days}
    assert build.check_concentration(good, days) == []
    assert any("missing" in e for e in build.check_concentration({days[0]: conc_row(days[0])}, days))
    bad = dict(good, **{days[1]: conc_row(days[1], t10=0.8, t50=0.7)})
    assert any("above top-50" in e for e in build.check_concentration(bad, days))
    no_top = dict(good, **{days[1]: conc_row(days[1], top=False)})
    assert any("no top-20" in e for e in build.check_concentration(no_top, days))
