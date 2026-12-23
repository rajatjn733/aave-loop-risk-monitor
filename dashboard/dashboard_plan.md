# Plan: Aave v3 wstETH/WETH risk monitor on Dune

Version: 0.2, 23 Dec 2026. Changes: history shown from 1 Jan 2024; wstETH supply rate out of scope
Status: draft, not started.
Companion to: `backtest/` in this repo. Both cover the same market, so each can link to the other.

## 1. Purpose

A public Dune dashboard showing, live, the risks the backtest found for wstETH/WETH looping on Aave v3: borrow-rate spikes, a shrinking carry, crowding among large loopers, and almost no liquidations while Aave prices wstETH at its exchange rate.

Readers can check the backtest's conclusions against current data, and see when the risks it describes are building up.

## 2. Scope

| Item | Choice |
|---|---|
| Market | Aave v3 Ethereum main market. Collateral: wstETH. Debt: WETH, variable rate, ETH-correlated e-mode (category 1) |
| Panels in this phase | 1 to 4 (section 4) |
| Deferred | Panel 5 (health-factor distribution of the largest positions) and panel 6 (Spark and Morpho Blue side by side) |
| History shown | From 1 Jan 2024 to the latest day. Data before 2024 is left out because it is messy (Lido's old oracle before May 2023, Aave's market-price oracle before 24 Jun 2023) |
| History loaded | Panels 1 and 3 still read Aave events from the market's launch (27 Jan 2023), because balances on 1 Jan 2024 are the sum of every earlier deposit and borrow. Only the charts start in 2024 |
| Out of scope | The wstETH supply rate on Aave, because the backtest's carry leaves it out |
| Time step | Daily (UTC), plus the latest value where it's cheap to get |
| Unit | ETH. wstETH is converted at the staking exchange rate (stETH per wstETH) |

**Note on scope:** the full dashboard is meant to cover 2–3 protocols. This phase covers one, so the dashboard should say so and list panel 6 as "coming next".

## 3. Key addresses

Taken from `backtest/collect_data.py`, which the backtest already checked on-chain.

| Contract | Address |
|---|---|
| Aave v3 Pool | `0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2` |
| wstETH | `0x7f39C581F595B53c5cb19bD0b3f8dA6c935E2Ca0` |
| WETH | `0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2` |
| aWETH (aEthWETH) | `0x4d5F47FA6A74757f35C14fD3a6Ef8E3C9BC514E8` |
| awstETH (aEthwstETH) | `0x0B925eD163218f6662a35e0f0371Ac234f9E9371` |
| WETH variable debt token | `0xeA51d7853EEFb32b6ee06b1C12E6dcCA88Be0fFE` |
| Aave oracle | `0x54586bE62E3c3580375aE3723C145253060Ca0C2` |

## 4. Panels

### Panel 1: WETH utilisation against the interest-rate curve

**Question:** where is WETH utilisation now compared with the rate curve's kink, and how often has it gone past it?

**Charts:**
- 1a. Line chart over time: daily WETH utilisation and variable borrow rate on two axes, with a line at the kink (optimal utilisation).
- 1b. Scatter: each day's (utilisation, borrow rate) point, with the curve drawn on top. One curve per rate-setting period, since governance has changed the settings.
- 1c. Counter: current utilisation, current borrow rate, and the gap to the kink in percentage points.
- 1d. Table: every change to WETH's rate settings (date, kink, base rate, slope 1, slope 2).

**Data:**
- Borrow rate and indexes: Pool `ReserveDataUpdated` event (reserve, variableBorrowRate, variableBorrowIndex, liquidityIndex). It fires on every action, so take the last event of each day. Rates are in ray (1e27) and are yearly rates (APR).
- Utilisation = total WETH variable debt / total aWETH supply.
  - Total debt: rebuild the debt token's scaled supply from its `Mint` and `Burn` events (scaled amount = (value − balanceIncrease) / index for a mint; (value + balanceIncrease) / index for a burn), then multiply by that day's borrow index.
  - Total aWETH: same method on the aWETH `Mint` and `Burn` events with the supply index.
  - This matches how the backtest measured utilisation (`weth_debt / aweth_supply` in `backtest/collect_data.py`).
- Rate settings: the Pool's `ReserveInterestRateStrategyChanged` event marks a new strategy contract. Newer strategy contracts (v3.1 onwards) emit `RateDataUpdate` with the kink and slopes per reserve. For the original v3.0 strategy, read the constants from the contract. Draw the curve in SQL from those settings using `sequence(0, 100)`.

