# Handover

## Owner
Not technical and uses a phone. Keep replies short and plain. Make changes directly in the repo; don't ask the owner to copy files. Earlier choices: moderate risk, stop buying after a 20% fall.

## What this is
A GitHub Pages app: https://stephl1207.github.io/stock-tracker/
It gives monthly signals for London-listed US sector funds and tests them with pretend money. It never places real orders.
.github/workflows/update.yml updates it after each US trading day.
- app/rotation.py: rules and pretend trades
- app/data.py: prices and news
- app/service.py: runs updates and saves progress
- static/: the page
- research/: past tests
- state/live/trial.json: live trial history

## Live trial
Started from 29 Dec 2026 closing prices with a pretend £100 each: Steady (main signal), One sector, With news, S&P 500 fund.
- Never edit or delete state/, or run the "reset" action, unless the owner asks.
- Don't change the trading rules during the trial.
- The three rules choose again at the first market close of each month.

On or after 6 Jan 2027, check that:
1. Update runs succeeded and no trading days are missing.
2. The first trades and the January re-check happened.
3. Prices look right and costs were counted.
4. All four results are reported against the S&P 500 fund.
One week tests reliability only. Steady normally ends a week about 1.9% ahead of or behind the market by chance.

## Evidence so far
Real funds, Mar 2018 to Dec 2026, what £100 became (worst fall):
- Steady £213 (-18%)
- One sector £296 (-39%)
- S&P 500 fund £341 (-25%)
No rule has reliably beaten the index fund. News did not help on unseen years.

## Honesty rules
- Don't tune rules until past results look good. 1990-2026 has already been looked at, so it is no longer an unseen test. A new rule needs a fresh live trial.
- Always show the index fund comparison and costs.
- Never call profits likely or guaranteed, or say the app is ready for real money because of a short trial.
