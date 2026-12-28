# Learnings: wstETH/WETH leveraged staking backtest

Written: 22 Dec 2026. Covers steps 1 to 5 of 6.
Purpose: test how much leverage on a wstETH/WETH loop was worth taking on Aave v3, once borrow costs, trading costs and exit risk are counted.

## 1. The answer in one paragraph

Looping wstETH against WETH on Aave v3 paid well in 2023 and 2024, but the gap between staking yield and borrow cost shrank every year, and by 2026 it was too thin to cover entry and exit costs, so leverage underperformed holding. Over the full sample, fixed leverage beat holding at every level, yet a six-month position beat holding only about half the time. While Aave prices wstETH at its exchange rate, the main risk is **exit risk** (selling into a depeg or being unable to unwind), not liquidation. Liquidation risk returns only if the oracle follows the market price, as it did before June 2023. Moderate leverage is defensible; 8x to 10x is not.

## 2. Findings

### Returns (step 4)

| | Hold (1x) | Fixed 5x | Fixed 10x | Carry rule 5x |
|---|---|---|---|---|
| Full sample, net APY | 3.26% | 5.02% | 7.22% | 2.64% |
| Full sample, max drawdown | 0.58% | 3.06% | 6.20% | 3.67% |
| 2023 | 4.45% | 7.72% | 11.77% | 7.72% |
| 2024 | 3.12% | 4.69% | 6.65% | 2.69% |
| 2025 | 2.83% | 3.31% | 3.91% | 0.29% |
| 2026 (to 30 Nov) | 2.29% | 1.63% | 0.80% | -1.89% |
| 180-day entries, median APY | 2.84% | 2.63% | 2.39% | -0.39% |
| 180-day entries, worst APY | 2.14% | -0.14% | -2.92% | -6.07% |
| 180-day entries, beat holding | – | 49% | 49% | 32% |

Net APY includes entry and exit costs.

1. **The carry has been shrinking.** Staking yield minus WETH borrow cost: +0.82% (2023), +0.56% (2024), +0.22% (2025), +0.09% (2026). Each turn of leverage adds roughly this gap, before costs. The 2026 carry was still positive: with costs set to zero, 10x earns 2.92% against 2.41% for holding, and 5x earns 2.63%. Entry and exit costs turn that into 0.80% against 2.29%.
2. **The full-sample result is flattering.** It is driven mostly by 2023. Always show results by year and across start dates next to it.
3. **Leverage changes how much you win or lose, not whether you win.** Every fixed level beat holding in the same 20 of 41 six-month windows, because gains and costs both scale with leverage minus one.
4. **Entry and exit costs matter for short holds.** At 10x they are about 1.3% of equity, which is large against a carry under 0.5% a year.
5. **The carry rule did worse than holding at every leverage.** The 7-day signal flips often, and each round trip at high leverage is expensive. Its settings were fixed in advance and not tuned, to avoid overfitting.
6. **Costs are a second-order issue over the full sample, but they decided 2026** (finding 1). A 0.20% swap cost instead of 0.05% takes 10x from 7.22% to 6.33%. Gas barely matters at 100 ETH.

### Risk (step 5)

Shocks were injected into real data from 1 Jun 2026; positions opened 1 May 2026. Loss is equity at 31 Aug versus no shock.

| Scenario | 5x | 8x | 10x |
|---|---|---|---|
| 8% depeg, market price only (worst day) | -40% | -64% | -80% |
| 8% depeg, market price only (after recovery) | 0% | 0% | 0% |
| 8% depeg, oracle too, in 1 day | -14% | -71%, liquidated | -89%, liquidated |
| 8% depeg, oracle too, over 5 days | -8% | -21% | -31% |
| Borrow rate at 20% for 30 days | -6% | -10% | -13% |
| 3% slashing | -15% | -24% | -30% |

7. **A market-only depeg cannot liquidate you** under the exchange-rate oracle, but a forced exit at the bottom costs about leverage × depeg.
8. **An oracle-visible depeg liquidates high leverage.** At 10x the health factor is about 1.056, so a one-day fall of just over 5% is enough.
9. **Speed matters as much as size.** Spread over five days, an 8% oracle drop liquidates nothing, because the rebalancing rule cuts leverage on the way down. The cost is selling low and buying back after recovery.
10. **Borrow spikes hurt slowly.** The carry rule's one success: it limits a 30-day 20% spike at 10x to -2.3%, against -12.9% for the fixed loop.
11. **Slashing costs about leverage × the cut** and liquidated nothing up to 3%.

### Protocol facts found in the data

12. **Aave's wstETH oracle changed on 24 Jun 2023.** Before: market stETH price (0.73% below to 0.25% above the exchange rate). After: exchange rate, through two later oracle contract changes (18 Mar 2024, 28 Jun 2025).
13. **E-mode limits rose on 31 Jan 2024**, from 90% LTV and 93% threshold to 93% and 95%. The liquidation bonus stayed at 1%. 10x needed exactly 90% LTV before then, with no room to spare.
14. **The April 2026 event.** It followed the Kelp DAO rsETH bridge exploit of 18 Apr (open question 1). WETH utilisation hit 100% on 18 Apr and stayed there until 29 Apr. WETH borrowing was frozen 19–20 Apr. stETH fell to 0.9938 ETH on 20 Apr. The daily borrow rate peaked at 8.35%, then sat at 5.00% at 100% utilisation. The 10x position lost about 6% of market value and recovered; its health factor did not move.
15. **Caps sometimes blocked entry.** The WETH borrow cap and wstETH supply cap were reached at times, and both reserves were frozen on 29 Oct 2026. Neither reserve was paused at any daily snapshot, so repaying and withdrawing stayed possible.

