import sys
from datetime import date
from pathlib import Path

import pytest
from eth_abi import encode

sys.path.insert(0, str(Path(__file__).parents[1]))
import collect_data as c

# Chain with 12s slots where every 7th and a run of 40 slots are missed.
SLOTS = [s for s in range(5000) if s % 7 and not 2000 <= s < 2040]
TS = [1000 + 12 * s for s in SLOTS]


@pytest.mark.parametrize("target", [1500, 1000 + 12 * 2000, 1000 + 12 * 2039, 1000 + 12 * 2040,
                                    1000 + 12 * 2041, 30001, 50000])
@pytest.mark.parametrize("guess", [0, 1700, 4000])
def test_last_block_before(target, guess):
    n = c.last_block_before(target, guess, lambda i: TS[i])
    assert TS[n] < target <= TS[n + 1]


def test_day_end_is_next_midnight_utc():
    assert c.day_end(date(2023, 4, 7)) == 1680912000


def test_decode_keeps_precision_and_marks_failures():
    big = 1086964597658947979202100359
    res = []
    for name in c.READS:
        if name == "emode1":
            raw = encode(["(uint16,uint16,uint16,address,string)"],
                         [(9300, 9500, 10100, "0x" + "0" * 40, "ETH correlated")])
            res.append((True, raw))
        elif name == "emode1_collateral":
            res.append((False, b""))
        else:
            res.append((True, big.to_bytes(32, "big")))
    out = c.decode_reads("0x" + encode(["(bool,bytes)[]"], [res]).hex())
    assert int(out["weth_borrow_index"]) == big
    assert out["emode1"]["lt"] == 9500
    assert out["emode1_collateral"] is None


def test_load_skips_half_written_line(tmp_path):
    f = tmp_path / "x.jsonl"
    f.write_text('{"date": "2023-02-01", "block": 1}\n{"date": "2023-02')
    assert list(c.load(f)) == ["2023-02-01"]
