"""
HASAN AI SIGNAL PRO V3  (GitHub Actions, signal-only, no orders)

Strategy ported from HASAN_AGENTS v15:
  1) HASAN GOLD BREAKOUT V2.34 (M30): closed candle breaks the Donchian(20) of the previous 20 candles
     AND is on the right side of EMA200.  SL = ATR(14) x 0.5, TP = ATR(14) x 3 (ATR = simple average, like MT5 iATR).
  2) HalfTrend (Heikin Ashi, M3): trend flip on a closed M3 candle.  SL = ATR(14) x 0.5, TP = 3 x SL.
  3) News agent: high-impact USD events (ForexFactory calendar): alert 30 min before, at release, and when the window ends.
     New signals are paused inside the news window.
Only the Python standard library is used.
"""
import json
import os
import sys
import time
from datetime import datetime, timezone, timedelta
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

# ============================ SETTINGS ============================
BASE_URL = "https://biquote.io"
SYMBOL = "XAUUSD"
STATE_FILE = "signal_history.json"
NEWS_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"

# --- Breakout V2.34 ---
BREAKOUT = 20
TREND_EMA = 200
ATR_PERIOD = 14
SL_ATR = 0.50
TP_ATR = 3.0
MAX_SPREAD = 0.60            # 60 points on XAUUSD (point = 0.01)
BO_MAX_AGE_MIN = 12          # skip a signal if its candle closed more than this many minutes ago (cron delay)

# --- HalfTrend (M3 built from M1) ---
USE_HALFTREND = True
HT_AMPLITUDE = 2
HT_CHANNEL_DEV = 2
HT_SL_ATR = 0.50
HT_RR = 3.0
HT_MAX_AGE_MIN = 9
HT_SCAN_BARS = 3             # look for a flip in the last N closed M3 candles (cron runs every ~5 min)

# --- News ---
USE_NEWS = True
NEWS_BEFORE_MIN = 30
NEWS_AFTER_MIN = 30
# ==================================================================

FA_DIR = {"UP": "صعودی", "DOWN": "نزولی", "FLAT": "خنثی"}
FA_VIEW = {"BULLISH": "صعودی", "BEARISH": "نزولی", "NEUTRAL": "خنثی"}


# ---------------------------- HTTP ----------------------------
class MarketClosed(RuntimeError):
    pass


def http_json(url, timeout=25):
    request = Request(url, headers={"User-Agent": "HASAN-AI-SIGNAL-PRO/3.0"})
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {body[:200]}") from exc
    except (URLError, TimeoutError) as exc:
        raise RuntimeError(f"connection failed: {exc}") from exc


def parse_time(value):
    """ISO string or epoch (s / ms) -> aware UTC datetime."""
    if isinstance(value, (int, float)):
        v = float(value)
        return datetime.fromtimestamp(v / 1000.0 if v > 1e11 else v, tz=timezone.utc)
    s = str(value).strip().replace("Z", "+00:00")
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def get_bars(interval, limit, minutes):
    """Closed candles only, oldest first. Each bar: dict(t=open datetime, o,h,l,c)."""
    data = http_json(f"{BASE_URL}/api/{SYMBOL}/ohlc?{urlencode({'interval': interval, 'limit': limit})}")
    raw = data.get("bars") if isinstance(data, dict) else None
    if not isinstance(raw, list):
        raise RuntimeError(f"unexpected OHLC response for {interval}")
    bars = []
    for b in raw:
        if b.get("isOpen", False):
            continue
        bars.append(dict(t=parse_time(b["openTime"]), o=float(b["open"]), h=float(b["high"]),
                         l=float(b["low"]), c=float(b["close"])))
    bars.sort(key=lambda x: x["t"])
    now = datetime.now(timezone.utc)
    # safety: drop a candle that has not finished yet
    bars = [b for b in bars if b["t"] + timedelta(minutes=minutes) <= now + timedelta(seconds=5)]
    return bars


