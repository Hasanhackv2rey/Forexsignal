import json
import os
import time
from datetime import datetime, timezone
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

BASE_URL = "https://biquote.io"
SYMBOLS = ["XAUUSD", "EURUSD"]
TIMEFRAMES = {
    "M1": "1m",
    "M5": "5m",
    "M15": "15m",
    "M30": "30m",
    "H1": "1h",
}
EMA_FAST = 20
EMA_SLOW = 50
RSI_PERIOD = 14
ATR_PERIOD = 14
BREAKOUT_LOOKBACK = 20
SL_ATR = 1.0
TP_ATR = 2.0
STATE_FILE = "signal_history.json"


def http_json(url, timeout=25):
    request = Request(url, headers={"User-Agent": "HASAN-AI-SIGNAL-PRO/2.0"})
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} from market API: {body[:300]}") from exc
    except (URLError, TimeoutError) as exc:
        raise RuntimeError(f"Market API connection failed: {exc}") from exc


def get_bars(symbol, interval, limit=120):
    query = urlencode({"interval": interval, "limit": limit})
    data = http_json(f"{BASE_URL}/api/{symbol}/ohlc?{query}")
    bars = data.get("bars") if isinstance(data, dict) else None
    if not isinstance(bars, list):
        raise RuntimeError(f"Unexpected OHLC response for {symbol} {interval}")
    # Use closed candles only. The API prepends the unfinished live candle.
    closed = [b for b in bars if not b.get("isOpen", False)]
    closed.sort(key=lambda b: b.get("openTime", ""))
    if len(closed) < max(EMA_SLOW + 2, BREAKOUT_LOOKBACK + 2, ATR_PERIOD + 2):
        raise RuntimeError(f"Not enough closed candles for {symbol} {interval}: {len(closed)}")
    return closed


def get_tick(symbol):
    tick = http_json(f"{BASE_URL}/api/{symbol}?allowStale=false")
    if not isinstance(tick, dict) or not isinstance(tick.get("mid"), (int, float)):
        raise RuntimeError(f"Invalid live quote for {symbol}")
    if tick.get("marketState") != "open" or tick.get("stale") is True:
        raise RuntimeError(f"{symbol} quote is not live (marketState={tick.get('marketState')})")
    return tick


def ema(values, period):
    alpha = 2.0 / (period + 1.0)
    result = values[0]
    for value in values[1:]:
        result = alpha * value + (1.0 - alpha) * result
    return result


def rsi(values, period=14):
    gains, losses = [], []
    for i in range(1, len(values)):
        change = values[i] - values[i - 1]
        gains.append(max(change, 0.0))
        losses.append(max(-change, 0.0))
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def atr(bars, period=14):
    trs = []
    for i in range(1, len(bars)):
        high = float(bars[i]["high"])
        low = float(bars[i]["low"])
        previous_close = float(bars[i - 1]["close"])
        trs.append(max(high - low, abs(high - previous_close), abs(low - previous_close)))
    value = sum(trs[:period]) / period
    for tr in trs[period:]:
        value = (value * (period - 1) + tr) / period
    return value


def analyze(symbol, timeframe, interval, tick):
    bars = get_bars(symbol, interval)
    closes = [float(b["close"]) for b in bars]
    last = bars[-1]
    previous_window = bars[-(BREAKOUT_LOOKBACK + 1):-1]
    prior_high = max(float(b["high"]) for b in previous_window)
    prior_low = min(float(b["low"]) for b in previous_window)

    fast = ema(closes[-(EMA_FAST * 3):], EMA_FAST)
    slow = ema(closes[-(EMA_SLOW * 3):], EMA_SLOW)
    momentum = rsi(closes[-(RSI_PERIOD * 5):], RSI_PERIOD)
    volatility = atr(bars[-(ATR_PERIOD * 5):], ATR_PERIOD)
    close = float(last["close"])
    entry = float(tick["ask"] if tick.get("ask") else tick["mid"])
    sell_entry = float(tick["bid"] if tick.get("bid") else tick["mid"])

    side = None
    if close > prior_high and fast > slow and 55.0 <= momentum <= 75.0:
        side = "BUY"
        entry = float(tick.get("ask") or tick["mid"])
        sl = entry - SL_ATR * volatility
        tp = entry + TP_ATR * volatility
    elif close < prior_low and fast < slow and 25.0 <= momentum <= 45.0:
        side = "SELL"
        entry = sell_entry
        sl = entry + SL_ATR * volatility
        tp = entry - TP_ATR * volatility
    else:
        return None

    digits = 2 if symbol == "XAUUSD" else 5
    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "side": side,
        "entry": round(entry, digits),
        "stop_loss": round(sl, digits),
        "take_profit": round(tp, digits),
        "rsi": round(momentum, 2),
        "ema_fast": round(fast, digits),
        "ema_slow": round(slow, digits),
        "atr": round(volatility, digits),
        "candle_time": last.get("openTime", ""),
        "quote_time": tick.get("timestamp", ""),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def send_telegram(message):
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise RuntimeError("TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID secret is missing")
    payload = json.dumps({"chat_id": chat_id, "text": message}).encode("utf-8")
    request = Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=25) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not result.get("ok"):
        raise RuntimeError(f"Telegram rejected message: {result}")


def format_signal(signal):
    return (
        "🚨 HASAN AI | FOREX SIGNAL PRO\n\n"
        f"📌 Symbol: {signal['symbol']}\n"
        f"⏱ Timeframe: {signal['timeframe']}\n"
        f"📈 Direction: {signal['side']}\n\n"
        f"🎯 Entry: {signal['entry']}\n"
        f"🛑 Stop Loss: {signal['stop_loss']}\n"
        f"💰 Take Profit: {signal['take_profit']}\n\n"
        f"RSI: {signal['rsi']}\n"
        f"EMA {EMA_FAST}: {signal['ema_fast']}\n"
        f"EMA {EMA_SLOW}: {signal['ema_slow']}\n"
        f"ATR: {signal['atr']}\n"
        f"🕒 Candle: {signal['candle_time']}\n\n"
        "⚠️ Automated technical signal; verify spread and execution before trading."
    )


def main():
    state = load_state()
    new_count = 0
    errors = []

    for symbol in SYMBOLS:
        try:
            tick = get_tick(symbol)
        except Exception as exc:
            errors.append(f"{symbol} quote: {exc}")
            continue

        for timeframe, interval in TIMEFRAMES.items():
            try:
                signal = analyze(symbol, timeframe, interval, tick)
                if not signal:
                    continue
                key = f"{symbol}:{timeframe}"
                fingerprint = f"{signal['side']}:{signal['candle_time']}"
                if state.get(key) == fingerprint:
                    continue
                send_telegram(format_signal(signal))
                state[key] = fingerprint
                new_count += 1
                print(f"Signal sent: {key} {fingerprint}")
                time.sleep(1)
            except Exception as exc:
                errors.append(f"{symbol} {timeframe}: {exc}")

    save_state(state)
    print(f"Completed. New signals sent: {new_count}")
    if errors:
        print("Warnings:")
        for error in errors:
            print(f"- {error}")
    # Fail the workflow if no symbol had usable market data.
    if len(errors) >= len(SYMBOLS) * len(TIMEFRAMES):
        raise RuntimeError("No timeframe could be analyzed; see warnings above.")


if __name__ == "__main__":
    main()
