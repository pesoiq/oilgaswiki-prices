/**
 * OilGasWiki Live Oil & Gas Prices — Cloudflare Worker (Free Tier: 100,000 req/day)
 *
 * Multi-provider edge-cached API (5 minutes / 300s TTL):
 *   - Primary live futures (ICE Brent @LCO.1, NYMEX WTI @CL.1, NYMEX Natural Gas @NG.1):
 *     CNBC Futures Quote API (single HTTP call, accurate ICE Brent, zero 429 rate-limits)
 *   - Official Gulf benchmark: Gulf Mercantile Exchange (gulfmerc.com) OQD Oman Marker Price
 *   - Arab Gulf crudes (Iraq, Saudi, UAE, Oman, Qatar, Kuwait, Bahrain + OPEC):
 *     Computed dynamically from GME Oman + GitHub osp_config.json
 *   - Automatic fallback to GitHub Actions data/prices.json if any upstream call fails
 *
 * Deployment (30 seconds in Cloudflare Dashboard):
 *   1. Workers & Pages -> Create -> Create Worker -> Name: oilgaswiki-prices
 *   2. Paste this entire file and click "Deploy".
 *   3. Optional: add Secret env var OILPRICE_API_KEY if you want OilPriceAPI quotes too.
 *   4. Test: https://oilgaswiki-prices.<your-subdomain>.workers.dev/prices.json
 */

const GITHUB_RAW_BASE = "https://raw.githubusercontent.com/pesoiq/oilgaswiki-prices/main";
const CACHE_TTL_SECONDS = 300; // 5 minutes edge cache

const UA =
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36";

const GLOBAL_SPECS = [
  {
    id: "brent",
    cnbc_symbol: "@LCO.1",
    yahoo_symbol: "BZ=F",
    oilpriceapi_code: "BRENT_CRUDE_USD",
    name_ar: "خام برنت",
    name_en: "ICE Brent Crude",
    exchange: "ICE Futures Europe",
    unit_ar: "دولار / برميل",
    unit_en: "USD/bbl",
    decimals: 2,
    min: 15,
    max: 300,
  },
  {
    id: "wti",
    cnbc_symbol: "@CL.1",
    yahoo_symbol: "CL=F",
    oilpriceapi_code: "WTI_USD",
    name_ar: "خام غرب تكساس",
    name_en: "WTI Crude",
    exchange: "NYMEX",
    unit_ar: "دولار / برميل",
    unit_en: "USD/bbl",
    decimals: 2,
    min: 15,
    max: 300,
  },
  {
    id: "natgas",
    cnbc_symbol: "@NG.1",
    yahoo_symbol: "NG=F",
    oilpriceapi_code: "NATURAL_GAS_USD",
    name_ar: "الغاز الطبيعي (هنري هب)",
    name_en: "Natural Gas (Henry Hub)",
    exchange: "NYMEX",
    unit_ar: "دولار / مليون و.ح.ب",
    unit_en: "USD/MMBtu",
    decimals: 3,
    min: 0.5,
    max: 50,
  },
];

function roundTo(val, dec) {
  const f = Math.pow(10, dec);
  return Math.round(val * f) / f;
}

function parseNum(val, fallback = null) {
  if (val === null || val === undefined) return fallback;
  const s = String(val).trim().replace(/[,%+]/g, "");
  if (!s) return fallback;
  if (s.toUpperCase() === "UNCH") return 0;
  const n = Number(s);
  return Number.isFinite(n) ? n : fallback;
}

function barrelsPerMetricTon(api) {
  const sg = 141.5 / (api + 131.5);
  return roundTo(6.28981077 / sg, 3);
}

function parseCnbcTime(raw) {
  const now = new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
  if (!raw) return now;
  const s = String(raw).trim();
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return `${s}T21:00:00Z`;
  const m = s.match(/(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})/);
  return m ? `${m[1]}Z` : now;
}

async function fetchCnbcBatch() {
  const symbols = GLOBAL_SPECS.map((s) => s.cnbc_symbol).join("|");
  const url =
    "https://quote.cnbc.com/quote-html-webservice/restQuote/symbolType/symbol?symbols=" +
    encodeURIComponent(symbols) +
    "&requestMethod=itv&noform=1&partnerId=2&fund=1&exthrs=1&output=json&events=1";
  const resp = await fetch(url, { headers: { "User-Agent": UA } });
  if (!resp.ok) throw new Error(`CNBC HTTP ${resp.status}`);
  const data = await resp.json();
  let quotes = data?.FormattedQuoteResult?.FormattedQuote || [];
  if (!Array.isArray(quotes)) quotes = [quotes];
  const map = {};
  for (const q of quotes) {
    if (q?.symbol) map[q.symbol] = q;
  }
  return map;
}

