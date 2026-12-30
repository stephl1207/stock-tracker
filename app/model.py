"""Walk-forward ridge regression forecasting the next 10 trading days' return.

A model used on day D is trained only on outcomes that were fully known before D's month began.
"""
import numpy as np
import pandas as pd

HORIZON = 10
RIDGE = 0.1
TRAIN_YEARS = 5
MIN_ROWS = 2000
FEATURES = ["mom5", "mom20", "mom60", "mom120", "trend200", "rsi14", "vol_ratio"]


def to_gbp(df: pd.DataFrame, fx: pd.Series) -> pd.DataFrame:
    out = df[["open", "high", "low", "close"]]
    currency = df["currency"].iloc[0]
    if currency == "GBp":
        return out / 100
    if currency == "USD":
        rate = fx.reindex(fx.index.union(df.index)).ffill().bfill().reindex(df.index)
        return out.div(rate, axis=0)
    return out.copy()


def features(p: pd.DataFrame) -> pd.DataFrame:
    """Per-stock features. Row t uses only bars up to t, except `label*` columns."""
    c = p["close"]
    r = np.log(c)
    d = r.diff()
    vol = d.rolling(20).std().clip(lower=1e-4)
    f = pd.DataFrame(index=p.index)
    for n in (5, 20, 60, 120):
        f[f"mom{n}"] = (r - r.shift(n)) / (vol * np.sqrt(n))
    sma = c.rolling(200).mean()
    f["trend200"] = (c / sma - 1) / (vol * np.sqrt(200))
    gain = d.clip(lower=0).ewm(alpha=1 / 14, min_periods=14).mean()
    loss = (-d.clip(upper=0)).ewm(alpha=1 / 14, min_periods=14).mean()
    f["rsi14"] = (gain / (gain + loss).clip(lower=1e-12) - 0.5) * 2
    f["vol_ratio"] = vol / vol.rolling(250, min_periods=60).mean() - 1
    prev = c.shift()
    tr = pd.concat([p["high"] - p["low"], (p["high"] - prev).abs(), (p["low"] - prev).abs()], axis=1).max(axis=1)
    f["atr_pct"] = tr.rolling(14).mean() / c
    f["uptrend"] = (c > sma).astype(float)
    f["scale"] = vol * np.sqrt(HORIZON)
    # Enter at the next open, leave HORIZON bars later: a return that could really be traded.
    o = np.log(p["open"])
    f["label"] = o.shift(-1 - HORIZON) - o.shift(-1)
    f["label_date"] = pd.Series(p.index, p.index).shift(-1 - HORIZON)
    return f


def fit(X: np.ndarray, y: np.ndarray):
    mu, sd = X.mean(0), X.std(0) + 1e-9
    Z = np.clip((X - mu) / sd, -4, 4)
    y = np.clip(y, -4, 4)
    beta = np.linalg.solve(Z.T @ Z + RIDGE * len(Z) * np.eye(Z.shape[1]), Z.T @ (y - y.mean()))
    return lambda A: np.clip((A - mu) / sd, -4, 4) @ beta + y.mean()


def walk_forward(feats: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Long table of features plus out-of-sample `pred` (expected 10-day return)."""
    panel = pd.concat([f.assign(ticker=t) for t, f in feats.items()])
    panel.index.name = "date"
    panel = panel.dropna(subset=FEATURES + ["atr_pct"]).reset_index().sort_values(["date", "ticker"])
    X = panel[FEATURES].to_numpy()
    y = (panel["label"] / panel["scale"]).to_numpy()
    known = panel["label_date"].to_numpy()
    month = panel["date"].dt.to_period("M")
    pred = np.full(len(panel), np.nan)
    for m in month.unique():
        start = m.to_timestamp()
        train = (known < start.to_datetime64()) & (known >= (start - pd.DateOffset(years=TRAIN_YEARS)).to_datetime64())
        if train.sum() < MIN_ROWS:
            continue
        rows = (month == m).to_numpy()
        pred[rows] = fit(X[train], y[train])(X[rows])
    panel["pred"] = pred * panel["scale"].to_numpy()
    return panel


def evaluate(panel: pd.DataFrame) -> dict:
    """Out-of-sample skill: rank correlation and what followed weak vs strong forecasts."""
    p = panel.dropna(subset=["pred", "label"])
    if p["date"].nunique() < 10 * HORIZON:
        return {"ic": None, "t_stat": None, "buckets": []}
    days = np.sort(p["date"].unique())[::HORIZON]  # non-overlapping outcomes
    s = p[p["date"].isin(days)]
    ranks = s.groupby("date")[["pred", "label"]].rank()
    ic = ranks.groupby(s["date"]).apply(lambda g: g["pred"].corr(g["label"]) if len(g) >= 10 else np.nan).dropna()
    if len(ic) < 5:
        return {"ic": None, "t_stat": None, "buckets": []}
    edges = np.quantile(p["pred"], [0.2, 0.4, 0.6, 0.8])
    which = np.searchsorted(edges, p["pred"])
    ret = np.exp(p["label"]) - 1
    buckets = [{"low": None if b == 0 else float(edges[b - 1]), "high": None if b == 4 else float(edges[b]),
                "avg": float(ret[which == b].mean()), "hit": float((ret[which == b] > 0).mean())}
               for b in range(5)]
    return {"ic": float(ic.mean()), "t_stat": float(ic.mean() / (ic.std() / np.sqrt(len(ic)) + 1e-12)),
            "buckets": buckets}


def bucket_for(pred: float, buckets: list[dict]) -> dict | None:
    for b in buckets:
        if b["high"] is None or pred <= b["high"]:
            return b
    return None
