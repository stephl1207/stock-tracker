"""Checks on the already-chosen rule. Nothing here is used to change it."""
import numpy as np
import pandas as pd

import sector_study as s

data = ind, mkt, rf = s.load_daily()
pd.options.display.width = 200
rule = s.CANDIDATES["top1 12m"]
tgt = s.targets(ind, mkt, rule)
v, _ = s.simulate(ind, mkt, rf, tgt, *s.EXAM)
m = (1 + mkt[s.EXAM[0]:s.EXAM[1]]).cumprod()
mv, mm = (x.resample("ME").last().pct_change().dropna() for x in (v, m))
ex = np.log1p(mv) - np.log1p(mm)
print(f"Exam: monthly log excess {ex.mean() * 1200:.1f}%/yr, t={ex.mean() / ex.std() * len(ex) ** .5:.2f}")
rng = np.random.default_rng(0)
x = ex.to_numpy()
starts = rng.integers(0, len(x) - 12, (10000, len(x) // 12 + 1))
boot = x[(starts[..., None] + np.arange(12)).reshape(10000, -1)[:, :len(x)]].mean(1) * 1200
print("95% block-bootstrap interval, %/yr:", np.percentile(boot, [2.5, 97.5]).round(1), " P(<=0):", (boot <= 0).mean())

print("\nBy period, %/yr:")
for a, b in [("1990", "1999"), ("2000", "2009"), ("2010", "2021-11"), ("2000", "2021-11")]:
    f = lambda q: 100 * ((1 + q[a:b]).prod() ** (12 / len(q[a:b])) - 1)
    print(f"  {a}-{b}: rule {f(mv):.1f}  market {f(mm):.1f}")
print("\nAll candidates on exam years (information only):")
print(s.table(s.CANDIDATES, data, s.EXAM).sort_values("per year %", ascending=False).round(2))

# After November 2021 only monthly data for 49 finer industries is available. Averaging them into the
# same ten groups is an approximation (big companies count for too little), so check it on known years.
groups = {
    "NoDur": "Agric Food Soda Beer Smoke Toys Hshld Clths Txtls Books", "Durbl": "Autos",
    "Manuf": "Chems Rubbr Steel FabPr Mach ElcEq Aero Ships Guns Paper Boxes BldMt Trans",
    "Enrgy": "Oil Coal", "HiTec": "Hardw Softw Chips LabEq", "Telcm": "Telcm", "Shops": "Whlsl Rtail",
    "Hlth": "Hlth MedEq Drugs", "Utils": "Util", "Other": "Gold Mines Cnstr Meals Banks Insur RlEst Fin BusSv PerSv Fun Other"}
i49 = s.french(s.RAW + "49_Industry_Portfolios.csv", 6)
ff = s.french(s.RAW + "F-F_Research_Data_Factors.csv", 6)
approx = pd.DataFrame({g: i49[c.split()].mean(axis=1) for g, c in groups.items()})[s.SECTORS]
print("\nMonthly data ends", approx.index[-1].date(), "factors", ff.index[-1].date())
market, tb = (ff["Mkt-RF"] + ff["RF"]).reindex(approx.index), ff["RF"].reindex(approx.index)
official = (1 + ind).resample("MS").prod() - 1


def monthly(frame, a, b):
    past = (1 + frame).rolling(12).apply(np.prod, raw=True).shift(1)
    pick = past.loc[a:b].idxmax(axis=1)
    got = pd.Series([frame.at[d, p] for d, p in pick.items()], pick.index)
    return got - (pick != pick.shift()) * 2 * s.TRADE_COST - s.FUND_FEE / 12, pick


def growth(q):
    c = (1 + q).cumprod()
    return f"£100 -> £{100 * c.iloc[-1]:.0f}, {100 * (c.iloc[-1] ** (12 / len(q)) - 1):.1f}%/yr, worst fall {100 * (c / c.cummax().clip(lower=1) - 1).min():.0f}%"


for name, frame, a, b in [("official groups", official, "1990", "2021-11"), ("approximate groups", approx, "1990", "2021-11"),
                          ("approximate groups", approx, "2021-12", "2026-12")]:
    got, pick = monthly(frame, a, b)
    print(f"{a}..{b} {name}: rule {growth(got)} | market {growth(market[a:b].dropna())}")
print("recent picks:", pick.value_counts().to_dict())

# The London funds have no separate cars/durables fund, and that group is mostly Tesla by 2020.
print("\nSensitivity to the durables group, exam years:")
level = (1 + ind).cumprod()
held = tgt[s.EXAM[0]:].idxmax(axis=1)
print("  months held:", held.value_counts().to_dict(), "\n  last picks:", held["2019-06":].to_dict())
for label, a, b in [("before the 2020 spike", "1990-01-01", "2019-12-31"), ("2020 to Nov 2021", "2020-01-01", s.EXAM[1])]:
    q, _ = s.simulate(ind, mkt, rf, tgt, a, b)
    print(f"  {label}: rule £{100 * q.iloc[-1]:.0f}, market £{100 * (1 + mkt[a:b]).prod():.0f}")
no_cars = ind.drop(columns="Durbl")
t2 = s.targets(no_cars, mkt, rule)
for label, (a, b) in {"design": s.DESIGN, "exam": s.EXAM}.items():
    q, turn = s.simulate(no_cars, mkt, rf, t2, a, b)
    print(f"  without durables, {label}:", {k: round(float(x), 2) for k, x in s.describe(q, rf, turn).items()},
          f"market £{100 * (1 + mkt[a:b]).prod():.0f}")
q, _ = s.simulate(no_cars, mkt, rf, t2, *s.EXAM)
qm = q.resample("ME").last().pct_change().dropna()
e2 = (np.log1p(qm) - np.log1p(mm)).to_numpy()
boot = e2[(starts[..., None] + np.arange(12)).reshape(10000, -1)[:, :len(e2)]].mean(1)
print(f"  without durables, exam excess {e2.mean() * 1200:.1f}%/yr, t={e2.mean() / e2.std() * len(e2) ** .5:.2f}, P(<=0)={(boot <= 0).mean():.3f}")
got, _ = monthly(approx.drop(columns="Durbl"), "2021-12", "2026-12")
print("  without durables, 2021-12 on, approximate groups:", growth(got))
