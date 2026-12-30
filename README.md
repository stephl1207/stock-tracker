# Stock Signals

A web app that picks one US sector fund a month from ten listed in London, shows how the rule did in the past, and follows it with pretend money. It never places real orders.

**This is an experiment, not financial advice.** In past tests the rule finished slightly ahead of the US market, by an amount that could be luck. It holds one sector at a time and fell 53% at its worst.

## Run

Needs Python 3.11 or newer and an internet connection.

    python -m venv .venv
    .venv/bin/pip install -r requirements.txt     # Windows: .venv\Scripts\pip
    .venv/bin/python -m app                       # Windows: .venv\Scripts\python

Open http://localhost:8000. The first load can take a few minutes. Add `--demo` to try it offline with made-up prices.

## Use it on your phone (GitHub Pages)

GitHub updates the page every trading day, so your computer can be off. You need a **personal** GitHub account: company-managed accounts cannot do this from their own repositories.

**The page and repository will be public.** They show the signals, settings and pretend portfolios, so do not add personal details.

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

The published page is read-only. Change settings by editing `state/live/settings.json` on GitHub. Reset or resume the pretend portfolios with the **Run workflow** options. These portfolios are separate from those in the local app.

## How it works

- **Main signal:** at the first close of each month, choose the sector fund with the highest return over the past 12 months. Buy it at the next open and keep it until another fund leads at a later monthly check.
- **With news:** a second pretend portfolio takes the three strongest sectors and picks the one with the best recent headlines, counted from a fixed list of good and bad words. Past tests did not show that news helps, so it does not affect the main signal.
- **Fall limit:** pretend portfolios stop buying after falling 20% from their peak. They do not sell early, so losses can be larger.
- **Timing:** update after 16:30 New York time (usually 21:30 in the UK).

## Evidence

The scripts in `research/` download real data and repeat the tests.

| Test | Rule | US market |
|---|---|---|
| 1990 to Nov 2021, £100 becomes | £3,547 (11.8% a year) | £2,616 (10.8% a year) |
| Worst fall in that time | -53% | -56% |
| Dec 2021 to Sep 2026, £100 becomes (approximate sector data) | £204 | £172 |

- The rule was chosen from 19 candidates using 1927-1989 only, then run once on 1990-2021. The returns cover all listed US companies, including ones that later failed.
- The lead is not statistically reliable: in about 32% of resampled histories there was none (t = 0.46).
- The first exam run included a cars and durables group and gave £11,075. Much of that came from 2020-21, when the group was probably mostly Tesla. No London fund matches it, so it was removed after seeing the result. The rule itself was not changed.
- Momentum was already well known when this was written, so the later years are not a perfectly blind test.
- 18 news rules were tried on real past news (newspaper mood 1981-2004, company headlines 2010-2015). No newspaper mood rule beat the rule without news. The best headline rule did (£226 against £190), but then lost on unseen years, January 2016 to May 2020 (£137 against £150), so news was not adopted. The live news portfolio uses a similar but not identical rule.
- Results include trading costs and fund fees, but not tax or changes in the pound.

Do not adjust the rule until past results look better. That fits it to history and usually makes future results worse.

## Costs

The defaults assume no commission, 0.1% lost to spread and slippage each way, and a 0.15% currency fee on funds priced in dollars. Enter your broker's real fees in *Settings*. With £100, even a £1 commission matters.

## Data

| Data | Source | Fallback |
|---|---|---|
| Fund prices | Yahoo Finance | Yahoo prices of a similar fund; Stooq double-checks funds being bought |
| GBP/USD | Yahoo Finance | Frankfurter (ECB rates) |
| Headlines | Google News | none; the news portfolio then follows the main signal |

These free services can be wrong or stop working.

Edit `app/universe.py` to change the funds. Settings, cached prices, news scores and pretend portfolios are saved in `data/`.

## Tests

    .venv/bin/pip install -r requirements-dev.txt
    .venv/bin/python -m pytest
