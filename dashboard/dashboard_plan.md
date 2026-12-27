# Plan: Aave v3 wstETH/WETH risk monitor

Version: 0.4, 23 Dec 2026. Changes: Dune dropped (paid); built instead as a Python pipeline reading free public RPCs, published as a static site on GitHub Pages and updated daily by GitHub Actions
Status: panels 1–4 built and checked locally. Not yet published.
Companion to: `backtest/` in this repo. Both cover the same market, so each can link to the other.

## 1. Purpose

A public dashboard showing, updated daily, the risks the backtest found for wstETH/WETH looping on Aave v3: borrow-rate spikes, a shrinking carry, crowding among large loopers, and almost no liquidations while Aave prices wstETH at its exchange rate.

Readers can check the backtest's conclusions against current data, and see when the risks it describes are building up.

## 2. Scope

| Item | Choice |
|---|---|
| Market | Aave v3 Ethereum main market. Collateral: wstETH. Debt: WETH, variable rate, ETH-correlated e-mode (category 1) |
| Panels in this phase | 1 to 4 (section 4) |
| Deferred | Panel 5 (health-factor distribution of the largest positions) and panel 6 (Spark and Morpho Blue side by side) |
| History shown | From 1 Jan 2024 to the latest day. Data before 2024 is left out because it is messy (Lido's old oracle before May 2023, Aave's market-price oracle before 24 Jun 2023) |
| History loaded | Daily snapshots from 24 Dec 2023, so 7-day windows are complete on 1 Jan 2024. Panel 3 replays balance events from the market's launch (27 Jan 2023), because balances on 1 Jan 2024 depend on every earlier event. Only the charts start in 2024 |
| Out of scope | The wstETH supply rate on Aave, because the backtest's carry leaves it out |
| Time step | Daily (UTC), at the last block before 00:00 UTC, as in the backtest. The site shows data up to the last complete day |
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

**Data:** one Multicall3 read per day at the end-of-day block, from two RPC providers:
- `getReserveData(WETH)`: current variable borrow rate (yearly, ray), borrow index, and the address of the rate-strategy contract.
- `totalSupply()` of aWETH and of the WETH variable debt token. Utilisation = debt / aWETH, as in the backtest.
- Rate settings from the strategy contract: `getInterestRateDataBps(WETH)` on newer (v2) contracts, or the fixed getters (`OPTIMAL_USAGE_RATIO()` and others) on older (v1) ones. Same method as `reference/scan_rate_settings.py`.
- Curve for 1b: below the kink, rate = base + slope1 × u / kink; above it, base + slope1 + slope2 × (u − kink) / (100 − kink).

**Checks:** daily utilisation should match `weth_utilisation` in `backtest/data/processed/daily.csv` to within 0.1 percentage points. The borrow rate should agree with the rate implied by the backtest's `borrow_index` changes.

**Answered while preparing:** table 1d shows why the borrow rate sat at 5.00% at 100% utilisation in April 2026 (section 11).

### Panel 2: Carry (staking yield minus WETH borrow rate)

**Question:** how much does each extra turn of leverage earn today, and how long has the carry been negative?

