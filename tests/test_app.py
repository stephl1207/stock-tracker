import json
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app import data, engine, model, publish
from app.engine import Market, Settings, new_account, step
from app.main import create_app
from app.service import Service
from app.universe import UNIVERSE

FREE = Settings(slippage=0, fx_fee=0, stamp_duty=0)


def market(open_, low=None, close=None, pred=None, ticker="AAPL", atr=0.02, dates=None, bar=None):
    col = lambda v: np.array(v, float).reshape(-1, 1)
    n = len(open_)
    return Market(pd.DatetimeIndex(dates) if dates else pd.bdate_range("2024-01-01", periods=n), [ticker], col(open_),
                  col(low or open_), col(close or open_), np.array(bar or [True] * n).reshape(-1, 1),
                  col(pred or [0.05] * n), col([atr] * n), col([1] * n))


def run(m, s=FREE, acct=None):
    acct = acct or new_account(s.capital)
    for i in range(len(m.dates)):
        step(acct, m, i, s, trade=i > 0)
    return acct


def test_order_fills_at_next_open_with_risk_sizing():
    acct = run(market([100, 110], close=[100, 112]))
    pos = acct["positions"]["AAPL"]
    assert pos["entry"] == 110 and pos["entry_date"] == "2024-01-02"
    assert pos["spent"] == pytest.approx(1 / 0.06)  # £1 risk over a 6% stop
    assert acct["equity"][-1][1] == pytest.approx(100 - pos["spent"] + pos["units"] * 112)


def test_gap_through_stop_fills_at_open():
    acct = run(market([100, 100, 80], low=[100, 99, 78]))
    trade = acct["trades"][0]
    assert trade["reason"] == "Stop-loss hit" and trade["return"] == pytest.approx(-0.2)


def test_costs_charged_by_market_and_kind():
    s = Settings()
    assert engine.cost_rates("AAPL", s) == pytest.approx((0.002, 0.002))
    assert engine.cost_rates("AZN.L", s) == pytest.approx((0.0055, 0.0005))
    assert engine.cost_rates("VUSA.L", s) == pytest.approx((0.0005, 0.0005))
    acct = run(market([100, 100, 100], pred=[0.05, -0.01, -0.01]), s)
    t = acct["trades"][0]
    assert t["received"] == pytest.approx(t["spent"] / 1.002 * 0.998)
    assert acct["cash"] == pytest.approx(100 + t["profit"])


def test_drawdown_halt_blocks_new_buys():
    s = FREE.model_copy(update={"max_drawdown": 0.05, "max_position_pct": 1, "risk_per_trade": 0.05})
    acct = run(market([100, 100, 50, 50, 50]), s)
    assert acct["halted"] and not acct["positions"] and not acct["pending"]


def test_buy_order_expires_if_market_stays_closed():
    dates = ["2024-01-01", "2024-01-05", "2024-01-15"]
    acct = run(market([100, 100, 100], dates=dates, bar=[True, False, False]))
    assert acct["pending"] == [] and acct["cash"] == 100


def test_split_rebase_preserves_value():
    acct = run(market([100, 100]))
    before = acct["positions"]["AAPL"]["units"] * 100
    engine.rebase(acct, market([25, 25]))
    pos = acct["positions"]["AAPL"]
    assert pos["units"] * 25 == pytest.approx(before) and pos["entry"] == 25


def test_all_returns_are_measured_from_starting_capital():
    m = market([100.0] * 80)
    m.pred = np.full((80, 1), 0.05)
    bt = engine.backtest(m, FREE.model_copy(update={"commission": 10}), "AAPL")
    assert bt["stats"]["Buy & hold all"]["total"] == pytest.approx(-0.1)
    for s in bt["stats"].values():
        assert s["final"] == pytest.approx(100 * (1 + s["total"]))


def test_predictions_do_not_use_future_data():
    prices, fx, _ = data.demo_data(date(2020, 12, 31))
    full = {t: model.to_gbp(p, fx) for t, p in list(prices.items())[:12]}
    cut = pd.Timestamp("2020-06-17")
    a = model.walk_forward({t: model.features(p) for t, p in full.items()})
    b = model.walk_forward({t: model.features(p[p.index <= cut]) for t, p in full.items()})
    a = a[a["date"] <= cut].set_index(["date", "ticker"])["pred"]
    b = b.set_index(["date", "ticker"])["pred"]
    assert b.notna().sum() > 1000
    pd.testing.assert_series_equal(a, b)


def test_model_finds_planted_signal_but_not_noise():
    rng = np.random.default_rng(0)
    idx = pd.bdate_range("2018-01-01", periods=900)

    def panel(persistence):
        feats = {}
        for k in range(12):
            drift = np.repeat(rng.choice([-1, 1], 15), 60) * persistence
            c = 100 * np.exp(np.cumsum(drift + 0.01 * rng.standard_normal(900)))
            p = pd.DataFrame({"open": c, "high": c * 1.01, "low": c * 0.99, "close": c}, idx)
            feats[f"S{k}"] = model.features(p)
        return model.evaluate(model.walk_forward(feats))

    assert panel(0.005)["t_stat"] > 3
    assert abs(panel(0)["t_stat"]) < 3


