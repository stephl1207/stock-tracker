"""What the app can buy: one London-listed fund for each US stock market sector.

`backup` tracks the same sector from another provider and is used if the first has no prices.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Fund:
    ticker: str
    name: str
    backup: str | None
    news: str  # Google News search


_FUNDS = [
    Fund("IITU.L", "US Technology", "SXLK.L", '"tech stocks"'),
    Fund("IUCM.L", "US Communication", "SXLC.L", '"communication services stocks" OR "media stocks" OR "telecom stocks"'),
    Fund("ICDU.L", "US Consumer Discretionary", "SXLY.L", '"consumer discretionary stocks" OR "retail stocks"'),
    Fund("ICSU.L", "US Consumer Staples", "SXLP.L", '"consumer staples stocks" OR "food stocks"'),
    Fund("IESU.L", "US Energy", "SXLE.L", '"energy stocks" OR "oil stocks"'),
    Fund("UIFS.L", "US Financials", "SXLF.L", '"bank stocks" OR "financial stocks"'),
    Fund("IHCU.L", "US Health Care", "SXLV.L", '"healthcare stocks" OR "pharma stocks"'),
    Fund("IISU.L", "US Industrials", "SXLI.L", '"industrial stocks" OR "defense stocks"'),
    Fund("IMSU.L", "US Materials", "SXLB.L", '"materials stocks" OR "mining stocks" OR "chemical stocks"'),
    Fund("IUSU.L", "US Utilities", "SXLU.L", '"utility stocks" OR "utilities stocks"'),
]
INDEX = Fund("VUSA.L", "Vanguard S&P 500 (whole US market)", None, '"S&P 500"')
FUNDS = {f.ticker: f for f in _FUNDS}
UNIVERSE = {**FUNDS, INDEX.ticker: INDEX}
MIN_FUNDS = 8
