# wstETH/WETH loop risk monitor

A daily dashboard for wstETH/WETH looping on Aave v3 Ethereum, the same market as
`../backtest/`. Python reads public RPCs, writes CSVs and a static page, and GitHub Actions
publishes it to GitHub Pages every day. The plan and findings are in `dashboard_plan.md`.

Built so far: panel 1 (WETH utilisation and the rate curve), panel 2 (carry), panel 3
(concentration among loopers) and panel 4 (liquidations).

## Files

| File | What it is |
|---|---|
| `collect.py` | Daily end-of-day reads from two free RPCs (dRPC and Blast), and wstETH liquidation events from two log providers (MEV Blocker and Tenderly). Resumable; reuses `backtest/collect_data.py` |
| `positions.py` | Panel 3: replays wstETH-collateral and WETH-debt events per address from the market's launch, checks the result against the contracts, and saves the state and daily concentration figures |
| `build.py` | Data checks, then `data/processed/*.csv` and `site/data.json`. Publishes nothing if a check fails |
| `validate.py` | Compares the dashboard's history with the backtest's data and the rate-settings reference |
| `site/index.html` | The page: interactive charts (Plotly), tables, light and dark mode |
| `data/raw/` | Raw reads, one JSON line per day per provider, plus panel 3's replay state (committed, so runs only fetch new days) |
| `data/cache/` | Panel 3's raw events (local only, not committed; `collect.py --rebuild-positions` uses it) |
| `data/processed/` | One CSV per panel |
| `reference/` | Daily WETH rate settings read separately by RPC, and the script that reads them |
| `tests/` | Tests of the build logic on synthetic data |
| `../.github/workflows/dashboard.yml` | The daily job |

## Run it locally

From the repo root:

```
.venv/bin/python dashboard/collect.py      # first run about 3 hours (panel 3 replays every event since 2023); committed state makes later runs seconds
.venv/bin/python dashboard/build.py
.venv/bin/python dashboard/validate.py
.venv/bin/python -m pytest -q dashboard/tests
.venv/bin/python -m http.server -d dashboard/site 8000    # then open http://localhost:8000
```

## Publishing

When the repo is on GitHub: Settings > Pages > Source: "GitHub Actions". The workflow then
runs daily at 01:30 UTC, or by hand from the Actions tab. GitHub pauses scheduled workflows
after 60 days without commits; the daily data commit keeps it running.