def test_clean_repairs_pence_glitch_and_drops_unfinished_bar():
    idx = pd.bdate_range("2024-01-01", periods=20)
    df = pd.DataFrame({c: 500.0 for c in data.OHLC}, idx)
    df.iloc[10] = 5.0
    out = data.clean(df, idx[-2].date())
    assert (out == 500).all().all() and out.index[-1] == idx[-2]


@pytest.mark.parametrize("now,expected", [
    (datetime(2024, 7, 10, 19, 0, tzinfo=timezone.utc), date(2024, 7, 9)),
    (datetime(2024, 7, 10, 21, 0, tzinfo=timezone.utc), date(2024, 7, 10)),
    (datetime(2024, 7, 14, 12, 0, tzinfo=timezone.utc), date(2024, 7, 12)),
])
def test_cutoff_waits_for_both_markets(now, expected):
    assert data.cutoff_date(now) == expected


def test_yahoo_failure_falls_back_to_stooq(monkeypatch, tmp_path):
    def fail(_):
        raise RuntimeError("down")
    idx = pd.bdate_range(end="2024-06-28", periods=400)
    monkeypatch.setattr(data, "yahoo", fail)
    monkeypatch.setattr(data, "stooq", lambda s: pd.DataFrame({c: 100.0 for c in data.OHLC}, idx))
    df = data.load_stock(UNIVERSE["AZN.L"], date(2024, 6, 28), tmp_path)
    assert df["source"].iloc[0] == "Stooq" and model.to_gbp(df, None)["close"].iloc[0] == 1
    with pytest.raises(data.DataError):
        data.load_stock(UNIVERSE["VUSA.L"], date(2024, 6, 28), tmp_path)


def test_yahoo_adapter(monkeypatch):
    import yfinance as yf

    class Fake:
        history_metadata = {"currency": "GBp"}

        def __init__(self, ticker): ...

        def history(self, **kw):
            idx = pd.date_range("2024-07-01", periods=2, tz="Europe/London")
            return pd.DataFrame({c: [1.0, 2.0] for c in ["Open", "High", "Low", "Close", "Volume"]}, idx)

    monkeypatch.setattr(yf, "Ticker", Fake)
    df, currency = data.yahoo("AZN.L")
    assert currency == "GBp" and list(df.index) == [pd.Timestamp("2024-07-01"), pd.Timestamp("2024-07-02")]


def test_rss_rejects_unsafe_links():
    xml = b"""<rss><channel><item><title>Good</title><link>https://a.example/1</link>
      <pubDate>Mon, 01 Jul 2024 10:00:00 GMT</pubDate></item>
      <item><title>Bad</title><link>javascript:alert(1)</link></item></channel></rss>"""
    assert [i["title"] for i in data.parse_rss(xml)] == ["Good"]


def test_paper_account_catches_up_and_survives_restart(monkeypatch, tmp_path):
    monkeypatch.setattr(data, "cutoff_date", lambda now=None: date(2024, 5, 31))
    first = Service(tmp_path, demo=True)
    first._load()
    monkeypatch.setattr(data, "cutoff_date", lambda now=None: date(2024, 6, 28))
    second = Service(tmp_path, demo=True)
    second._load()
    days = [d for d, _ in second.paper["equity"]]
    assert days[0] == "2024-05-31" and days[-1] == "2024-06-28" and len(days) == len(set(days)) == 21
    second._compute()
    assert len(second.paper["equity"]) == 21


def test_published_site_is_self_contained_and_keeps_paper_history(monkeypatch, tmp_path):
    monkeypatch.setattr(data, "cutoff_date", lambda now=None: date(2024, 5, 31))
    publish.build(Service(tmp_path / "state", demo=True), tmp_path / "site")
    monkeypatch.setattr(data, "cutoff_date", lambda now=None: date(2024, 6, 3))
    publish.build(Service(tmp_path / "state", demo=True), tmp_path / "site")
    site = tmp_path / "site"
    state = json.loads((site / "data" / "state.json").read_text())
    assert [d for d, _ in state["paper"]["equity"]] == ["2024-05-31", "2024-06-03"]
    assert all((site / "data" / "stock" / f"{s['ticker']}.json").exists() for s in state["signals"])
    html = (site / "index.html").read_text()
    assert "<html data-static" in html and '="/' not in html  # project pages live under /repo-name/
    publish.build(Service(tmp_path / "state", demo=True), site, action="reset")
    state = json.loads((site / "data" / "state.json").read_text())
    assert [d for d, _ in state["paper"]["equity"]] == ["2024-06-03"]


def test_api_protection_and_settings(tmp_path):
    service = Service(tmp_path, demo=True)
    service._load()
    client = TestClient(create_app(service), base_url="http://localhost")
    ok = {"X-Requested-With": "stock-signals"}
    state = client.get("/api/state").json()
    assert state["ready"] and len(state["signals"]) == len(UNIVERSE)
    assert client.post("/api/paper/reset").status_code == 403
    assert client.get("/api/state", headers={"host": "evil.example"}).status_code == 400
    assert client.put("/api/settings", json={"capital": -5}, headers=ok).status_code == 422
    new = client.put("/api/settings", json={"capital": 500}, headers=ok).json()
    assert new["backtest"]["curves"]["Strategy"][0] == pytest.approx(500, rel=0.1)
    assert client.get("/api/stock/NOPE").status_code == 404
