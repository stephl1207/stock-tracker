"""Does news improve the locked rule "hold the sector with the best past 12 months"?

A: San Francisco Fed Daily News Sentiment Index (newspaper articles, 1980 onwards) used to go to cash.
B: about 1.4 million dated company headlines (2009-2020) scored by sector and used to help pick the sector.
A news rule is only worth adopting if it beats the no-news rule on DESIGN years and again on EXAM years.

    python research/news_study.py design|exam
"""
import re
import sys
from io import BytesIO

import httpx
import numpy as np
import pandas as pd

import sector_study as s

RAW = "https://raw.githubusercontent.com/"
MOOD = RAW + "dinggaoliu/AMSCANet/HEAD/Data/news_sentiment_data.csv"
HEADLINES = ("https://media.githubusercontent.com/media/Adeleye-Emmanuel/Financial-News-Modelling/HEAD/"
             "Daily%20Financial%20News%20for%206000%2B%20stocks/analyst_ratings_processed.csv")
COMPANIES = RAW + "datasets/s-and-p-500-companies/main/data/constituents.csv"
PERIODS = {"A": {"design": ("1981-01-01", "2004-12-31"), "exam": ("2005-01-01", "2021-11-30")},
           "B": {"design": ("2010-04-01", "2015-12-31"), "exam": ("2016-01-01", "2020-05-31")}}
MOOD_LAG_DAYS = 10  # the index is published weekly

GOOD = set("""beat beats beating raises raised raise upgrade upgrades upgraded surge surges surging soar soars jump jumps
rally rallies gain gains rise rises rising higher strong stronger record growth profit profits approval approves approved
wins win outperform outperforms bullish positive boost boosts buy exceeds tops topped expands accelerates rebound""".split())
BAD = set("""miss misses missed cuts cut lowers lowered lower downgrade downgrades downgraded plunge plunges plunging fall
falls falling drop drops tumble tumbles slump slumps decline declines weak weaker loss losses lawsuit probe investigation
recall recalls bankruptcy fraud underperform bearish negative sell warns warning layoffs delays delayed halts sinks slides
fears concerns default""".split())
SECTOR = {"Consumer Staples": "NoDur", "Industrials": "Manuf", "Materials": "Manuf", "Energy": "Enrgy",
          "Information Technology": "HiTec", "Communication Services": "Telcm", "Consumer Discretionary": "Shops",
          "Health Care": "Hlth", "Utilities": "Utils", "Financials": "Other", "Real Estate": "Other"}


def get(url):
    return BytesIO(httpx.get(url, follow_redirects=True, timeout=300).raise_for_status().content)


def tone(title: str) -> int:
    words = set(re.findall(r"[a-z]+", str(title).lower()))
    return int(np.sign(len(words & GOOD) - len(words & BAD)))


def daily_tone(index):
    """(sum of tones, number of headlines) per sector and trading day."""
    news = pd.read_csv(get(HEADLINES), usecols=["title", "date", "stock"]).dropna()
    firms = pd.read_csv(get(COMPANIES)).set_index("Symbol")
    group = firms["GICS Sector"].map(SECTOR)
    news["sector"] = news["stock"].map(group)
    news = news.dropna(subset=["sector"])
    when = pd.to_datetime(news["date"], utc=True, format="mixed").dt.tz_convert("America/New_York")
    # Headlines from 16:00 onwards count for the next day.
    day = (when + pd.Timedelta(hours=8)).dt.tz_localize(None).dt.normalize()
    pos = index.searchsorted(day)
    news, pos = news[pos < len(index)], pos[pos < len(index)]
    news = news.assign(day=index[pos], tone=news["title"].map(tone))
    g = news.groupby(["day", "sector"])["tone"].agg(["sum", "count"]).unstack(fill_value=0)
    fill = lambda c: g[c].reindex(index=index, columns=s.TRADABLE).fillna(0)
    return fill("sum"), fill("count")


def rows_at(tgt, frame):
    return frame.reindex(tgt.index)


def mood_rules(tgt, index):
    m = pd.read_csv(get(MOOD), encoding="utf-8-sig")
    mood = pd.Series(m.iloc[:, 1].to_numpy(), pd.to_datetime(m.iloc[:, 0])).sort_index()
    mood.index += pd.Timedelta(days=MOOD_LAG_DAYS)
    mood = mood.reindex(index, method="ffill")
    change = mood - mood.shift(63)
    rules = {"cash when mood below 1y average": mood < mood.rolling(252, min_periods=120).mean(),
             "cash when mood above 1y average": mood > mood.rolling(252, min_periods=120).mean(),
             "cash when mood in worst fifth of 3y": mood < mood.rolling(756, min_periods=200).quantile(.2),
             "cash when mood in best fifth of 3y": mood > mood.rolling(756, min_periods=200).quantile(.8),
             "cash when mood fell over 3m": change < 0, "cash when mood rose over 3m": change > 0}
    return {n: tgt.mul(~rows_at(tgt, off).fillna(False).astype(bool), axis=0) for n, off in rules.items()}


def headline_rules(tgt, ind):
    total, count = daily_tone(ind.index)
    avg = lambda n: total.rolling(n).sum() / (count.rolling(n).sum() + 20)
    level = (1 + ind).cumprod()
    past = rows_at(tgt, level / level.shift(252) - 1)
    out = {}
    for n in (21, 63):
        fresh = rows_at(tgt, avg(n) - avg(252))
        for sign, word in ((1, "good"), (-1, "bad")):
            score = {f"best {n}d {word} news among top 3 momentum": (sign * fresh).where(past.rank(axis=1, ascending=False) <= 3),
                     f"momentum rank + {n}d {word} news rank": past.rank(axis=1) + (sign * fresh).rank(axis=1) + past * 1e-6,
                     f"{n}d {word} news only": sign * fresh}
            for name, sc in score.items():
                w = pd.DataFrame(0.0, tgt.index, tgt.columns)
                for d, r in sc.iterrows():
                    if r.notna().any() and tgt.loc[d].sum():
                        w.loc[d, r.idxmax()] = 1.0
                out[name] = w
    return out


def results(data, rules, period):
    ind, mkt, rf = data
    rows = {}
    for n, t in rules.items():
        v, turn = s.simulate(ind, mkt, rf, t, *period)
        rows[n] = s.describe(v, rf, turn)
    return pd.DataFrame(rows).T


if __name__ == "__main__":
    pd.options.display.width = 200
    data = ind, mkt, rf = s.load_daily(s.TRADABLE)
    base = s.targets(ind, mkt, s.CANDIDATES["top1 12m"])
    for test, rules in {"A": mood_rules(base, ind.index), "B": headline_rules(base, ind)}.items():
        design = results(data, {"NO NEWS": base, **rules}, PERIODS[test]["design"])
        best = design["per year %"].drop("NO NEWS").idxmax()
        print(f"\nTest {test} design {PERIODS[test]['design']}\n", design.round(2), f"\nbest news rule: {best}")
        won = design.at[best, "per year %"] > design.at["NO NEWS", "per year %"]
        if sys.argv[1:] == ["exam"] and won:
            print(f"\nTest {test} EXAM {PERIODS[test]['exam']}\n",
                  results(data, {"NO NEWS": base, best: rules[best]}, PERIODS[test]["exam"]).round(2))
