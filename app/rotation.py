"""Sector rotation: once a month, hold the sector fund with the best past 12 months.

The rule was chosen on 1927-1989 data and is deliberately not adjustable; see research/.
Decisions use a day's close and fill at the fund's next open.
"""
from dataclasses import dataclass

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

from .universe import FUNDS, INDEX, MIN_FUNDS

LOOKBACK = 252
NEWS_SHORTLIST = 3
NEWS_MAX_AGE_DAYS = 7


class Settings(BaseModel):
    capital: float = Field(100, ge=10, le=10_000_000)
    max_drawdown: float = Field(0.20, ge=0.05, le=0.95)
    trade_cost: float = Field(0.001, ge=0, le=0.03)
    fx_fee: float = Field(0.0015, ge=0, le=0.03)
    commission: float = Field(0, ge=0, le=50)


@dataclass
class Market:
    dates: pd.DatetimeIndex
    open: pd.DataFrame  # NaN on days without trading
    close: pd.DataFrame  # forward-filled
    momentum: pd.DataFrame
    foreign: set[str]  # funds priced in dollars, so buying costs a currency fee


def to_gbp(df: pd.DataFrame, fx: pd.Series) -> pd.DataFrame:
    out = df[["open", "close"]]
    currency = df["currency"].iloc[0]
    if currency == "GBp":
        return out / 100
    if currency == "USD":
        rate = fx.reindex(fx.index.union(df.index)).ffill().bfill().reindex(df.index)
        return out.div(rate, axis=0)
    return out


def build_market(prices: dict[str, pd.DataFrame], fx: pd.Series) -> Market:
    gbp = {t: to_gbp(p, fx) for t, p in prices.items()}
    frame = lambda col: pd.DataFrame({t: p[col] for t, p in gbp.items()}).sort_index()
    close = frame("close").ffill()
    return Market(close.index, frame("open"), close, close / close.shift(LOOKBACK) - 1,
                  {t for t, p in prices.items() if p["currency"].iloc[0] == "USD"})


def choose(momentum: pd.Series, news: dict | None = None) -> str | None:
    """Best past 12 months or, given news scores, the best news among the top three."""
    ranked = momentum.reindex(list(FUNDS)).dropna().sort_values(ascending=False)
    if len(ranked) < MIN_FUNDS:
        return None
    if news:
        # Ties, including funds without news, go to the stronger momentum.
        return max(ranked.index[:NEWS_SHORTLIST], key=lambda t: (news.get(t) or 0, ranked[t]))
    return ranked.index[0]


def news_on(archive: dict, day: str) -> dict | None:
    """Latest news scores already known on `day`, unless they are too old."""
    known = [d for d in archive if d <= day]
    if not known or (pd.Timestamp(day) - pd.Timestamp(max(known))).days > NEWS_MAX_AGE_DAYS:
        return None
    return {t: v["score"] for t, v in archive[max(known)].items()}


def new_account(capital: float) -> dict:
    return {"capital": capital, "cash": capital, "position": None, "target": None, "month": None, "trades": [],
            "equity": [], "peak": capital, "halted": False, "halted_on": None, "costs": 0.0, "last_date": None}


def _rate(m: Market, ticker: str, s: Settings) -> float:
    return s.trade_cost + (s.fx_fee if ticker in m.foreign else 0)


def _fill(acct: dict, m: Market, i: int, s: Settings) -> None:
    """Carry out waiting orders whose funds are trading today. A sale must happen before the purchase."""
    day = m.dates[i].date().isoformat()
    pos = acct["position"]
    if pos and acct["target"] != pos["ticker"]:
        t = pos["ticker"]
        price = m.open[t].iloc[i] if t in m.open else np.nan
        if not price > 0:
            return
        gross = pos["units"] * price
        cost = min(gross * _rate(m, t, s) + s.commission, gross)
        acct["cash"] += gross - cost
        acct["costs"] += cost
        acct["trades"].append({"ticker": t, "bought": pos["since"], "sold": day, "spent": pos["spent"],
                               "received": gross - cost, "return": (gross - cost) / pos["spent"] - 1})
        acct["position"] = pos = None
    t = acct["target"]
    if not pos and t and not acct["halted"] and t in m.open and m.open[t].iloc[i] > 0:
        spent = acct["cash"]
        invested = (spent - s.commission) / (1 + _rate(m, t, s))
        if invested <= 0:
            return
        price = m.open[t].iloc[i]
        acct["costs"] += spent - invested
        acct["cash"] = 0.0
        acct["position"] = {"ticker": t, "units": invested / price, "since": day, "spent": spent, "last": price, "ref_date": day}


