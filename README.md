# OilGasWiki Live Oil, Gas & Arab Crude Prices

نظام مجاني 100% لعرض وتحديث أسعار النفط والغاز والخامات النفطية العربية على موقع **[OilGasWiki](https://www.oilgaswiki.com/)** (بلوجر) باستخدام **GitHub Actions + Cloudflare Workers**.

## ما الذي يغطيه النظام؟
1. **المؤشرات العالمية الحية (العقود الآجلة):**
   - خام برنت (`ICE Brent Crude`)
   - خام غرب تكساس (`NYMEX WTI Crude`)
   - الغاز الطبيعي (`Henry Hub Natural Gas`)
2. **خام القياس الإقليمي الرسمي:**
   - خام عُمان (`GME OQD Marker Price`) مباشرةً من بورصة الخليج للسلع (`gulfmerc.com`)
3. **الخامات النفطية العربية (7 دول عربية + سلة أوبك):**
   - 🇮🇶 العراق: البصرة المتوسط، البصرة الثقيل
   - 🇸🇦 السعودية: العربي الخفيف، العربي المتوسط، العربي الثقيل
   - 🇦🇪 الإمارات: خام مربان
   - 🇴🇲 عُمان: خام عُمان (GME)
   - 🇶🇦 قطر: قطر البري (دخان)، قطر البحري
   - 🇰🇼 الكويت: الخام الكويتي للتصدير (KEC)
   - 🇧🇭 البحرين: خام البحرين (بانوكو العربي المتوسط)
   - 🛢️ أوبك: سلة أوبك المرجعية (ORB)

## هيكل الملفات
- `osp_config.json` — فروقات الأسعار الرسمية الشهرية (`OSP`) والمواصفات الهندسية (`API°` و `%S`). **عدّله شهرياً من متصفح GitHub خلال ثوانٍ عند صدور نشرات أرامكو/سومو/أدنوك/قطر للطاقة/KPC.**
- `scripts/fetch_prices.py` — سكربت Python بدون أي مكتبات خارجية يجلب الأسعار ويولّد `data/prices.json`.
- `.github/workflows/update-prices.yml` — تحديث تلقائي كل 15 دقيقة عبر GitHub Actions.
- `data/prices.json` — ملف JSON العام الجاهز للقراءة من بلوجر مباشرة.
- `cloudflare-worker/worker.js` — (اختياري موصى به) كود Cloudflare Worker لتسريع التحديث كل **5 دقائق** على حافة Cloudflare Edge مجاناً حتى 100 ألف طلب يومياً.
- `blogger/oil-prices-page.html` — كود الصفحة الكاملة في بلوجر.
- `blogger/ticker-gadget.html` — كود الشريط العلوي المتحرك (إضافة أداة HTML/JavaScript في التنسيق).

## تفعيل Cloudflare Worker (اختياري لتحديث كل 5 دقائق)
1. افتح لوحة [Cloudflare Dashboard](https://dash.cloudflare.com/) ← **Workers & Pages** ← **Create** ← **Create Worker**.
2. سمّهِ `oilgaswiki-prices` والصق محتوى `cloudflare-worker/worker.js` ثم اضغط **Deploy**.
3. انسخ رابط الـ Worker (مثلاً `https://oilgaswiki-prices.xxxx.workers.dev/prices.json`) وضعه في متغير `WORKER_URL` داخل الصفحة والشريط.
4. *(اختياري مستقبلاً)* إذا أردت ربط مفتاح `OilPriceAPI` المجاني، أضف متغير بيئة سري باسم `OILPRICE_API_KEY` في GitHub Secrets أو Cloudflare Worker Secrets.