**Checks:** daily utilisation should match `weth_utilisation` in `backtest/data/processed/daily.csv` to within 0.1 percentage points. The borrow rate should agree with the rate implied by the backtest's `borrow_index` changes.

**Bonus:** table 1d may answer the backtest's open question 2: why the borrow rate sat at 5.00% at 100% utilisation in April 2026.

### Panel 2: Carry (staking yield minus WETH borrow rate)

**Question:** how much does each extra turn of leverage earn today, and how long has the carry been negative?

**Charts:**
- 2a. Line chart: staking yield, WETH borrow rate and carry, each as a 7-day average (the same window as the backtest's carry rule), with a zero line.
- 2b. Bar chart: average carry by year. It should reproduce the backtest numbers for 2024–2026 (+0.56%, +0.22%, +0.09%).
- 2c. Counters: current 7-day carry, and the number of days in a row it has been negative or positive.
- 2d. Small table: what the carry means for 3x, 5x and 10x, using L × staking yield − (L − 1) × borrow rate. Fees are left out, and a note under the table says so.

**Data:**
- Staking yield: the change in stETH per wstETH over time, annualised, from Lido's `TokenRebased` event. The rate is postTotalEther / postTotalShares, and yield comes from the change in that rate between reports. Read from late December 2023, so the first 7-day average is ready on 1 Jan 2024.
- Borrow rate: from panel 1's query.
- Carry = staking yield − WETH borrow rate, the same definition as `carry()` in `backtest/backtest.py`. The wstETH supply rate on Aave is out of scope (0.00–0.07% a year).
- Compare like with like: convert both sides to the same basis, either both APR or both APY with daily compounding.

**Checks:** yearly carry should match the backtest's figures to within 0.05 percentage points. Daily staking yield should match the change in `staking_rate` in `daily.csv`.

### Panel 3: Concentration among loopers

**Question:** how much of the trade sits with a few addresses, and so how crowded the exit would be if they unwound together?

**Charts:**
- 3a. Lines over time: share of total WETH debt held by the top 10 and top 50 borrowers, and share of total wstETH collateral held by the top 10 and top 50 suppliers.
- 3b. Counter: number of looper addresses, meaning addresses with both wstETH collateral and WETH debt. Show the count in e-mode 1 as well.
- 3c. Table: top 20 loopers by WETH debt. Columns: address (with a label where known), wstETH collateral in ETH, WETH debt, implied leverage, and share of total WETH debt.
- 3d. Counter: Herfindahl index of WETH debt (sum of squared shares), as a single concentration score.

**Data:**
- Balances per address: scaled balances from the `Mint`, `Burn` and `BalanceTransfer` events of awstETH and the WETH debt token, multiplied by the day's index. aTokens can be transferred, so `BalanceTransfer` is needed; debt tokens cannot.
- E-mode: Pool `UserEModeSet` event; keep each address's latest category.
- Implied leverage = collateral / (collateral − debt), both in ETH, with collateral valued at the Aave oracle price. This is not a health factor: health factors are left for panel 5.
- Labels: Dune's `labels.addresses`, plus a short hand-made list for well-known looping products and smart-wallet services. Many of the largest positions will be contracts (vaults, managed strategies) rather than individuals. Say so on the dashboard, because one contract can stand for many users who would all exit at once.

**Cost control:** rebuilding balances for every address every day is the most expensive query on the dashboard. Compute the history at weekly steps and the latest snapshot daily. If that is still slow, save the balance history as a Dune materialized view.

**Checks:** the sum of all rebuilt debt balances should equal panel 1's total WETH debt to within 0.1%. Spot-check the top 3 addresses against `getUserReserveData` at a recent block, using the same RPC setup as the backtest.

### Panel 4: Liquidations

**Question:** does this market actually get liquidated, and did that change when the oracle changed?

**Charts:**
- 4a. Bar chart: daily liquidated collateral in ETH, wstETH collateral / WETH debt only. Mark 31 Jan 2024 (e-mode limits raised to 93% LTV / 95% threshold) and 18–29 Apr 2026 (WETH at 100% utilisation).
- 4b. Same bars for all liquidations with wstETH as collateral and any debt, for context.
- 4c. Counters: total liquidated since 1 Jan 2024, number of liquidations, and the largest single one.
- 4d. Table: the 20 largest wstETH/WETH liquidations (date, borrower, debt repaid, collateral seized, liquidator, transaction link).

**Data:**
- Pool `LiquidationCall` event (collateralAsset, debtAsset, user, debtToCover, liquidatedCollateralAmount, liquidator, receiveAToken). Filter collateralAsset = wstETH and debtAsset = WETH.
- Convert wstETH to ETH at that day's exchange rate from panel 2's staking-rate query.

**Expected result:** almost nothing in the whole period, because Aave has priced wstETH at its exchange rate since 24 Jun 2023. That is the backtest's oracle finding, and an empty chart here is a result, not a bug. Show it with a text note so the reader doesn't think the panel is broken.

**Checks:** count the liquidations from the raw event and from Dune's curated `lending` tables (if available for Aave v3), and compare a few transactions on Etherscan.

## 5. Dashboard layout

1. **Header text:** what the market is, why it matters (looping), a link to the backtest write-up, and "last updated".
2. **Row of counters:** current utilisation, current 7-day carry, top-10 share of WETH debt, liquidations in the last 30 days.
3. Panel 1 (1a, 1b, 1d)
4. Panel 2 (2a, 2b, 2d)
5. Panel 3 (3a, 3c)
6. Panel 4 (4a, 4d)
7. **Footer text:** method notes, known limits, what's coming next (panels 5 and 6), and a link to the SQL on GitHub.

Each chart gets a one-line caption saying what to look for, in plain words.

## 6. Query structure

Build shared base queries first and have the panels read from them (Dune lets one query read another's results), so no logic is written twice.

| Query | Output | Used by |
|---|---|---|
| `q_reserve_daily` | Per reserve per day: borrow rate, indexes | 1, 2, 3 |
| `q_staking_rate_daily` | Per day: stETH per wstETH, staking yield | 2, 4 |
| `q_weth_totals_daily` | Per day: total WETH debt, total aWETH, utilisation | 1, 3 |
| `q_rate_strategy` | WETH rate-setting periods and curve points | 1 |
| `q_positions` | Per address: wstETH collateral, WETH debt, e-mode (weekly history, latest daily) | 3 |
| `q_liquidations` | wstETH liquidations, converted to ETH | 4 |

Keep a copy of every query in the GitHub repo under `dune/queries/`, named as above, with the Dune query ID in a comment at the top.

## 7. Build order and time

| Step | Work | Days |
|---|---|---|
| 1 | Set up the Dune account. Check that the event tables in sections 4.1–4.4 exist under the names expected, and note the real names | 0.5 |
| 2 | `q_reserve_daily`, `q_weth_totals_daily`; check against `daily.csv` | 1.5 |
| 3 | Panel 1, including `q_rate_strategy` and the curve | 1 |
| 4 | `q_staking_rate_daily`; panel 2; check yearly carry against the backtest | 1 |
| 5 | Panel 4 (simple; one event) | 0.5 |
| 6 | `q_positions`; panel 3, labels, RPC spot checks | 2 |
| 7 | Layout, captions, header and footer text, counters | 1 |
| 8 | Export SQL to the repo, write a short README, final checks | 0.5 |
| | **Total** | **about 8 days** |

Panel 4 comes before panel 3 because it's quick and finishes the "easy three" early. Panel 3 is the riskiest step, so leave room for it.

## 8. Risks and limits

- **Table names:** Dune's decoded table names for Aave v3 and Lido could differ from those assumed here. Step 1 checks them before any building starts.
- **Free-tier limits:** heavy queries (panel 3) may use up free credits or time out. Fall back to weekly history and materialized views.
- **Scaled-balance maths:** small errors from rounding or a missed event type will add up over time. Section 4's checks against the backtest's RPC data are there to catch this.
- **Labels:** many large addresses won't be labelled, and hand-made labels need a source for each.
- **Daily steps** miss intraday spikes in utilisation and rates, as in the backtest.

## 9. Deliverables

- A public Dune dashboard with panels 1 to 4
- SQL for every query in `dune/queries/`, plus a README
- A short section in the backtest write-up linking to the dashboard, and the other way round

## 10. Decisions needed before starting

1. Dashboard title. Suggestion: "Aave v3 wstETH/WETH loop risk monitor".
2. Put the SQL in the same GitHub repo as the backtest, or a separate one? Same repo is simpler and shows the link between the two.
3. Build now, or after step 6 of the backtest?
