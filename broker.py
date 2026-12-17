import json
import logging
import urllib.parse
import urllib.request
import uuid
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Dict, Any, Optional, Tuple, List

logger = logging.getLogger("broker")
logging.getLogger("yfinance").setLevel(logging.CRITICAL)

try:
    from growwapi import GrowwAPI
    HAS_GROWW_SDK = True
except ImportError:
    HAS_GROWW_SDK = False

try:
    import pyotp
    HAS_PYOTP = True
except ImportError:
    HAS_PYOTP = False

try:
    import yfinance as yf
    HAS_YFINANCE = True
except ImportError:
    HAS_YFINANCE = False

# DB import for auto-saving refreshed tokens (lazy to avoid circular import)
_db_module = None
def _get_db():
    global _db_module
    if _db_module is None:
        try:
            import database
            _db_module = database
        except Exception:
            pass
    return _db_module

_quote_cache: Dict[str, Dict[str, Any]] = {}
_last_fetch_time: Dict[str, float] = {}

def _default_quote(cache_key: str) -> Dict[str, Any]:
    is_bees = "BEES" in cache_key
    ltp = 649.60 if is_bees else 62585.35
    return {
        "ltp": ltp,
        "day_high": ltp,
        "day_low": ltp,
        "prev_close": ltp,
        "pct_change": 0.0,
        "trend": "UP"
    }

US_KNOWN_TICKERS = {
    "SPY", "QQQ", "DIA", "IWM", "VOO", "VTI",
    "AAPL", "MSFT", "NVDA", "GOOGL", "GOOG", "AMZN", "META", "TSLA",
    "NFLX", "AMD", "AVGO", "INTC", "ORCL", "CRM", "ADBE", "CSCO", "QCOM",
    "JPM", "BAC", "V", "MA", "GS", "BRK-B", "PYPL", "COIN",
    "WMT", "COST", "KO", "PEP", "MCD", "NKE", "DIS", "SBUX",
    "UNH", "JNJ", "LLY", "PFE", "XOM", "CVX", "BA", "CAT",
    "PLTR", "UBER", "ABNB", "SNOW", "ARM", "TSM", "BABA", "SMCI"
}

