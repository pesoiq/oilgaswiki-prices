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
- `cloudflare-worker/worker.js` — **المحرك الحيّ الأساسي** لتحديث الأسعار تلقائياً كل **5 دقائق** على حافة Cloudflare Edge مجاناً حتى 100 ألف طلب يومياً (يعمل باستقلالية كاملة دون الحاجة إلى GitHub Actions).
- `scripts/fetch_prices.py` — سكربت Python محلي (أو عبر GitHub Actions إذا كانت مفعّلة) لتوليد نسخة احتياطية محدثة في `data/prices.json`.
- `scripts/publish_blogger_page.py` — سكربت نشر وتحديث صفحة بلوجر مباشرة عبر Blogger API (مع خيار `--worker-url`).
- `data/prices.json` — ملف JSON احتياطي جاهز للقراءة الفورية من بلوجر.
- `blogger/oil-prices-page.html` — كود الصفحة الكاملة المنشورة على OilGasWiki (`https://www.oilgaswiki.com/p/oil-prices.html`).
- `blogger/ticker-gadget.html` — كود الشريط العلوي المتحرك (إضافة أداة HTML/JavaScript في التنسيق).

## تفعيل التحديث الحيّ كل 5 دقائق عبر Cloudflare Worker (دقيقة واحدة)
1. افتح لوحة [Cloudflare Dashboard](https://dash.cloudflare.com/) ← **Workers & Pages** ← **Create** ← **Create Worker**.
2. سمّهِ `oilgaswiki-prices` والصق محتوى `cloudflare-worker/worker.js` ثم اضغط **Deploy**.
3. انسخ رابط الـ Worker (مثلاً `https://oilgaswiki-prices.xxxx.workers.dev/prices.json`).
4. لتحديث صفحة بلوجر والشريط تلقائياً برابط الـ Worker، نفّذ الأمر:
   ```bash
   python3 scripts/publish_blogger_page.py --worker-url "https://oilgaswiki-prices.xxxx.workers.dev/prices.json"
   ```
5. *(اختياري مستقبلاً)* إذا أردت ربط مفتاح `OilPriceAPI` المجاني، أضف متغير بيئة سري باسم `OILPRICE_API_KEY` في إعدادات Cloudflare Worker.
