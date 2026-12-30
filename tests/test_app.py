import json
from datetime import date, datetime, timezone

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app import data, publish, rotation
from app.main import create_app
from app.rotation import Market, Settings, new_account, step
from app.service import Service
from app.universe import FUNDS

FREE = Settings(trade_cost=0, fx_fee=0)
FUND_LIST = list(FUNDS)


def market(days, returns=None, start="2024-01-01"):
    """Flat prices, except constant daily returns per fund. Momentum is set so earlier funds rank higher."""
    idx = pd.bdate_range(start, periods=days)
    close = pd.DataFrame({t: 100 * (1 + (returns or {}).get(t, 0)) ** np.arange(days) for t in FUND_LIST}, idx)
    momentum = pd.DataFrame({t: float(-k) for k, t in enumerate(FUND_LIST)}, idx)
    return Market(idx, close.copy(), close, momentum, momentum.copy(), pd.Series(0.1, idx), set())


def run(m, s=FREE, archive=None, rule="momentum"):
    acct = new_account(s.capital, rule)
    for i in range(len(m.dates)):
        step(acct, m, i, s, archive, trade=i > 0)
    return acct


def test_buys_leader_at_next_open_and_switches_only_at_a_new_month():
    m = market(30)
    m.momentum.loc["2024-01-10":, FUND_LIST[3]] = 9.0  # new leader mid-month
    m.open.loc["2024-01-02", FUND_LIST[0]] = 110
    acct = run(m)
    assert acct["trades"][0]["bought"] == "2024-01-02" and acct["trades"][0]["sold"] == "2024-02-02"
    assert acct["trades"][0]["return"] == pytest.approx(100 / 110 - 1)
    assert list(acct["positions"]) == [FUND_LIST[3]]


def test_costs_include_currency_fee_only_for_dollar_funds():
    m = market(3)
    s = Settings(trade_cost=0.001, fx_fee=0.002, commission=1)
    assert run(m, s)["equity"][-1][1] == pytest.approx(99 / 1.001)
    m.foreign.add(FUND_LIST[0])
    assert run(m, s)["equity"][-1][1] == pytest.approx(99 / 1.003)


def test_sale_waits_for_a_trading_day_before_buying():
    m = market(30)
    m.momentum.loc["2024-02-01":, FUND_LIST[1]] = 9.0
    m.open.loc["2024-02-02":"2024-02-05", FUND_LIST[0]] = np.nan
    acct = run(m)
    assert acct["trades"][0]["sold"] == acct["positions"][FUND_LIST[1]]["since"] == "2024-02-06"
    assert acct["equity"][-1][1] == pytest.approx(100)


def test_drawdown_pauses_buying():
    m = market(30, {FUND_LIST[0]: -0.02})
    m.momentum.loc["2024-02-01":, FUND_LIST[1]] = 9.0
    acct = run(m)
    assert acct["halted"] and not acct["positions"] and acct["cash"] > 0


def test_news_only_reorders_the_top_three_and_ignores_later_or_old_scores():
    score = lambda **k: {t: {"score": k.get(f"f{i}", 0), "count": 5} for i, t in enumerate(FUND_LIST)}
    picks = lambda archive: next(iter(run(market(1, start="2024-01-10"), archive=archive, rule="news")["target"]))
    assert picks({"2024-01-10": score(f2=0.1, f5=0.9)}) == FUND_LIST[2]
    assert picks({"2024-01-11": score(f2=0.1)}) == FUND_LIST[0]
    assert picks({"2024-01-02": score(f2=0.1)}) == FUND_LIST[0]


def test_steady_holds_equal_thirds_and_rebalances_monthly():
    m = market(30, {FUND_LIST[0]: 0.01})
    m.short.loc["2024-02-01":, FUND_LIST[4]] = 9.0  # replaces the third fund
    acct = run(m, rule="steady")
    day = m.dates.get_loc(pd.Timestamp("2024-02-02"))
    value = {t: p["units"] * m.close[t].iloc[day] for t, p in acct["positions"].items()}
    assert set(value) == {FUND_LIST[0], FUND_LIST[1], FUND_LIST[4]}
    assert list(value.values()) == pytest.approx([acct["equity"][day][1] / 3] * 3)
    assert acct["cash"] == pytest.approx(0) and [t["ticker"] for t in acct["trades"]] == [FUND_LIST[2]]


def test_steady_moves_to_cash_below_trend_and_waits_when_trend_is_unknown():
    m = market(50)
    m.trend.loc["2024-02-01":] = -0.01
    acct = run(m, rule="steady")
    assert not acct["positions"] and acct["cash"] == pytest.approx(100) and len(acct["trades"]) == 3
    m.trend[:] = np.nan
    assert run(m, rule="steady")["target"] is None