## 3. Method learnings

16. **Read the oracle, don't assume it.** I first claimed Aave priced wstETH at its exchange rate throughout. Reading `getAssetPrice` at historical blocks showed it did not. This single fact decides whether a depeg can liquidate a looper.
17. **Use cumulative indices, not quoted APYs.** Borrow and supply indices capture every rate spike exactly; averaged APYs smooth them away.
18. **Track two equities.** Oracle equity drives leverage and liquidation; market equity is what you could actually exit with. They diverge exactly when it matters.
19. **Trade the day after the signal.** Signals use data up to day t and trades use day t+1 prices. A test checks that changing future data never changes past results.
20. **Fix strategy settings before seeing results.** The carry rule was specified in advance and reported as it came out.
21. **Test the maths on synthetic data.** Tests check that 1x equals holding wstETH, trades hit their target leverage, returns match L×s − (L−1)×b, and liquidation triggers at the right day. Tests caught a real bug in the block search; two other failures were mistakes in the tests themselves.
22. **Stress by injecting shocks into real data** rather than with separate formulas, so the same liquidation, rebalancing and cap rules respond.

## 4. Data and tooling learnings

23. **Free archive data is enough.** dRPC (main) and Blast (cross-check) served 2023 history with no API key. PublicNode needs a token for history; LlamaRPC, 1RPC, Flashbots and Merkle failed or rate-limited.
24. **Batch reads with Multicall3.** All 19 contract reads for a day come from one `eth_call`, so a day costs one request per provider.
25. **Cross-check two providers on every day.** They matched exactly on all 1,404 days. Prices were within 0.43% of DefiLlama on 10 random dates.
26. **Prefer Curve over Uniswap for early history.** The Uniswap wstETH/WETH pool had no active liquidity on some early 2023 days, so its price was stale. Where both exist they differ by at most 0.21%.
27. **Gas history is the slow part.** Contract reads took minutes; the `eth_feeHistory` gas pass took about 2.7 hours, so the whole download took about 3 hours against my estimate of 15 minutes. Gas also barely affects results at this size, so a cruder gas source would do.
28. **Make collection resumable.** Each finished day is appended to a file and skipped on rerun, so interruptions cost nothing.

## 5. Limitations

- Daily data misses intraday lows of price, borrow rate and health factor.
- No depeg on the scale of June 2022 is in the sample; the stress tests stand in for it.
- A fixed swap cost is too generous for large exits under stress.
- The backtest assumes a flash loan is always available. During the April 2026 event, Aave's WETH pool was 100% utilised, so a real exit would have needed another flash loan source.
- Liquidation is modelled as full closure, harsher than Aave's partial liquidations.
- Exits go through DEXs; waiting in Lido's withdrawal queue could avoid the depeg loss while borrow costs continue.
- Token incentives and tax are excluded.

## 6. Open questions

1. ~~What caused the April 2026 event?~~ **Answered:** the Kelp DAO exploit. On 18 Apr 2026 at 17:35 UTC a forged LayerZero message released 116,500 rsETH from Kelp's bridge. The attacker supplied part of it to Aave and borrowed WETH, including about 52,854 WETH on Ethereum Core. Withdrawals then exhausted WETH liquidity. Sources: [Aave incident report](https://governance.aave.com/t/rseth-incident-report-april-20-2026/24580), [Glassnode](https://insights.glassnode.com/anatomy-of-a-liquidity-freeze/). For a looper this means exit liquidity can vanish because of a collateral they don't hold.
2. ~~Why did the WETH borrow rate sit at 5.00% at 100% utilisation?~~ **Answered** by the dashboard's daily reads of the rate settings (`../dashboard/DESIGN.md`, finding 3): on 20 Apr 2026 (block 24918924) Aave's Risk Steward set WETH's curve to a 94% kink, 0% base, 2% slope 1 and 3% slope 2, so the rate at 100% utilisation was 5.00%. The settings went back to 92% / 2.35% / 6% on 18 May 2026.
3. Does a real looper's wallet history match the backtest? (Step 6.)

## 7. Next steps (step 6)

1. Compare the backtest with a real looper's wallet.
2. Publish a write-up with a recommended leverage range.

## 8. Files

| File | What it is |
|---|---|
| `strategy_spec.md` | Strategy rules, assumptions and verified protocol dates |
| `collect_data.py` | Downloads daily on-chain data from two free RPCs; resumable |
| `build_dataset.py` | Builds `data/processed/daily.csv` and runs the data checks |
| `backtest.py` | Daily simulation engine and summary metrics |
| `analyze.py` | Step 4: full sample, by year, start dates, costs, chart |
| `stress.py` | Step 5: injected shocks and the April 2026 event |
| `tests/` | 50 tests |
| `results/` | CSV outputs and `apy_vs_drawdown.png` |

To rerun everything: `python collect_data.py && python build_dataset.py && python analyze.py && python stress.py`, from the `backtest/` folder, using the Python in the repo-root `.venv` (`../.venv/bin/python`).
