import json
import os
from datetime import datetime, timezone
from urllib.request import Request, urlopen

SYMBOLS = ["XAUUSD", "EURUSD"]

def get_market_status():
    return {
        "project": "HASAN AI TRADER",
        "status": "ONLINE",
        "symbols": SYMBOLS,
        "last_check": datetime.now(timezone.utc).isoformat()
    }

def main():
    status = get_market_status()

    print(json.dumps(status, indent=2))

    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")

    if not token or not chat_id:
        raise RuntimeError("Telegram secrets are missing")

    message = (
        "HASAN AI TRADER\n"
        "Market Monitor: ONLINE\n"
        "Symbols: XAUUSD, EURUSD\n"
        f"Last Check: {status['last_check']}\n"
        "Note: Live market data is not connected yet."
    )

    url = f"https://api.telegram.org/bot{token}/sendMessage"

    data = json.dumps({
        "chat_id": chat_id,
        "text": message
    }).encode("utf-8")

    request = Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"}
    )

    with urlopen(request, timeout=20) as response:
        result = json.loads(response.read().decode("utf-8"))

    if not result.get("ok"):
        raise RuntimeError("Telegram message failed")

    print("Telegram notification sent successfully.")

if __name__ == "__main__":
    main()