def test_rebalancing_costs_balance():
    m = market(30, {FUND_LIST[0]: 0.02})
    s = Settings(trade_cost=0.01, fx_fee=0, commission=0.5)
    acct = run(m, s, rule="steady")
    paid = sum(p["spent"] - p["received"] for p in acct["positions"].values())
    assert acct["cash"] == pytest.approx(100 - paid) and acct["cash"] >= 0
    assert acct["costs"] > 3 * 0.5 + 0.9


def test_index_portfolio_buys_once_and_is_never_paused():
    m = market(60)
    m.close["VUSA.L"] = m.open["VUSA.L"] = np.linspace(100, 50, 60)
    acct = run(m, rule="index")
    assert not acct["halted"] and not acct["trades"] and acct["positions"]["VUSA.L"]["since"] == "2024-01-02"


def test_split_or_backup_fund_preserves_value():
    acct = run(market(3))
    m = market(3)
    m.close /= 4
    rotation.rebase(acct, m)
    assert acct["positions"][FUND_LIST[0]]["units"] * 25 == pytest.approx(100)


@pytest.mark.parametrize("rule", ["steady", "momentum"])
def test_backtest_does_not_use_future_data(rule):
    prices, fx, _ = data.demo_data(date(2020, 12, 31))
    cut = pd.Timestamp("2019-06-14")
    full = rotation.build_market(prices, fx)
    part = rotation.build_market({t: p[p.index <= cut] for t, p in prices.items()}, fx)

    def curve(m):
        acct = new_account(100, rule)
        for i in np.flatnonzero(m.dates <= cut)[260:]:
            step(acct, m, i, Settings())
        return acct["equity"], acct["trades"]
    assert curve(full) == curve(part) and len(curve(part)[1]) > 3


def test_late_headlines_are_not_scored():
    items = [{"title": "Oil stocks surge", "date": "2024-06-28T10:00:00+00:00"},
             {"title": "Oil stocks plunge", "date": "2024-06-29T10:00:00+00:00"}]
    assert data.score_news(items, date(2024, 6, 28)) == {"score": round(1 / 21, 4), "count": 1}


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


def test_missing_fund_uses_its_backup(monkeypatch, tmp_path):
    idx = pd.bdate_range(end="2024-06-28", periods=400)

    def fake(ticker):
        if ticker != "SXLK.L":
            raise RuntimeError("down")
        return pd.DataFrame({c: 100.0 for c in data.OHLC}, idx), "USD"
    monkeypatch.setattr(data, "yahoo", fake)
    df = data.load_fund(FUNDS["IITU.L"], date(2024, 6, 28), tmp_path)
    assert df["source"].iloc[0] == "Yahoo SXLK.L"
    assert rotation.to_gbp(df, pd.Series(1.25, idx))["close"].iloc[0] == pytest.approx(80)
    with pytest.raises(RuntimeError):
        data.load_fund(FUNDS["IESU.L"], date(2024, 6, 28), tmp_path)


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
    days = [d for d, _ in second.paper["news"]["equity"]]
    assert days[0] == "2024-05-31" and days[-1] == "2024-06-28" and len(days) == len(set(days)) == 21
    second._compute()
    assert len(second.paper["news"]["equity"]) == 21


def test_published_site_is_self_contained_and_keeps_paper_history(monkeypatch, tmp_path):
    monkeypatch.setattr(data, "cutoff_date", lambda now=None: date(2024, 5, 31))
    publish.build(Service(tmp_path / "state", demo=True), tmp_path / "site")
    monkeypatch.setattr(data, "cutoff_date", lambda now=None: date(2024, 6, 3))
    publish.build(Service(tmp_path / "state", demo=True), tmp_path / "site")
    site = tmp_path / "site"
    state = json.loads((site / "data" / "state.json").read_text())
    assert [d for d, _ in state["paper"]["steady"]["equity"]] == ["2024-05-31", "2024-06-03"]
    assert all((site / "data" / "stock" / f"{s['ticker']}.json").exists() for s in state["signals"])
    html = (site / "index.html").read_text()
    assert "<html data-static" in html and '="/' not in html  # project pages live under /repo-name/
    publish.build(Service(tmp_path / "state", demo=True), site, action="reset")
    state = json.loads((site / "data" / "state.json").read_text())
    assert [d for d, _ in state["paper"]["steady"]["equity"]] == ["2024-06-03"]


def test_api_protection_and_settings(tmp_path):
    service = Service(tmp_path, demo=True)
    service._load()
    client = TestClient(create_app(service), base_url="http://localhost")
    ok = {"X-Requested-With": "stock-signals"}
    state = client.get("/api/state").json()
    assert state["ready"] and len(state["signals"]) == len(FUNDS)
    assert client.post("/api/paper/reset").status_code == 403
    assert client.get("/api/state", headers={"host": "evil.example"}).status_code == 400
    assert client.put("/api/settings", json={"capital": -5}, headers=ok).status_code == 422
    new = client.put("/api/settings", json={"capital": 500}, headers=ok).json()
    assert new["backtest"]["curves"]["Steady"][0] == pytest.approx(500, rel=0.1)
    assert client.get("/api/stock/NOPE").status_code == 404
