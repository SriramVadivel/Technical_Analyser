"""Fetch last-available NSE prices from Yahoo Finance's public chart endpoint.

Standard library only (no pip installs). Writes data/market.json for the web app.
Unofficial, possibly delayed data - not an exchange-licensed live feed.
If a symbol fails, its previous data is kept. If every symbol fails, the run fails
and the existing market.json is left untouched.
"""
import json
import math
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

# ---- EDIT HERE: symbol -> sector (NSE symbols; ".NS" is added automatically) ----
STOCKS = {
    "RELIANCE": "Energy", "TCS": "IT", "INFY": "IT",
    "HDFCBANK": "Banking", "ICICIBANK": "Banking", "SBIN": "Banking",
    "ITC": "FMCG", "HINDUNILVR": "FMCG", "BHARTIARTL": "Telecom",
    "LT": "Infrastructure", "MARUTI": "Automotive", "TATAMOTORS": "Automotive",
    "SUNPHARMA": "Pharma", "AXISBANK": "Banking", "WIPRO": "IT", "NTPC": "Energy",
}
OUTPUT = os.path.join("data", "market.json")
IST = timezone(timedelta(hours=5, minutes=30))
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; BharatPulseBot/1.0)",
           "Accept": "application/json"}
URL = "https://query1.finance.yahoo.com/v8/finance/chart/{}?{}"


def fetch_json(url, tries=3):
    last = None
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=25) as r:
                return json.loads(r.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            last = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(str(last))


def parse_chart(payload, intraday):
    """Convert a Yahoo chart response into validated bars. Returns [] if unusable."""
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
            v = quote.get("volume", [0] * len(stamps))[i] or 0
        except (TypeError, ValueError, IndexError, KeyError):
            continue  # Yahoo uses null for missing bars
        if not all(math.isfinite(x) for x in (o, h, l, c)) or min(o, h, l, c) <= 0:
            continue
        if h < max(o, c, l) or l > min(o, c, h):
            continue
        t = datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(IST)
        key = t.strftime("%Y-%m-%d %H:%M") if intraday else t.strftime("%Y-%m-%d")
        bars[key] = {"date": key, "open": round(o, 4), "high": round(h, 4),
                     "low": round(l, 4), "close": round(c, 4), "volume": int(v)}
    return [bars[k] for k in sorted(bars)]


def merge(old, new, limit):
    merged = {b["date"]: b for b in (old or [])}
    merged.update({b["date"]: b for b in new})
    return [merged[k] for k in sorted(merged)][-limit:]


def main():
    previous = {}
    if os.path.exists(OUTPUT):
        try:
            with open(OUTPUT, encoding="utf-8") as f:
                previous = json.load(f).get("symbols", {})
        except (OSError, ValueError):
            previous = {}
    symbols, ok = dict(previous), 0
    now = int(time.time())
    for name, sector in STOCKS.items():
        entry = dict(previous.get(name) or {})
        entry.update({"name": name, "sector": sector})
        entry.setdefault("daily", [])
        entry.setdefault("intraday", [])
        yahoo = urllib.parse.quote(name + ".NS")
        try:
            daily_q = urllib.parse.urlencode({"range": "10y", "interval": "1d"})
            daily = parse_chart(fetch_json(URL.format(yahoo, daily_q)), False)
            if daily:
                entry["daily"] = merge(entry["daily"], daily, 3500)
                ok += 1
            else:
                print(f"WARN {name}: no daily bars, keeping previous")
            # Yahoo limits 30m history to roughly the last 60 days
            intra_q = urllib.parse.urlencode({"period1": now - 58 * 86400, "period2": now,
                                              "interval": "30m"})
            try:
                intra = parse_chart(fetch_json(URL.format(yahoo, intra_q)), True)
                if intra:
                    entry["intraday"] = merge(entry["intraday"], intra, 6000)
                else:
                    print(f"WARN {name}: no 30m bars, keeping previous")
            except RuntimeError as exc:
                print(f"WARN {name}: 30m failed: {exc}")
            symbols[name] = entry
            print(f"{name}: daily={len(entry['daily'])} intraday={len(entry['intraday'])}")
        except RuntimeError as exc:
            print(f"WARN {name}: {exc}; keeping previous")
        time.sleep(1.0)
    if ok == 0:
        raise SystemExit("No symbol returned fresh daily data; market.json not changed.")
    out = {"updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "source": "Yahoo Finance public chart endpoint (unofficial, may be delayed)",
           "timezone": "Asia/Kolkata", "symbols": symbols}
    os.makedirs("data", exist_ok=True)
    tmp = OUTPUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"))
    os.replace(tmp, OUTPUT)
    print(f"Updated {ok}/{len(STOCKS)} symbols")


if __name__ == "__main__":
    main()
