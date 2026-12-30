"""Ties data, rules and simulator together and persists settings, news scores and paper portfolios."""
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from . import data, rotation
from .rotation import Settings
from .universe import FUNDS, MIN_FUNDS, UNIVERSE

log = logging.getLogger(__name__)
RETRY_SECONDS = 900
STUDY = json.loads((Path(__file__).parent / "study.json").read_text())


class Service:
    def __init__(self, root: Path, demo: bool = False):
        self.demo = demo
        self.dir = root / ("demo" if demo else "live")
        self.dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()  # guards results, settings and the paper portfolios
        self.busy = threading.Lock()
        self.status = {"state": "idle", "message": "", "error": None}
        self.last_attempt = 0.0
        self.loaded = None  # (cutoff, prices, fx, errors)
        self.market = self.backtest = None
        self.headlines: dict[str, list] = {}
        self.news_errors: dict[str, str] = {}
        self.checks: dict[str, str] = {}
        self.settings = Settings(**(self._read("settings.json") or {}))
        self.paper = self._read("trial.json")  # {rule: account}
        self.archive = self._read("news.json") or {}  # {day: {ticker: {"score", "count"}}}

    def _read(self, name):
        path = self.dir / name
        return json.loads(path.read_text()) if path.exists() else None

    def _write(self, name, obj):
        tmp = self.dir / (name + ".tmp")
        tmp.write_text(json.dumps(obj, default=float))
        os.replace(tmp, self.dir / name)

    def refresh(self, force: bool = False) -> bool:
        """Start a background refresh unless one is running or nothing new is expected."""
        if not force:
            current = self.loaded and self.loaded[0] == data.cutoff_date()
            if current or time.time() - self.last_attempt < RETRY_SECONDS:
                return False
        if not self.busy.acquire(blocking=False):
            return False
        self.last_attempt = time.time()
        self.status = {"state": "running", "message": "Downloading prices", "error": None}
        threading.Thread(target=self._run, daemon=True).start()
        return True

    def _run(self):
        try:
            self._load()
            self.status = {"state": "idle", "message": "", "error": None}
        except Exception as e:
            log.exception("Refresh failed")
            self.status = {"state": "idle", "message": "", "error": f"Could not update prices: {e}"}
        finally:
            self.busy.release()

    def _load(self):
        def progress(done, total):
            self.status["message"] = f"Downloading prices ({done}/{total})"

        cutoff = data.cutoff_date()
        if self.demo:
            prices, fx, errors = data.demo_data(cutoff)
        else:
            prices, fx, errors = data.load_all(cutoff, self.dir / "cache", progress)
        loaded = len(set(prices) & set(FUNDS))
        if loaded < MIN_FUNDS:
            sample = next(iter(errors.values()), "unknown reason")
            raise data.DataError(f"only {loaded} of {len(FUNDS)} sector funds loaded ({sample})")
        market = rotation.build_market(prices, fx)
        headlines, news_errors = {}, {}
        if not self.demo:
            self.status["message"] = "Reading the news"
            for t, fund in FUNDS.items():
                try:
                    headlines[t] = data.news(fund)
                except Exception as e:
                    log.warning("News failed for %s: %s", t, e)
                    news_errors[t] = "News could not be loaded."
        with self.lock:
            self.loaded, self.market = (cutoff, prices, fx, errors), market
            self.headlines, self.news_errors, self.checks = headlines, news_errors, {}
            if headlines:
                self.archive[cutoff.isoformat()] = {t: data.score_news(h, cutoff) for t, h in headlines.items()}
                self._write("news.json", self.archive)
            self._compute()
            wanted = sorted({t for a in self.paper.values() for t in a["target"] or {}})
        if not self.demo:
            self.status["message"] = "Cross-checking prices"
            checks = {t: data.cross_check(prices[t]) for t in wanted if t in prices}
            with self.lock:
                self.checks = checks

    def _compute(self):
        m, s = self.market, self.settings
        if self.paper is None:
            self.paper = {rule: rotation.new_account(s.capital, rule) for rule in rotation.RULES}
        for acct in self.paper.values():
            if acct["last_date"] is None:
                rotation.step(acct, m, len(m.dates) - 1, s, self.archive, trade=False)
            else:
                rotation.rebase(acct, m)
                for i in np.flatnonzero(m.dates > acct["last_date"]):
                    rotation.step(acct, m, i, s, self.archive)
        self._write("trial.json", self.paper)
        self.backtest = rotation.backtest(m, s)

    def update_settings(self, settings: Settings):
        with self.lock:
            self.settings = settings
            self._write("settings.json", settings.model_dump())
            if self.market is not None:
                self._compute()

    def reset_paper(self):
        with self.lock:
            self.paper, self.checks = None, {}
            (self.dir / "trial.json").unlink(missing_ok=True)
            if self.market is not None:
                self._compute()

    def resume_paper(self):
        """Lift the drawdown pause, measuring future falls from today's value."""
        with self.lock:
            for acct in (self.paper or {}).values():
                if acct["halted"]:
                    acct.update(halted=False, halted_on=None, peak=acct["equity"][-1][1], pending=bool(acct["target"]))
            if self.paper:
                self._write("trial.json", self.paper)

    def _quote(self, ticker, gbp):
        """Convert a GBP price to the currency the stock is quoted in."""
        _, prices, fx, _ = self.loaded
        currency = prices[ticker]["currency"].iloc[-1] if ticker in prices else "GBP"
        factor = {"GBp": 100, "USD": float(fx.iloc[-1])}.get(currency, 1)
        return {"value": float(gbp * factor), "currency": currency}

    def _orders(self, acct):
        """What this portfolio does at the next market open."""
        held, target = acct["positions"], acct["target"] or {}
        if not acct["pending"]:
            return {"sell": [], "buy": [], "hold": list(held), "shares": target, "pending": False}
        return {"sell": [t for t in held if t not in target], "buy": [t for t in target if t not in held and not acct["halted"]],
                "hold": [t for t in held if t in target], "shares": target, "pending": True}

    def _signals(self):
        m, orders = self.market, self._orders(self.paper["steady"])
        known = self.archive.get(self.loaded[0].isoformat(), {})
        action = {t: word.upper() for word in ("sell", "buy", "hold") for t in orders[word]}
        rows = []
        for t, fund in FUNDS.items():
            if t not in m.close:
                continue
            i = m.dates.get_loc(m.open[t].last_valid_index())
            past, year = m.short[t].iloc[i], m.momentum[t].iloc[i]
            rows.append({"ticker": t, "name": fund.name, "price": self._quote(t, m.close[t].iloc[i]),
                         "price_date": m.dates[i].date().isoformat(), "past3m": float(past) if np.isfinite(past) else None,
                         "past12m": float(year) if np.isfinite(year) else None,
                         "news": known.get(t), "action": action.get(t, "AVOID"), "check": self.checks.get(t)})
        return sorted(rows, key=lambda r: -(r["past3m"] if r["past3m"] is not None else -9))

    def snapshot(self) -> dict:
        self.refresh()
        with self.lock:
            out = {"demo": self.demo, "status": dict(self.status), "settings": self.settings.model_dump(), "ready": False}
            if self.market is None or self.paper is None:
                return out
            cutoff, prices, _, errors = self.loaded
            paper = {}
            for name, acct in self.paper.items():
                paper[name] = {**{k: acct[k] for k in ("capital", "cash", "equity", "halted", "halted_on", "costs")},
                               "orders": self._orders(acct), "trades": acct["trades"][::-1],
                               "positions": {t: {**p, "value": p["units"] * p["last"]} for t, p in acct["positions"].items()}}
            trend = self.market.trend.iloc[-1]
            out.update(ready=True, as_of=self.market.dates[-1].date().isoformat(), cutoff=cutoff.isoformat(),
                       generated=datetime.now(timezone.utc).isoformat(), errors=errors,
                       names={t: f.name for t, f in UNIVERSE.items()},
                       sources={t: p["source"].iloc[-1] for t, p in prices.items()},
                       signals=self._signals(), backtest=self.backtest, study=STUDY, paper=paper,
                       trend=float(trend) if np.isfinite(trend) else None)
            return json.loads(json.dumps(out, default=float))

    def stock(self, ticker: str) -> dict:
        with self.lock:
            if self.loaded is None or ticker not in self.loaded[1]:
                raise KeyError(ticker)
            df = self.loaded[1][ticker]
        close = df["close"]
        sma = close.rolling(200).mean()
        out = {"ticker": ticker, "name": UNIVERSE[ticker].name, "currency": df["currency"].iloc[-1],
               "dates": [d.date().isoformat() for d in df.index[-252:]], "close": close.iloc[-252:].tolist(),
               "sma200": [None if np.isnan(v) else float(v) for v in sma.iloc[-252:]], "news": [], "news_error": None}
        out["news"] = [{**n, "tone": data.tone(n["title"])} for n in self.headlines.get(ticker, [])[:12]]
        out["news_error"] = "News is turned off in demo mode." if self.demo else self.news_errors.get(ticker)
        return out