INDIAN_STOCK_CATALOG = [
    {"symbol": "BANKBEES", "name": "Nippon India ETF Bank BeES", "category": "ETF", "yf": "BANKBEES.NS", "fallback": 649.60},
    {"symbol": "NIFTYBEES", "name": "Nippon India ETF Nifty 50 BeES", "category": "ETF", "yf": "NIFTYBEES.NS", "fallback": 278.50},
    {"symbol": "GOLDBEES", "name": "Nippon India ETF Gold BeES", "category": "ETF", "yf": "GOLDBEES.NS", "fallback": 63.80},
    {"symbol": "SILVERBEES", "name": "Nippon India Silver ETF", "category": "ETF", "yf": "SILVERBEES.NS", "fallback": 89.40},
    {"symbol": "ITBEES", "name": "Nippon India ETF Nifty IT", "category": "ETF", "yf": "ITBEES.NS", "fallback": 44.20},
    {"symbol": "JUNIORBEES", "name": "Nippon India ETF Nifty Next 50", "category": "ETF", "yf": "JUNIORBEES.NS", "fallback": 745.00},
    {"symbol": "RELIANCE", "name": "Reliance Industries Ltd", "category": "NSE Stock", "yf": "RELIANCE.NS", "fallback": 1295.00},
    {"symbol": "TCS", "name": "Tata Consultancy Services", "category": "NSE Stock", "yf": "TCS.NS", "fallback": 4120.00},
    {"symbol": "HDFCBANK", "name": "HDFC Bank Ltd", "category": "NSE Stock", "yf": "HDFCBANK.NS", "fallback": 1745.00},
    {"symbol": "ICICIBANK", "name": "ICICI Bank Ltd", "category": "NSE Stock", "yf": "ICICIBANK.NS", "fallback": 1290.00},
    {"symbol": "INFY", "name": "Infosys Ltd", "category": "NSE Stock", "yf": "INFY.NS", "fallback": 1865.00},
    {"symbol": "SBIN", "name": "State Bank of India", "category": "NSE Stock", "yf": "SBIN.NS", "fallback": 835.00},
    {"symbol": "BHARTIARTL", "name": "Bharti Airtel Ltd", "category": "NSE Stock", "yf": "BHARTIARTL.NS", "fallback": 1620.00},
    {"symbol": "ITC", "name": "ITC Ltd", "category": "NSE Stock", "yf": "ITC.NS", "fallback": 475.00},
    {"symbol": "LT", "name": "Larsen & Toubro Ltd", "category": "NSE Stock", "yf": "LT.NS", "fallback": 3620.00},
    {"symbol": "BAJFINANCE", "name": "Bajaj Finance Ltd", "category": "NSE Stock", "yf": "BAJFINANCE.NS", "fallback": 6850.00},
    {"symbol": "TATASTEEL", "name": "Tata Steel Ltd", "category": "NSE Stock", "yf": "TATASTEEL.NS", "fallback": 146.50},
    {"symbol": "AXISBANK", "name": "Axis Bank Ltd", "category": "NSE Stock", "yf": "AXISBANK.NS", "fallback": 1155.00},
    {"symbol": "KOTAKBANK", "name": "Kotak Mahindra Bank", "category": "NSE Stock", "yf": "KOTAKBANK.NS", "fallback": 1765.00},
    {"symbol": "SUNPHARMA", "name": "Sun Pharma Industries", "category": "NSE Stock", "yf": "SUNPHARMA.NS", "fallback": 1810.00},
    {"symbol": "MARUTI", "name": "Maruti Suzuki India", "category": "NSE Stock", "yf": "MARUTI.NS", "fallback": 11250.00},
    {"symbol": "WIPRO", "name": "Wipro Ltd", "category": "NSE Stock", "yf": "WIPRO.NS", "fallback": 295.00},
    {"symbol": "ADANIENT", "name": "Adani Enterprises Ltd", "category": "NSE Stock", "yf": "ADANIENT.NS", "fallback": 2480.00},
    {"symbol": "HINDUNILVR", "name": "Hindustan Unilever Ltd", "category": "NSE Stock", "yf": "HINDUNILVR.NS", "fallback": 2490.00},
    {"symbol": "HCLTECH", "name": "HCL Technologies Ltd", "category": "NSE Stock", "yf": "HCLTECH.NS", "fallback": 1840.00},
    {"symbol": "TECHM", "name": "Tech Mahindra Ltd", "category": "NSE Stock", "yf": "TECHM.NS", "fallback": 1685.00},
    {"symbol": "TITAN", "name": "Titan Company Ltd", "category": "NSE Stock", "yf": "TITAN.NS", "fallback": 3320.00},
    {"symbol": "ASIANPAINT", "name": "Asian Paints Ltd", "category": "NSE Stock", "yf": "ASIANPAINT.NS", "fallback": 2450.00},
    {"symbol": "NTPC", "name": "NTPC Ltd", "category": "NSE Stock", "yf": "NTPC.NS", "fallback": 365.00},
    {"symbol": "POWERGRID", "name": "Power Grid Corporation of India", "category": "NSE Stock", "yf": "POWERGRID.NS", "fallback": 325.00},
    {"symbol": "ONGC", "name": "Oil & Natural Gas Corporation", "category": "NSE Stock", "yf": "ONGC.NS", "fallback": 260.00},
    {"symbol": "COALINDIA", "name": "Coal India Ltd", "category": "NSE Stock", "yf": "COALINDIA.NS", "fallback": 415.00},
    {"symbol": "JSWSTEEL", "name": "JSW Steel Ltd", "category": "NSE Stock", "yf": "JSWSTEEL.NS", "fallback": 965.00},
    {"symbol": "HINDALCO", "name": "Hindalco Industries Ltd", "category": "NSE Stock", "yf": "HINDALCO.NS", "fallback": 665.00},
    {"symbol": "M&M", "name": "Mahindra & Mahindra Ltd", "category": "NSE Stock", "yf": "M&M.NS", "fallback": 2980.00},
    {"symbol": "BAJAJ-AUTO", "name": "Bajaj Auto Ltd", "category": "NSE Stock", "yf": "BAJAJ-AUTO.NS", "fallback": 9100.00},
    {"symbol": "EICHERMOT", "name": "Eicher Motors Ltd", "category": "NSE Stock", "yf": "EICHERMOT.NS", "fallback": 4890.00},
    {"symbol": "ULTRACEMCO", "name": "UltraTech Cement Ltd", "category": "NSE Stock", "yf": "ULTRACEMCO.NS", "fallback": 11200.00},
    {"symbol": "DRREDDY", "name": "Dr. Reddy's Laboratories", "category": "NSE Stock", "yf": "DRREDDY.NS", "fallback": 1220.00},
    {"symbol": "CIPLA", "name": "Cipla Ltd", "category": "NSE Stock", "yf": "CIPLA.NS", "fallback": 1520.00},
    {"symbol": "TRENT", "name": "Trent Ltd (Tata Retail)", "category": "NSE Stock", "yf": "TRENT.NS", "fallback": 6850.00},
    {"symbol": "BEL", "name": "Bharat Electronics Ltd", "category": "NSE Stock", "yf": "BEL.NS", "fallback": 310.00},
    {"symbol": "HAL", "name": "Hindustan Aeronautics Ltd", "category": "NSE Stock", "yf": "HAL.NS", "fallback": 4450.00},
    {"symbol": "IRCTC", "name": "Indian Railway Catering & Tourism", "category": "NSE Stock", "yf": "IRCTC.NS", "fallback": 820.00},
    {"symbol": "ETERNAL", "name": "Eternal Ltd (Zomato)", "category": "NSE Stock", "yf": "ETERNAL.NS", "fallback": 265.00},
    {"symbol": "ARCFIN", "name": "ARC Finance Ltd", "category": "BSE Stock", "yf": "ARCFIN.BO", "fallback": 1.45},
]

US_STOCK_CATALOG = [
    {"symbol": "SPY", "name": "SPDR S&P 500 ETF Trust", "category": "US ETF", "yf": "SPY", "fallback": 598.40},
    {"symbol": "QQQ", "name": "Invesco QQQ Trust (Nasdaq 100)", "category": "US ETF", "yf": "QQQ", "fallback": 512.20},
    {"symbol": "DIA", "name": "SPDR Dow Jones Industrial ETF", "category": "US ETF", "yf": "DIA", "fallback": 445.10},
    {"symbol": "NVDA", "name": "NVIDIA Corporation", "category": "US Tech", "yf": "NVDA", "fallback": 142.50},
    {"symbol": "AAPL", "name": "Apple Inc.", "category": "US Tech", "yf": "AAPL", "fallback": 234.80},
    {"symbol": "MSFT", "name": "Microsoft Corporation", "category": "US Tech", "yf": "MSFT", "fallback": 424.60},
    {"symbol": "GOOGL", "name": "Alphabet Inc. (Google)", "category": "US Tech", "yf": "GOOGL", "fallback": 178.30},
    {"symbol": "AMZN", "name": "Amazon.com Inc.", "category": "US Tech", "yf": "AMZN", "fallback": 208.90},
    {"symbol": "META", "name": "Meta Platforms Inc.", "category": "US Tech", "yf": "META", "fallback": 584.20},
    {"symbol": "TSLA", "name": "Tesla Inc.", "category": "US Auto/AI", "yf": "TSLA", "fallback": 345.60},
    {"symbol": "AMD", "name": "Advanced Micro Devices", "category": "US Tech", "yf": "AMD", "fallback": 141.20},
    {"symbol": "AVGO", "name": "Broadcom Inc.", "category": "US Tech", "yf": "AVGO", "fallback": 168.40},
    {"symbol": "NFLX", "name": "Netflix Inc.", "category": "US Media", "yf": "NFLX", "fallback": 885.50},
    {"symbol": "JPM", "name": "JPMorgan Chase & Co.", "category": "US Finance", "yf": "JPM", "fallback": 246.30},
    {"symbol": "V", "name": "Visa Inc.", "category": "US Finance", "yf": "V", "fallback": 312.70},
    {"symbol": "BRK-B", "name": "Berkshire Hathaway Inc.", "category": "US Finance", "yf": "BRK-B", "fallback": 472.10},
    {"symbol": "PLTR", "name": "Palantir Technologies", "category": "US AI", "yf": "PLTR", "fallback": 66.80},
    {"symbol": "COIN", "name": "Coinbase Global Inc.", "category": "US Crypto", "yf": "COIN", "fallback": 302.40},
]