async function fetchGmeOman() {
  const resp = await fetch("https://www.gulfmerc.com/", { headers: { "User-Agent": UA } });
  if (!resp.ok) throw new Error(`GME HTTP ${resp.status}`);
  const html = await resp.text();
  const m = html.match(
    /OQD\s+Marker\s+Price\s+([A-Za-z]+\s+\d{1,2},\s+\d{4})\s+is\s*(?:<\/span>)?\s*([0-9]+(?:\.[0-9]+)?)/i
  );
  if (!m) throw new Error("Failed parsing GME OQD Marker");
  const dateStr = m[1].trim();
  const price = Number(m[2]);
  if (!Number.isFinite(price) || price < 15 || price > 300) {
    throw new Error(`Invalid GME Oman price: ${price}`);
  }
  const parsedDate = new Date(dateStr + " UTC");
  const markerDate = Number.isNaN(parsedDate.getTime())
    ? dateStr
    : parsedDate.toISOString().slice(0, 10);

  let sparkline = [];
  const ms = html.match(/name:\s*'Price USD'\s*,\s*data:\s*\[([^\]]+)\]/i);
  if (ms) {
    sparkline = (ms[1].match(/[0-9]+(?:\.[0-9]+)?/g) || [])
      .map(Number)
      .filter((v) => v >= 15 && v <= 300)
      .map((v) => roundTo(v, 2));
  }
  let prevClose = price;
  if (sparkline.length >= 2) {
    if (Math.abs(sparkline[sparkline.length - 1] - price) < 0.01) {
      prevClose = sparkline[sparkline.length - 2];
    } else {
      prevClose = sparkline[sparkline.length - 1];
      sparkline.push(roundTo(price, 2));
    }
  } else if (!sparkline.length) {
    sparkline = [roundTo(price, 2)];
  }
  const change = roundTo(price - prevClose, 2);
  const changePct = prevClose ? roundTo((change / prevClose) * 100, 2) : 0;

  return {
    id: "oman",
    symbol: "GME:OQD",
    name_ar: "خام عُمان (GME)",
    name_en: "Oman Crude (GME OQD)",
    exchange: "Gulf Mercantile Exchange (GME)",
    unit_ar: "دولار / برميل",
    unit_en: "USD/bbl",
    decimals: 2,
    price: roundTo(price, 2),
    prev_close: roundTo(prevClose, 2),
    change,
    change_pct: changePct,
    market_time_utc: markerDate.length === 10 ? `${markerDate}T08:30:00Z` : markerDate,
    marker_date: markerDate,
    sparkline: sparkline.slice(-24),
    pricing_type: "official_exchange",
    pricing_label_ar: "بورصة رسمية (GME)",
    source: "Gulf Mercantile Exchange (gulfmerc.com)",
    stale: false,
  };
}