def step(acct: dict, m: Market, i: int, s: Settings, archive: dict | None = None, trade: bool = True) -> None:
    """Advance one day. trade=False only makes decisions (used when an account is opened)."""
    day = m.dates[i].date().isoformat()
    if trade:
        _fill(acct, m, i, s)
    pos = acct["position"]
    if pos and pos["ticker"] in m.close and np.isfinite(m.close[pos["ticker"]].iloc[i]):
        pos["last"], pos["ref_date"] = float(m.close[pos["ticker"]].iloc[i]), day
    equity = acct["cash"] + (pos["units"] * pos["last"] if pos else 0)
    acct["equity"].append([day, equity])
    acct["peak"] = max(acct["peak"], equity)
    if not acct["halted"] and equity <= acct["peak"] * (1 - s.max_drawdown):
        acct["halted"], acct["halted_on"] = True, day
    acct["last_date"] = day
    # The first close of each month decides. Wait if today's holding has no prices to compare.
    if acct["month"] != day[:7] and (not pos or pos["ticker"] in m.close):
        pick = choose(m.momentum.iloc[i], news_on(archive, day) if archive is not None else None)
        if pick:
            acct["target"], acct["month"] = pick, day[:7]


def rebase(acct: dict, m: Market) -> None:
    """Splits, dividends or a switch to the backup fund rescale past prices; rescale the holding to match."""
    pos = acct["position"]
    if pos and pos["ticker"] in m.close and pd.Timestamp(pos["ref_date"]) in m.dates:
        price = float(m.close.at[pd.Timestamp(pos["ref_date"]), pos["ticker"]])
        if price > 0:
            pos["units"] *= pos["last"] / price
            pos["last"] = price


def stats(equity: pd.Series, capital: float) -> dict:
    years = max((equity.index[-1] - equity.index[0]).days / 365.25, 1e-9)
    total = equity.iloc[-1] / capital
    return {"final": float(equity.iloc[-1]), "annual": float(total ** (1 / years) - 1),
            "drawdown": float((equity / equity.cummax().clip(lower=capital) - 1).min())}


def backtest(m: Market, s: Settings) -> dict | None:
    """The rule on the real funds. The drawdown pause is off, because resuming is a personal decision."""
    ready = np.flatnonzero(m.momentum.reindex(columns=list(FUNDS)).notna().sum(axis=1) >= MIN_FUNDS)
    if len(ready) < 60:
        return None
    start = ready[0]
    acct = new_account(s.capital)
    free_running = s.model_copy(update={"max_drawdown": 1.0})
    for i in range(start, len(m.dates)):
        step(acct, m, i, free_running, trade=i > start)
    dates = m.dates[start:]
    equity = pd.Series([e for _, e in acct["equity"]], dates)
    curves = {"Strategy": equity}
    if INDEX.ticker in m.close and np.isfinite(m.close[INDEX.ticker].iloc[start]):
        c = m.close[INDEX.ticker].iloc[start:]
        curves["S&P 500 fund"] = (s.capital - s.commission) / (1 + _rate(m, INDEX.ticker, s)) * c / c.iloc[0]
    fell = equity / equity.cummax() - 1 <= -s.max_drawdown
    weekly = pd.DataFrame(curves).iloc[::-5].iloc[::-1]
    return {"stats": {k: stats(v, s.capital) for k, v in curves.items()}, "trades": len(acct["trades"]),
            "costs": acct["costs"], "limit_hit": fell.idxmax().date().isoformat() if fell.any() else None,
            "dates": [d.date().isoformat() for d in weekly.index],
            "curves": {k: weekly[k].round(4).tolist() for k in weekly}}
