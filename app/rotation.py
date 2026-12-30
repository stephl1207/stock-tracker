"""Monthly sector rules, run as pretend portfolios next to a plain index fund.

steady:   a third each in the three sectors with the best past 3 months, or cash while the
          US market is below its 200-day average. This is the main signal.
momentum: everything in the sector with the best past 12 months.
news:     like momentum, but picks the best headlines among the top three.
index:    buys the S&P 500 fund and keeps it.

The first two were chosen on 1927-1989 data and are deliberately not adjustable; see research/.
Decisions use a day's close and fill at the fund's next open.
"""
from dataclasses import dataclass

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

from .universe import FUNDS, INDEX, MIN_FUNDS

LOOKBACK = 252
SHORT_LOOKBACK = 63
TREND_DAYS = 200
STEADY_FUNDS = 3
RULES = ("steady", "momentum", "news", "index")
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
    momentum: pd.DataFrame  # past 12 months
    short: pd.DataFrame  # past 3 months
    trend: pd.Series  # index fund relative to its 200-day average; NaN if unknown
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
    index = close[INDEX.ticker] if INDEX.ticker in close else pd.Series(np.nan, close.index)
    return Market(close.index, frame("open"), close, close / close.shift(LOOKBACK) - 1,
                  close / close.shift(SHORT_LOOKBACK) - 1, index / index.rolling(TREND_DAYS).mean() - 1,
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


def decide(rule: str, m: Market, i: int, archive: dict | None = None) -> dict[str, float] | None:
    """Share of the portfolio for each fund, {} for cash, or None if there is too little data."""
    if rule == "index":
        return {INDEX.ticker: 1.0} if INDEX.ticker in m.close else None
    if rule == "steady":
        ranked = m.short.iloc[i].reindex(list(FUNDS)).dropna().sort_values(ascending=False)
        if len(ranked) < MIN_FUNDS or not np.isfinite(m.trend.iloc[i]):
            return None
        return {t: 1 / STEADY_FUNDS for t in ranked.index[:STEADY_FUNDS]} if m.trend.iloc[i] > 0 else {}
    day = m.dates[i].date().isoformat()
    pick = choose(m.momentum.iloc[i], news_on(archive or {}, day) if rule == "news" else None)
    return {pick: 1.0} if pick else None


def new_account(capital: float, rule: str = "steady") -> dict:
    return {"rule": rule, "capital": capital, "cash": capital, "positions": {}, "target": None, "month": None,
            "pending": False, "trades": [], "equity": [], "peak": capital, "halted": False, "halted_on": None,
            "costs": 0.0, "last_date": None}


def _rate(m: Market, ticker: str, s: Settings) -> float:
    return s.trade_cost + (s.fx_fee if ticker in m.foreign else 0)


def _fill(acct: dict, m: Market, i: int, s: Settings) -> None:
    """Move to the target shares at today's open, once every fund involved is trading."""
    if not acct["pending"]:
        return
    held, target = acct["positions"], acct["target"]
    funds = [*held, *(t for t in target if t not in held)]
    price = {t: float(m.open[t].iloc[i]) if t in m.open else np.nan for t in funds}
    if not all(p > 0 for p in price.values()):
        return
    day = m.dates[i].date().isoformat()
    now = {t: held[t]["units"] * price[t] if t in held else 0.0 for t in funds}
    total = acct["cash"] + sum(now.values())
    cost = {}
    for _ in range(50):  # costs depend on trade sizes, which depend on costs
        pot = max(total - sum(cost.values()), 0)
        want = {t: target.get(t, 0) * pot for t in funds}
        if acct["halted"]:
            want = {t: min(want[t], now[t]) for t in funds}
        move = {t: want[t] - now[t] for t in funds}
        cost = {t: abs(v) * _rate(m, t, s) + s.commission for t, v in move.items() if abs(v) > 1e-6 * total}
    if sum(cost.values()) >= total:
        return
    for t, fee in cost.items():
        if move[t] > 0:
            p = held.setdefault(t, {"units": 0.0, "since": day, "spent": 0.0, "received": 0.0})
            p["spent"] += move[t] + fee
        else:
            p = held[t]
            p["received"] += -move[t] - fee
        p.update(units=want[t] / price[t], last=price[t], ref_date=day)
        acct["cash"] -= move[t] + fee
        acct["costs"] += fee
        if want[t] == 0:
            acct["trades"].append({"ticker": t, "bought": p["since"], "sold": day, "spent": p["spent"],
                                   "received": p["received"], "return": p["received"] / p["spent"] - 1})
            del held[t]
    acct["cash"] = max(acct["cash"], 0.0)
    acct["pending"] = False


def step(acct: dict, m: Market, i: int, s: Settings, archive: dict | None = None, trade: bool = True) -> None:
    """Advance one day. trade=False only makes decisions (used when an account is opened)."""
    day = m.dates[i].date().isoformat()
    if trade:
        _fill(acct, m, i, s)
    held = acct["positions"]
    for t, p in held.items():
        if t in m.close and np.isfinite(m.close[t].iloc[i]):
            p["last"], p["ref_date"] = float(m.close[t].iloc[i]), day
    equity = acct["cash"] + sum(p["units"] * p["last"] for p in held.values())
    acct["equity"].append([day, equity])
    acct["peak"] = max(acct["peak"], equity)
    buy_and_hold = acct["rule"] == "index"
    if not buy_and_hold and not acct["halted"] and equity <= acct["peak"] * (1 - s.max_drawdown):
        acct["halted"], acct["halted_on"] = True, day
    acct["last_date"] = day
    # The first close of each month decides. Wait if a fund held today has no prices to compare.
    due = acct["target"] is None if buy_and_hold else acct["month"] != day[:7]
    if due and all(t in m.close for t in held):
        target = decide(acct["rule"], m, i, archive)
        if target is not None:
            acct.update(target=target, month=day[:7], pending=target != {} or bool(held))


def rebase(acct: dict, m: Market) -> None:
    """Splits, dividends or a switch to the backup fund rescale past prices; rescale the holdings to match."""
    for t, p in acct["positions"].items():
        if t in m.close and pd.Timestamp(p["ref_date"]) in m.dates:
            price = float(m.close.at[pd.Timestamp(p["ref_date"]), t])
            if price > 0:
                p["units"] *= p["last"] / price
                p["last"] = price


def stats(equity: pd.Series, capital: float) -> dict:
    years = max((equity.index[-1] - equity.index[0]).days / 365.25, 1e-9)
    total = equity.iloc[-1] / capital
    return {"final": float(equity.iloc[-1]), "annual": float(total ** (1 / years) - 1),
            "drawdown": float((equity / equity.cummax().clip(lower=capital) - 1).min())}


def backtest(m: Market, s: Settings) -> dict | None:
    """The rules on the real funds. The drawdown pause is off, because resuming is a personal decision."""
    ready = np.flatnonzero((m.momentum.reindex(columns=list(FUNDS)).notna().sum(axis=1) >= MIN_FUNDS) & m.trend.notna())
    if len(ready) < 60:
        return None
    start = ready[0]
    free_running = s.model_copy(update={"max_drawdown": 1.0})
    curves, accounts = {}, {}
    for rule, label in (("steady", "Steady"), ("momentum", "One sector"), ("index", "S&P 500 fund")):
        acct = accounts[rule] = new_account(s.capital, rule)
        for i in range(start, len(m.dates)):
            step(acct, m, i, free_running, trade=i > start)
        curves[label] = pd.Series([e for _, e in acct["equity"]], m.dates[start:])
    acct, equity = accounts["steady"], curves["Steady"]
    fell = equity / equity.cummax() - 1 <= -s.max_drawdown
    weekly = pd.DataFrame(curves).iloc[::-5].iloc[::-1]
    return {"stats": {k: stats(v, s.capital) for k, v in curves.items()}, "trades": len(acct["trades"]),
            "costs": acct["costs"], "limit_hit": fell.idxmax().date().isoformat() if fell.any() else None,
            "dates": [d.date().isoformat() for d in weekly.index],
            "curves": {k: weekly[k].round(4).tolist() for k in weekly}}
