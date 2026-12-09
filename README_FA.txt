HASAN AI SIGNAL PRO V3  (استراتژی HASAN_AGENTS v15 روی GitHub Actions)

فایل‌ها:
- market_status.py : Breakout V2.34 روی M30 (شکست ۲۰ کندل + EMA200، SL=0.5 ATR، TP=3 ATR) + HalfTrend روی M3 + ایجنت خبر
- .github/workflows/market-status.yml : اجرا هر ۵ دقیقه
- signal_history.json : جلوگیری از ارسال تکراری

نصب: همان مراحل نسخه قبل (جایگزینی سه فایل، حفظ Secrets، فعال‌کردن Read and write permissions، اجرای دستی Workflow).

ایجنت خبر: ۳۰ دقیقه قبل از خبر مهم دلار، لحظه‌ی انتشار، و پایان بازه پیام می‌دهد؛ در این بازه سیگنال جدید نمی‌فرستد.
این نسخه سفارش باز نمی‌کند و فقط سیگنال و تحلیل می‌فرستد. بدون الگوهای نموداری و Optimizer روزانه.
