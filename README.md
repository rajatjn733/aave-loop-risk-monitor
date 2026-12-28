# Aave v3 wstETH/WETH loop: backtest and risk monitor

Looping means depositing wstETH on Aave, borrowing WETH against it, buying more wstETH and repeating. It earns the staking yield on the whole position and pays the WETH borrow rate on the debt. This repo studies that trade on Aave v3 Ethereum in two parts, built from public on-chain data only:

- **`backtest/`**: a daily backtest from Jan 2023 to Nov 2026 of how much leverage was worth taking, once borrow costs, trading costs and exit risk are counted, with stress tests.
- **`dashboard/`**: a daily risk monitor for the same market, published at **[rajatjn733.github.io/aave-loop-risk-monitor](https://rajatjn733.github.io/aave-loop-risk-monitor/)**: WETH utilisation against the rate curve, carry, concentration among loopers, and liquidations.

## Main findings

**From the backtest** (details in [`backtest/LEARNINGS.md`](backtest/LEARNINGS.md)):

- **The carry has shrunk every year.** Staking yield minus WETH borrow cost was +0.82% in 2023, +0.56% in 2024, +0.22% in 2025 and +0.09% in 2026 (to 30 Nov). Each turn of leverage adds roughly this gap, so in 2026 every leveraged position did worse than simply holding wstETH (10x: 0.80% against 2.29%).
- **The full-sample result flatters.** Fixed 10x earned 7.22% a year over the sample against 3.26% for holding, but mostly from 2023. A six-month position beat holding only about half the time, at every leverage.
- **The main risk is exit, not liquidation.** Aave values wstETH at its exchange rate, so a market depeg can't liquidate a loop, but a forced exit at the bottom costs about leverage × depeg. Moderate leverage is defensible; 8–10x is not.

**From the dashboard** (details in [`dashboard/DESIGN.md`](dashboard/DESIGN.md)):

- **The oracle can still liquidate loops through its settings.** On 10 Mar 2026 a price-cap setting made Aave value wstETH 2.84% below its exchange rate for four hours. About 20 loops at around 14x were liquidated within seconds, about 10,580 ETH of wstETH in all. Daily data misses it entirely.
- **The trade is concentrated.** About 600 addresses loop wstETH against WETH, but the top 10 hold about 90% of the loop debt, and two subvaults of one vault (Mellow's strETH) hold about 55%.
- **Real loopers run more leverage than the backtest supports.** Of the 20 largest positions, 15 back their debt with wstETH alone, and 11 of those run 9–18x.
- **Governance capped the borrow rate during the April 2026 squeeze.** With WETH at 100% utilisation, the rate settings were cut so the maximum rate was 5%. This answers one of the backtest's open questions.

![Net APY against maximum drawdown by leverage](backtest/results/apy_vs_drawdown.png)

## How it's checked

- Every daily read comes from two independent free RPC providers that must agree exactly.
- The dashboard's history must match the backtest's data (utilisation within 0.001 percentage points, yearly carry within 0.001 points).
- The per-address balances behind panel 3 are rebuilt by replaying about 394,000 events. Each run checks them against the contracts' own totals and the 50 largest holders' balances.
- 68 tests on synthetic data cover the maths, the checks and the balance replay.

## Setup

Tested with Python 3.14.

```
python3 -m venv .venv
.venv/bin/pip install -r backtest/requirements.txt
.venv/bin/python -m pytest -q backtest/tests dashboard/tests
```

The raw data is committed, so nothing needs downloading to rerun the analysis:

```
cd backtest && ../.venv/bin/python build_dataset.py && ../.venv/bin/python analyze.py && ../.venv/bin/python stress.py
```

To build and view the dashboard locally, see [`dashboard/README.md`](dashboard/README.md).

## Layout

| Path | What it is |
|---|---|
| `backtest/` | Data download, backtest engine, analysis, stress tests, results and `LEARNINGS.md` |
| `dashboard/` | Daily pipeline (`collect.py`, `positions.py`, `build.py`, `validate.py`), the page in `site/`, and `DESIGN.md` |
| `.github/workflows/dashboard.yml` | The daily job that updates and publishes the dashboard |
