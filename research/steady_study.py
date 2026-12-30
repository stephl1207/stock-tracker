"""Choose a lower-risk rule, test it once on later years, and measure what a short live trial can show.

The filter below was fixed before looking at any later-year results for these rules: at least three
sectors, cash when the market is below its 200-day average, then the best Sharpe ratio on DESIGN years.

    python research/steady_study.py
"""
import numpy as np
import pandas as pd

import sector_study as s

data = ind, mkt, rf = s.load_daily(s.TRADABLE)
eligible = [n for n, (m, k, trend) in s.CANDIDATES.items() if k >= 3 and trend]
design = s.table(eligible, data, s.DESIGN)
winner = design.loc[eligible, "sharpe"].idxmax()
pd.options.display.width = 200
print("Design years\n", design.round(3), "\nchosen:", winner)
print("\nExam years\n", s.table([winner, "top1 12m"], data, s.EXAM).round(3))

for name in (winner, "top1 12m"):
    v, _ = s.simulate(ind, mkt, rf, s.targets(ind, mkt, s.CANDIDATES[name]), *s.EXAM)
    lead = np.log(v).diff().dropna() - np.log1p(mkt.reindex(v.index)).iloc[1:]
    week = lead.rolling(5).sum().dropna()
    year = lead.rolling(252).sum().dropna()
    need = (2 * lead.std() / lead.mean()) ** 2 / 252 if lead.mean() > 0 else np.inf
    print(f"\n{name} against the market: average weekly lead {100 * week.mean():.2f}%, normal weekly swing {100 * week.std():.2f}%, "
          f"ahead in {100 * (week > 0).mean():.0f}% of weeks and {100 * (year > 0).mean():.0f}% of years, "
          f"years needed to confirm: {need:.0f}")

# Information only: sub-periods, then 2021-12 onwards from monthly data with approximate groups.
v, _ = s.simulate(ind, mkt, rf, s.targets(ind, mkt, s.CANDIDATES[winner]), *s.EXAM)
m = (1 + mkt[s.EXAM[0]:s.EXAM[1]]).cumprod()
fall = lambda q: 100 * (q / q.cummax() - 1).min()
for a, b in [("1990", "1999"), ("2000", "2009"), ("2010", "2021")]:
    f = lambda q: f"{100 * (q[a:b].iloc[-1] / q[a:b].iloc[0] - 1):.0f}% (worst fall {fall(q[a:b]):.0f}%)"
    print(f"{a}-{b}: rule {f(v)}, market {f(m)}")

GROUPS = {"NoDur": "Agric Food Soda Beer Smoke Toys Hshld Clths Txtls Books",
          "Manuf": "Chems Rubbr Steel FabPr Mach ElcEq Aero Ships Guns Paper Boxes BldMt Trans",
          "Enrgy": "Oil Coal", "HiTec": "Hardw Softw Chips LabEq", "Telcm": "Telcm", "Shops": "Whlsl Rtail",
          "Hlth": "Hlth MedEq Drugs", "Utils": "Util",
          "Other": "Gold Mines Cnstr Meals Banks Insur RlEst Fin BusSv PerSv Fun Other"}
i49 = s.french(s.RAW + "49_Industry_Portfolios.csv", 6)
ff = s.french(s.RAW + "F-F_Research_Data_Factors.csv", 6)
approx = pd.DataFrame({g: i49[[c for c in i49 if c in names.split()]].mean(axis=1) for g, names in GROUPS.items()})
market, bills = (ff["Mkt-RF"] + ff["RF"]).reindex(approx.index), ff["RF"].reindex(approx.index)
past = (1 + approx).rolling(3).apply(np.prod, raw=True).shift(1)
level = (1 + market).cumprod()
up = (level > level.rolling(10).mean()).shift(1, fill_value=False).astype(bool)


def monthly(a, b):
    top = past.loc[a:b].rank(axis=1, ascending=False) <= 3
    w = top.mul(up.loc[a:b], axis=0) / 3
    cost = w.diff().abs().sum(axis=1) * s.TRADE_COST + w.sum(axis=1) * s.FUND_FEE / 12
    return (w * approx).sum(axis=1).loc[a:b] + (1 - w.sum(axis=1)) * bills.loc[a:b] - cost


print("\nApproximate monthly check:")
for a, b in [("1990", "2021-11"), ("2021-12", "2026-12")]:
    for label, q in (("rule", monthly(a, b)), ("market", market[a:b].dropna())):
        c = pd.concat([pd.Series([1.0]), (1 + q).cumprod()])
        print(f"  {a}..{q.index[-1]:%Y-%m} {label}: £{100 * c.iloc[-1]:.0f}, worst month-end fall {fall(c):.0f}%")
