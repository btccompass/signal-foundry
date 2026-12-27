"""Collectors. Each returns a daily/weekly/monthly pandas Series. One failing source never stops the rest."""
import csv, io, os, time
from concurrent.futures import ThreadPoolExecutor
import numpy as np, pandas as pd, requests
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"}

def get(url, tries=3):
    err = None
    for i in range(tries):
        try:
            # FRED stalls cloud servers that pose as a browser, so it gets a plain request
            r = requests.get(url, headers={} if "stlouisfed" in url else UA, timeout=15)
            if r.status_code == 200: return r
            err = f"HTTP {r.status_code}"
            if r.status_code not in (418, 429, 500, 502, 503, 504): break
        except requests.RequestException as e: err = type(e).__name__
        if i < tries - 1: time.sleep(2 * (i + 1))
    raise RuntimeError(err)

def _series(pairs):
    s = pd.Series({pd.Timestamp(a).normalize(): float(b) for a, b in pairs if b not in ("", ".", None)}, dtype=float)
    s.index = pd.DatetimeIndex(s.index); return s[np.isfinite(s)].sort_index()

def fred(sid):
    rows = list(csv.reader(io.StringIO(get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}").text)))
    return _series((r[0], r[1]) for r in rows[1:] if len(r) > 1)

def explore21(name, col):
    d = pd.read_csv(io.StringIO(get(f"https://charts.explore21.com/data/{name}.csv").text))
    return _series(zip(d["date"], d[col])) if col in d else (_ for _ in ()).throw(RuntimeError(f"column {col} missing"))

def fear_greed():
    j = get("https://api.alternative.me/fng/?limit=0").json()["data"]
    return _series((pd.Timestamp(int(x["timestamp"]), unit="s"), x["value"]) for x in j)

def okx_funding():
    j = get("https://www.okx.com/api/v5/public/funding-rate-history?instId=BTC-USDT-SWAP&limit=100").json()["data"]
    s = pd.Series({pd.Timestamp(int(x["fundingTime"]), unit="ms"): float(x["fundingRate"]) * 100 for x in j}).sort_index()
    return s.resample("D").mean().dropna()

def okx_oi():
    x = get("https://www.okx.com/api/v5/public/open-interest?instType=SWAP&instId=BTC-USDT-SWAP").json()["data"][0]
    return _series([(pd.Timestamp(int(x["ts"]), unit="ms"), x["oiCcy"])])

def dvol():
    now = int(time.time() * 1000)
    j = get(f"https://www.deribit.com/api/v2/public/get_volatility_index_data?currency=BTC&start_timestamp={now-900*86400000}&end_timestamp={now}&resolution=1D").json()
    return _series((pd.Timestamp(r[0], unit="ms"), r[4]) for r in j["result"]["data"])

def stablecoins():
    j = get("https://stablecoins.llama.fi/stablecoincharts/all").json()
    return _series((pd.Timestamp(int(x["date"]), unit="s"), x["totalCirculatingUSD"]["peggedUSD"] / 1e9) for x in j)

def btc_volume():
    """Dollar volume on Binance, finished weeks only, in $bn."""
    j = get("https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=1w&limit=80").json()
    return _series((pd.Timestamp(k[0], unit="ms") + pd.Timedelta(days=6), float(k[7]) / 1e9) for k in j if k[6] < time.time() * 1000)

def btc_price(since, now):
    """Completed UTC days only. Three independent sources, in order."""
    start = pd.Timestamp(since); today = now.normalize()
    def binance():
        j = get(f"https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=1d&limit=1000&startTime={int(start.timestamp()*1000)}").json()
        return _series((pd.Timestamp(k[0], unit="ms"), k[4]) for k in j)
    def coinbase():
        a = max(start, today - pd.Timedelta(days=295))
        j = get(f"https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=86400&start={a:%Y-%m-%d}&end={today:%Y-%m-%d}").json()
        return _series((pd.Timestamp(k[0], unit="s"), k[4]) for k in j)
    for name, f in (("binance", binance), ("coinbase", coinbase), ("explore21", lambda: explore21("bitcoin-price", "btc_close_usd").loc[start:])):
        try:
            s = f(); s = s[s.index < today]
            if len(s): return name, s
        except Exception as e: print(f"price source {name} failed: {e}")
    raise RuntimeError("all price sources failed")

# metric: (label, unit, source, url, days before it counts as stale, function)
E21, F = "https://charts.explore21.com/", "https://fred.stlouisfed.org/series/"
METRICS = {
 "mvrv": ("MVRV ratio", "x", "Explore21", E21, 3, lambda: explore21("bitcoin-mvrv-ratio", "mvrv_ratio")),
 "mvrv_z": ("MVRV Z-Score", "", "Explore21", E21, 3, lambda: explore21("bitcoin-mvrv-z-score", "mvrv_z_score")),
 "realized_price": ("Realised price", "$", "Explore21", E21, 3, lambda: explore21("bitcoin-realized-price", "realized_price_usd")),
 "puell": ("Puell Multiple", "x", "Explore21", E21, 3, lambda: explore21("bitcoin-puell-multiple", "puell_multiple")),
 "fear_greed": ("Fear & Greed", "/100", "Alternative.me", "https://alternative.me/crypto/fear-and-greed-index/", 2, fear_greed),
 "funding": ("Perpetual funding, daily mean of 8h rates", "%", "OKX", "https://www.okx.com/", 2, okx_funding),
 "open_interest": ("Open interest (OKX perpetual)", "BTC", "OKX", "https://www.okx.com/", 2, okx_oi),
 "dvol": ("Implied volatility (DVOL)", "", "Deribit", "https://www.deribit.com/", 3, dvol),
 "stablecoins": ("Stablecoin supply", "$bn", "DefiLlama", "https://defillama.com/stablecoins", 3, stablecoins),
 "fed_funds": ("Fed funds rate", "%", "FRED", F + "DFF", 7, lambda: fred("DFF")),
 "us10y": ("10-year Treasury yield", "%", "FRED", F + "DGS10", 7, lambda: fred("DGS10")),
 "real10y": ("10-year real yield", "%", "FRED", F + "DFII10", 7, lambda: fred("DFII10")),
 "curve": ("10y minus 2y yield", "pp", "FRED", F + "T10Y2Y", 7, lambda: fred("T10Y2Y")),
 "dollar": ("Broad dollar index", "", "FRED", F + "DTWEXBGS", 10, lambda: fred("DTWEXBGS")),
 "hy_spread": ("High-yield credit spread", "pp", "FRED", F + "BAMLH0A0HYM2", 7, lambda: fred("BAMLH0A0HYM2")),
 "fed_assets": ("Fed balance sheet", "$bn", "FRED", F + "WALCL", 14, lambda: fred("WALCL") / 1000),
 "tga": ("Treasury cash balance", "$bn", "FRED", F + "WDTGAL", 14, lambda: fred("WDTGAL") / 1000),
 "rrp": ("Fed reverse repo", "$bn", "FRED", F + "RRPONTSYD", 7, lambda: fred("RRPONTSYD")),
 "m2": ("US M2 money supply", "$bn", "FRED", F + "WM2NS", 45, lambda: fred("WM2NS")),
 "cpi": ("US CPI index", "", "FRED", F + "CPIAUCSL", 75, lambda: fred("CPIAUCSL")),
 "us2y": ("2-year Treasury yield", "%", "FRED", F + "DGS2", 7, lambda: fred("DGS2")),
 "conditions": ("Financial conditions index", "", "FRED", F + "NFCI", 14, lambda: fred("NFCI")),
 "claims": ("New jobless claims", "", "FRED", F + "ICSA", 14, lambda: fred("ICSA")),
 "unemployment": ("Unemployment rate", "%", "FRED", F + "UNRATE", 75, lambda: fred("UNRATE")),
 "ecb": ("European Central Bank balance sheet", "€bn", "FRED", F + "ECBASSETSW", 21, lambda: fred("ECBASSETSW") / 1000),
 "boj": ("Bank of Japan balance sheet", "¥bn", "FRED", F + "JPNASSETS", 75, lambda: fred("JPNASSETS") / 10),
 "eurusd": ("Dollars per euro", "", "FRED", F + "DEXUSEU", 14, lambda: fred("DEXUSEU")),
 "usdjpy": ("Yen per dollar", "", "FRED", F + "DEXJPUS", 14, lambda: fred("DEXJPUS")),
 "volume": ("Weekly trading volume on Binance", "$bn", "Binance", "https://www.binance.com/en/trade/BTC_USDT", 9, btc_volume),
 "sp500": ("S&P 500", "", "FRED", F + "SP500", 7, lambda: fred("SP500")),
}
FEEDS = {"Federal Reserve": "https://www.federalreserve.gov/feeds/press_monetary.xml",
         "Glassnode Insights": "https://insights.glassnode.com/rss/", "CoinDesk": "https://www.coindesk.com/arc/outboundfeeds/rss/"}

def collect_all():
    got, status = {}, {}
    def one(k):
        try:
            s = METRICS[k][5]()
            if not len(s): raise RuntimeError("no rows")
            return s, "ok"
        except Exception as e: return None, f"failed: {str(e)[:80]}"
    with ThreadPoolExecutor(4) as pool:
        for k, (s, msg) in zip(METRICS, pool.map(one, METRICS)):
            status[k] = msg
            if s is not None: got[k] = s
    if {"fed_assets", "tga", "rrp"} <= got.keys():
        j = pd.concat([got["fed_assets"], got["tga"], got["rrp"]], axis=1).ffill().dropna()
        got["net_liquidity"] = j.iloc[:, 0] - j.iloc[:, 1] - j.iloc[:, 2]; status["net_liquidity"] = "ok"
    return got, status

def headlines(n=5):
    """Titles and links only. Headlines are never used as evidence in the thesis."""
    out = []
    for name, url in FEEDS.items():
        try:
            for it in list(ET.fromstring(get(url, 1).content).iter("item"))[:n]:
                out.append(dict(source=name, title=(it.findtext("title") or "").strip()[:200], link=(it.findtext("link") or "").strip(), published=it.findtext("pubDate")))
        except Exception as e: print(f"feed {name} failed: {e}")
    return out
