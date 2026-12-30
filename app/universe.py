"""Tradable universe. Edit these lists to change what the app analyses."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Stock:
    ticker: str
    name: str
    market: str  # "US" or "UK"
    kind: str = "share"  # "share" or "etf"; UK ETFs are exempt from stamp duty


_US = {
    "AAPL": "Apple", "MSFT": "Microsoft", "NVDA": "NVIDIA", "AMZN": "Amazon",
    "GOOGL": "Alphabet", "META": "Meta Platforms", "AVGO": "Broadcom", "TSLA": "Tesla",
    "JPM": "JPMorgan Chase", "V": "Visa", "UNH": "UnitedHealth", "XOM": "Exxon Mobil",
    "JNJ": "Johnson & Johnson", "PG": "Procter & Gamble", "HD": "Home Depot",
    "COST": "Costco", "KO": "Coca-Cola", "PEP": "PepsiCo", "WMT": "Walmart",
    "DIS": "Walt Disney", "INTC": "Intel", "CSCO": "Cisco", "PFE": "Pfizer",
    "BA": "Boeing", "CAT": "Caterpillar",
}
_UK = {
    "AZN.L": "AstraZeneca", "SHEL.L": "Shell", "HSBA.L": "HSBC", "ULVR.L": "Unilever",
    "BP.L": "BP", "GSK.L": "GSK", "RIO.L": "Rio Tinto", "DGE.L": "Diageo",
    "BATS.L": "British American Tobacco", "REL.L": "RELX", "LLOY.L": "Lloyds Banking Group",
    "BARC.L": "Barclays", "TSCO.L": "Tesco", "VOD.L": "Vodafone", "RR.L": "Rolls-Royce",
    "BA.L": "BAE Systems", "NG.L": "National Grid",
}
# London-listed UCITS ETFs: UK retail brokers generally cannot sell US-domiciled ETFs like SPY.
_ETF = {
    "VUSA.L": "Vanguard S&P 500 ETF", "ISF.L": "iShares FTSE 100 ETF",
    "EQQQ.L": "Invesco Nasdaq-100 ETF", "VWRL.L": "Vanguard All-World ETF",
    "VMID.L": "Vanguard FTSE 250 ETF",
}
INDEX_BENCHMARK = "VWRL.L"

UNIVERSE = {
    **{t: Stock(t, n, "US") for t, n in _US.items()},
    **{t: Stock(t, n, "UK") for t, n in _UK.items()},
    **{t: Stock(t, n, "UK", "etf") for t, n in _ETF.items()},
}
