HASAN AI SIGNAL PRO V2

فایل‌ها:
- market_status.py: دریافت کندل‌های بسته‌شده از biquote، تحلیل EMA/RSI/ATR و شکست ۲۰ کندل، ارسال سیگنال تلگرام
- .github/workflows/market-status.yml: اجرای زمان‌بندی‌شده هر ۵ دقیقه و ذخیره تاریخچه برای جلوگیری از تکرار
- signal_history.json: وضعیت سیگنال‌های ارسال‌شده

نصب در مخزن GitHub:
1) از فایل‌های فعلی نسخه پشتیبان بگیر.
2) market_status.py را در ریشه مخزن جایگزین کن.
3) فایل market-status.yml را در .github/workflows/ قرار بده و Workflow قدیمی Market Monitor را با آن جایگزین کن تا دو اجراکننده هم‌زمان نداشته باشی.
4) signal_history.json را در ریشه مخزن اضافه کن.
5) GitHub Secrets موجود TELEGRAM_BOT_TOKEN و TELEGRAM_CHAT_ID را حفظ کن.
6) در Settings > Actions > General، اجازه Read and write permissions برای GITHUB_TOKEN را فعال کن.
7) از Actions، HASAN AI Signal Engine را با Run workflow دستی اجرا کن.

نیازمندی‌های کد: فقط کتابخانه‌های استاندارد Python؛ نصب requirements لازم نیست.

منطق:
- فقط کندل‌های بسته‌شده بررسی می‌شوند.
- EMA20/EMA50 برای روند، RSI14 برای مومنتوم، شکست سقف/کف ۲۰ کندل برای ورود.
- SL=1 ATR و TP=2 ATR.
- سیگنال برای هر نماد/تایم‌فریم/کندل فقط یک‌بار ارسال می‌شود.

محدودیت مهم:
- زمان‌بندی GitHub Actions تضمین‌شده و لحظه‌ای نیست؛ اجرای cron هر ۵ دقیقه ممکن است با تأخیر انجام شود.
- سیگنال‌ها آزمایشی هستند و قبل از استفاده واقعی باید چند روز در حساب دمو/بک‌تست ارزیابی شوند.
- biquote منبع داده ثالث است؛ تازگی قیمت و دسترس‌پذیری آن در هر اجرا بررسی می‌شود.
- این کد سفارش معاملاتی باز نمی‌کند.
