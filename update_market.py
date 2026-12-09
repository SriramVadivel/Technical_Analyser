"""Build data/market.json for SignalGrid from Yahoo Finance (free, unofficial, may be delayed).

Standard library only - no pip installs. Reads the ticker list from tickers.json (the file you
export from the web page's "Manage list > Export list"). Failures keep the previously saved
data for that ticker; if every ticker fails the run fails and market.json is left untouched.
"""
import json
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

TICKERS_FILE = "tickers.json"
OUTPUT = os.path.join("data", "market.json")
IST = timezone(timedelta(hours=5, minutes=30))
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; SignalGridBot/1.0)", "Accept": "application/json"}
URL = "https://query1.finance.yahoo.com/v8/finance/chart/{}?{}"
SYMBOL_RE = re.compile(r"^[A-Z0-9&._-]{1,20}$")
YAHOO_RE = re.compile(r"^[A-Z0-9&._^=-]{1,25}$")
MAX_DAILY, MAX_INTRADAY = 3000, 3000
DEFAULTS = ["RELIANCE", "TCS", "INFY", "HDFCBANK", "ICICIBANK", "SBIN", "ITC", "HINDUNILVR",
            "BHARTIARTL", "LT", "MARUTI", "M&M", "SUNPHARMA", "AXISBANK", "WIPRO", "NTPC"]


def load_tickers():
    """Returns [(symbol, yahoo_symbol)] for enabled, valid tickers."""
    items = [{"symbol": s} for s in DEFAULTS]
    if os.path.exists(TICKERS_FILE):
        with open(TICKERS_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            data = data.get("tickers", [])
        if not isinstance(data, list):
            raise SystemExit("tickers.json must be a JSON array")
        items = data
    out, seen = [], set()
    for t in items:
        if not isinstance(t, dict):
            continue
        sym = str(t.get("symbol", "")).strip().upper()
        if not SYMBOL_RE.match(sym) or sym in seen or t.get("enabled") is False:
            if sym and not SYMBOL_RE.match(sym):
                print(f"SKIP invalid symbol {sym!r}")
            continue
        yahoo = str(t.get("yahoo") or "").strip().upper()
        if yahoo and not YAHOO_RE.match(yahoo):
            print(f"SKIP {sym}: invalid yahoo symbol {yahoo!r}")
            continue
        seen.add(sym)
        out.append((sym, yahoo or sym + ".NS"))
    return out


def fetch_json(url, tries=3):
    last = None
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=25) as r:
                return json.loads(r.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            last = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(str(last))


def parse_chart(payload, intraday):
    """Yahoo chart response -> sorted, validated compact bars [date,o,h,l,c,v]."""
    try:
        result = payload["chart"]["result"][0]
        stamps = result.get("timestamp") or []
        quote = result["indicators"]["quote"][0]
    except (KeyError, IndexError, TypeError):
        return []
    bars = {}
    for i, ts in enumerate(stamps):
        try:
            o, h, l, c = (float(quote[k][i]) for k in ("open", "high", "low", "close"))
            v = (quote.get("volume") or [0] * len(stamps))[i] or 0
        except (TypeError, ValueError, IndexError, KeyError):
            continue  # Yahoo uses null for missing bars
        if not all(math.isfinite(x) for x in (o, h, l, c)) or min(o, h, l, c) <= 0:
            continue
        if h < max(o, c, l) or l > min(o, c, h):
            continue
        t = datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(IST)
        key = t.strftime("%Y-%m-%d %H:%M") if intraday else t.strftime("%Y-%m-%d")
        bars[key] = [key, round(o, 4), round(h, 4), round(l, 4), round(c, 4), int(v)]
    return [bars[k] for k in sorted(bars)]


def merge(old, new, limit):
    merged = {b[0]: b for b in (old or []) if isinstance(b, list) and len(b) >= 5}
    merged.update({b[0]: b for b in new})
    return [merged[k] for k in sorted(merged)][-limit:]


def main():
    tickers = load_tickers()
    if not tickers:
        raise SystemExit("No enabled tickers in tickers.json")
    previous = {}
    if os.path.exists(OUTPUT):
        try:
            with open(OUTPUT, encoding="utf-8") as f:
                previous = json.load(f).get("symbols", {})
        except (OSError, ValueError):
            previous = {}
    wanted = {s for s, _ in tickers}
    symbols = {k: v for k, v in previous.items() if k in wanted}  # drop tickers you removed
    ok, now = 0, int(time.time())
    for sym, yahoo_sym in tickers:
        yahoo = urllib.parse.quote(yahoo_sym, safe="")
        entry = dict(symbols.get(sym) or {})
        entry["daily"] = [b for b in entry.get("daily", []) if isinstance(b, list)]
        entry["intraday"] = [b for b in entry.get("intraday", []) if isinstance(b, list)]
        try:
            q = urllib.parse.urlencode({"range": "10y", "interval": "1d"})
            daily = parse_chart(fetch_json(URL.format(yahoo, q)), False)
            if daily:
                entry["daily"] = merge(entry["daily"], daily, MAX_DAILY)
                ok += 1
            else:
                print(f"WARN {sym}: no daily bars; keeping previous")
            try:  # Yahoo only serves ~60 days of 30m history
                q = urllib.parse.urlencode({"period1": now - 58 * 86400, "period2": now, "interval": "30m"})
                intra = parse_chart(fetch_json(URL.format(yahoo, q)), True)
                if intra:
                    entry["intraday"] = merge(entry["intraday"], intra, MAX_INTRADAY)
                else:
                    print(f"WARN {sym}: no 30m bars; keeping previous")
            except RuntimeError as exc:
                print(f"WARN {sym}: 30m failed: {exc}")
            if entry["daily"] or entry["intraday"]:
                symbols[sym] = entry
            print(f"{sym} ({yahoo_sym}): daily={len(entry['daily'])} intraday={len(entry['intraday'])}")
        except RuntimeError as exc:
            print(f"WARN {sym}: {exc}; keeping previous")
        time.sleep(1.0)
    if ok == 0:
        raise SystemExit("No ticker returned fresh daily data; market.json not changed.")
    out = {"updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "source": "Yahoo Finance public chart endpoint (unofficial, may be delayed)",
           "timezone": "Asia/Kolkata", "format": "bars are [date, open, high, low, close, volume]", "symbols": symbols}
    os.makedirs("data", exist_ok=True)
    tmp = OUTPUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"))
    os.replace(tmp, OUTPUT)
    print(f"Updated {ok}/{len(tickers)} tickers; file size {os.path.getsize(OUTPUT)} bytes")


if __name__ == "__main__":
    main()
