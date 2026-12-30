"""Save the long-run results shown in the app: python research/export_study.py"""
import json
from pathlib import Path

import pandas as pd

import news_study as n
import sector_study as s

data = ind, mkt, rf = s.load_daily(s.TRADABLE)
base = s.targets(ind, mkt, s.CANDIDATES["top1 12m"])
hold = pd.DataFrame({ind.index[0]: pd.Series(0.0, [*ind.columns, "MKT"])}).T.assign(MKT=1.0)


def summary(tgt, period):
    v, _ = s.simulate(ind, mkt, rf, tgt, *period)
    d = s.describe(v, rf)
    return {"final": d["£100 becomes"], "annual": d["per year %"] / 100, "drawdown": d["worst fall %"] / 100}, 100 * v


strategy, curve = summary(base, s.EXAM)
steady, scurve = summary(s.targets(ind, mkt, s.CANDIDATES["top3 3m +trend"]), s.EXAM)  # chosen in steady_study.py
market, mcurve = summary(hold, s.EXAM)
quarterly = pd.DataFrame({"Steady": scurve, "One sector": curve, "US market": mcurve}).resample("QE").last()
news = {}
for test, rules in {"A": n.mood_rules(base, ind.index), "B": n.headline_rules(base, ind)}.items():
    period = n.PERIODS[test]["design"]
    without, scores = summary(base, period)[0]["final"], {k: summary(r, period)[0]["final"] for k, r in rules.items()}
    best = max(scores, key=scores.get)
    news[test] = {"period": period, "without": without, "tried": len(rules), "best": scores[best]}
    if scores[best] > without:  # only a rule that won on the design years gets an exam
        exam = n.PERIODS[test]["exam"]
        news[test]["exam"] = {"period": exam, "without": summary(base, exam)[0]["final"], "best": summary(rules[best], exam)[0]["final"]}
out = {"exam": s.EXAM, "design": s.DESIGN, "stats": {"Steady": steady, "One sector": strategy, "US market": market},
       "dates": [d.date().isoformat() for d in quarterly.index],
       "curves": {k: quarterly[k].round(2).tolist() for k in quarterly}, "news": news,
       # From steady_study.py and robustness.py: monthly data with approximate sector groups.
       "recent": {"from": "2021-12", "to": "2026-09", "steady": 138, "one_sector": 204, "market": 172},
       # From steady_study.py: how much the lead over the market swings in a normal week.
       "week": {"swing": 0.0187, "ahead": 0.49},
       # sector_study.py exam, with the durables group left in.
       "with_durables": 11075}
(Path(__file__).parent.parent / "app" / "study.json").write_text(json.dumps(out))
print(json.dumps({k: v for k, v in out.items() if k not in ("dates", "curves")}, indent=1))