def _resolve_yf_ticker(symbol: str) -> str:
    cache_key = symbol.upper().strip()
    if cache_key.startswith("US:"):
        return cache_key[3:].strip()
    if cache_key.startswith("NSE:") or cache_key.startswith("IN:"):
        raw = cache_key.split(":", 1)[1].strip()
        if raw in ["BANK NIFTY", "BANKNIFTY"]:
            return "^NSEBANK"
        if raw in ["NIFTY", "NIFTY 50"]:
            return "^NSEI"
        return raw if raw.endswith(".NS") or raw.endswith(".BO") else f"{raw}.NS"
    if cache_key.endswith(".NS") or cache_key.endswith(".BO") or cache_key.startswith("^"):
        return cache_key
    if "BANK" in cache_key and "BEES" in cache_key:
        return "BANKBEES.NS"
    if "NIFTY" in cache_key and "BEES" in cache_key:
        return "NIFTYBEES.NS"
    if "GOLDBEES" in cache_key:
        return "GOLDBEES.NS"
    if cache_key in ["BANK NIFTY", "BANKNIFTY", "^NSEBANK"]:
        return "^NSEBANK"
    if cache_key in ["NIFTY", "NIFTY 50", "^NSEI"]:
        return "^NSEI"
    if cache_key == "ARCFIN":
        return "ARCFIN.BO"
    if cache_key in US_KNOWN_TICKERS:
        return cache_key
    return f"{cache_key}.NS"

_market_stocks_cache: Dict[str, Any] = {"ts": 0.0, "data": None}

def _yahoo_chart_request(yf_ticker: str, range_str: str = "5d", interval: str = "5m") -> Optional[Dict[str, Any]]:
    """
    Directly query Yahoo Finance v8 chart JSON endpoint.
    Avoids yfinance fast_info 'currentTradingPeriod' errors and returns both quote meta and OHLC candles.
    """
    encoded = urllib.parse.quote(yf_ticker, safe="")
    for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
        url = f"https://{host}/v8/finance/chart/{encoded}?range={range_str}&interval={interval}&includePrePost=false"
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=4.0) as resp:
                if resp.status != 200:
                    continue
                raw = json.loads(resp.read().decode("utf-8"))
            break
        except Exception:
            raw = None
    if not raw:
        return None
    try:
        results = raw.get("chart", {}).get("result") or []
        if not results:
            return None
        res = results[0]
        meta = res.get("meta", {}) or {}
        timestamps = res.get("timestamp") or []
        quote_list = (res.get("indicators", {}).get("quote") or [{}])[0]
        opens = quote_list.get("open") or []
        highs = quote_list.get("high") or []
        lows = quote_list.get("low") or []
        closes = quote_list.get("close") or []

        candles = []
        for i, ts in enumerate(timestamps):
            try:
                o = opens[i] if i < len(opens) else None
                h = highs[i] if i < len(highs) else None
                l = lows[i] if i < len(lows) else None
                c = closes[i] if i < len(closes) else None
                if o is None or c is None:
                    continue
                o, c = float(o), float(c)
                h = float(h) if h is not None else max(o, c)
                l = float(l) if l is not None else min(o, c)
                if o > 0 and c > 0:
                    candles.append({
                        "time": datetime.fromtimestamp(int(ts)).isoformat(),
                        "open": round(o, 2),
                        "high": round(max(o, h, l, c), 2),
                        "low": round(min(o, h, l, c), 2),
                        "close": round(c, 2),
                    })
            except Exception:
                continue

        ltp = float(meta.get("regularMarketPrice") or (candles[-1]["close"] if candles else 0.0) or 0.0)
        prev_close = float(meta.get("regularMarketPreviousClose") or meta.get("previousClose") or meta.get("chartPreviousClose") or ltp or 0.0)
        day_high = float(meta.get("regularMarketDayHigh") or (max((c["high"] for c in candles[-20:]), default=ltp) if candles else ltp) or ltp)
        day_low = float(meta.get("regularMarketDayLow") or (min((c["low"] for c in candles[-20:]), default=ltp) if candles else ltp) or ltp)

        if ltp > 0:
            if day_high < ltp:
                day_high = ltp
            if day_low <= 0 or day_low > ltp:
                day_low = ltp
            pct_change = round(((ltp - prev_close) / prev_close) * 100.0, 2) if prev_close > 0 else 0.0
            return {
                "quote": {
                    "ltp": round(ltp, 2),
                    "day_high": round(day_high, 2),
                    "day_low": round(day_low, 2),
                    "prev_close": round(prev_close, 2),
                    "pct_change": pct_change,
                    "trend": "UP" if pct_change >= 0 else "DOWN",
                },
                "candles": candles,
            }
    except Exception:
        return None
    return None

