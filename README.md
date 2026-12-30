# Stock Signals

A local web app that suggests swing trades (days to weeks) in large US and UK stocks and London-listed ETFs, tests them against history, and follows them with pretend money. It never places real orders.

**This is an experiment, not financial advice.** No model can reliably predict the market. Check the *Track record* tab: if it says "No proven edge", treat the signals as unproven and compare them with the index fund shown there.

## Run

Needs Python 3.11 or newer and an internet connection.

    python -m venv .venv
    .venv/bin/pip install -r requirements.txt     # Windows: .venv\Scripts\pip
    .venv/bin/python -m app                       # Windows: .venv\Scripts\python

Open http://localhost:8000. The first load can take a few minutes. Add `--demo` to try it offline with made-up prices.

## Use it on your phone (GitHub Pages)

GitHub updates the page every trading day, so your computer can be off. You need a **personal** GitHub account: company-managed accounts cannot do this from their own repositories.

**The page and repository will be public.** They show the signals, settings and pretend portfolio, so do not add personal details.

1. On your computer, install [Git](https://git-scm.com) and the [GitHub CLI](https://cli.github.com), then sign in to your personal account with `gh auth login`.
2. In this folder, run:

       git init -b main
       git add .
       git commit -m "Stock Signals"
       gh repo create stock-signals --public --source . --push

3. On GitHub, open the repository's **Settings > Pages** and set **Source** to **GitHub Actions**.
4. Open **Actions > Update** and select **Run workflow**. (The run started by step 2 may have failed because Pages was not on yet.)
5. When it finishes, open `https://YOUR-USERNAME.github.io/stock-signals/` on your phone. Choose **Add to Home Screen** from the browser's menu.

The page updates after New York closes, usually by 23:00 UK time, though GitHub sometimes runs late. If prices cannot be loaded, the last page stays up and shows a warning once it is four days old.

The published page is read-only. Change settings by editing `state/live/settings.json` on GitHub. Reset or resume the paper portfolio with the **Run workflow** options. This portfolio is separate from the one in the local app.

## How it works

- **Forecast:** a ridge regression on momentum, trend, RSI and volatility predicts each stock's return over 10 trading days. It is retrained monthly, using only outcomes known by then.
- **Buy:** when the forecast exceeds trading costs plus a margin and the price is above its 200-day average.
- **Sell:** when the stop is hit, the forecast turns negative, or after 20 trading days.
- **Risk:** about 1% of the portfolio per trade, and no new buys after a 20% fall from the peak. Price gaps can cause larger losses.
- **Timing:** signals use closing prices and are for the next market open. Update after 16:30 New York time (usually 21:30 in the UK).

## Costs

The defaults assume a broker with fractional shares and no commission, a 0.15% currency fee, and 0.5% UK stamp duty. Enter your broker's real fees in *Settings*. With £100, even a £1 commission can wipe out most gains.

## Data

| Data | Source | Fallback |
|---|---|---|
| Prices | Yahoo Finance | Stooq (shares only; also used to double-check buys) |
| GBP/USD | Yahoo Finance | Frankfurter (ECB rates) |
| Headlines | Google News | none |

These free services can be wrong or stop working. Headlines are not used in forecasts. Test results are flattered because the stock list contains companies that are large today.

Edit `app/universe.py` to change the stock list. Settings, cached prices and the paper portfolio are saved in `data/`.

## Tests

    .venv/bin/pip install -r requirements-dev.txt
    .venv/bin/python -m pytest