def get_tick():
    tick = http_json(f"{BASE_URL}/api/{SYMBOL}")
    if not isinstance(tick, dict) or not isinstance(tick.get("mid"), (int, float)):
        raise RuntimeError("invalid live quote")
    if tick.get("marketState") != "open" or tick.get("stale") is True:
        raise MarketClosed(f"marketState={tick.get('marketState')}")
    return tick


# ---------------------------- indicators ----------------------------
def ema_series(values, period):
    alpha = 2.0 / (period + 1.0)
    out, e = [], values[0]
    for v in values:
        e = alpha * v + (1.0 - alpha) * e
        out.append(e)
    return out


def rma_series(values, period):
    alpha = 1.0 / period
    out, e = [], values[0]
    for v in values:
        e = alpha * v + (1.0 - alpha) * e
        out.append(e)
    return out


def true_ranges(bars):
    trs = []
    for i, b in enumerate(bars):
        if i == 0:
            trs.append(b["h"] - b["l"])
        else:
            pc = bars[i - 1]["c"]
            trs.append(max(b["h"] - b["l"], abs(b["h"] - pc), abs(b["l"] - pc)))
    return trs


def atr_sma(bars, period=ATR_PERIOD):
    """MT5 iATR(14): simple average of the last 14 true ranges."""
    trs = true_ranges(bars)[-period:]
    return sum(trs) / len(trs)


def rsi_last(closes, period=14):
    ups, dns = [0.0], [0.0]
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        ups.append(max(d, 0.0))
        dns.append(max(-d, 0.0))
    u, d = rma_series(ups, period)[-1], rma_series(dns, period)[-1]
    return 100.0 if d == 0 else 100.0 - 100.0 / (1.0 + u / d)


def market_view(bars):
    """Trend view like the HASAN agents: EMA50/EMA200, price vs EMA50, RSI."""
    closes = [b["c"] for b in bars]
    e50, e200 = ema_series(closes, 50)[-1], ema_series(closes, TREND_EMA)[-1]
    r = rsi_last(closes)
    c = closes[-1]
    score, why = 0, []
    if e50 > e200:
        score += 1
        why.append("EMA50 بالای EMA200 (روند کلی صعودی)")
    else:
        score -= 1
        why.append("EMA50 زیر EMA200 (روند کلی نزولی)")
    if c > e50:
        score += 1
        why.append("قیمت بالای EMA50")
    else:
        score -= 1
        why.append("قیمت زیر EMA50")
    if r > 55:
        score += 1
        why.append(f"RSI = {r:.0f} (قدرت خریداران)")
    elif r < 45:
        score -= 1
        why.append(f"RSI = {r:.0f} (قدرت فروشندگان)")
    label = "BULLISH" if score >= 2 else ("BEARISH" if score <= -2 else "NEUTRAL")
    return dict(label=label, score=score, why=why, rsi=r)


# ---------------------------- strategy 1: breakout V2.34 ----------------------------
def breakout_signal(bars):
    """Signal on the last CLOSED M30 candle."""
    need = max(TREND_EMA, BREAKOUT + 2, ATR_PERIOD + 2)
    if len(bars) < need + 20:
        raise RuntimeError(f"not enough M30 candles ({len(bars)})")
    closes = [b["c"] for b in bars]
    last = bars[-1]
    window = bars[-(BREAKOUT + 1):-1]
    hh = max(b["h"] for b in window)
    ll = min(b["l"] for b in window)
    ema200 = ema_series(closes, TREND_EMA)[-1]
    side = None
    if last["c"] > hh and last["c"] > ema200:
        side = "BUY"
    elif last["c"] < ll and last["c"] < ema200:
        side = "SELL"
    return side, dict(atr=atr_sma(bars), hh=hh, ll=ll, ema200=ema200, candle=last["t"], close=last["c"])


