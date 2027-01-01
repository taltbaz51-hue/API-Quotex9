# شبل التداول — نسخة فحص Termux

## التثبيت على Android عبر Termux

1. نزّل Termux من مصدره الرسمي (يفضّل F-Droid أو GitHub الرسمي).
2. انقل `shibl-trading-termux.zip` إلى مجلد Downloads.
3. افتح Termux ونفّذ:

```bash
termux-setup-storage
cd ~/storage/downloads
unzip shibl-trading-termux.zip -d shibl-trading
cd shibl-trading
bash termux-install.sh
nano .env
bash termux-start.sh
```

4. افتح Chrome على الهاتف وانتقل إلى: `http://127.0.0.1:8000`
5. لإنشاء حساب، استخدم زر إنشاء حساب. إذا كان `SHIBL_REQUIRE_ACTIVATION=true` في `.env`، يلزم مفتاح اشتراك أنشأه المالك؛ للفحص المحلي فقط يمكن ضبطه `false` ثم إعادة تشغيل السيرفر.

## أوامر مفيدة

- إيقاف السيرفر: `Ctrl + C`
- إعادة التشغيل: `bash termux-start.sh`
- تحديث الحزم: `python -m pip install -r requirements-termux.txt --upgrade`
- السجلات تظهر مباشرة في نافذة Termux.

## إعدادات أساسية

- `SHIBL_DATA_DIR=./data` قاعدة البيانات محلية.
- `SHIBL_REQUIRE_ACTIVATION=false` يسمح بالتسجيل المحلي للاختبار فقط.
- `SHIBL_BRIDGE_ENABLED=false` يبقي اتصال الوسيط الخارجي معطلاً افتراضياً.
- `QUOTEX_LIVE_ALLOWED=false` يمنع فتح وضع LIVE افتراضياً.

## حدود مهمة يجب معرفتها قبل الاستخدام

- بيانات الأسعار الاصطناعية في هذا الإصدار بيانات محاكاة وليست أسعار سوق حقيقية.
- وضع PRACTICE المحلي يسجل أوامر محاكاة فقط، ونتيجة الربح/الخسارة فيه ليست نتيجة من Quotex ولا تمثل أداءً متوقعاً.
- محرك Waker يمسح السوق ويصدر إشارات؛ لا يقوم وحده بإرسال صفقات حقيقية.
- لا يوجد ضمن الملفات المرفقة بروتوكول رسمي موثق من Quotex لتنفيذ أوامر التداول. لذلك تم تعطيل تنفيذ LIVE ورفضه بدلاً من إظهار نجاح وهمي أو تعريض الحساب للخطر. لا تضع كلمة مرور الوسيط في Termux ولا تفعّل LIVE قبل وجود موصل معتمد واختباره.
- لا تشغّل السيرفر على `0.0.0.0` في شبكة عامة دون إعداد HTTPS ومصادقة وحماية مناسبة.

## النشر على Render

يوجد `render.yaml` للنشر. قبل النشر، اضبط أسرار المالك ومفاتيح الإدارة من لوحة Render، واحتفظ بقرص دائم لقاعدة SQLite. لا ترفع ملف `.env` أو كلمات المرور إلى GitHub.
