# Design: Aave v3 wstETH/WETH loop risk monitor

A daily dashboard for wstETH/WETH looping on Aave v3 Ethereum, the market studied in `../backtest/`. This document describes what each panel shows, where the data comes from, how it is checked, and what was found while building it. How to run it is in `README.md`.

## 1. Purpose

Show, updated daily, the risks the backtest found for this trade: borrow-rate spikes, a shrinking carry, crowding among large loopers, and liquidations. Readers can check the backtest's conclusions against current data and see when those risks build up.

## 2. Scope

| Item | Choice |
|---|---|
| Market | Aave v3 Ethereum main market. Collateral: wstETH. Debt: WETH, variable rate |
| History shown | From 1 Jan 2024. Earlier data is left out because Aave priced wstETH at its market price before 24 Jun 2023, which makes it hard to compare |
| History loaded | Daily reads from 24 Dec 2023, so 7-day windows are complete on 1 Jan 2024. Panel 3 replays balance events from the market's launch (27 Jan 2023), because balances on any day depend on every earlier event |
| Time step | Daily, at the last block before 00:00 UTC, as in the backtest. The page shows data up to the last complete day |
| Unit | ETH. wstETH is converted at the staking exchange rate (stETH per wstETH) |
| Left out | The wstETH supply rate on Aave (under 0.1% a year), because the backtest's carry leaves it out. Health factors and other protocols (Spark, Morpho) are not covered yet |

## 3. Key addresses

| Contract | Address |
|---|---|
| Aave v3 Pool | `0x87870Bca3F3fD6335C3F4ce8392D69350B4fA4E2` |
| wstETH | `0x7f39C581F595B53c5cb19bD0b3f8dA6c935E2Ca0` |
| WETH | `0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2` |
| aWETH (aEthWETH) | `0x4d5F47FA6A74757f35C14fD3a6Ef8E3C9BC514E8` |
| awstETH (aEthwstETH) | `0x0B925eD163218f6662a35e0f0371Ac234f9E9371` |
| WETH variable debt token | `0xeA51d7853EEFb32b6ee06b1C12E6dcCA88Be0fFE` |
| Aave oracle | `0x54586bE62E3c3580375aE3723C145253060Ca0C2` |
| Multicall3 | `0xcA11bde05977b3631167028862bE2a173976CA11` |

## 4. Panels

### Panel 1: WETH utilisation against the rate curve

**Question:** how close is WETH borrowing to the curve's kink, where the borrow rate starts rising fast?

**Shows:** daily utilisation with the kink as a dashed step line; the daily borrow rate as a separate chart (no second axis); each day's (utilisation, rate) point against the curves the settings drew on four dates; every change to WETH's rate settings.

**Data:** one Multicall3 read per day from two providers (dRPC and Blast): `getReserveData(WETH)` for the borrow rate, borrow index and rate-strategy address; `totalSupply()` of aWETH and the WETH debt token (utilisation = debt ÷ aWETH, as in the backtest); and the rate settings from the strategy contract (`getInterestRateDataBps` on v2 strategies, the fixed getters on v1). Curve: below the kink, base + slope 1 × u ÷ kink; above it, base + slope 1 + slope 2 × (u − kink) ÷ (100 − kink).

**Utilisation can read slightly above 100%** (at most 100.02%, on 23–25 Apr 2026), because the treasury's accrued interest is not yet minted as aWETH. Counting it gives exactly 100%. The dashboard keeps the backtest's definition and allows up to 100.1%.

### Panel 2: Carry

**Question:** how much does each extra turn of leverage earn?

**Shows:** 7-day staking yield and borrow cost; carry (their difference) with a zero line; carry by year, first day to last day; and what today's carry means at 1x to 10x, from L × staking yield − (L − 1) × borrow cost, before costs.

**Data:** `stEthPerToken()` on wstETH and the WETH borrow index, from the same daily read. 7-day carry = (ln(rate_t ÷ rate_t−7) − ln(index_t ÷ index_t−7)) × 365 ÷ 7, the formula of `carry()` in `backtest/backtest.py`. Using the index rather than the quoted rate captures every rate spike.

### Panel 3: Concentration among loopers

**Question:** how much of the trade sits with a few addresses, and so how crowded the exit would be if they unwound together?

