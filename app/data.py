"""Free market data: Yahoo Finance prices, Stooq cross-checks, Frankfurter (ECB) rates and Google News."""
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime
from io import StringIO
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import numpy as np
import pandas as pd
from defusedxml import ElementTree

from .universe import UNIVERSE, Fund

log = logging.getLogger(__name__)
OHLC = ["open", "high", "low", "close"]
HEADERS = {"User-Agent": "Mozilla/5.0 (personal stock-signals app)"}
YEARS = 10
MAX_STALE_DAYS = 7
GOOD = set("""beat beats beating raises raised raise upgrade upgrades upgraded surge surges surging soar soars jump jumps
rally rallies gain gains rise rises rising higher strong stronger record growth profit profits approval approves approved
wins win outperform outperforms bullish positive boost boosts buy exceeds tops topped expands accelerates rebound""".split())
BAD = set("""miss misses missed cuts cut lowers lowered lower downgrade downgrades downgraded plunge plunges plunging fall
falls falling drop drops tumble tumbles slump slumps decline declines weak weaker loss losses lawsuit probe investigation
recall recalls bankruptcy fraud underperform bearish negative sell warns warning layoffs delays delayed halts sinks slides
fears concerns default""".split())


class DataError(Exception):
    pass


def cutoff_date(now: datetime | None = None) -> date:
    """Latest date for which both London and New York have finished trading."""
    ny = (now or datetime.now(ZoneInfo("UTC"))).astimezone(ZoneInfo("America/New_York"))
    day = ny.date() if (ny.hour, ny.minute) >= (16, 30) else ny.date() - timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def clean(df: pd.DataFrame, cutoff: date) -> pd.DataFrame:
    """Drop bad or unfinished bars and repair isolated pounds/pence mix-ups."""
    df = df[OHLC].apply(pd.to_numeric, errors="coerce")
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df = df[df.index <= pd.Timestamp(cutoff)]
    df = df.replace([np.inf, -np.inf], np.nan).dropna()
    df = df[(df > 0).all(axis=1)].copy()
    median = df["close"].rolling(11, center=True, min_periods=1).median()
    for col in OHLC:
        ratio = df[col] / median
        df.loc[ratio.between(50, 200), col] /= 100
        df.loc[ratio.between(0.005, 0.02), col] *= 100
    df["high"] = df[OHLC].max(axis=1)
    df["low"] = df[OHLC].min(axis=1)
    return df


def yahoo(ticker: str) -> tuple[pd.DataFrame, str]:
    import yfinance as yf

    t = yf.Ticker(ticker)
    df = t.history(period=f"{YEARS}y", interval="1d", auto_adjust=True)
    if df is None or df.empty:
        raise DataError("Yahoo returned no data")
    df = df.rename(columns=str.lower)
    df.index = pd.to_datetime([d.date() for d in df.index])
    return df[OHLC], (t.history_metadata or {}).get("currency") or ""


def parse_stooq(text: str) -> pd.DataFrame:
    if not text.startswith("Date,Open"):
        raise DataError("Stooq returned no price data")
    df = pd.read_csv(StringIO(text), parse_dates=["Date"], index_col="Date")
    df.columns = [c.lower() for c in df.columns]
    if df.empty:
        raise DataError("Stooq returned no price data")
    return df[OHLC]


def stooq(ticker: str) -> pd.DataFrame:
    r = httpx.get("https://stooq.com/q/d/l/", params={"s": ticker.lower().removesuffix(".l") + ".uk", "i": "d"},
                  headers=HEADERS, timeout=20, follow_redirects=True)
    r.raise_for_status()
    return parse_stooq(r.text)


def _cached(path: Path, cutoff: date) -> pd.DataFrame | None:
    if not path.exists():
        return None
    df = pd.read_csv(path, parse_dates=["date"], index_col="date")
    fresh = time.time() - path.stat().st_mtime < 3600
    if len(df) and (df.index[-1].date() == cutoff or fresh):
        return df
    return None


def _prices(ticker: str, cutoff: date) -> pd.DataFrame:
    df, currency = yahoo(ticker)
    if currency not in ("USD", "GBP", "GBp"):
        raise DataError(f"unsupported currency {currency!r}")
    df = clean(df, cutoff)
    if len(df) < 300:
        raise DataError("less than 300 days of history")
    if (cutoff - df.index[-1].date()).days > MAX_STALE_DAYS:
        raise DataError(f"stale: last price {df.index[-1].date()}")
    return df.assign(currency=currency, source=f"Yahoo {ticker}")


def load_fund(fund: Fund, cutoff: date, cache: Path) -> pd.DataFrame:
    """OHLC in quoted currency, with columns `currency` and `source`."""
    path = cache / f"{fund.ticker}.csv"
    hit = _cached(path, cutoff)
    if hit is not None:
        return hit
    try:
        df = _prices(fund.ticker, cutoff)
    except Exception as e:
        log.warning("Yahoo failed for %s: %s", fund.ticker, e)
        if not fund.backup:
            raise
        df = _prices(fund.backup, cutoff)
    df.index.name = "date"
    df.to_csv(path)
    return df


