"""Trading simulator shared by the backtest and the paper account.

Decisions use a day's close; orders fill at the stock's next open.
"""
from dataclasses import dataclass

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

from .universe import UNIVERSE

ORDER_EXPIRY_DAYS = 7


class Settings(BaseModel):
    capital: float = Field(100, ge=10, le=10_000_000)
    risk_per_trade: float = Field(0.01, ge=0.001, le=0.05)
    max_drawdown: float = Field(0.20, ge=0.05, le=0.60)
    max_positions: int = Field(5, ge=1, le=20)
    max_position_pct: float = Field(0.25, ge=0.02, le=1)
    min_order: float = Field(1, ge=0, le=10_000)
    min_edge: float = Field(0.002, ge=0, le=0.1)
    atr_stop: float = Field(3, ge=1, le=10)
    max_hold: int = Field(20, ge=3, le=60)
    commission: float = Field(0, ge=0, le=50)
    slippage: float = Field(0.0005, ge=0, le=0.02)
    fx_fee: float = Field(0.0015, ge=0, le=0.03)
    stamp_duty: float = Field(0.005, ge=0, le=0.02)


def cost_rates(ticker: str, s: Settings) -> tuple[float, float]:
    """Proportional (buy, sell) cost, excluding fixed commission."""
    stock = UNIVERSE[ticker]
    fx = s.fx_fee if stock.market == "US" else 0
    duty = s.stamp_duty if stock.market == "UK" and stock.kind == "share" else 0
    return s.slippage + fx + duty, s.slippage + fx


@dataclass
class Market:
    dates: pd.DatetimeIndex
    tickers: list[str]
    open: np.ndarray
    low: np.ndarray
    close: np.ndarray  # forward-filled for valuation
    bar: np.ndarray  # True where the stock really traded
    pred: np.ndarray
    atr: np.ndarray
    uptrend: np.ndarray

    def __post_init__(self):
        self.col = {t: j for j, t in enumerate(self.tickers)}


def build_market(prices_gbp: dict[str, pd.DataFrame], panel: pd.DataFrame) -> Market:
    tickers = list(prices_gbp)
    dates = pd.DatetimeIndex(sorted(set().union(*(p.index for p in prices_gbp.values()))))

    def price(col):
        return pd.DataFrame({t: p[col] for t, p in prices_gbp.items()}).reindex(index=dates, columns=tickers)

    def feature(col):
        return panel.pivot(index="date", columns="ticker", values=col).reindex(index=dates, columns=tickers).to_numpy(float)

    close = price("close")
    return Market(dates, tickers, price("open").to_numpy(), price("low").to_numpy(), close.ffill().to_numpy(),
                  close.notna().to_numpy(), feature("pred"), feature("atr_pct"), feature("uptrend"))


def new_account(capital: float) -> dict:
    return {"capital": capital, "cash": capital, "positions": {}, "pending": [], "trades": [], "equity": [],
            "peak": capital, "halted": False, "halted_on": None, "costs": 0.0, "last_date": None}


def _sell(acct, ticker, price, day, reason, s):
    pos = acct["positions"].pop(ticker)
    gross = pos["units"] * price
    cost = gross * cost_rates(ticker, s)[1] + s.commission
    proceeds = gross - cost
    acct["cash"] += proceeds
    acct["costs"] += cost
    acct["trades"].append({
        "ticker": ticker, "bought": pos["entry_date"], "sold": day, "spent": pos["spent"], "received": proceeds,
        "profit": proceeds - pos["spent"], "return": proceeds / pos["spent"] - 1, "reason": reason})


def _buy(acct, order, price, day, s):
    amount = min(order["amount"], acct["cash"])
    invested = (amount - s.commission) / (1 + cost_rates(order["ticker"], s)[0])
    if amount < s.min_order or invested <= 0:
        return
    acct["cash"] -= amount
    acct["costs"] += amount - invested
    acct["positions"][order["ticker"]] = {
        "units": invested / price, "entry": price, "entry_date": day, "spent": amount, "high": price,
        "atr": order["atr"], "stop": price * (1 - s.atr_stop * order["atr"]), "bars": 0,
        "last": price, "ref_date": day}


def required_edge(ticker: str, s: Settings) -> float:
    return sum(cost_rates(ticker, s)) + s.min_edge


