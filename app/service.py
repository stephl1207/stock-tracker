"""Ties data, model and simulator together and persists settings and the paper account."""
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from . import data, engine, model
from .engine import Settings
from .universe import INDEX_BENCHMARK, UNIVERSE

log = logging.getLogger(__name__)
RETRY_SECONDS = 900


class Service:
    def __init__(self, root: Path, demo: bool = False):
        self.demo = demo
        self.dir = root / ("demo" if demo else "live")
        self.dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()  # guards results, settings and the paper account
        self.busy = threading.Lock()
        self.status = {"state": "idle", "message": "", "error": None}
        self.last_attempt = 0.0
        self.loaded = None  # (cutoff, prices, fx, errors)
        self.market = self.panel = self.result = None
        self.checks: dict[str, str] = {}
        self.settings = Settings(**(self._read("settings.json") or {}))
        self.paper = self._read("paper.json")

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
        if len(prices) < 10:
            sample = next(iter(errors.values()), "unknown reason")
            raise data.DataError(f"only {len(prices)} of {len(UNIVERSE)} stocks loaded ({sample})")
        self.status["message"] = "Training and testing the model"
        gbp = {t: model.to_gbp(p, fx) for t, p in prices.items()}
        panel = model.walk_forward({t: model.features(p) for t, p in gbp.items()})
        market = engine.build_market(gbp, panel)
        with self.lock:
            self.loaded, self.panel, self.market = (cutoff, prices, fx, errors), panel, market
            self.checks = {}
            self._compute()
            buys = [o["ticker"] for o in self.paper["pending"] if o["side"] == "BUY"]
        if not self.demo:
            self.status["message"] = "Cross-checking prices"
            checks = {t: data.cross_check(UNIVERSE[t], prices[t]) for t in buys if t in prices}
            with self.lock:
                self.checks = checks

    def _compute(self):
        m, s = self.market, self.settings
        if self.paper is None:
            self.paper = engine.new_account(s.capital)
        if self.paper["last_date"] is None:
            engine.step(self.paper, m, len(m.dates) - 1, s, trade=False)
        else:
            engine.rebase(self.paper, m)
            for i in np.flatnonzero(m.dates > self.paper["last_date"]):
                engine.step(self.paper, m, i, s)
        self._write("paper.json", self.paper)
        skill = model.evaluate(self.panel)
        self.result = {"skill": skill, "backtest": engine.backtest(m, s, INDEX_BENCHMARK)}

    def update_settings(self, settings: Settings):
        with self.lock:
            self.settings = settings
            self._write("settings.json", settings.model_dump())
            if self.market is not None:
                self._compute()

    def reset_paper(self):
        with self.lock:
            self.paper, self.checks = None, {}
            (self.dir / "paper.json").unlink(missing_ok=True)
            if self.market is not None:
                self._compute()

    def resume_paper(self):
        """Lift the drawdown halt, measuring future drawdown from today's value."""
        with self.lock:
            if self.paper and self.paper["halted"]:
                self.paper.update(halted=False, halted_on=None, peak=self.paper["equity"][-1][1])
                self._write("paper.json", self.paper)

    def _quote(self, ticker, gbp):
        """Convert a GBP price to the currency the stock is quoted in."""
        _, prices, fx, _ = self.loaded
        currency = prices[ticker]["currency"].iloc[-1] if ticker in prices else "GBP"
        factor = {"GBp": 100, "USD": float(fx.iloc[-1])}.get(currency, 1)
        return {"value": float(gbp * factor), "currency": currency}

    def _signals(self):
        m, s, acct = self.market, self.settings, self.paper
        pending = {o["ticker"]: o for o in acct["pending"]}
        rows = []
        for t, j in m.col.items():
            i = int(np.flatnonzero(m.bar[:, j])[-1])
            pred, close = m.pred[i, j], m.close[i, j]
            order, pos = pending.get(t), acct["positions"].get(t)
            need = engine.required_edge(t, s)
            row = {"ticker": t, "name": UNIVERSE[t].name, "market": UNIVERSE[t].market, "kind": UNIVERSE[t].kind,
                   "price": self._quote(t, close), "price_date": m.dates[i].date().isoformat(),
                   "forecast": float(pred) if np.isfinite(pred) else None,
                   "cost": sum(engine.cost_rates(t, s)), "amount": None, "stop": None,
                   "past": model.bucket_for(pred, self.result["skill"]["buckets"]) if np.isfinite(pred) else None,
                   "check": self.checks.get(t)}
            if order and order["side"] == "SELL":
                row.update(action="SELL", reason=order["reason"])
            elif order:
                row.update(action="BUY", reason=order["reason"], amount=order["amount"],
                           stop=self._quote(t, close * (1 - s.atr_stop * order["atr"])))
            elif pos:
                row.update(action="HOLD", reason="In the paper portfolio; no exit rule triggered",
                           stop=self._quote(t, pos["stop"]))
            elif not np.isfinite(pred):
                row.update(action="AVOID", reason="Not enough history to forecast")
            elif engine.qualifies(m, i, j, s):
                why = ("Buying is paused by the drawdown limit" if acct["halted"]
                       else "Qualifies, but position or cash limits are used up")
                row.update(action="WATCH", reason=why)
            elif pred <= need:
                row.update(action="AVOID", reason="Forecast does not cover trading costs")
            else:
                row.update(action="AVOID", reason="Price is below its 200-day average, or too volatile")
            rows.append(row)
        order = ["SELL", "BUY", "HOLD", "WATCH", "AVOID"]
        return sorted(rows, key=lambda r: (order.index(r["action"]), -(r["forecast"] if r["forecast"] is not None else -9)))

    def _verdict(self):
        skill, bt = self.result["skill"], self.result["backtest"]
        if not bt or skill["t_stat"] is None:
            return {"edge": False, "text": "There is not enough history to judge this strategy."}
        others = {k: v["total"] for k, v in bt["stats"].items() if k != "Strategy"}
        beats = all(bt["stats"]["Strategy"]["total"] > v for v in others.values())
        if skill["t_stat"] > 2 and beats:
            return {"edge": True, "text": "Forecasts showed some skill and beat buy-and-hold in the past, after "
                    "costs. This may not continue, and today's stock list flatters past results."}
        why = []
        if skill["t_stat"] <= 2:
            why.append("its forecasts were not reliably better than chance")
        if not beats:
            why.append("it did not beat simply buying and holding")
        return {"edge": False, "text": f"No proven edge: in historical testing, {' and '.join(why)}. "
                "Treat these signals as an experiment."}

    def snapshot(self) -> dict:
        self.refresh()
        with self.lock:
            out = {"demo": self.demo, "status": dict(self.status), "settings": self.settings.model_dump(), "ready": False}
            if self.result is None:
                return out
            cutoff, prices, _, errors = self.loaded
            acct = self.paper
            positions = [{"ticker": t, "name": UNIVERSE[t].name if t in UNIVERSE else t,
                          "since": p["entry_date"], "spent": p["spent"], "value": p["units"] * p["last"],
                          "stop": self._quote(t, p["stop"]), "days": p["bars"],
                          "missing": t not in self.market.col} for t, p in acct["positions"].items()]
            out.update(ready=True, as_of=self.market.dates[-1].date().isoformat(), cutoff=cutoff.isoformat(),
                       generated=datetime.now(timezone.utc).isoformat(), errors=errors, verdict=self._verdict(),
                       sources={t: p["source"].iloc[-1] for t, p in prices.items()},
                       signals=self._signals(), skill=self.result["skill"], backtest=self.result["backtest"],
                       paper={**{k: acct[k] for k in ("capital", "cash", "equity", "halted", "halted_on", "costs")},
                              "trades": acct["trades"][::-1], "positions": positions})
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
        if self.demo:
            out["news_error"] = "News is turned off in demo mode."
        else:
            try:
                out["news"] = data.news(UNIVERSE[ticker])
            except Exception as e:
                log.warning("News failed for %s: %s", ticker, e)
                out["news_error"] = "News could not be loaded."
        return out
