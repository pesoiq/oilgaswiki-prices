#!/usr/bin/env python3
"""Fetch real-time global oil/gas benchmarks + official GME Oman marker + compute Arab OSP crudes.

Multi-provider resilient architecture (Python 3 stdlib only, zero pip dependencies):
  1. Primary live futures (ICE Brent @LCO.1, NYMEX WTI @CL.1, NYMEX Natural Gas @NG.1):
     CNBC Futures Quote API (single HTTP call, exact ICE Brent, no rate-limit issues).
  2. Sparkline enrichment & automatic fallback:
     Yahoo Finance chart API (query2 -> query1, polite spacing, non-fatal if rate-limited)
     + rolling sparkline preservation from previous data/prices.json.
  3. Optional upgrade: OILPRICE_API_KEY env var (OilPriceAPI live quotes overlay).
  4. Official Gulf benchmark: Gulf Mercantile Exchange (gulfmerc.com) OQD Oman Marker Price + 30-day series.
  5. Arab Gulf crudes (Iraq, Saudi Arabia, UAE, Oman, Qatar, Kuwait, Bahrain + OPEC Basket):
     Computed transparently from Official GME Oman Marker +/- verified monthly OSP differentials in osp_config.json.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

NY_TZ = ZoneInfo("America/New_York")

ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT_DIR / "osp_config.json"
OUT_PATH = ROOT_DIR / "data" / "prices.json"

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

GLOBAL_SPECS = [
    {
        "id": "brent",
        "cnbc_symbol": "@LCO.1",
        "yahoo_symbol": "BZ=F",
        "oilpriceapi_code": "BRENT_CRUDE_USD",
        "name_ar": "خام برنت",
        "name_en": "ICE Brent Crude",
        "exchange": "ICE Futures Europe",
        "unit_ar": "دولار / برميل",
        "unit_en": "USD/bbl",
        "decimals": 2,
        "min_valid": 15.0,
        "max_valid": 300.0,
    },
    {
        "id": "wti",
        "cnbc_symbol": "@CL.1",
        "yahoo_symbol": "CL=F",
        "oilpriceapi_code": "WTI_USD",
        "name_ar": "خام غرب تكساس",
        "name_en": "WTI Crude",
        "exchange": "NYMEX",
        "unit_ar": "دولار / برميل",
        "unit_en": "USD/bbl",
        "decimals": 2,
        "min_valid": 15.0,
        "max_valid": 300.0,
    },
    {
        "id": "natgas",
        "cnbc_symbol": "@NG.1",
        "yahoo_symbol": "NG=F",
        "oilpriceapi_code": "NATURAL_GAS_USD",
        "name_ar": "الغاز الطبيعي (هنري هب)",
        "name_en": "Natural Gas (Henry Hub)",
        "exchange": "NYMEX",
        "unit_ar": "دولار / مليون و.ح.ب",
        "unit_en": "USD/MMBtu",
        "decimals": 3,
        "min_valid": 0.5,
        "max_valid": 50.0,
    },
]


def http_get_text(url: str, headers: dict[str, str] | None = None, timeout: int = 20) -> str:
    req_headers = {"User-Agent": UA, "Accept": "application/json,text/html,*/*"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        charset = resp.headers.get_content_charset() or "utf-8"
        return resp.read().decode(charset, errors="replace")


def parse_num(val: Any, default: float | None = None) -> float | None:
    if val is None:
        return default
    s = str(val).strip().replace(",", "").replace("%", "").replace("+", "")
    if not s or s.upper() in {"UNCH", "N/A", "NONE", "--"}:
        return 0.0 if s.upper() == "UNCH" else default
    try:
        return float(s)
    except ValueError:
        return default


def load_previous_output() -> dict[str, Any]:
    if not OUT_PATH.exists():
        return {}
    try:
        return json.loads(OUT_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def fetch_cnbc_batch() -> dict[str, dict[str, Any]]:
    symbols = "|".join(s["cnbc_symbol"] for s in GLOBAL_SPECS)
    url = (
        "https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol"
        f"?symbols={urllib.parse.quote(symbols, safe='|@.')}"
        "&requestMethod=itv&noform=1&partnerId=2&fund=1&exthrs=1&output=json&events=1"
    )
    raw = json.loads(http_get_text(url))
    quotes = raw.get("FormattedQuoteResult", {}).get("FormattedQuote", [])
    if isinstance(quotes, dict):
        quotes = [quotes]
    by_sym: dict[str, dict[str, Any]] = {}
    for q in quotes:
        sym = q.get("symbol")
        if sym:
            by_sym[sym] = q
    return by_sym


def fetch_yahoo_chart(yahoo_symbol: str, decimals: int, min_v: float, max_v: float) -> dict[str, Any] | None:
    for host in ("query2.finance.yahoo.com", "query1.finance.yahoo.com"):
        url = f"https://{host}/v8/finance/chart/{urllib.parse.quote(yahoo_symbol)}?interval=1h&range=5d"
        try:
            raw = json.loads(http_get_text(url, timeout=12))
            res = raw.get("chart", {}).get("result")
            if not res:
                continue
            item = res[0]
            meta = item.get("meta", {})
            price = parse_num(meta.get("regularMarketPrice"))
            raw_closes = item.get("indicators", {}).get("quote", [{}])[0].get("close") or []
            timestamps = item.get("timestamp") or []
            closes: list[float] = []
            session_closes: dict[str, float] = {}
            for i, c in enumerate(raw_closes):
                if c is None:
                    continue
                val = float(c)
                if not (min_v <= val <= max_v):
                    continue
                rv = round(val, decimals)
                closes.append(rv)
                if i < len(timestamps) and timestamps[i]:
                    d_ny = dt.datetime.fromtimestamp(int(timestamps[i]), tz=NY_TZ)
                    sess_d = (d_ny + dt.timedelta(days=1)).date() if d_ny.hour >= 18 else d_ny.date()
                    session_closes[sess_d.isoformat()] = rv
            ordered_sessions = [v for _, v in sorted(session_closes.items())]
            last_sess_close = ordered_sessions[-1] if len(ordered_sessions) >= 1 else None
            last_sess_prev = ordered_sessions[-2] if len(ordered_sessions) >= 2 else None

            explicit_prev = parse_num(meta.get("previousClose"))
            prev = explicit_prev if explicit_prev is not None else (
                last_sess_prev if last_sess_prev is not None else parse_num(meta.get("chartPreviousClose"))
            )
            mkt_ts = meta.get("regularMarketTime")
            mkt_iso = (
                dt.datetime.fromtimestamp(int(mkt_ts), tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                if mkt_ts
                else None
            )
            return {
                "price": round(price, decimals) if (price is not None and min_v <= price <= max_v) else None,
                "prev_close": round(prev, decimals) if prev is not None else None,
                "last_session_close": last_sess_close,
                "last_session_prev_close": last_sess_prev,
                "sparkline": closes[-24:],
                "market_time_utc": mkt_iso,
            }
        except Exception:
            continue
    return None


def parse_cnbc_time(raw_time: str | None) -> str:
    now_iso = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not raw_time:
        return now_iso
    s = raw_time.strip()
    # Formats like "2026-12-25" or "2026-12-28T07:30:05.000-0500"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return f"{s}T21:00:00Z"
    norm = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", s)
    try:
        parsed = dt.datetime.fromisoformat(norm)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        pass
    m = re.match(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})", s)
    if m:
        return m.group(1) + "Z"
    return now_iso


def is_futures_schedule_closed(now_utc: dt.datetime | None = None) -> bool:
    now_ny = (now_utc or dt.datetime.now(dt.timezone.utc)).astimezone(NY_TZ)
    dow = now_ny.weekday()  # Mon=0 .. Sun=6
    hr = now_ny.hour
    if dow == 5:  # Saturday
        return True
    if dow == 6 and hr < 18:  # Sunday before 18:00 ET
        return True
    if dow == 4 and hr >= 17:  # Friday from 17:00 ET
        return True
    if 0 <= dow <= 3 and hr == 17:  # Mon-Thu settlement break 17:00-18:00 ET
        return True
    return False


def detect_quote_closed(
    q: dict[str, Any] | None,
    market_time_iso: str | None,
    schedule_closed: bool,
    now_utc: dt.datetime,
) -> bool:
    if schedule_closed:
        return True
    status = str((q or {}).get("curmktstatus") or "").strip().upper()
    if status in {"CLOSED", "POST_MKT", "PRE_MKT"}:
        return True
    if market_time_iso:
        try:
            q_dt = dt.datetime.fromisoformat(market_time_iso.replace("Z", "+00:00"))
            if (now_utc - q_dt).total_seconds() > 4 * 3600:
                return True
        except ValueError:
            pass
    return False


def build_global_benchmarks(prev_benchmarks: dict[str, dict[str, Any]], errors: list[str]) -> list[dict[str, Any]]:
    cnbc_map: dict[str, dict[str, Any]] = {}
    try:
        cnbc_map = fetch_cnbc_batch()
    except Exception as exc:
        errors.append(f"cnbc_batch: {exc}")

    now_utc = dt.datetime.now(dt.timezone.utc)
    schedule_closed = is_futures_schedule_closed(now_utc)
    results: list[dict[str, Any]] = []
    for idx, spec in enumerate(GLOBAL_SPECS):
        dec = spec["decimals"]
        prev_saved = prev_benchmarks.get(spec["id"], {})
        q = cnbc_map.get(spec["cnbc_symbol"])

        # Polite spacing before optional Yahoo sparkline / fallback request
        if idx > 0:
            time.sleep(0.4)
        yahoo = fetch_yahoo_chart(spec["yahoo_symbol"], dec, spec["min_valid"], spec["max_valid"])

        price: float | None = None
        prev_close: float | None = None
        change: float | None = None
        change_pct: float | None = None
        market_time_utc: str | None = None
        source = "CNBC Futures"

        if q:
            p = parse_num(q.get("last"))
            if p is not None and spec["min_valid"] <= p <= spec["max_valid"]:
                price = round(p, dec)
                pc = parse_num(q.get("previous_day_closing"))
                prev_close = round(pc, dec) if pc is not None else price
                chg = parse_num(q.get("change"))
                pct = parse_num(q.get("change_pct"))
                change = round(chg, dec) if chg is not None else round(price - prev_close, dec)
                change_pct = (
                    round(pct, 2)
                    if pct is not None
                    else (round((change / prev_close) * 100.0, 2) if prev_close else 0.0)
                )
                market_time_utc = parse_cnbc_time(q.get("last_time"))

        # Fallback to Yahoo if CNBC did not yield valid quote
        if price is None and yahoo and yahoo.get("price") is not None:
            price = yahoo["price"]
            prev_close = yahoo["prev_close"] if yahoo["prev_close"] is not None else price
            change = round(price - prev_close, dec)
            change_pct = round((change / prev_close) * 100.0, 2) if prev_close else 0.0
            market_time_utc = yahoo["market_time_utc"] or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            source = "Yahoo Finance Futures"

        # Final fallback to previous saved value (marked stale)
        if price is None:
            errors.append(f"{spec['id']}: no live quote from CNBC or Yahoo")
            if prev_saved:
                fb = dict(prev_saved)
                fb["stale"] = True
                results.append(fb)
            continue

        is_closed = detect_quote_closed(q, market_time_utc, schedule_closed, now_utc)

        # When markets are closed (weekend/holiday) and CNBC resets change to 0 (UNCH),
        # recover real last-session change from Yahoo daily closes (same contract within 0.5%)
        # or from previous saved snapshot if matching the exact same closing price.
        if is_closed and abs(change or 0.0) < 1e-6:
            y_last = yahoo.get("last_session_close") if yahoo else None
            y_prev = yahoo.get("last_session_prev_close") if yahoo else None
            if (
                y_last is not None
                and y_prev is not None
                and price > 0
                and abs(y_last - price) / price < 0.005
                and abs(price - y_prev) > 1e-6
            ):
                prev_close = y_prev
                change = round(price - prev_close, dec)
                change_pct = round((change / prev_close) * 100.0, 2) if prev_close else 0.0
            elif (
                prev_saved
                and prev_saved.get("price") is not None
                and abs(float(prev_saved["price"]) - price) < 1e-6
                and abs(float(prev_saved.get("change") or 0.0)) > 1e-6
            ):
                prev_close = round(float(prev_saved["prev_close"]), dec)
                change = round(float(prev_saved["change"]), dec)
                change_pct = round(float(prev_saved["change_pct"]), 2)

        # Build clean sparkline (prefer Yahoo 24h series adjusted/appended with live price, else rolling history)
        sparkline: list[float] = []
        if yahoo and len(yahoo.get("sparkline") or []) >= 4:
            sparkline = list(yahoo["sparkline"][-23:])
            # Avoid visual spike if Yahoo contract differs slightly (e.g. ICE vs NYMEX Brent);
            # shift Yahoo series gently to end cleanly at current live price
            offset = round(price - sparkline[-1], dec)
            if abs(offset) > 0:
                sparkline = [round(v + offset, dec) for v in sparkline]
            sparkline.append(price)
        else:
            old_spark = list(prev_saved.get("sparkline") or [])
            if not old_spark or abs(old_spark[-1] - price) > 1e-6:
                old_spark.append(price)
            sparkline = old_spark[-24:] if old_spark else [prev_close, price]

        results.append(
            {
                "id": spec["id"],
                "symbol": spec["cnbc_symbol"],
                "yahoo_symbol": spec["yahoo_symbol"],
                "name_ar": spec["name_ar"],
                "name_en": spec["name_en"],
                "exchange": spec["exchange"],
                "unit_ar": spec["unit_ar"],
                "unit_en": spec["unit_en"],
                "decimals": dec,
                "price": price,
                "prev_close": prev_close,
                "change": change,
                "change_pct": change_pct,
                "market_time_utc": market_time_utc,
                "market_status": "closed" if is_closed else "open",
                "sparkline": sparkline,
                "pricing_type": "live_futures",
                "pricing_label_ar": "إغلاق آخر جلسة" if is_closed else "مباشر (عقود آجلة)",
                "source": source,
                "stale": False,
            }
        )

    return results


def fetch_oilpriceapi_override(api_key: str, benchmarks_by_id: dict[str, dict[str, Any]]) -> None:
    """Optional enhancement: if OILPRICE_API_KEY is set, overlay latest quotes from OilPriceAPI."""
    for spec in GLOBAL_SPECS:
        code = spec.get("oilpriceapi_code")
        if not code or spec["id"] not in benchmarks_by_id:
            continue
        url = f"https://api.oilpriceapi.com/v1/prices/latest?by_code={code}"
        try:
            raw = json.loads(http_get_text(url, headers={"Authorization": f"Token {api_key}"}))
            data = raw.get("data", {})
            price = parse_num(data.get("price"))
            if price is None or not (spec["min_valid"] <= price <= spec["max_valid"]):
                continue
            b = benchmarks_by_id[spec["id"]]
            prev = b["prev_close"]
            b["price"] = round(price, spec["decimals"])
            b["change"] = round(price - prev, spec["decimals"])
            b["change_pct"] = round(((price - prev) / prev) * 100.0, 2) if prev else 0.0
            if data.get("created_at"):
                b["market_time_utc"] = data["created_at"]
            b["source"] = "OilPriceAPI"
        except Exception as exc:
            print(f"[warn] OilPriceAPI override skipped for {code}: {exc}", file=sys.stderr)


def fetch_gme_oman() -> dict[str, Any]:
    """Fetch official GME (formerly DME) Oman Crude Oil Futures OQD Marker Price."""
    html = http_get_text("https://www.gulfmerc.com/")

    m_marker = re.search(
        r"OQD\s+Marker\s+Price\s+([A-Za-z]+\s+\d{1,2},\s+\d{4})\s+is\s*(?:</span>)?\s*([0-9]+(?:\.[0-9]+)?)",
        html,
        re.IGNORECASE,
    )
    if not m_marker:
        raise ValueError("Could not parse OQD Marker Price from gulfmerc.com")

    marker_date_str = m_marker.group(1).strip()
    price = float(m_marker.group(2))
    if not (15.0 <= price <= 300.0):
        raise ValueError(f"Out-of-range GME Oman price: {price}")

    try:
        marker_date_iso = dt.datetime.strptime(marker_date_str, "%B %d, %Y").strftime("%Y-%m-%d")
    except ValueError:
        marker_date_iso = marker_date_str

    sparkline: list[float] = []
    m_series = re.search(
        r"name:\s*'Price USD'\s*,\s*data:\s*\[([^\]]+)\]",
        html,
        re.DOTALL | re.IGNORECASE,
    )
    if m_series:
        nums = re.findall(r"[0-9]+(?:\.[0-9]+)?", m_series.group(1))
        sparkline = [round(float(x), 2) for x in nums if 15.0 <= float(x) <= 300.0]

    prev_close = price
    if len(sparkline) >= 2:
        if abs(sparkline[-1] - price) < 0.01:
            prev_close = sparkline[-2]
        else:
            prev_close = sparkline[-1]
            sparkline.append(round(price, 2))
    elif not sparkline:
        sparkline = [round(price, 2)]

    change = round(price - prev_close, 2)
    change_pct = round((change / prev_close) * 100.0, 2) if prev_close else 0.0

    return {
        "id": "oman",
        "symbol": "GME:OQD",
        "name_ar": "خام عُمان (GME)",
        "name_en": "Oman Crude (GME OQD)",
        "exchange": "Gulf Mercantile Exchange (GME)",
        "unit_ar": "دولار / برميل",
        "unit_en": "USD/bbl",
        "decimals": 2,
        "price": round(price, 2),
        "prev_close": round(prev_close, 2),
        "change": change,
        "change_pct": change_pct,
        "market_time_utc": f"{marker_date_iso}T08:30:00Z" if len(marker_date_iso) == 10 else marker_date_iso,
        "marker_date": marker_date_iso,
        "sparkline": sparkline[-24:],
        "pricing_type": "official_exchange",
        "pricing_label_ar": "بورصة رسمية (GME)",
        "source": "Gulf Mercantile Exchange (gulfmerc.com)",
        "stale": False,
    }


def barrels_per_metric_ton(api_gravity: float) -> float:
    """Standard petroleum engineering conversion: SG = 141.5 / (API + 131.5); bbl/MT = 6.28981 / SG."""
    sg = 141.5 / (api_gravity + 131.5)
    return round(6.28981077 / sg, 3)


def build_arab_crudes(config: dict[str, Any], oman_benchmark: dict[str, Any]) -> list[dict[str, Any]]:
    oman_price = oman_benchmark["price"]
    oman_prev = oman_benchmark["prev_close"]
    oman_date = oman_benchmark.get("marker_date", "")

    items: list[dict[str, Any]] = []
    for c in config.get("arab_crudes", []):
        diff = float(c.get("osp_diff_usd", 0.0))
        est_price = round(oman_price + diff, 2)
        est_prev = round(oman_prev + diff, 2)
        change = round(est_price - est_prev, 2)
        change_pct = round((change / est_prev) * 100.0, 2) if est_prev else 0.0
        api_g = float(c["api_gravity"])
        bbl_per_mt = barrels_per_metric_ton(api_g)

        items.append(
            {
                "id": c["id"],
                "country_code": c["country_code"],
                "country_ar": c["country_ar"],
                "flag": c["flag"],
                "name_ar": c["name_ar"],
                "name_en": c["name_en"],
                "producer_ar": c["producer_ar"],
                "price": est_price,
                "price_per_mt": round(est_price * bbl_per_mt, 2),
                "bbl_per_mt": bbl_per_mt,
                "change": change,
                "change_pct": change_pct,
                "osp_diff_usd": diff,
                "osp_basis_ar": c["osp_basis_ar"],
                "effective_month_ar": c["effective_month_ar"],
                "benchmark_date": oman_date,
                "api_gravity": api_g,
                "sulfur_pct": float(c["sulfur_pct"]),
                "grade_type_ar": c["grade_type_ar"],
                "pricing_type": c["pricing_type"],
                "pricing_label_ar": c["pricing_label_ar"],
                "note_ar": c.get("note_ar", ""),
            }
        )

    opec = config.get("opec_basket_reference")
    if opec and opec.get("price_usd") is not None:
        opec_price = round(float(opec["price_usd"]), 2)
        prev = opec.get("prev_price_usd")
        change = round(opec_price - float(prev), 2) if prev is not None else None
        change_pct = round((change / float(prev)) * 100.0, 2) if (prev and change is not None) else None
        bbl_mt = barrels_per_metric_ton(32.7)
        items.append(
            {
                "id": "opec_basket",
                "country_code": "OPEC",
                "country_ar": "أوبك",
                "flag": "🛢️",
                "name_ar": "سلة أوبك المرجعية",
                "name_en": "OPEC Reference Basket (ORB)",
                "producer_ar": "منظمة أوبك (OPEC)",
                "price": opec_price,
                "price_per_mt": round(opec_price * bbl_mt, 2),
                "bbl_per_mt": bbl_mt,
                "change": change,
                "change_pct": change_pct,
                "osp_diff_usd": None,
                "osp_basis_ar": f"متوسط مرجّح يومي ({opec.get('date', '')})",
                "effective_month_ar": opec.get("date", "يومي"),
                "benchmark_date": opec.get("date", ""),
                "api_gravity": 32.7,
                "sulfur_pct": 1.77,
                "grade_type_ar": "متوسط مرجّح للخامات",
                "pricing_type": "official_daily_ref",
                "pricing_label_ar": "مرجع يومي رسمي",
                "note_ar": "متوسط مرجّح لخامات الدول الأعضاء في منظمة أوبك (يشمل العربي الخفيف، البصرة المتوسط، مربان، الخام الكويتي وغيرها).",
            }
        )

    return items


def main() -> int:
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    prev_out = load_previous_output()
    prev_benchmarks = {b["id"]: b for b in prev_out.get("benchmarks", [])}
    errors: list[str] = []

    benchmarks = build_global_benchmarks(prev_benchmarks, errors)
    benchmarks_by_id = {b["id"]: b for b in benchmarks}

    oilprice_key = os.environ.get("OILPRICE_API_KEY", "").strip()
    if oilprice_key:
        fetch_oilpriceapi_override(oilprice_key, benchmarks_by_id)

    try:
        oman_item = fetch_gme_oman()
        benchmarks.append(oman_item)
        benchmarks_by_id["oman"] = oman_item
    except Exception as exc:
        errors.append(f"oman: {exc}")
        if "oman" in prev_benchmarks:
            fallback = dict(prev_benchmarks["oman"])
            fallback["stale"] = True
            benchmarks.append(fallback)
            benchmarks_by_id["oman"] = fallback

    if "oman" not in benchmarks_by_id or "brent" not in benchmarks_by_id:
        print(f"[error] Critical benchmarks missing. Errors: {errors}", file=sys.stderr)
        return 1

    arab_crudes = build_arab_crudes(config, benchmarks_by_id["oman"])
    now_utc = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    any_open = any(b.get("market_status") == "open" for b in benchmarks if b.get("pricing_type") == "live_futures")
    payload = {
        "schema_version": 1,
        "site": "OilGasWiki",
        "site_url": "https://www.oilgaswiki.com/",
        "updated_at_utc": now_utc,
        "osp_config_updated": config.get("config_updated_at"),
        "market_status": "open" if any_open else "closed",
        "benchmarks": benchmarks,
        "arab_crudes": arab_crudes,
        "methodology_ar": (
            "تُحدّث أسعار خام برنت (ICE) وخام غرب تكساس (NYMEX) والغاز الطبيعي (Henry Hub) آلياً من بيانات العقود الآجلة العالمية، "
            "بينما يُجلب سعر خام عُمان مباشرةً من بورصة الخليج للسلع (GME). "
            "وتُحسب الأسعار التقديرية للخامات العربية (العراق، السعودية، الإمارات، قطر، الكويت، البحرين) "
            "بشفافية وفق المعادلة السوقية الرسمية: سعر خام القياس (عُمان/دبي) ± الفارق الشهري الرسمي (OSP) المعلن من شركات النفط الوطنية."
        ),
        "warnings": errors,
    }

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = OUT_PATH.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp_path.replace(OUT_PATH)

    print(f"OK: wrote {OUT_PATH} ({len(benchmarks)} benchmarks, {len(arab_crudes)} arab/OPEC grades)")
    for b in benchmarks:
        sign = "+" if b["change"] >= 0 else ""
        print(
            f"  {b['id']:8s} | {b['price']:>8} {b['unit_en']:10s} | {sign}{b['change']} ({sign}{b['change_pct']}%) | spark={len(b['sparkline'])} | src={b['source']}"
        )
    if errors:
        print("WARNINGS:", errors, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