def _fetch_yf_quote_reliable(yf_sym: str) -> Optional[Dict[str, Any]]:
    # 1. Fast direct Yahoo v8 chart endpoint (no crumb/currentTradingPeriod issues)
    data = _yahoo_chart_request(yf_sym, range_str="5d", interval="1d")
    if data and data.get("quote"):
        q = data["quote"]
        candles = data.get("candles") or []
        if len(candles) >= 2:
            # Always use yesterday's actual session close (candles[-2]) instead of 5d chartPreviousClose
            prev_c = candles[-2]["close"]
            if prev_c > 0:
                q["prev_close"] = round(prev_c, 2)
                q["pct_change"] = round(((q["ltp"] - prev_c) / prev_c) * 100.0, 2)
                q["trend"] = "UP" if q["pct_change"] >= 0 else "DOWN"
        return q

    # 2. Fallback to yfinance history/fast_info
    if HAS_YFINANCE:
        try:
            t = yf.Ticker(yf_sym)
            fi = t.fast_info
            p = float(fi.get("lastPrice", 0.0) or fi.get("previousClose", 0.0) or 0.0)
            pc = float(fi.get("previousClose", 0.0) or p)
            dh = float(fi.get("dayHigh", 0.0) or p)
            dl = float(fi.get("dayLow", 0.0) or p)
            if p > 0:
                pct = round(((p - pc) / pc) * 100.0, 2) if pc > 0 else 0.0
                return {
                    "ltp": round(p, 2),
                    "day_high": round(max(dh, p), 2),
                    "day_low": round(dl if 0 < dl <= p else p, 2),
                    "prev_close": round(pc, 2),
                    "pct_change": pct,
                    "trend": "UP" if pct >= 0 else "DOWN",
                }
        except Exception:
            pass
    return None

def _fetch_single_catalog_stock(item: Dict[str, Any], market: str) -> Dict[str, Any]:
    sym = item["symbol"]
    yf_sym = item["yf"]
    currency = "INR" if market == "IN" else "USD"
    ltp = float(item.get("fallback", 0.0))
    prev_close = ltp
    day_high = ltp
    day_low = ltp
    pct_change = 0.0
    is_live = False

    q = _fetch_yf_quote_reliable(yf_sym)
    if q and q.get("ltp", 0) > 0:
        ltp = q["ltp"]
        prev_close = q["prev_close"]
        day_high = q["day_high"]
        day_low = q["day_low"]
        pct_change = q["pct_change"]
        is_live = True

    return {
        "symbol": sym,
        "yf_symbol": yf_sym,
        "name": item["name"],
        "category": item["category"],
        "market": market,
        "currency": currency,
        "ltp": ltp,
        "prev_close": prev_close,
        "day_high": day_high,
        "day_low": day_low,
        "pct_change": pct_change,
        "trend": "UP" if pct_change >= 0 else "DOWN",
        "is_live": is_live,
    }

def fetch_all_market_stocks(force: bool = False) -> Dict[str, Any]:
    now = time.time()
    if not force and _market_stocks_cache["data"] is not None and (now - _market_stocks_cache["ts"] < 10.0):
        return _market_stocks_cache["data"]

    from concurrent.futures import ThreadPoolExecutor
    tasks = [(item, "IN") for item in INDIAN_STOCK_CATALOG] + [(item, "US") for item in US_STOCK_CATALOG]
    results = []
    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(lambda pair: _fetch_single_catalog_stock(pair[0], pair[1]), tasks))

    india_list = [r for r in results if r["market"] == "IN"]
    us_list = [r for r in results if r["market"] == "US"]
    payload = {
        "updated_at": time.strftime("%H:%M:%S"),
        "india_count": len(india_list),
        "us_count": len(us_list),
        "india": india_list,
        "us": us_list,
    }
    _market_stocks_cache["ts"] = now
    _market_stocks_cache["data"] = payload
    return payload

