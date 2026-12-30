"""Long-run test of simple rules on real US industry returns (Kenneth French data library).

The industries include every listed company, also those that later failed, so there is no
hindsight in what gets traded. Rules are compared on DESIGN years only. The winner is then run
on EXAM years. Do not edit CANDIDATES after looking at exam results: that would make them worthless.

    python research/sector_study.py design
    python research/sector_study.py exam
    python research/sector_study.py design|exam tradable
"""
import re
import sys
from io import StringIO
from itertools import product

import httpx
import numpy as np
import pandas as pd

LFS = "https://media.githubusercontent.com/media/fernando-duarte/ERP/HEAD/Input/"
RAW = "https://raw.githubusercontent.com/Racuden28/30-quant-research-projects/HEAD/17-five-factor-holdout/data/raw/"
DESIGN = ("1927-07-01", "1989-12-31")
EXAM = ("1990-01-01", "2021-11-30")
TRADE_COST = 0.001  # spread and slippage on every pound bought or sold
FUND_FEE = 0.0015  # per year
SECTORS = ["NoDur", "Durbl", "Manuf", "Enrgy", "HiTec", "Telcm", "Shops", "Hlth", "Utils", "Other"]

# No London fund matches the durables group, which is mostly Tesla by 2020. Including it made the exam
# result look far better (£11,075 instead of £3,547), so results shown to users leave it out.
TRADABLE = [c for c in SECTORS if c != "Durbl"]

# (months of past return, sectors held, go to cash when the market is below its 200-day average)
CANDIDATES = {f"top{k} {m}m{' +trend' if f else ''}": (m, k, f)
              for m, k, f in product([3, 6, 12], [1, 3, 5], [False, True])}
CANDIDATES["market +trend"] = (12, 0, True)


def french(url: str, digits: int) -> pd.DataFrame:
    """First table of a French-library file, as decimal returns."""
    text = httpx.get(url, follow_redirects=True, timeout=120).raise_for_status().text
    rows, header = [], None
    for line in text.splitlines():
        if re.match(rf"\s*\d{{{digits}}}\s*,", line):
            rows.append(line)
        elif rows:
            break
        elif line.count(",") >= 3:
            header = line
    df = pd.read_csv(StringIO("\n".join([header, *rows])), index_col=0, skipinitialspace=True)
    df.columns = [c.strip() for c in df.columns]
    df.index = pd.to_datetime(df.index.astype(str), format="%Y%m%d" if digits == 8 else "%Y%m")
    return df.where(df > -99) / 100


def load_daily(sectors=SECTORS):
    ind = french(LFS + "10_Industry_Portfolios_Daily.CSV", 8)[sectors]
    ff = french(LFS + "F-F_Research_Data_Factors_daily.CSV", 8).reindex(ind.index)
    return ind, ff["Mkt-RF"] + ff["RF"], ff["RF"]


def targets(ind, mkt, rule):
    """Weights decided at each month's last close, using only returns up to that close."""
    months, k, trend = rule
    level, mlevel = (1 + ind).cumprod(), (1 + mkt).cumprod()
    past = level / level.shift(21 * months) - 1
    up = mlevel > mlevel.rolling(200).mean()
    ends = pd.Series(ind.index, ind.index).groupby(ind.index.to_period("M")).last()
    out = {}
    for d in ends:
        w = pd.Series(0.0, [*ind.columns, "MKT"])
        if past.loc[d].notna().all() and (up[d] or not trend):
            if k:
                w[past.loc[d].nlargest(k).index] = 1 / k
            else:
                w["MKT"] = 1.0
        out[d] = w
    return pd.DataFrame(out).T


def simulate(ind, mkt, rf, tgt, start, end):
    """Orders fill at the close one day after the decision. Uninvested money earns T-bills."""
    r = ind.assign(MKT=mkt).loc[start:end]
    rf = rf.loc[start:end]
    before = tgt[tgt.index < r.index[0]]
    w = before.iloc[-1].to_numpy() if len(before) else np.zeros(r.shape[1])
    pending, value, out, turnover = None, 1 - TRADE_COST * w.sum(), [], 0.0
    decide = set(tgt.index)
    for d, day, cash in zip(r.index, r.to_numpy(), rf.to_numpy()):
        g = 1 + w @ day + (1 - w.sum()) * cash - w.sum() * FUND_FEE / 252
        w = w * (1 + day) / g
        value *= g
        if pending is not None:
            moved = np.abs(pending - w).sum()
            turnover += moved
            value *= 1 - TRADE_COST * moved
            w, pending = pending, None
        if d in decide:
            pending = tgt.loc[d].to_numpy()
        out.append(value)
    return pd.Series(out, r.index), turnover


def describe(v, rf, turnover=0.0):
    years = (v.index[-1] - v.index[0]).days / 365.25
    ret = v.pct_change().dropna()
    ex = ret - rf.reindex(ret.index)
    return {"£100 becomes": 100 * v.iloc[-1], "per year %": 100 * (v.iloc[-1] ** (1 / years) - 1),
            "worst fall %": 100 * (v / v.cummax().clip(lower=1) - 1).min(),
            "sharpe": ex.mean() / ex.std() * 252 ** 0.5, "turnover/yr": turnover / years}


def table(names, data, period):
    ind, mkt, rf = data
    rows = {}
    for n in names:
        v, t = simulate(ind, mkt, rf, targets(ind, mkt, CANDIDATES[n]), *period)
        rows[n] = describe(v, rf, t)
    hold = pd.DataFrame({ind.index[0]: pd.Series(0.0, [*ind.columns, "MKT"])}).T
    hold["MKT"] = 1.0
    v, _ = simulate(ind, mkt, rf, hold, *period)
    rows["HOLD MARKET"] = describe(v, rf)
    return pd.DataFrame(rows).T


def choose(t):
    ok = t[(t["worst fall %"] > t.loc["HOLD MARKET", "worst fall %"])].drop("HOLD MARKET", errors="ignore")
    return ok["per year %"].idxmax()


if __name__ == "__main__":
    data = load_daily(TRADABLE if "tradable" in sys.argv else SECTORS)
    design = table(CANDIDATES, data, DESIGN)
    winner = choose(design)
    pd.options.display.width = 200
    if "exam" in sys.argv:
        print(f"Exam {EXAM} for {winner}, chosen on {DESIGN}\n", table([winner], data, EXAM).round(2))
    else:
        print(design.sort_values("per year %", ascending=False).round(2), "\nchosen:", winner)
