# Strategy spec: leveraged staking (wstETH/WETH loop) backtest

Version: 0.2, 20 Dec 2026
Status: choices in section 11 confirmed; data facts checked on-chain in step 2.

## 1. Question

How much leverage on a wstETH/WETH loop was worth taking on Aave v3 since 2023, once borrow costs, trading costs and exit risk are counted?

## 2. Scope

| Item | Choice |
|---|---|
| Protocol | Aave v3, Ethereum mainnet, main market |
| Collateral / debt | wstETH / WETH (variable rate), in ETH-correlated E-mode |
| Start | First day with the market live, E-mode available and all data present; 27 Jan 2023: all data present from the first day collected |
| End | 30 Nov 2026, frozen so results are reproducible |
| Time step | Daily, at the last block before 00:00 UTC |
| Unit of account | ETH. ETH/USD moves are out of scope |
| Starting equity | 100 ETH |

Out of scope: June 2022, other protocols and chains, token incentives, tax, and the effect of our own position on Aave's rates.

## 3. Position

Leverage `L` = collateral value / equity, at the Aave oracle price.

| Leverage | LTV | Health factor at 93% threshold | At 95% threshold |
|---|---|---|---|
| 1x (benchmark, no debt) | 0% | n/a | n/a |
| 2x | 50.0% | 1.86 | 1.90 |
| 3x | 66.7% | 1.40 | 1.43 |
| 5x | 80.0% | 1.16 | 1.19 |
| 8x | 87.5% | 1.06 | 1.09 |
| 10x | 90.0% | 1.03 | 1.06 |

E-mode limits were 90% LTV and 93% threshold until 30 Jan 2024, then 93% and 95%; the liquidation bonus was 1% throughout. The backtest uses the limits in force on each day. If a leverage level was not allowed on a given day, that run starts on the first day it was; it is never silently reduced.

**Entry and exit:** one transaction using a flash loan, rather than repeated manual loops.

## 4. Strategies

1. **Hold:** 1x wstETH. The benchmark.
2. **Fixed loop:** 2x, 3x, 5x, 8x and 10x. Return to target when leverage drifts more than 5% from it (for example, outside 4.75x to 5.25x).
3. **Carry rule:** same targets, with an exit switch:
   - carry = 7-day average staking yield minus 7-day average borrow rate, both annualised
   - drop to 1x after 3 consecutive days of negative carry
   - return to target after 3 consecutive days of carry above 0.25%

Signals use data up to day `t`; trades happen at day `t+1` prices, to avoid look-ahead.

## 5. Daily calculations

- `collateral_t` = wstETH units, grown by the Aave wstETH supply index
- `debt_t` = `debt_(t-1) × borrow_index_t / borrow_index_(t-1)`
- `oracle_price_t` = Aave oracle price of wstETH / Aave oracle price of WETH
- `market_price_t` = Curve stETH/ETH price (pool fee removed) × staking exchange rate
- `health_factor_t` = `collateral_t × oracle_price_t × liquidation_threshold_t / debt_t`
- `oracle_equity_t` = `collateral_t × oracle_price_t − debt_t`
- `market_equity_t` = `collateral_t × market_price_t − debt_t`

Oracle equity drives leverage and liquidation. **Market equity drives reported returns and drawdowns.**

Use the oracle prices Aave actually reported, read at historical blocks. The pricing method changed on 24 Jun 2023. Until then it followed the market stETH price (between 0.73% below and 0.25% above the exchange rate). From then on it equals the exchange rate, through two later oracle contract changes.

**Liquidation:** if health factor falls below 1, close the whole position, charge the liquidation bonus in force that day, and end the run. This is stricter than Aave, which can liquidate partially.

## 6. Costs

| Cost | Default | Sensitivity range |
|---|---|---|
| Swap fee and slippage, on amount traded | 0.05% | 0.02% to 0.20% |
| Flash loan fee, on amount borrowed | 0.05% | 0% to 0.05% |
| Gas per entry, exit or rebalance | 1,000,000 gas × that day's median gas price | 0.5x to 2x |

These defaults are assumptions, to be checked against real transactions in step 2. Final results include the cost of a full exit.

## 7. Data

| Series | Source |
|---|---|
| Staking exchange rate | `stEthPerToken()` on the wstETH contract |
| Borrow and supply indices | Aave v3 Pool reserve data |
| Oracle prices | Aave v3 oracle |
| LTV, threshold, bonus, E-mode, caps | Aave v3 Pool settings, read daily |
| Market price | Curve stETH/ETH × exchange rate; cross-check with Uniswap v3 wstETH/WETH when it has liquidity (it had none at sampled blocks in early 2023) |
| Gas price | Median base fee over two 1,024-block windows a day; excludes priority tips |

Checks: no missing days, indices never decrease, every day's contract reads matched between two RPC providers, and 10 random dates of market price compared with DefiLlama. Investigate any decrease in the staking rate (possible slashing) rather than deleting it.

## 8. Outputs

For each strategy and leverage level:

- net APY, and excess APY over holding wstETH
- maximum drawdown (market equity)
- share of days with negative carry
- lowest health factor
- number of rebalances and total costs

**Main chart:** net APY against maximum drawdown, by leverage.

**Start-date check:** repeat with a new entry each month, held for 180 days, and report the median and worst result. This stops one lucky start date from driving the conclusion.

## 9. Stress tests (step 5)

Hypothetical shocks to each leverage level, separate from the historical results:

| Shock | Sizes |
|---|---|
| Market depeg, forced exit at that price | 2%, 5%, 8% |
| Same depeg, also passed into the oracle | 2%, 5%, 8% |
| Borrow rate held high | 5%, 10%, 20% APR for 7 and 30 days |
| Slashing (cut to staking exchange rate) | 0.5%, 1%, 3% |

## 10. Known limitations

- Daily data misses intraday price and health factor lows.
- There was no depeg on the scale of June 2022 in the sample, so historical drawdowns understate the risk.
- A fixed slippage rate is too generous for large exits under stress.
- Exits are assumed to go through DEXs. Waiting in Lido's withdrawal queue may avoid the depeg loss, but borrow costs continue.
- Supply and borrow caps may have blocked entry on some days.

## 11. Confirmed decisions

1. Starting equity of 100 ETH
2. Leverage levels: 1x, 2x, 3x, 5x, 8x, 10x
3. 5% rebalancing band
4. Carry rule: 7-day average, 3-day confirmation, 0.25% re-entry level
5. End date of 30 Nov 2026