# ---------------------------- strategy 2: HalfTrend ----------------------------
def heikin_ashi(bars):
    out, prev_o, prev_c = [], None, None
    for b in bars:
        c = (b["o"] + b["h"] + b["l"] + b["c"]) / 4.0
        o = (b["o"] + b["c"]) / 2.0 if prev_o is None else (prev_o + prev_c) / 2.0
        out.append(dict(t=b["t"], o=o, c=c, h=max(b["h"], o, c), l=min(b["l"], o, c)))
        prev_o, prev_c = o, c
    return out


def rolling(values, n, fn):
    return [None if i + 1 < n else fn(values[i + 1 - n:i + 1]) for i in range(len(values))]


def half_trend(bars, amplitude=2, dev=2):
    """0 = up-trend, 1 = down-trend per candle (same logic as the agents)."""
    h = [b["h"] for b in bars]
    l = [b["l"] for b in bars]
    c = [b["c"] for b in bars]
    n = len(bars)
    hi_p = rolling(h, amplitude, max)
    lo_p = rolling(l, amplitude, min)
    hi_ma = rolling(h, amplitude, lambda x: sum(x) / len(x))
    lo_ma = rolling(l, amplitude, lambda x: sum(x) / len(x))
    trend = [0] * n
    nxt, max_low, min_high = 0, l[0], h[0]
    for i in range(1, n):
        trend[i] = trend[i - 1]
        if hi_p[i] is None:
            continue
        if nxt == 1:
            max_low = max(lo_p[i], max_low)
            if hi_ma[i] < max_low and c[i] < l[i - 1]:
                trend[i], nxt, min_high = 1, 0, hi_p[i]
        else:
            min_high = min(hi_p[i], min_high)
            if lo_ma[i] > min_high and c[i] > h[i - 1]:
                trend[i], nxt, max_low = 0, 1, lo_p[i]
    return trend