**Loop debt:** for every address with both wstETH collateral and WETH debt, loop debt = min(WETH debt, wstETH value at the exchange rate). Pure loops (wstETH worth more than the debt) count in full; accounts that also back their WETH debt with other collateral, such as weETH, count only for the part their wstETH covers. This is a lower bound when one account mixes collateral; a proportional split would need every account's other collateral. A first version counted only pure loops, which missed 110 mixed accounts with 588,612 ETH of WETH debt on 26 Dec 2026 and made a collateral rotation look like an unwind (finding 6).

**Shows:** number of loopers (and how many use wstETH alone); top-10 and top-50 shares of loop debt over time; loop debt as a share of all WETH borrowed; the effective number of loopers (1 ÷ Herfindahl index of loop debt); and the 20 largest by loop debt, with contract or wallet, e-mode category and leverage. Leverage = collateral ÷ (collateral − debt) for pure loops, "mixed" for the rest. Collateral is valued at the exchange rate, not the Aave oracle (which is capped and can sit below it), so a few pure loops show 16–18x. There is no hand-made list of address owners, because it would go stale on a daily page; the largest looper is identified once, in a dated sentence (finding 7).

**Data:** Aave balances are stored "scaled": the stored number times the reserve's index gives the current amount. Each event carries the index, so replaying every event rebuilds every address's scaled balance exactly:
- `Mint(caller, onBehalfOf, value, balanceIncrease, index)`: + (value − balanceIncrease) ÷ index
- `Burn(from, target, value, balanceIncrease, index)`: − (value + balanceIncrease) ÷ index
- `BalanceTransfer(from, to, value, index)`: value is already scaled (aTokens only; debt tokens can't be transferred)
- E-mode from the Pool's `UserEModeSet(user, categoryId)`

Events come from `eth_getLogs` on MEV Blocker's public RPC (10,000 blocks per request), with Tenderly's (1,500 blocks) as a fallback. The full replay is about 394,000 events. The replay state is committed as `data/raw/positions_state.json`, one address per line, so a daily run fetches only that day's events (about 170) and the daily diff is small. The raw events stay in a local cache that isn't committed; `collect.py --rebuild-positions` recomputes the daily figures from it after a change of definition.

### Panel 4: Liquidations

**Question:** does this trade actually get liquidated?

**Shows:** wstETH seized by month, split into loops (WETH debt) and other debt (mostly stablecoins); totals since 2024 and for the last 30 days; the largest loop liquidations with transaction links, and behind a toggle the largest with any debt.

**Data:** the Pool's `LiquidationCall` events with wstETH as collateral, from MEV Blocker and Tenderly, which must agree. wstETH is converted to ETH at that day's staking rate.

## 5. Pipeline and checks

```
collect.py  ->  data/raw/  ->  build.py  ->  data/processed/*.csv  ->  site/data.json + site/index.html
                (append-only,   (checks; stops   (one CSV per panel)       (static page, no server)
                 resumable)      on any error)
```

GitHub Actions runs the tests, `collect.py`, `build.py` and `validate.py` daily at 01:30 UTC, commits the new data and publishes `site/` to GitHub Pages. If any check fails, nothing is published.

| Check | Where | Rule |
|---|---|---|
| Two providers agree | `build.py` | Daily reads from dRPC and Blast, and liquidation events from MEV Blocker and Tenderly, must be identical |
| Complete history | `build.py` | No missing days; each day's log range starts one block after the previous day's end |
| Sanity | `build.py` | Borrow index never falls; utilisation within 0–100.1%; shares within 0–1; top-10 share never above top-50 |
| Replay matches the contracts | `positions.py` | Before saving, `scaledTotalSupply()` of both tokens and `scaledBalanceOf()` of the 50 largest holders of each must match the replay. The rebuilt total WETH debt matched panel 1's total on all 1,091 days (worst gap about 4e-16) |
| Matches the backtest | `validate.py` | On shared days: utilisation within 0.001 percentage points, borrow index and staking rate within 1e-9, rate settings exactly equal to a separate daily scan (`reference/`), yearly carry within 0.001 points |
| Logic | `tests/` | Tests on synthetic data for the transforms, carry, checks and balance replay |

## 6. Limits

- **Free RPCs can change their limits or disappear.** Every read has a second provider; the collector retries and resumes. If one goes, swap in another.
- **Daily steps miss intraday events,** such as the 10 Mar 2026 oracle cap (finding 5), which was over by midnight.
- **Concentration counts addresses, not people.** One vault contract can stand for many depositors, and one person can use many addresses.
- **GitHub pauses scheduled workflows after 60 days without repository activity;** the daily data commit keeps it active.

## 7. Findings

Checked on-chain between 23 and 28 Dec 2026.

1. **The scaled-balance method is exact.** Over 1,000-block windows in Jan 2024 and Dec 2026, summing Mint and Burn events matched the change in `scaledTotalSupply()` of aWETH and the WETH debt token to every digit shown.
2. **WETH's rate settings changed 30 times between 1 Jan 2024 and 30 Nov 2026, and once more by 22 Dec 2026** (daily RPC reads in `reference/weth_rate_settings_daily.csv`). The kink moved from 80% to 90% on 31 Jan 2024 and between 92% and 95% from Jul 2025. Slope 2, the steep part above the kink, was 80% until 16 Jul 2025, then cut to 60%, 40% and 20% within a week, to 8% on 2 Oct 2025, and has moved between 3% and 10% in 2026 (10% by 23 Dec 2026).
3. **This answers the backtest's open question 2.** On 20 Apr 2026, during the April event, the settings became a 94% kink, 0% base, 2% slope 1 and 3% slope 2, so the rate at 100% utilisation was 0 + 2 + 3 = 5.00%. They went back to 92% / 2.35% / 6% on 18 May 2026. The change was in block 24918924.
4. **The backtest's yearly carry is first day to last day of each year,** using the log change in staking rate and borrow index. The dashboard uses the same method.
5. **On 10 Mar 2026 an oracle-cap setting liquidated loops worth about 10,580 ETH of wstETH.** Aave's wstETH price adapter (`0xe1d97bf61901b075e9626c8a2340a7de385861ef`) reports min(exchange rate, snapshot rate grown at a maximum speed since the snapshot). At block 24626860 (11:46:11 UTC) its settings changed to a snapshot rate of 1.19193 dated 3 Mar 2026, about 3% below the real rate of 1.22885. The cap then valued wstETH at 1.193947 ETH per wstETH, 2.84% below the exchange rate, with `isCapped()` true. The oracle contract address did not change. About 20 loop positions were liquidated in blocks 24626860–24626867; the largest had a health factor of 1.0235 (about 14x leverage) just before. A new snapshot rate of 1.22828 took effect at block 24628089 (15:53:59 UTC), 4.1 hours later. End-of-day data shows nothing, because the price was back at the exchange rate by midnight. This is a real case of the backtest's "depeg passed into the oracle" stress scenario, caused by a configuration change rather than a market move. The incident is publicly documented; this is an independent reconstruction from chain data. [Chaos Labs' post-mortem](https://governance.aave.com/t/post-mortem-exchange-rate-misallignment-on-wsteth-core-and-prime-instances/24269) explains the cause: the snapshot rate could rise only 3% every three days, so it stopped at about 1.1919 instead of 1.2282, while the snapshot date was still set to seven days earlier. It reports about 10,938 wstETH across 34 accounts on the Core and Prime markets together. This dashboard reads Core only and finds 8,610 wstETH across 22 accounts, 20 of them loops. The gap is probably Prime, which has not been checked here.
6. **Collateral rotations looked like unwinds under a pure-loop definition.** On 21 Jul 2025 account `0x9600a48ed0f931d0c422d574e3275a90d8b22745` (a minimal proxy with about $1.4B of collateral) withdrew about 230,000 ETH of wstETH and added weETH, keeping its roughly 340,000 ETH of WETH debt. Counting only accounts whose wstETH exceeds their debt, loop debt fell by 343,000 ETH that day. Panel 3 now counts the wstETH-backed part of every account's debt instead (see panel 3). On 26 Dec 2026 the account holds 70,594 ETH of wstETH against 344,459 ETH of WETH debt, at a health factor of 1.02.
7. **The largest looper is a Mellow strETH subvault.** `0x893aa69fbaa1ee81b536f0fbe3a3453e86290080` is a proxy whose `vault()` is `0x277c6a642564a91ff78b008022d65683cee5ccc5`, whose share token reads "Mellow stRATEGY" (strETH) and whose `hasSubvault()` confirms the link; it is one of eight subvaults. The third largest looper, `0xcdfa7efe670869c6b6be4375654e0b206ef49c89`, is another. Together they hold about 55% of loop debt on 26 Dec 2026, so one vault's strategy decides most of this market's unwinds.
