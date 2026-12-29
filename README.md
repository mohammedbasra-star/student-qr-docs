# نظام إصدار وثائق الطلاب برمز QR

نظام ويب برمجي متكامل لإصدار وثائق الطلاب بصيغة PDF عربية (RTL) مع رمز تحقق QR موقع رقمياً (`HMAC-SHA256`)، وصفحة تحقق عامة.

## المتطلبات
- Python 3.11+
- خط عربي مضمّن (`Amiri-Regular.ttf`, `Amiri-Bold.ttf`) داخل `app/static/fonts/`

## التثبيت والتشغيل
1. إنشاء البيئة الافتراضية وتثبيت الحزم:
   ```bash
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```
2. نسخ ملف الإعدادات وتعديله:
   ```bash
   cp .env.example .env
   ```
   > **تحذير:** يجب تثبيت `BASE_URL` و`QR_SIGNING_KEY` قبل أي إصدار حقيقي؛ تغييرهما لاحقاً يكسر روابط التحقق القديمة.
3. تهيئة المستخدمين التجريبيين وملف 100 طالب وهمي:
   ```bash
   .venv/bin/python scripts/seed_demo.py
   ```
4. تشغيل الخادم:
   ```bash
   .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
   ```

## تشغيل الاختبارات
```bash
.venv/bin/pytest -v
```

## النسخ الاحتياطي
انسخ ملف قاعدة البيانات `data/app.db` ومجلد الملفات المولدة `data/generated/` دورياً إلى وسيلة تخزين خارجية.