def load_fx(cutoff: date, cache: Path) -> pd.Series:
    """US dollars per pound."""
    path = cache / "GBPUSD.csv"
    hit = _cached(path, cutoff)
    if hit is not None:
        return hit["rate"]
    try:
        fx = clean(yahoo("GBPUSD=X")[0], cutoff)["close"]
    except Exception as e:
        log.warning("Yahoo FX failed: %s", e)
        start = cutoff - timedelta(days=366 * YEARS)
        r = httpx.get(f"https://api.frankfurter.dev/v1/{start}..{cutoff}",
                      params={"base": "GBP", "symbols": "USD"}, headers=HEADERS,
                      timeout=30, follow_redirects=True)
        r.raise_for_status()
        fx = pd.Series({pd.Timestamp(d): v["USD"] for d, v in r.json()["rates"].items()}).sort_index()
    if fx.empty or (cutoff - fx.index[-1].date()).days > MAX_STALE_DAYS:
        raise DataError("no current GBP/USD exchange rate")
    fx.index.name = "date"
    fx.rename("rate").to_frame().to_csv(path)
    return fx


def load_all(cutoff: date, cache: Path, progress=lambda done, total: None):
    """Returns (prices by ticker, fx, errors by ticker)."""
    cache.mkdir(parents=True, exist_ok=True)
    fx = load_fx(cutoff, cache)
    prices, errors = {}, {}

    def one(fund):
        try:
            return fund.ticker, load_fund(fund, cutoff, cache), None
        except Exception as e:
            return fund.ticker, None, str(e)

    with ThreadPoolExecutor(4) as pool:
        for i, (ticker, df, err) in enumerate(pool.map(one, UNIVERSE.values()), 1):
            if err:
                errors[ticker] = err
            else:
                prices[ticker] = df
            progress(i, len(UNIVERSE))
    return prices, fx, errors


def cross_check(df: pd.DataFrame) -> str:
    """Compare the latest close with a second source: 'ok', 'conflict' or 'unavailable'."""
    try:
        theirs = stooq(df["source"].iloc[-1].split()[-1])["close"].loc[df.index[-1]]
        mine = df["close"].iloc[-1]
    except Exception:
        return "unavailable"
    if df["currency"].iloc[-1] == "GBP" and theirs / mine > 50:
        theirs /= 100
    return "ok" if abs(theirs / mine - 1) < 0.03 else "conflict"


def parse_rss(content: bytes, limit: int = 8) -> list[dict]:
    items = []
    for item in ElementTree.fromstring(content).iter("item"):
        link = (item.findtext("link") or "").strip()
        title = (item.findtext("title") or "").strip()
        if not title or not link.startswith(("https://", "http://")):
            continue
        try:
            when = parsedate_to_datetime(item.findtext("pubDate") or "").isoformat()
        except (ValueError, TypeError):
            when = ""
        items.append({"title": title, "link": link, "date": when,
                      "source": (item.findtext("source") or "").strip()})
    return sorted(items, key=lambda i: i["date"], reverse=True)[:limit]


def news(fund: Fund) -> list[dict]:
    """Up to 100 recent headlines from many publishers, through Google News."""
    r = httpx.get("https://news.google.com/rss/search",
                  params={"q": f"({fund.news}) when:30d", "hl": "en-US", "gl": "US", "ceid": "US:en"},
                  headers=HEADERS, timeout=20, follow_redirects=True)
    r.raise_for_status()
    return parse_rss(r.content, 100)


def tone(title: str) -> int:
    """1 for a good-news headline, -1 for bad, 0 for neither. Same word list as research/news_study.py."""
    words = set(re.findall(r"[a-z]+", title.lower()))
    return int(np.sign(len(words & GOOD) - len(words & BAD)))


def score_news(items: list[dict], cutoff: date) -> dict:
    """Average tone, pulled towards zero when there are few headlines."""
    # Later headlines could already reflect the next open, where orders fill.
    known = [tone(i["title"]) for i in items if i["date"] and i["date"][:10] <= cutoff.isoformat()]
    return {"score": round(sum(known) / (len(known) + 20), 4), "count": len(known)}


def demo_data(cutoff: date):
    """Synthetic random-walk prices with no built-in predictability."""
    idx = pd.bdate_range("2016-01-04", cutoff)
    n = len(idx)

    def noise(seed):
        return np.random.default_rng(seed).standard_normal(n)

    market = 0.0003 + 0.008 * noise(1)
    fx = pd.Series(1.3 * np.exp(np.cumsum(0.003 * noise(2))), idx)
    prices = {}
    for i, s in enumerate(UNIVERSE.values()):
        vol = 0.006
        close = 100 * np.exp(np.cumsum(market + vol * noise(100 + i)))
        open_ = np.r_[close[0], close[:-1]] * np.exp(0.003 * noise(300 + i))
        spread = 0.006 * np.abs(noise(500 + i))
        prices[s.ticker] = pd.DataFrame({
            "open": open_, "high": np.maximum(open_, close) * (1 + spread),
            "low": np.minimum(open_, close) * (1 - spread), "close": close,
            "currency": "GBp", "source": "SYNTHETIC",
        }, index=idx)
    return prices, fx, {}