function buildArabCrudes(config, oman) {
  const list = (config.arab_crudes || []).map((c) => {
    const diff = Number(c.osp_diff_usd || 0);
    const price = roundTo(oman.price + diff, 2);
    const prev = roundTo(oman.prev_close + diff, 2);
    const change = roundTo(price - prev, 2);
    const changePct = prev ? roundTo((change / prev) * 100, 2) : 0;
    const bblMt = barrelsPerMetricTon(Number(c.api_gravity));
    return {
      id: c.id,
      country_code: c.country_code,
      country_ar: c.country_ar,
      flag: c.flag,
      name_ar: c.name_ar,
      name_en: c.name_en,
      producer_ar: c.producer_ar,
      price,
      price_per_mt: roundTo(price * bblMt, 2),
      bbl_per_mt: bblMt,
      change,
      change_pct: changePct,
      osp_diff_usd: diff,
      osp_basis_ar: c.osp_basis_ar,
      effective_month_ar: c.effective_month_ar,
      benchmark_date: oman.marker_date || "",
      api_gravity: Number(c.api_gravity),
      sulfur_pct: Number(c.sulfur_pct),
      grade_type_ar: c.grade_type_ar,
      pricing_type: c.pricing_type,
      pricing_label_ar: c.pricing_label_ar,
      note_ar: c.note_ar || "",
    };
  });

  const opec = config.opec_basket_reference;
  if (opec && opec.price_usd !== undefined && opec.price_usd !== null) {
    const p = roundTo(Number(opec.price_usd), 2);
    const prev =
      opec.prev_price_usd !== null && opec.prev_price_usd !== undefined
        ? Number(opec.prev_price_usd)
        : null;
    const change = prev !== null ? roundTo(p - prev, 2) : null;
    const changePct = prev && change !== null ? roundTo((change / prev) * 100, 2) : null;
    const bblMt = barrelsPerMetricTon(32.7);
    list.push({
      id: "opec_basket",
      country_code: "OPEC",
      country_ar: "أوبك",
      flag: "🛢️",
      name_ar: "سلة أوبك المرجعية",
      name_en: "OPEC Reference Basket (ORB)",
      producer_ar: "منظمة أوبك (OPEC)",
      price: p,
      price_per_mt: roundTo(p * bblMt, 2),
      bbl_per_mt: bblMt,
      change,
      change_pct: changePct,
      osp_diff_usd: null,
      osp_basis_ar: `متوسط مرجّح يومي (${opec.date || ""})`,
      effective_month_ar: opec.date || "يومي",
      benchmark_date: opec.date || "",
      api_gravity: 32.7,
      sulfur_pct: 1.77,
      grade_type_ar: "متوسط مرجّح للخامات",
      pricing_type: "official_daily_ref",
      pricing_label_ar: "مرجع يومي رسمي",
      note_ar: "متوسط مرجّح لخامات الدول الأعضاء في منظمة أوبك.",
    });
  }
  return list;
}

function corsHeaders(extra = {}) {
  return {
    "Content-Type": "application/json; charset=utf-8",
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, OPTIONS",
    "Cache-Control": `public, max-age=${CACHE_TTL_SECONDS}, s-maxage=${CACHE_TTL_SECONDS}`,
    ...extra,
  };
}