def build_m3(m1):
    """Aggregate closed M1 candles into complete M3 candles."""
    groups = {}
    for b in m1:
        k = int(b["t"].timestamp() // 180)
        groups.setdefault(k, []).append(b)
    out = []
    for k in sorted(groups):
        g = groups[k]
        if len(g) < 3:
            continue
        out.append(dict(t=datetime.fromtimestamp(k * 180, tz=timezone.utc), o=g[0]["o"],
                        h=max(x["h"] for x in g), l=min(x["l"] for x in g), c=g[-1]["c"]))
    return out


def halftrend_signal(m3):
    if len(m3) < 150:
        raise RuntimeError(f"not enough M3 candles ({len(m3)})")
    trend = half_trend(heikin_ashi(m3), HT_AMPLITUDE, HT_CHANNEL_DEV)
    for back in range(1, HT_SCAN_BARS + 1):          # newest flip first
        i = len(m3) - back
        if trend[i] == 0 and trend[i - 1] == 1:
            return "BUY", i
        if trend[i] == 1 and trend[i - 1] == 0:
            return "SELL", i
    return None, None


# ---------------------------- news agent ----------------------------
def load_news():
    data = http_json(NEWS_URL, timeout=15)
    events = []
    for e in data:
        if e.get("country") == "USD" and e.get("impact") == "High":
            events.append(dict(t=parse_time(e["date"]).astimezone(timezone.utc), title=e.get("title", ""),
                               forecast=e.get("forecast") or "-", previous=e.get("previous") or "-"))
    events.sort(key=lambda x: x["t"])
    return events


def news_window(events, now):
    for ev in events:
        dm = (ev["t"] - now).total_seconds() / 60.0
        if -NEWS_AFTER_MIN <= dm <= NEWS_BEFORE_MIN:
            return ev, dm
    return None, None


def gold_move(m1, m30):
    """What gold did in the last 30 minutes (M1 data) compared with the M30 ATR."""
    if len(m1) < 32 or len(m30) < 20:
        return None
    atr = rma_series(true_ranges(m30), 14)[-1]
    c = m1[-1]["c"]
    move = c - m1[-31]["c"]
    rng = max(b["h"] for b in m1[-30:]) - min(b["l"] for b in m1[-30:])
    d = "UP" if move > 0.3 * atr else ("DOWN" if move < -0.3 * atr else "FLAT")
    return dict(move=move, range_atr=rng / atr if atr else 0.0, direction=d, price=c)


# ---------------------------- state + telegram ----------------------------
def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(state):
    news_keys = [k for k in state if k.startswith("news|")]
    for k in news_keys[:-40]:            # keep the file small
        state.pop(k, None)
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def send_telegram(message):
    token, chat_id = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise RuntimeError("TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID secret is missing")
    payload = json.dumps({"chat_id": chat_id, "text": message}).encode("utf-8")
    request = Request(f"https://api.telegram.org/bot{token}/sendMessage", data=payload,
                      headers={"Content-Type": "application/json"}, method="POST")
    with urlopen(request, timeout=25) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not result.get("ok"):
        raise RuntimeError(f"Telegram rejected message: {result}")


def write_panel_data(m30, m1, events):
    """Candles + calendar for the web panel (the workflow publishes this file to the 'data' branch)."""
    if not m30 and not m1:
        return
    row = lambda b: [int(b["t"].timestamp() * 1000), b["o"], b["h"], b["l"], b["c"]]
    data = {
        "generated": datetime.now(timezone.utc).isoformat(),
        "m30": [row(b) for b in (m30 or [])[-500:]],
        "m1": [row(b) for b in (m1 or [])[-700:]],
        "news": [[int(e["t"].timestamp() * 1000), e["title"], e["forecast"], e["previous"]] for e in (events or [])],
    }
    try:
        with open("panel_data.json", "w", encoding="utf-8") as f:
            json.dump(data, f, separators=(",", ":"))
    except OSError as exc:
        print(f"WARNING: could not write panel_data.json: {exc}")


# ---------------------------- messages ----------------------------
def fmt_signal(name, tf, side, entry, sl, tp, view, extra, news_note):
    arrow = "🟢 خرید (BUY)" if side == "BUY" else "🔴 فروش (SELL)"
    lines = [
        f"🚨 HASAN AI | {name}",
        "",
        f"📌 نماد: {SYMBOL}   ⏱ تایم‌فریم: {tf}",
        f"📈 جهت: {arrow}",
        "",
        f"🎯 ورود: {entry:.2f}",
        f"🛑 حد ضرر: {sl:.2f}  ({abs(entry - sl):.2f}$)",
        f"💰 حد سود: {tp:.2f}  ({abs(tp - entry):.2f}$)",
        "",
        f"🧭 روند بازار: {FA_VIEW.get(view['label'], '-')} (امتیاز {view['score']:+d})",
    ]
    lines += [f"• {w}" for w in view["why"]]
    lines += ["", extra]
    if news_note:
        lines += ["", news_note]
    return "\n".join(lines)


TRAIL_BO = ("🔒 حد ضرر متحرک دلاری (برای ۰.۰۱ لات): در +5$ سود، 2$ قفل؛ "
            "به ازای هر 2$ سود بیشتر، 2$ دیگر قفل شود.")
TRAIL_HT = ("🔒 قفل سود (برای ۰.۰۱ لات): +2$ → SL روی ورود، +4$ → قفل 2$، +6$ → قفل 4$ ... تا TP.")
DISCLAIMER = "⚠️ سیگنال خودکار تکنیکال است؛ اسپرد و اجرا را قبل از معامله بررسی کنید."


def upcoming_note(events, now):
    nxt = [e for e in events if e["t"] > now]
    if not nxt:
        return ""
    e = nxt[0]
    mins = (e["t"] - now).total_seconds() / 60
    if mins > 360:
        return ""
    return f"📅 خبر مهم بعدی: {e['title']} تا {int(mins // 60)} ساعت و {int(mins % 60)} دقیقه دیگر"


# ---------------------------- main ----------------------------
def main():
    state = load_state()
    now = datetime.now(timezone.utc)
    errors, sent = [], 0

    def once_send(key, value, message):
        nonlocal sent
        if state.get(key) == value:
            return False
        send_telegram(message)
        state[key] = value
        sent += 1
        time.sleep(1)
        return True

    # ---- market data ----
    m30 = m1 = events = None
    try:
        m30 = get_bars("30m", 500, 30)
    except Exception as exc:
        errors.append(f"M30 data: {exc}")
    try:
        m1 = get_bars("1m", 700, 1)
    except Exception as exc:
        errors.append(f"M1 data: {exc}")
    if USE_NEWS:
        try:
            events = load_news()
        except Exception as exc:
            errors.append(f"news calendar: {exc}")
            events = []
    events = events or []
    view = None
    if m30 and len(m30) >= TREND_EMA + 20:
        view = market_view(m30)
    ev, dm = news_window(events, now)
    in_news = ev is not None

    # ---- 1) news agent ----
    if USE_NEWS:
        try:
            if ev:
                key = ev["t"].isoformat() + "|" + ev["title"]
                a = gold_move(m1, m30) if (m1 and m30) else None
                vfa = FA_VIEW.get(view["label"], "-") if view else "-"
                mv = (f"حرکت ۳۰ دقیقه‌ی اخیر طلا: {FA_DIR[a['direction']]} ({a['move']:+.2f}$)، "
                      f"نوسان {a['range_atr']:.2f} برابر ATR") if a else "داده‌ی ۱ دقیقه‌ای در دسترس نیست"
                if dm > 0:
                    once_send(f"news|{key}|pre", "1",
                              f"⚠️ خبر مهم دلار تا حدود {max(1, round(dm))} دقیقه دیگر\n"
                              f"{ev['title']} | پیش‌بینی: {ev['forecast']} | قبلی: {ev['previous']}\n"
                              f"روند بازار: {vfa}\n{mv}\n"
                              f"سیگنال جدید تا {NEWS_AFTER_MIN} دقیقه بعد از خبر متوقف است.")
                    if a:
                        state[f"news|{key}|price"] = f"{a['price']:.2f}"
                else:
                    pre = state.get(f"news|{key}|price")
                    since = f"{a['price'] - float(pre):+.2f}$" if (a and pre) else "-"
                    once_send(f"news|{key}|t0", "1",
                              f"🔔 خبر منتشر شد: {ev['title']}\n"
                              f"مقدار واقعی را در تقویم ببینید | پیش‌بینی: {ev['forecast']} | قبلی: {ev['previous']}\n"
                              f"تغییر قیمت طلا از هشدار قبلی: {since}\n{mv}\n"
                              f"روند بازار: {vfa}\nسیگنال جدید تا {NEWS_AFTER_MIN} دقیقه‌ی دیگر متوقف می‌ماند.")
            else:
                # window just ended -> tell once
                for e in events:
                    mins_after = (now - e["t"]).total_seconds() / 60
                    if NEWS_AFTER_MIN < mins_after <= NEWS_AFTER_MIN + 15:
                        k = e["t"].isoformat() + "|" + e["title"]
                        if f"news|{k}|t0" in state:
                            once_send(f"news|{k}|end", "1", "✅ بازه‌ی خبر تمام شد؛ سیگنال‌ها دوباره فعال هستند.")
        except Exception as exc:
            errors.append(f"news agent: {exc}")

    # ---- live quote (needed for entries) ----
    tick, closed = None, False
    try:
        tick = get_tick()
    except MarketClosed as exc:
        closed = True
        print(f"Market closed / quote not live ({exc}) - no signals this run")
    except Exception as exc:
        errors.append(f"quote: {exc}")

    note = upcoming_note(events, now)

    # ---- 2) breakout V2.34 (M30) ----
    if tick and m30 and view:
        try:
            side, info = breakout_signal(m30)
            age = (now - (info["candle"] + timedelta(minutes=30))).total_seconds() / 60
            if side:
                bid, ask = tick.get("bid"), tick.get("ask")
                spread = (ask - bid) if (bid and ask) else 0.0
                fp = f"{side}:{info['candle'].isoformat()}"
                if state.get("bo:M30") == fp:
                    pass
                elif in_news:
                    print(f"Breakout {side} skipped: news window ({ev['title']})")
                elif age > BO_MAX_AGE_MIN:
                    print(f"Breakout {side} skipped: candle closed {age:.0f} min ago (too old)")
                elif spread > MAX_SPREAD:
                    print(f"Breakout {side} skipped: spread {spread:.2f} > {MAX_SPREAD}")
                else:
                    entry = float((ask if side == "BUY" else bid) or tick["mid"])
                    d = info["atr"] * SL_ATR
                    sl = entry - d if side == "BUY" else entry + d
                    tp = entry + info["atr"] * TP_ATR if side == "BUY" else entry - info["atr"] * TP_ATR
                    extra = (f"📐 HASAN GOLD BREAKOUT V2.34: بسته‌شدن کندل M30 بیرون از سقف/کف {BREAKOUT} کندل قبل "
                             f"و در سمت درست EMA{TREND_EMA}\n"
                             f"ATR(14) = {info['atr']:.2f} | EMA200 = {info['ema200']:.2f} | "
                             f"اسپرد = {spread:.2f}\n{TRAIL_BO}\n🕒 کندل: {info['candle'].isoformat()}\n{DISCLAIMER}")
                    once_send("bo:M30", fp, fmt_signal("GOLD BREAKOUT V2.34", "M30", side, entry, sl, tp, view, extra, note))
        except Exception as exc:
            errors.append(f"breakout: {exc}")

    # ---- 3) HalfTrend (M3) ----
    if USE_HALFTREND and tick and m1 and view:
        try:
            m3 = build_m3(m1)
            side, i = halftrend_signal(m3)
            if side:
                bar = m3[i]
                age = (now - (bar["t"] + timedelta(minutes=3))).total_seconds() / 60
                bid, ask = tick.get("bid"), tick.get("ask")
                spread = (ask - bid) if (bid and ask) else 0.0
                fp = f"{side}:{bar['t'].isoformat()}"
                if state.get("ht:M3") == fp:
                    pass
                elif in_news:
                    print(f"HalfTrend {side} skipped: news window")
                elif age > HT_MAX_AGE_MIN:
                    print(f"HalfTrend {side} skipped: candle closed {age:.0f} min ago (too old)")
                elif spread > MAX_SPREAD:
                    print(f"HalfTrend {side} skipped: spread {spread:.2f}")
                else:
                    atr = atr_sma(m3)
                    entry = float((ask if side == "BUY" else bid) or tick["mid"])
                    d = atr * HT_SL_ATR
                    sl = entry - d if side == "BUY" else entry + d
                    tp = entry + d * HT_RR if side == "BUY" else entry - d * HT_RR
                    extra = (f"📐 HalfTrend (Heikin Ashi M3، amplitude {HT_AMPLITUDE}، deviation {HT_CHANNEL_DEV}): "
                             f"تغییر روند روی کندل بسته‌شده\nATR(14) M3 = {atr:.2f} | اسپرد = {spread:.2f}\n"
                             f"{TRAIL_HT}\n🕒 کندل: {bar['t'].isoformat()}\n{DISCLAIMER}")
                    once_send("ht:M3", fp, fmt_signal("HALFTREND", "M3", side, entry, sl, tp, view, extra, note))
        except Exception as exc:
            errors.append(f"halftrend: {exc}")

    save_state(state)
    write_panel_data(m30, m1, events)
    print(f"Completed. Messages sent: {sent}")
    for e in errors:
        print(f"WARNING: {e}")
    # fail the run only when something real is broken (not when the market is closed)
    if errors and not closed and not sent and (m30 is None and m1 is None):
        sys.exit(1)


if __name__ == "__main__":
    main()