def lookup_custom_stock(symbol: str, market: str = "AUTO") -> Dict[str, Any]:
    raw = symbol.upper().strip()
    if not raw:
        return {"found": False, "message": "Empty symbol"}
    mkt = market.upper().strip()

    candidates = []
    if mkt == "US":
        yf_sym = raw[3:] if raw.startswith("US:") else raw
        candidates.append((yf_sym, yf_sym, "US"))
    elif mkt == "IN":
        clean_in = raw.replace("NSE:", "").replace("IN:", "").replace(".NS", "").replace(".BO", "")
        yf_sym = raw if raw.endswith(".NS") or raw.endswith(".BO") else f"{clean_in}.NS"
        candidates.append((clean_in, yf_sym, "IN"))
    else:
        yf_sym = _resolve_yf_ticker(raw)
        clean_sym = raw.replace("US:", "").replace("NSE:", "").replace("IN:", "").replace(".NS", "").replace(".BO", "")
        inferred_mkt = "US" if (not yf_sym.endswith(".NS") and not yf_sym.endswith(".BO") and not yf_sym.startswith("^")) else "IN"
        candidates.append((clean_sym, yf_sym, inferred_mkt))
        if inferred_mkt == "IN" and not raw.endswith(".NS") and not raw.endswith(".BO"):
            candidates.append((clean_sym, f"{clean_sym}.BO", "IN"))
            candidates.append((clean_sym, clean_sym, "US"))
        elif inferred_mkt == "US":
            candidates.append((clean_sym, f"{clean_sym}.NS", "IN"))

    for clean_sym, cand_yf, cand_mkt in candidates:
        q = _fetch_yf_quote_reliable(cand_yf)
        if q and q.get("ltp", 0) > 0:
            return {
                "found": True,
                "stock": {
                    "symbol": clean_sym,
                    "yf_symbol": cand_yf,
                    "name": f"{clean_sym} ({'US Market' if cand_mkt == 'US' else 'NSE India'})",
                    "category": "US Stock" if cand_mkt == "US" else "NSE Stock",
                    "market": cand_mkt,
                    "currency": "USD" if cand_mkt == "US" else "INR",
                    "ltp": q["ltp"],
                    "prev_close": q["prev_close"],
                    "day_high": q["day_high"],
                    "day_low": q["day_low"],
                    "pct_change": q["pct_change"],
                    "trend": q["trend"],
                    "is_live": True,
                }
            }
    # Smart search fallback via Yahoo Finance search API for partial names (e.g. REL -> RELIANCE.NS)
    try:
        sq = urllib.parse.quote(raw, safe="")
        s_url = f"https://query2.finance.yahoo.com/v1/finance/search?q={sq}&quotesCount=5&newsCount=0"
        s_req = urllib.request.Request(s_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(s_req, timeout=4.0) as s_resp:
            if s_resp.status == 200:
                s_data = json.loads(s_resp.read().decode("utf-8"))
                for item in (s_data.get("quotes") or []):
                    y_sym = str(item.get("symbol") or "").upper()
                    if not y_sym:
                        continue
                    q = _fetch_yf_quote_reliable(y_sym)
                    if q and q.get("ltp", 0) > 0:
                        is_in = y_sym.endswith(".NS") or y_sym.endswith(".BO")
                        clean_s = y_sym.replace(".NS", "").replace(".BO", "")
                        return {
                            "found": True,
                            "stock": {
                                "symbol": clean_s,
                                "yf_symbol": y_sym,
                                "name": str(item.get("longname") or item.get("shortname") or clean_s),
                                "category": "NSE/BSE Stock" if is_in else "US Stock",
                                "market": "IN" if is_in else "US",
                                "currency": "INR" if is_in else "USD",
                                "ltp": q["ltp"],
                                "prev_close": q["prev_close"],
                                "day_high": q["day_high"],
                                "day_low": q["day_low"],
                                "pct_change": q["pct_change"],
                                "trend": q["trend"],
                                "is_live": True,
                            }
                        }
    except Exception:
        pass
    return {"found": False, "message": f"Symbol {raw} not found. Try exact NSE (e.g. RELIANCE, TATAMOTORS) or US ticker (e.g. NVDA, AAPL)."}

_candle_cache: Dict[str, Tuple[float, list]] = {}
_spark_series: Dict[str, list] = {}

def record_spark_point(symbol: str, price: float):
    if price <= 0:
        return
    key = symbol.upper().strip()
    arr = _spark_series.setdefault(key, [])
    if not arr or arr[-1] != price or len(arr) < 2:
        arr.append(round(float(price), 2))
    else:
        arr[-1] = round(float(price), 2)
    if len(arr) > 45:
        del arr[:-45]

def get_spark_series(symbol: str, fallback_price: float = 0.0) -> list:
    key = symbol.upper().strip()
    arr = _spark_series.get(key, [])
    if len(arr) < 10:
        try:
            candles = fetch_candles(symbol, "1D")
            if not candles or len(candles) < 5:
                candles = fetch_candles(symbol, "5D")
            if candles:
                closes = [c["close"] for c in candles[-35:]]
                _spark_series[key] = closes[-45:]
                return _spark_series[key]
        except Exception:
            pass
    if not arr and fallback_price > 0:
        return [round(float(fallback_price), 2)]
    return list(arr)

def fetch_candles(symbol: str, timeframe: str = "1D") -> list:
    now = time.time()
    cache_key = f"{symbol.upper().strip()}_{timeframe.upper()}"
    if cache_key in _candle_cache and (now - _candle_cache[cache_key][0] < 15.0):
        return _candle_cache[cache_key][1]

    tf_map = {
        "1D": ("1d", "5m"),
        "5D": ("5d", "15m"),
        "1M": ("1mo", "1d"),
        "1Y": ("1y", "1wk"),
    }
    period, interval = tf_map.get(timeframe.upper(), ("1d", "5m"))
    yf_ticker = _resolve_yf_ticker(symbol)

    # 1. Primary: Direct Yahoo Finance v8 chart JSON
    data = _yahoo_chart_request(yf_ticker, range_str=period, interval=interval)
    candles = data.get("candles", []) if data else []
    if timeframe.upper() == "1D" and len(candles) < 3:
        # Pre-market / holiday fallback: load recent 5d 5m candles from the latest active session
        data_5d = _yahoo_chart_request(yf_ticker, range_str="5d", interval="5m")
        c5 = data_5d.get("candles", []) if data_5d else []
        if c5:
            candles = c5[-48:]

    if candles:
        candles = candles[-60:]
        _candle_cache[cache_key] = (now, candles)
        return candles

    # 2. Secondary fallback: yfinance library
    if HAS_YFINANCE:
        try:
            df = yf.Ticker(yf_ticker).history(period=period, interval=interval)
            if (df is None or df.empty) and timeframe.upper() == "1D":
                df = yf.Ticker(yf_ticker).history(period="5d", interval="5m")
            if df is not None and not df.empty:
                yf_candles = []
                for idx, row in df.tail(60).iterrows():
                    o = float(row.get("Open", 0) or 0)
                    h = float(row.get("High", 0) or 0)
                    l = float(row.get("Low", 0) or 0)
                    c = float(row.get("Close", 0) or 0)
                    if o > 0 and c > 0:
                        yf_candles.append({
                            "time": idx.isoformat() if hasattr(idx, "isoformat") else str(idx),
                            "open": round(o, 2),
                            "high": round(max(o, h, l, c), 2),
                            "low": round(min(o, h, l, c), 2),
                            "close": round(c, 2),
                        })
                if yf_candles:
                    _candle_cache[cache_key] = (now, yf_candles)
                    return yf_candles
        except Exception as e:
            logger.warning(f"Candle fetch error for {symbol} ({timeframe}): {e}")

    return _candle_cache.get(cache_key, (0, []))[1]

def fetch_live_quote(symbol: str) -> Dict[str, Any]:
    now = time.time()
    cache_key = symbol.upper().strip()
    if cache_key in _quote_cache and (now - _last_fetch_time.get(cache_key, 0) < 1.0):
        return _quote_cache[cache_key]

    try:
        yf_ticker = _resolve_yf_ticker(symbol)
        quote = _fetch_yf_quote_reliable(yf_ticker)
        if quote and quote.get("ltp", 0) > 0:
            _quote_cache[cache_key] = quote
            _last_fetch_time[cache_key] = now
            return quote
    except Exception as e:
        logger.warning(f"Live feed error for {symbol}: {e}")

    _last_fetch_time[cache_key] = now
    return _quote_cache.get(cache_key, _default_quote(cache_key))

def fetch_real_live_nse_price(symbol: str) -> float:
    return fetch_live_quote(symbol)["ltp"]


def extract_groww_balance(margin_data: Any) -> float:
    if not isinstance(margin_data, dict):
        return 0.0

    keys_to_check = [
        "available_cash", "net_margin_available", "available_margin",
        "clear_balance", "cash_balance", "margin_available", "total_margin", "net_balance"
    ]

    for k in keys_to_check:
        if k in margin_data and margin_data[k] is not None:
            try:
                val = float(margin_data[k])
                if val > 0:
                    return val
            except (ValueError, TypeError):
                pass

    for sub in ["equity", "cash", "payload", "data"]:
        if sub in margin_data and isinstance(margin_data[sub], dict):
            sub_dict = margin_data[sub]
            for k in keys_to_check:
                if k in sub_dict and sub_dict[k] is not None:
                    try:
                        val = float(sub_dict[k])
                        if val > 0:
                            return val
                    except (ValueError, TypeError):
                        pass

    for k, v in margin_data.items():
        if isinstance(v, (int, float)) and v > 0:
            return float(v)

    return 0.0


class BaseBroker:
    def get_ltp(self, symbol: str, exchange: str = "NSE") -> float:
        raise NotImplementedError

    def get_quote(self, symbol: str, exchange: str = "NSE") -> Dict[str, Any]:
        ltp = self.get_ltp(symbol, exchange)
        return {"ltp": ltp, "day_high": ltp, "day_low": ltp, "prev_close": ltp, "pct_change": 0.0, "trend": "UP"}

    def place_cnc_buy(self, symbol: str, quantity: int, price: float) -> Dict[str, Any]:
        raise NotImplementedError

    def place_cnc_sell(self, symbol: str, quantity: int, price: float) -> Dict[str, Any]:
        raise NotImplementedError

    def get_available_balance(self) -> float:
        raise NotImplementedError

    def get_portfolio(self) -> Dict[str, Any]:
        return {"connected": False, "holdings": [], "positions": [], "total_invested": 0.0, "total_current": 0.0, "total_pnl": 0.0}

    def test_connection(self) -> Dict[str, Any]:
        raise NotImplementedError


class PaperBroker(BaseBroker):
    def __init__(self, initial_balance: float = 100000.0, simulated_ltp: float = 649.60):
        self.balance = initial_balance
        self.current_ltp = simulated_ltp

    def get_ltp(self, symbol: str, exchange: str = "NSE") -> float:
        real_p = fetch_real_live_nse_price(symbol)
        if real_p > 0:
            return real_p
        return self.current_ltp

    def get_quote(self, symbol: str, exchange: str = "NSE") -> Dict[str, Any]:
        q = fetch_live_quote(symbol)
        if q.get("ltp", 0) > 0:
            return q
        return {"ltp": self.current_ltp, "day_high": self.current_ltp, "day_low": self.current_ltp, "prev_close": self.current_ltp, "pct_change": 0.0, "trend": "UP"}

    def place_cnc_buy(self, symbol: str, quantity: int, price: float) -> Dict[str, Any]:
        cost = quantity * price
        if self.balance >= cost:
            self.balance -= cost
            order_id = f"PAPER-BUY-{uuid.uuid4().hex[:8].upper()}"
            logger.info(f"[PAPER BROKER] CNC Buy: {quantity} {symbol} @ ₹{price:.2f} | Balance: ₹{self.balance:.2f}")
            return {"status": "SUCCESS", "order_id": order_id, "filled_price": price, "quantity": quantity}
        else:
            return {"status": "FAILED", "reason": "Insufficient balance"}

    def place_cnc_sell(self, symbol: str, quantity: int, price: float) -> Dict[str, Any]:
        proceeds = quantity * price
        self.balance += proceeds
        order_id = f"PAPER-SELL-{uuid.uuid4().hex[:8].upper()}"
        logger.info(f"[PAPER BROKER] CNC Sell: {quantity} {symbol} @ ₹{price:.2f} | Balance: ₹{self.balance:.2f}")
        return {"status": "SUCCESS", "order_id": order_id, "filled_price": price, "quantity": quantity}

    def get_available_balance(self) -> float:
        return self.balance

    def test_connection(self) -> Dict[str, Any]:
        return {
            "success": True,
            "mode": "PAPER_SIMULATION",
            "message": "Paper Simulation Connected. Live real-time market feed active.",
            "available_cash": self.balance
        }


class GrowwBroker(BaseBroker):
    def __init__(self, api_key: str = "", secret_key: str = "", access_token: str = ""):
        self.api_key = api_key.strip()
        self.secret_key = secret_key.strip()
        self.access_token = access_token.strip()
        self.client = None
        self._init_client()

    def _init_client(self):
        if not HAS_GROWW_SDK:
            logger.error("growwapi SDK is not installed.")
            return

        # If access token not provided, try to generate it using API Key & Secret Key
        if not self.access_token and self.api_key and self.secret_key:
            res = self.connect_with_keys(self.api_key, self.secret_key)
            if res.get("success"):
                self.access_token = res["token"]
                # Auto-save the new token to DB so it persists across restarts
                try:
                    db = _get_db()
                    if db:
                        db.set_setting("groww_access_token", self.access_token)
                        logger.info("Auto-generated Groww token saved to DB.")
                except Exception as e:
                    logger.warning(f"Could not save token to DB: {e}")

        if self.access_token:
            try:
                self.client = GrowwAPI(token=self.access_token)
            except Exception as e:
                logger.error(f"Error initializing GrowwAPI: {e}")
                self.client = None

    @staticmethod
    def connect_with_keys(api_key: str, secret_key: str) -> Dict[str, Any]:
        """
        Authenticates directly using Groww API Key and Secret Key.
        Automatically obtains access token and verifies account details.
        """
        if not HAS_GROWW_SDK:
            return {"success": False, "message": "growwapi library not found."}

        api_key = api_key.strip()
        secret_key = secret_key.strip()

        if not api_key:
            return {"success": False, "message": "Groww API Key cannot be empty."}
        if not secret_key:
            return {"success": False, "message": "Groww Secret Key cannot be empty."}

        token = None
        err_msg = ""

        # Method 1: Groww Approval API with Secret Key (Official Groww Method)
        try:
            token = GrowwAPI.get_access_token(api_key=api_key, secret=secret_key)
        except Exception as e:
            err_msg = str(e)
            logger.info(f"Groww secret method response: {e}. Trying TOTP fallback...")

        # Method 2: If Secret Key is a TOTP Secret Key (from Authenticator), compute TOTP
        if not token and HAS_PYOTP:
            try:
                clean_secret = secret_key.replace(" ", "").upper()
                totp_code = pyotp.TOTP(clean_secret).now()
                token = GrowwAPI.get_access_token(api_key=api_key, totp=totp_code)
            except Exception as e2:
                logger.debug(f"TOTP fallback also failed: {e2}")

        if not token:
            return {
                "success": False,
                "message": f"Groww Authentication Failed: Please check your API Key and Secret Key. ({err_msg})"
            }

        # Initialize client with the freshly obtained token and fetch user details
        try:
            client = GrowwAPI(token=token)
        except Exception as e:
            return {
                "success": False,
                "message": f"Groww client error: {e}"
            }

        user_name = ""
        avail_cash = 0.0

        def _fetch_profile():
            try:
                profile = client.get_user_profile()
                if isinstance(profile, dict):
                    return profile.get("name") or profile.get("user_name") or profile.get("email") or ""
            except Exception as e:
                logger.info(f"User profile query notice: {e}")
            return ""

        def _fetch_margin():
            try:
                margin = client.get_available_margin_details()
                return extract_groww_balance(margin)
            except Exception as e:
                logger.info(f"Margin details query notice: {e}")
            return 0.0

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_prof = pool.submit(_fetch_profile)
            f_marg = pool.submit(_fetch_margin)
            user_name = f_prof.result()
            avail_cash = f_marg.result()

        name_display = f"Welcome, {user_name}!" if user_name else "Account Verified!"
        cash_str = f" Available Cash: ₹{avail_cash:,.2f}" if avail_cash > 0 else ""
        return {
            "success": True,
            "token": token,
            "user_name": user_name,
            "available_cash": avail_cash,
            "message": f"✅ {name_display} Connected to Groww!{cash_str}"
        }

    def test_connection(self) -> Dict[str, Any]:
        if not self.access_token:
            if self.api_key and self.secret_key:
                return self.connect_with_keys(self.api_key, self.secret_key)
            return {
                "success": False,
                "message": "API Key or Secret Key is missing. Please enter both."
            }

        if not self.client:
            self._init_client()

        if not self.client:
            return {
                "success": False,
                "message": "Groww client could not be initialized. Click 'Connect Groww Account'."
            }

        try:
            user_name = ""
            try:
                profile = self.client.get_user_profile()
                if isinstance(profile, dict):
                    user_name = profile.get("name") or profile.get("user_name") or profile.get("email") or ""
            except Exception as e_prof:
                msg = str(e_prof)
                if ("expired" in msg.lower() or "401" in msg or "authentication failed" in msg.lower()):
                    raise e_prof

            avail_cash = 0.0
            try:
                margin = self.client.get_available_margin_details()
                avail_cash = extract_groww_balance(margin)
            except Exception:
                pass

            name_msg = f" ({user_name})" if user_name else ""
            cash_msg = f" Available Cash: ₹{avail_cash:,.2f}" if avail_cash > 0 else ""
            return {
                "success": True,
                "user_name": user_name,
                "available_cash": avail_cash,
                "message": f"✅ Connected to Groww{name_msg}!{cash_msg}"
            }
        except Exception as e:
            msg = str(e)
            if ("expired" in msg.lower() or "401" in msg or "authentication failed" in msg.lower()) and self.api_key and self.secret_key:
                # Token expired, auto-regenerate right now!
                logger.info("Access token expired. Auto-regenerating using API Key & Secret Key...")
                res = self.connect_with_keys(self.api_key, self.secret_key)
                if res.get("success") and res.get("token"):
                    self.access_token = res["token"]
                    # Persist new token to DB automatically
                    try:
                        db = _get_db()
                        if db:
                            db.set_setting("groww_access_token", self.access_token)
                            logger.info("Refreshed Groww token auto-saved to DB.")
                    except Exception:
                        pass
                    # Reinitialize client with new token
                    try:
                        self.client = GrowwAPI(token=self.access_token)
                    except Exception:
                        pass
                return res

            return {
                "success": False,
                "message": f"Connection test: {msg}"
            }

    def get_ltp(self, symbol: str, exchange: str = "NSE") -> float:
        if self.client:
            try:
                sym_clean = symbol.upper().replace(" ", "")
                exchange_symbol = f"{exchange.upper()}_{sym_clean}"
                res = self.client.get_ltp(exchange_trading_symbols=(exchange_symbol,), segment="CASH")
                if isinstance(res, dict):
                    if exchange_symbol in res:
                        val = res[exchange_symbol]
                        return float(val.get("ltp") if isinstance(val, dict) else val)
                    if "responseList" in res:
                        for item in res["responseList"]:
                            if item.get("tradingSymbol") == sym_clean:
                                return float(item.get("ltp", 0.0))
            except Exception:
                pass

        return fetch_real_live_nse_price(symbol)

    def get_quote(self, symbol: str, exchange: str = "NSE") -> Dict[str, Any]:
        # Base quote from NSE/yfinance cache (provides prev_close, day_high, day_low)
        q = dict(fetch_live_quote(symbol))
        # Override with real-time Groww LTP if connected
        if self.client:
            try:
                sym_clean = symbol.upper().replace(" ", "")
                exchange_symbol = f"{exchange.upper()}_{sym_clean}"
                res = self.client.get_ltp(exchange_trading_symbols=(exchange_symbol,), segment="CASH")
                live_ltp = 0.0
                if isinstance(res, dict):
                    if exchange_symbol in res:
                        val = res[exchange_symbol]
                        live_ltp = float(val.get("ltp") if isinstance(val, dict) else val)
                    elif "responseList" in res:
                        for item in res["responseList"]:
                            if item.get("tradingSymbol") == sym_clean:
                                live_ltp = float(item.get("ltp", 0.0))
                                break
                if live_ltp > 0:
                    q["ltp"] = round(live_ltp, 2)
                    if live_ltp > q.get("day_high", 0):
                        q["day_high"] = round(live_ltp, 2)
                    if q.get("day_low", 0) <= 0 or live_ltp < q["day_low"]:
                        q["day_low"] = round(live_ltp, 2)
                    # Fetch exact previous close from Groww OHLC (cached 60s)
                    now_ts = time.time()
                    if not hasattr(self, "_ohlc_close_cache"):
                        self._ohlc_close_cache = {}
                    cached_pc = self._ohlc_close_cache.get(exchange_symbol)
                    if not cached_pc or (now_ts - cached_pc[0] > 60.0):
                        try:
                            ohlc_res = self.client.get_ohlc(exchange_trading_symbols=(exchange_symbol,), segment="CASH")
                            if isinstance(ohlc_res, dict) and exchange_symbol in ohlc_res:
                                ohlc_item = ohlc_res[exchange_symbol]
                                if isinstance(ohlc_item, dict) and float(ohlc_item.get("close", 0) or 0) > 0:
                                    self._ohlc_close_cache[exchange_symbol] = (now_ts, float(ohlc_item["close"]))
                        except Exception:
                            pass
                    if exchange_symbol in self._ohlc_close_cache:
                        q["prev_close"] = round(self._ohlc_close_cache[exchange_symbol][1], 2)
                    prev = q.get("prev_close", 0)
                    if prev > 0:
                        q["pct_change"] = round(((live_ltp - prev) / prev) * 100.0, 2)
                        q["trend"] = "UP" if q["pct_change"] >= 0 else "DOWN"
            except Exception:
                pass
        return q

    def place_cnc_buy(self, symbol: str, quantity: int, price: float) -> Dict[str, Any]:
        if not self.client:
            return {"status": "ERROR", "reason": "Groww client not connected"}

        try:
            res = self.client.place_order(
                validity="DAY",
                exchange="NSE",
                order_type="MARKET",
                product="CNC",
                quantity=quantity,
                segment="CASH",
                trading_symbol=symbol.upper(),
                transaction_type="BUY"
            )
            order_id = res.get("order_id") if isinstance(res, dict) else None
            if order_id:
                return {"status": "SUCCESS", "order_id": order_id, "filled_price": price, "quantity": quantity}
            else:
                return {"status": "FAILED", "reason": str(res)}
        except Exception as e:
            logger.error(f"Groww Buy Order failed: {e}")
            return {"status": "ERROR", "reason": str(e)}

    def place_cnc_sell(self, symbol: str, quantity: int, price: float) -> Dict[str, Any]:
        if not self.client:
            return {"status": "ERROR", "reason": "Groww client not connected"}

        try:
            res = self.client.place_order(
                validity="DAY",
                exchange="NSE",
                order_type="MARKET",
                product="CNC",
                quantity=quantity,
                segment="CASH",
                trading_symbol=symbol.upper(),
                transaction_type="SELL"
            )
            order_id = res.get("order_id") if isinstance(res, dict) else None
            if order_id:
                return {"status": "SUCCESS", "order_id": order_id, "filled_price": price, "quantity": quantity}
            else:
                return {"status": "FAILED", "reason": str(res)}
        except Exception as e:
            logger.error(f"Groww Sell Order failed: {e}")
            return {"status": "ERROR", "reason": str(e)}

    def get_available_balance(self) -> float:
        if not self.client:
            return 0.0
        try:
            margin = self.client.get_available_margin_details()
            return extract_groww_balance(margin)
        except Exception:
            return 0.0

    def get_portfolio(self) -> Dict[str, Any]:
        if not self.client:
            return {"connected": False, "holdings": [], "positions": [], "total_invested": 0.0, "total_current": 0.0, "total_pnl": 0.0}
        holdings_out = []
        positions_out = []
        total_invested = 0.0
        total_current = 0.0

        try:
            raw_h = self.client.get_holdings_for_user()
            h_list = raw_h.get("holdings", []) if isinstance(raw_h, dict) else (raw_h if isinstance(raw_h, list) else [])
            for item in h_list:
                if not isinstance(item, dict):
                    continue
                sym = str(item.get("trading_symbol") or item.get("symbol") or "").upper()
                qty = int(float(item.get("quantity") or item.get("holding_quantity") or 0))
                avg_p = float(item.get("average_price") or item.get("avg_price") or 0.0)
                if not sym or qty <= 0:
                    continue
                ltp = self.get_ltp(sym)
                if ltp <= 0:
                    ltp = avg_p
                invested = round(qty * avg_p, 2)
                current_val = round(qty * ltp, 2)
                pnl = round(current_val - invested, 2)
                pnl_pct = round((pnl / invested) * 100.0, 2) if invested > 0 else 0.0
                total_invested += invested
                total_current += current_val
                holdings_out.append({
                    "symbol": sym,
                    "quantity": qty,
                    "avg_price": round(avg_p, 2),
                    "ltp": round(ltp, 2),
                    "invested": invested,
                    "current_value": current_val,
                    "pnl": pnl,
                    "pnl_pct": pnl_pct,
                    "type": "HOLDING"
                })
        except Exception as e:
            logger.warning(f"Groww holdings fetch error: {e}")

        try:
            raw_p = self.client.get_positions_for_user()
            p_list = raw_p.get("positions", []) if isinstance(raw_p, dict) else (raw_p if isinstance(raw_p, list) else [])
            for item in p_list:
                if not isinstance(item, dict):
                    continue
                sym = str(item.get("trading_symbol") or item.get("symbol") or "").upper()
                qty = int(float(item.get("quantity") or item.get("net_quantity") or 0))
                if not sym or qty == 0:
                    continue
                avg_p = float(item.get("net_price") or item.get("buy_price") or 0.0)
                ltp = self.get_ltp(sym) or avg_p
                positions_out.append({
                    "symbol": sym,
                    "quantity": qty,
                    "avg_price": round(avg_p, 2),
                    "ltp": round(ltp, 2),
                    "pnl": round((ltp - avg_p) * qty, 2),
                    "type": "POSITION"
                })
        except Exception as e:
            logger.warning(f"Groww positions fetch error: {e}")

        return {
            "connected": True,
            "holdings": holdings_out,
            "positions": positions_out,
            "total_invested": round(total_invested, 2),
            "total_current": round(total_current, 2),
            "total_pnl": round(total_current - total_invested, 2),
        }
