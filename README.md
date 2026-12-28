# Aave v3 wstETH/WETH loop: backtest and risk monitor

Looping means depositing wstETH on Aave, borrowing WETH against it, buying more wstETH and repeating. It earns the staking yield on the whole position and pays the WETH borrow rate on the debt. This repo studies that trade on Aave v3 Ethereum in two parts, built from public on-chain data only:

- **`backtest/`**: a daily backtest from Jan 2023 to Nov 2026 of how much leverage was worth taking, once borrow costs, trading costs and exit risk are counted, with stress tests.
- **`dashboard/`**: a daily risk monitor for the same market, published at **[rajatjn733.github.io/aave-loop-risk-monitor](https://rajatjn733.github.io/aave-loop-risk-monitor/)**: WETH utilisation against the rate curve, carry, concentration among loopers, and liquidations.

## Main findings

**From the backtest** (details in [`backtest/LEARNINGS.md`](backtest/LEARNINGS.md)):

- **The carry has shrunk every year.** Staking yield minus WETH borrow cost was +0.82% in 2023, +0.56% in 2024, +0.22% in 2025 and +0.09% in 2026 (to 30 Nov). Each turn of leverage adds roughly this gap, before costs.
- **In 2026 costs, not negative carry, made leverage lose to holding.** Without costs, 10x would have earned 2.92% against 2.41% for holding. With entry and exit costs it earned 0.80% against 2.29%: the carry was too thin to pay for the round trip in 11 months.
- **The full-sample result flatters.** Fixed 10x earned 7.22% a year over the sample against 3.26% for holding, but mostly from 2023. A six-month position beat holding only about half the time, at every leverage.
- **The main risk is exit, not liquidation.** Aave values wstETH at its exchange rate, so a market depeg can't liquidate a loop, but a forced exit at the bottom costs about leverage × depeg. Moderate leverage is defensible; 8–10x is not.

**From the dashboard** (details in [`dashboard/DESIGN.md`](dashboard/DESIGN.md)):

- **The oracle can still liquidate loops through its settings.** On 10 Mar 2026 a price-cap setting made Aave value wstETH 2.84% below its exchange rate for four hours. Twenty loops were liquidated within seconds, 8,610 wstETH (10,580 ETH) in all; the largest was at about 14x. Daily data misses it entirely. This is an independent on-chain reconstruction of a known incident: [Chaos Labs' post-mortem](https://governance.aave.com/t/post-mortem-exchange-rate-misallignment-on-wsteth-core-and-prime-instances/24269) gives the cause and reports about 10,938 wstETH across 34 accounts on Aave's Core and Prime markets together, while this repo covers Core only.
- **The trade is concentrated.** About 600 addresses loop wstETH against WETH, but the top 10 hold about 90% of the loop debt, and two subvaults of one vault (Mellow's strETH) hold about 55%.
- **Real loopers run more leverage than the backtest supports.** On 27 Dec 2026, 14 of the 20 largest positions backed their debt with wstETH alone, and 10 of those ran 9–18x. The dashboard has the current figures.
- **The April 2026 squeeze came from outside this trade.** On 18 Apr an attacker took 116,500 rsETH from Kelp DAO's bridge and borrowed WETH against part of it on Aave; withdrawals then took WETH to 100% utilisation ([Aave incident report](https://governance.aave.com/t/rseth-incident-report-april-20-2026/24580)). On 20 Apr Aave's Risk Steward cut the rate settings so the maximum borrow rate was 5%.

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
