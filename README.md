# F-Style Scalper Bot

بوت تداول ورقي (Paper Trading) يجلب أسعار Bybit أو Binance الحقيقية، ويطبّق فلاتر F-Style Scalper (الحجم الذكي + RSI + Heikin Ashi) مع SL وثلاثة أهداف، وواجهة ويب مباشرة.

لا يرسل أوامر حقيقية. لا توجد مفاتيح API لأنه يستخدم بيانات السوق العامة فقط.

## التشغيل محليًا

```
pip install -r requirements.txt
python app.py
```

ثم افتح http://localhost:8000

## الرفع على GitHub

1. أنشئ مستودعًا جديدًا (Repository) على github.com.
2. ارفع كل الملفات (Add file → Upload files) أو استخدم:

```
git init && git add . && git commit -m "init"
git branch -M main
git remote add origin https://github.com/USERNAME/fstyle-bot.git
git push -u origin main
```

## النشر على Railway

1. railway.app → New Project → Deploy from GitHub repo → اختر المستودع.
2. تبويب Variables: أضف المتغيرات من .env.example عند الحاجة (كلها اختيارية، لها قيم افتراضية).
3. تبويب Settings → Networking → Generate Domain للحصول على رابط الواجهة.

مهم: Bybit وBinance (العقود) تحجبان عناوين أمريكا. في Settings → Region اختر Europe (Amsterdam) أو Southeast Asia (Singapore). إذا ظهر خطأ 403/451 غيّر المنطقة أو المنصة (EXCHANGE=binance أو bybit).

## ملاحظات

- الحالة (الصفقات والإحصائيات) محفوظة في الذاكرة فقط وتُصفَّر عند إعادة تشغيل الخدمة.
- أبقِ --workers 1 في أمر التشغيل، فأكثر من worker يعني بوتات مكررة.
- منطق الإشارات تقديري لأن كود المؤشر الأصلي غير متاح.

- `pair_study.py`: الخطة الجديدة — جوج صفقات من الـ POC بالبروفايل بوحدو (باكتيست فقط).