def step(acct: dict, m: Market, i: int, s: Settings, trade: bool = True) -> None:
    """Advance one day. trade=False only makes decisions (used when an account is opened)."""
    day = m.dates[i].date().isoformat()
    pos = acct["positions"]
    if trade:
        waiting = []
        for order in sorted(acct["pending"], key=lambda o: o["side"] != "SELL"):
            j = m.col.get(order["ticker"])
            if j is not None and m.bar[i, j]:
                if order["side"] == "BUY":
                    _buy(acct, order, m.open[i, j], day, s)
                elif order["ticker"] in pos:
                    _sell(acct, order["ticker"], m.open[i, j], day, order["reason"], s)
            elif order["side"] == "SELL" or (m.dates[i] - pd.Timestamp(order["date"])).days <= ORDER_EXPIRY_DAYS:
                waiting.append(order)
        acct["pending"] = waiting
        for t in list(pos):
            j = m.col.get(t)
            if j is not None and m.bar[i, j] and m.low[i, j] <= pos[t]["stop"]:
                # A gap below the stop fills at the worse opening price.
                _sell(acct, t, min(m.open[i, j], pos[t]["stop"]), day, "Stop-loss hit", s)

    for t, p in pos.items():
        j = m.col.get(t)
        if j is not None and m.bar[i, j]:
            p["last"], p["ref_date"] = m.close[i, j], day
            p["bars"] += 1
            p["high"] = max(p["high"], p["last"])
            p["stop"] = max(p["stop"], p["high"] * (1 - s.atr_stop * p["atr"]))
    acct["pending"] = [o for o in acct["pending"] if o["side"] == "BUY" or o["ticker"] in pos]
    equity = acct["cash"] + sum(p["units"] * p["last"] for p in pos.values())
    acct["equity"].append([day, equity])
    acct["peak"] = max(acct["peak"], equity)
    if not acct["halted"] and equity <= acct["peak"] * (1 - s.max_drawdown):
        acct["halted"], acct["halted_on"] = True, day
    acct["last_date"] = day

    queued = {o["ticker"] for o in acct["pending"]}
    for t, p in pos.items():
        j = m.col.get(t)
        if j is None or not m.bar[i, j] or t in queued:
            continue
        reason = ("Forecast turned negative" if m.pred[i, j] < 0 else
                  f"Held for the {s.max_hold}-day limit" if p["bars"] >= s.max_hold else None)
        if reason:
            acct["pending"].append({"side": "SELL", "ticker": t, "date": day, "reason": reason})
    if acct["halted"]:
        acct["pending"] = [o for o in acct["pending"] if o["side"] == "SELL"]
        return
    buys = [o for o in acct["pending"] if o["side"] == "BUY"]
    slots = s.max_positions - len(pos) - len(buys)
    cash = acct["cash"] - sum(o["amount"] for o in buys)
    ranked = sorted((j for j, t in enumerate(m.tickers) if t not in pos and t not in queued and qualifies(m, i, j, s)),
                    key=lambda j: required_edge(m.tickers[j], s) - m.pred[i, j])
    for j in ranked[:max(slots, 0)]:
        loss = s.atr_stop * m.atr[i, j] + sum(cost_rates(m.tickers[j], s))
        amount = min(equity * s.risk_per_trade / loss, equity * s.max_position_pct, cash)
        if amount < max(s.min_order, 0.01) or amount <= s.commission:
            continue
        cash -= amount
        acct["pending"].append({"side": "BUY", "ticker": m.tickers[j], "date": day, "amount": amount,
                                "atr": m.atr[i, j], "reason": "Forecast exceeds trading costs in an uptrend"})


def qualifies(m: Market, i: int, j: int, s: Settings) -> bool:
    # A stop 100% or more below the price is meaningless, so skip such volatile stocks.
    return bool(m.bar[i, j] and m.uptrend[i, j] == 1 and m.pred[i, j] > required_edge(m.tickers[j], s)
                and s.atr_stop * m.atr[i, j] < 0.9)


def rebase(acct: dict, m: Market) -> None:
    """Splits and dividends rescale past adjusted prices; rescale holdings to match."""
    for t, p in acct["positions"].items():
        day = pd.Timestamp(p["ref_date"])
        if t in m.col and day in m.dates:
            k = m.close[m.dates.get_loc(day), m.col[t]] / p["last"]
            if np.isfinite(k) and k > 0:
                p["units"] /= k
                for key in ("entry", "stop", "high", "last"):
                    p[key] *= k


def stats(equity: pd.Series, capital: float) -> dict:
    daily = equity.pct_change().dropna()
    years = max((equity.index[-1] - equity.index[0]).days / 365.25, 1e-9)
    total = equity.iloc[-1] / capital  # includes the cost of the first purchases
    return {"total": total - 1, "annual": total ** (1 / years) - 1,
            "drawdown": float((equity / equity.cummax().clip(lower=capital) - 1).min()),
            "sharpe": float(daily.mean() / daily.std() * np.sqrt(252)) if daily.std() > 0 else 0.0,
            "final": float(equity.iloc[-1])}


def _hold(m: Market, start: int, tickers: list[str], s: Settings) -> pd.Series:
    cols = [m.col[t] for t in tickers]
    share = s.capital / len(cols)
    units = [(share - s.commission) / (1 + cost_rates(t, s)[0]) / m.close[start, j] for t, j in zip(tickers, cols)]
    return pd.Series(m.close[start:, cols] @ np.array(units), m.dates[start:])


def backtest(m: Market, s: Settings, index_ticker: str) -> dict | None:
    ready = np.flatnonzero(np.isfinite(m.pred).sum(axis=1) >= min(10, len(m.tickers)))
    if len(ready) < 60:
        return None
    start = ready[0]
    acct = new_account(s.capital)
    for i in range(start, len(m.dates)):
        step(acct, m, i, s, trade=i > start)
    equity = pd.Series([e[1] for e in acct["equity"]], m.dates[start:])
    curves = {"Strategy": equity}
    held = [t for t in m.tickers if np.isfinite(m.close[start, m.col[t]])]
    if held and s.capital / len(held) > s.commission:
        curves["Buy & hold all"] = _hold(m, start, held, s)
    if index_ticker in held:
        curves["World index ETF"] = _hold(m, start, [index_ticker], s)
    trades = acct["trades"]
    weekly = pd.DataFrame(curves).iloc[::-5].iloc[::-1]
    return {"stats": {k: stats(v, s.capital) for k, v in curves.items()}, "trades": len(trades), "costs": acct["costs"],
            "win_rate": sum(t["profit"] > 0 for t in trades) / len(trades) if trades else None,
            "halted_on": acct["halted_on"],
            "dates": [d.date().isoformat() for d in weekly.index],
            "curves": {k: weekly[k].round(4).tolist() for k in weekly}}