**Charts:**
- 2a. Line chart: staking yield, WETH borrow rate and carry, each as a 7-day average (the same window as the backtest's carry rule), with a zero line.
- 2b. Bar chart: average carry by year. It should reproduce the backtest numbers for 2024–2026 (+0.56%, +0.22%, +0.09%).
- 2c. Counters: current 7-day carry, and the number of days in a row it has been negative or positive.
- 2d. Small table: what the carry means for 3x, 5x and 10x, using L × staking yield − (L − 1) × borrow rate. Fees are left out, and a note under the table says so.

**Data:**
- Staking rate: `stEthPerToken()` on the wstETH contract, in the same daily read. (Lido's `TokenRebased` event gives the same number, checked on-chain.)
- Borrow cost: WETH borrow index from panel 1's read.
- 7-day carry = (ln(rate_t / rate_t−7) − ln(index_t / index_t−7)) × 365 / 7, the same formula as `carry()` in `backtest/backtest.py`. The wstETH supply rate on Aave is out of scope.
- Yearly carry (2b): first day to last day of each year, as in the backtest.

**Checks:** yearly carry should match the backtest's figures to within 0.05 percentage points. Daily staking yield should match the change in `staking_rate` in `daily.csv`.

### Panel 3: Concentration among loopers

**Question:** how much of the trade sits with a few addresses, and so how crowded the exit would be if they unwound together?

**Definition of loop debt (changed after finding 6):** for every address with both wstETH collateral and WETH debt, loop debt = min(WETH debt, wstETH value at the exchange rate). Pure loops (wstETH worth more than the debt) count in full; accounts that also back their WETH debt with other collateral, such as weETH, count only for the part their wstETH covers. This is a lower bound when one account mixes collateral; a proportional split would need every account's other collateral and is left out. The first version counted only pure loops, which missed 110 mixed accounts with 588,612 ETH of WETH debt on 26 Dec 2026 and made collateral rotations look like unwinds.

**Charts:**
- 3a. Lines over time: share of loop debt held by the top 10 and top 50 loopers; loop debt as a share of all WETH borrowed.
- 3b. Counters: number of loopers (and how many back their debt with wstETH alone), top-10 share, loops' share of WETH borrowing, and the effective number of loopers (1 ÷ Herfindahl index of loop debt).
- 3c. Table: top 20 by loop debt. Columns: address, contract or wallet, wstETH collateral in ETH, WETH debt, debt backed by wstETH, leverage, share of loop debt, e-mode category. Leverage = collateral ÷ (collateral − debt) for pure loops; "mixed" for the rest, because their leverage depends on other collateral. Collateral is valued at the exchange rate, not the Aave oracle (which is capped and can sit below it), so a few pure loops show 16–18x.
- Labels: no hand-made list, because it would go stale on a daily page. The largest looper is identified once, in a dated sentence (finding 7).

**Data:** scaled balances per address from replaying the `Mint`, `Burn` and `BalanceTransfer` events of awstETH and the WETH debt token from the market's launch, plus the Pool's `UserEModeSet`, all from MEV Blocker's `eth_getLogs` (10,000 blocks per request). The full replay is 394,086 events to 26 Dec 2026. The replay state (each address's scaled balances) is committed as `data/raw/positions_state.json`, so daily runs only fetch new events; the raw events stay in a local cache (`data/cache/`, not committed). `collect.py --rebuild-positions` recomputes the daily figures from that cache after a change of definition.

**Checks:** every run compares the replayed state with the contracts before saving it: `scaledTotalSupply()` of both tokens, and `scaledBalanceOf()` of the 50 largest holders of each. The rebuilt total WETH debt matches panel 1's total on all 1,091 days (worst gap about 4e-16, against a 0.1% limit). A rebuild must end at exactly the saved, checked state or it writes nothing.

**Result (26 Dec 2026):** 604 loopers (494 pure) hold 370,108 ETH of wstETH-backed WETH debt, 19.7% of all WETH borrowed on Aave (86% on 1 Jan 2024, as other WETH borrowing grew). The top 10 hold 90.0% and the effective number of loopers is about 4. Two subvaults of Mellow's strETH vault hold about 55% of all loop debt.

### Panel 4: Liquidations

**Question:** does this market actually get liquidated, and did that change when the oracle changed?

**Charts:**
- 4a/4b. Stacked bar chart by month: wstETH seized in ETH, split into loops (WETH debt) and other debt (mostly stablecoins). Monthly rather than daily, because daily bars over three years are too thin to read.
- 4c. Counters: total liquidated since 1 Jan 2024, number of liquidations, and the largest single one.
- 4d. Table: the 20 largest wstETH/WETH liquidations (date with transaction link, debt repaid, collateral seized, borrower), and behind a toggle the 20 largest with any debt.

**Data:**
- Pool `LiquidationCall` event (collateralAsset, debtAsset, user, debtToCover, liquidatedCollateralAmount, liquidator, receiveAToken), from `eth_getLogs` on MEV Blocker, filtered by collateralAsset = wstETH. Keep debtAsset to split WETH debt from other debt.
- Convert wstETH to ETH at that day's staking rate from panel 2's read.

**Result (23 Dec 2026):** not the near-empty chart expected. 2,122 wstETH liquidations since 1 Jan 2024, 50 of them loops (WETH debt), seizing 11,003 ETH of wstETH; most of that in one event on 10 Mar 2026 (finding 5). Other debt (mostly stablecoins): 2,072 liquidations, 170,859 ETH.

**Checks (in `build.py`):** both providers must return identical events for every day; each day's range must start one block after the previous day's end and end at that day's end-of-day block, so no block is missed or counted twice; every day since 1 Jan 2024 must be present. Check a few transactions on Etherscan by hand.

## 5. Dashboard layout

1. **Header text:** what the market is, why it matters (looping), a link to the backtest write-up, and "data to <last complete day>".
2. **Row of counters:** current utilisation, current 7-day carry, top-10 share of WETH debt, liquidations in the last 30 days.
3. Panel 1 (1a, 1b, 1d)
4. Panel 2 (2a, 2b, 2d)
5. Panel 3 (3a, 3c)
6. Panel 4 (4a, 4d)
7. **Footer text:** method notes, known limits, what's coming next (panels 5 and 6), and a link to the code on GitHub.

Each chart gets a one-line caption saying what to look for, in plain words. Charts are interactive (hover for values, zoom by dragging) and work on a phone.

## 6. Pipeline

```
collect.py  ->  data/raw/*.jsonl  ->  build.py  ->  data/processed/*.csv  ->  site/data.json + site/index.html
                (append-only,          (data checks;      (one CSV per panel,      (static page, no server)
                 resumable)             stops on errors)   readable on GitHub)
```

| Part | What it does |
|---|---|
| `collect.py` | Finds each day's end-of-day block and makes the daily reads, from two providers (dRPC and Blast, as in the backtest). Reuses the backtest's RPC client, block search and resumable writer from `backtest/collect_data.py`. Later: event downloads for panels 3 and 4 |
| `build.py` | Turns raw reads into one CSV per panel and `site/data.json`. Hard checks: no missing days, indexes never fall, both providers agree. Exits with an error if a check fails, so a bad day is never published |
| `validate.py` | Compares the dashboard's numbers with the backtest's `daily.csv` and the rate-settings reference, on the days they share |
| `site/index.html` | The page. Loads `data.json` and draws the charts with a charting library from a CDN |
| `.github/workflows/dashboard.yml` | Daily at 01:30 UTC: run `collect.py`, `build.py` and `validate.py`; commit the new raw data back to the repo; publish `site/` to GitHub Pages |

**Why commit the data:** each run only fetches days it doesn't have, and anyone can rebuild the page from the repo without RPC access.

## 7. Build order

| Step | Work | Status |
|---|---|---|
| 1 | Daily reads for panels 1 and 2; `build.py` with checks; `validate.py` against the backtest | Done |
| 2 | Page with panels 1 and 2 and the header counters; check it locally | Done |
| 3 | GitHub Actions workflow (tested when the repo is pushed) | Written |
| 4 | Panel 4: liquidation events | Done |
| 5 | Panel 3: positions and concentration | Done |
| 6 | Captions, footer, phone layout, final checks | Done, except a dry run of a one-day update (rerun after 00:30 UTC) |

Panel 4 comes before panel 3 because it's quick. Panel 3 is the riskiest step.

## 8. Risks and limits

- **Free RPCs can change their limits or disappear.** Two providers are used for every read, and the collector retries and resumes. If one goes, swap in another; the backtest's notes list which free endpoints worked.
- **GitHub Pages only goes live when the repo is pushed,** which is planned for when the project is complete. Until then the page is checked locally.
- **Scheduled workflows on GitHub pause after 60 days without commits to the repo.** The daily data commit keeps it active.
- **Scaled-balance maths (panel 3):** small errors from rounding or a missed event type would add up. Spot checks against `scaledBalanceOf` catch this.
- **Labels:** many large addresses won't be labelled, and hand-made labels need a source for each.
- **Daily steps** miss intraday spikes in utilisation and rates, as in the backtest.

## 9. Deliverables

- A public page on GitHub Pages with panels 1 to 4, updated daily
- The pipeline code in `dashboard/`, with a README
- A short section in the backtest write-up linking to the dashboard, and the other way round

## 10. Decisions

Decided: the code lives in this repo, next to the backtest; the dashboard is built before backtest step 6; no Dune (paid), so a Python pipeline and GitHub Pages instead.

Still open: dashboard title. Suggestion: "Aave v3 wstETH/WETH loop risk monitor".

## 11. Findings so far

Checked on-chain on 23 Dec 2026.

1. **The scaled-balance method is exact.** Over 1,000-block windows in Jan 2024 and Dec 2026, summing Mint and Burn events matched the change in `scaledTotalSupply()` of aWETH and the WETH debt token to every digit shown.
2. **WETH's rate settings changed 30 times between 1 Jan 2024 and 30 Nov 2026, and once more by 22 Dec 2026** (daily RPC reads in `reference/weth_rate_settings_daily.csv`). The kink moved from 80% to 90% on 31 Jan 2024 and between 92% and 95% from Jul 2025. Slope 2, the steep part above the kink, was 80% until 16 Jul 2025, then cut to 60%, 40% and 20% within a week, to 8% on 2 Oct 2025, and has moved between 3% and 10% in 2026 (10% by 23 Dec 2026).
3. **This answers the backtest's open question 2.** On 20 Apr 2026, during the April event, the settings became a 94% kink, 0% base, 2% slope 1 and 3% slope 2, so the rate at 100% utilisation was 0 + 2 + 3 = 5.00%. They went back to 92% / 2.35% / 6% on 18 May 2026. The change was in block 24918924.
4. **The backtest's yearly carry is first day to last day of each year,** using the log change in staking rate and borrow index. The dashboard uses the same method.
5. **On 10 Mar 2026 an oracle-cap setting liquidated loops worth about 10,580 ETH of wstETH.** Aave's wstETH price adapter (`0xe1d97bf61901b075e9626c8a2340a7de385861ef`) reports min(exchange rate, snapshot rate grown at a maximum speed since the snapshot). At block 24626860 (11:46:11 UTC) its settings changed to a snapshot rate of 1.19193 dated 3 Mar 2026, about 3% below the real rate of 1.22885. The cap then valued wstETH at 1.193947 ETH per wstETH, 2.84% below the exchange rate, with `isCapped()` true. The oracle contract address did not change. About 20 loop positions were liquidated in blocks 24626860–24626867; the largest had a health factor of 1.0235 (about 14x leverage) just before. A new snapshot rate of 1.22828 took effect at block 24628089 (15:53:59 UTC), 4.1 hours later. End-of-day data shows nothing, because the price was back at the exchange rate by midnight. This is a real case of the backtest's "depeg passed into the oracle" stress scenario, caused by a configuration change rather than a market move.
6. **Collateral rotations looked like unwinds under a pure-loop definition.** On 21 Jul 2025 account `0x9600a48ed0f931d0c422d574e3275a90d8b22745` (a minimal proxy with about $1.4B of collateral) withdrew about 230,000 ETH of wstETH and added weETH, keeping its roughly 340,000 ETH of WETH debt. Counting only accounts whose wstETH exceeds their debt, loop debt fell by 343,000 ETH that day. Panel 3 now counts the wstETH-backed part of every account's debt instead (see panel 3). On 26 Dec 2026 the account holds 70,594 ETH of wstETH against 344,459 ETH of WETH debt, at a health factor of 1.02.
7. **The largest looper is a Mellow strETH subvault.** `0x893aa69fbaa1ee81b536f0fbe3a3453e86290080` is a proxy whose `vault()` is `0x277c6a642564a91ff78b008022d65683cee5ccc5`, whose share token reads "Mellow stRATEGY" (strETH) and whose `hasSubvault()` confirms the link; it is one of eight subvaults. The third largest looper, `0xcdfa7efe670869c6b6be4375654e0b206ef49c89`, is another. Together they hold about 55% of loop debt on 26 Dec 2026, so one vault's strategy decides most of this market's unwinds.