export default {
  async fetch(request, env, ctx) {
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: corsHeaders() });
    }

    const url = new URL(request.url);
    const cacheKey = new Request(`${url.origin}/prices.json`, { method: "GET" });
    const cache = caches.default;

    if (url.searchParams.get("refresh") !== "1") {
      const cached = await cache.match(cacheKey);
      if (cached) return cached;
    }

    try {
      const [configRes, ghBackupRes, cnbcRes, omanRes] = await Promise.allSettled([
        fetch(`${GITHUB_RAW_BASE}/osp_config.json`, { headers: { "User-Agent": UA } }).then((r) => {
          if (!r.ok) throw new Error(`osp_config HTTP ${r.status}`);
          return r.json();
        }),
        fetch(`${GITHUB_RAW_BASE}/data/prices.json`, { headers: { "User-Agent": UA } }).then((r) =>
          r.ok ? r.json() : null
        ),
        fetchCnbcBatch(),
        fetchGmeOman(),
      ]);

      const ghBackup = ghBackupRes.status === "fulfilled" ? ghBackupRes.value : null;
      const ghBenchMap = {};
      if (ghBackup?.benchmarks) {
        for (const b of ghBackup.benchmarks) ghBenchMap[b.id] = b;
      }

      if (configRes.status !== "fulfilled") {
        if (ghBackup) {
          return new Response(JSON.stringify(ghBackup), {
            status: 200,
            headers: corsHeaders({ "X-OGW-Source": "github-fallback" }),
          });
        }
        throw new Error("Could not load osp_config.json");
      }

      const config = configRes.value;
      const cnbcMap = cnbcRes.status === "fulfilled" ? cnbcRes.value : {};
      const warnings = [];
      if (cnbcRes.status !== "fulfilled") warnings.push(`cnbc: ${cnbcRes.reason?.message}`);

      const benchmarks = [];
      for (const spec of GLOBAL_SPECS) {
        const q = cnbcMap[spec.cnbc_symbol];
        const prevSpark = ghBenchMap[spec.id]?.sparkline || [];
        const p = q ? parseNum(q.last) : null;
        if (p !== null && p >= spec.min && p <= spec.max) {
          const price = roundTo(p, spec.decimals);
          const pc = parseNum(q.previous_day_closing, price);
          const prevClose = roundTo(pc, spec.decimals);
          const chg = parseNum(q.change);
          const pct = parseNum(q.change_pct);
          const change = chg !== null ? roundTo(chg, spec.decimals) : roundTo(price - prevClose, spec.decimals);
          const changePct =
            pct !== null ? roundTo(pct, 2) : prevClose ? roundTo((change / prevClose) * 100, 2) : 0;

          let spark = prevSpark.length ? [...prevSpark] : [prevClose, price];
          if (Math.abs(spark[spark.length - 1] - price) > 1e-6) {
            spark = [...spark.slice(-23), price];
          }

          benchmarks.push({
            id: spec.id,
            symbol: spec.cnbc_symbol,
            yahoo_symbol: spec.yahoo_symbol,
            name_ar: spec.name_ar,
            name_en: spec.name_en,
            exchange: spec.exchange,
            unit_ar: spec.unit_ar,
            unit_en: spec.unit_en,
            decimals: spec.decimals,
            price,
            prev_close: prevClose,
            change,
            change_pct: changePct,
            market_time_utc: parseCnbcTime(q.last_time),
            sparkline: spark,
            pricing_type: "live_futures",
            pricing_label_ar: "مباشر (عقود آجلة)",
            source: "CNBC Futures (Cloudflare Edge)",
            stale: false,
          });
        } else if (ghBenchMap[spec.id]) {
          benchmarks.push({ ...ghBenchMap[spec.id], stale: true });
        }
      }

      let oman = null;
      if (omanRes.status === "fulfilled") {
        oman = omanRes.value;
        benchmarks.push(oman);
      } else {
        warnings.push(`oman: ${omanRes.reason?.message}`);
        if (ghBenchMap.oman) {
          oman = { ...ghBenchMap.oman, stale: true };
          benchmarks.push(oman);
        }
      }

      if (!oman || benchmarks.length < 3) {
        if (ghBackup) {
          return new Response(JSON.stringify(ghBackup), {
            status: 200,
            headers: corsHeaders({ "X-OGW-Source": "github-fallback" }),
          });
        }
        throw new Error(`Incomplete data: ${warnings.join("; ")}`);
      }

      if (env?.OILPRICE_API_KEY) {
        await Promise.allSettled(
          GLOBAL_SPECS.map(async (spec) => {
            const b = benchmarks.find((x) => x.id === spec.id);
            if (!b) return;
            const r = await fetch(
              `https://api.oilpriceapi.com/v1/prices/latest?by_code=${spec.oilpriceapi_code}`,
              { headers: { Authorization: `Token ${env.OILPRICE_API_KEY}` } }
            );
            if (!r.ok) return;
            const d = (await r.json())?.data;
            const p = parseNum(d?.price);
            if (p !== null && p >= spec.min && p <= spec.max) {
              b.price = roundTo(p, spec.decimals);
              b.change = roundTo(b.price - b.prev_close, spec.decimals);
              b.change_pct = b.prev_close ? roundTo((b.change / b.prev_close) * 100, 2) : 0;
              if (d.created_at) b.market_time_utc = d.created_at;
              b.source = "OilPriceAPI (Cloudflare Edge)";
            }
          })
        );
      }

      const payload = {
        schema_version: 1,
        site: "OilGasWiki",
        site_url: "https://www.oilgaswiki.com/",
        updated_at_utc: new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
        osp_config_updated: config.config_updated_at,
        benchmarks,
        arab_crudes: buildArabCrudes(config, oman),
        methodology_ar:
          "تُحدّث أسعار خام برنت (ICE) وخام غرب تكساس (NYMEX) والغاز الطبيعي (Henry Hub) آلياً كل 5 دقائق عبر Cloudflare Edge، بينما يُجلب سعر خام عُمان مباشرةً من بورصة الخليج للسلع (GME)، وتُحسب الخامات العربية وفق المعادلة الرسمية: عُمان/دبي ± الفارق الشهري الرسمي (OSP).",
        warnings,
      };

      const response = new Response(JSON.stringify(payload), {
        status: 200,
        headers: corsHeaders({ "X-OGW-Source": "cloudflare-live" }),
      });
      ctx.waitUntil(cache.put(cacheKey, response.clone()));
      return response;
    } catch (err) {
      try {
        const fb = await fetch(`${GITHUB_RAW_BASE}/data/prices.json`, {
          headers: { "User-Agent": UA },
        });
        if (fb.ok) {
          return new Response(await fb.text(), {
            status: 200,
            headers: corsHeaders({ "X-OGW-Source": "github-emergency-fallback" }),
          });
        }
      } catch (_) {}
      return new Response(JSON.stringify({ error: String(err) }), {
        status: 502,
        headers: corsHeaders(),
      });
    }
  },
};
