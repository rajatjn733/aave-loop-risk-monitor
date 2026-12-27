# Aave v3 wstETH/WETH loop research

Two linked projects on one market: wstETH collateral and WETH debt in Aave v3's ETH-correlated e-mode on Ethereum.

| Folder | What it is | Status |
|---|---|---|
| `backtest/` | Daily backtest of leveraged staking ("looping") from Jan 2023 to Nov 2026, with stress tests | Steps 1–5 done; validation and write-up left |
| `dashboard/` | Daily risk monitor for the same market (Python pipeline, GitHub Pages): utilisation, rate curve, carry, liquidations; concentration next | Panels 1, 2 and 4 built; not yet published |
| `writeup/` | Draft of the public write-up | Empty |

Start with `backtest/LEARNINGS.md` for results and `dashboard/dashboard_plan.md` for the dashboard.

## Setup

```
python3 -m venv .venv
.venv/bin/pip install -r backtest/requirements.txt
.venv/bin/python -m pytest backtest/tests
```

To rebuild the data and results, run from `backtest/`:

```
../.venv/bin/python collect_data.py && ../.venv/bin/python build_dataset.py && ../.venv/bin/python analyze.py && ../.venv/bin/python stress.py
```

The raw RPC downloads are in `backtest/data/raw/`, so `collect_data.py` only needs rerunning to extend the data; a full download takes about 3 hours, mostly gas history.
