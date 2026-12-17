import time
import sys
import threading
import logging
from datetime import datetime
import uvicorn

import database as db
from config import POLL_INTERVAL_SECONDS
from telegram_notifier import TelegramNotifier
from broker import PaperBroker, GrowwBroker
from grid_engine import GridEngine
from dashboard import app, set_engine_and_broker

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler("inthrial_algo.log", encoding="utf-8")
    ]
)
logger = logging.getLogger("inthrial_main")

def is_market_hours() -> bool:
    now = datetime.now()
    if now.weekday() > 4:  # Sat or Sun
        return False
    market_open = now.replace(hour=9, minute=15, second=0, microsecond=0)
    market_close = now.replace(hour=15, minute=30, second=0, microsecond=0)
    return market_open <= now <= market_close

def run_web_server():
    # Bind to 0.0.0.0 so it is accessible from browser or network IP
    uvicorn.run(app, host="0.0.0.0", port=8000, log_level="warning")

def main():
    logger.info("==================================================")
    logger.info("    INTHRIAL ALGO GRIP — TERMINAL ENGINE START    ")
    logger.info("==================================================")

    # 1. Start Web Server in Background Thread FIRST so UI is immediately available
    server_thread = threading.Thread(target=run_web_server, daemon=True)
    server_thread.start()
    logger.info("Web Server live at: http://127.0.0.1:8000")

    # Load dynamic settings from Database
    mode = db.get_setting("trading_mode", "PAPER")
    symbol = db.get_setting("trading_symbol", "BANKBEES")
    api_key = db.get_setting("groww_api_key", "")
    secret_key = db.get_setting("groww_secret_key", "")
    token = db.get_setting("groww_access_token", "")
    tg_token = db.get_setting("telegram_bot_token", "")
    tg_chat = db.get_setting("telegram_chat_id", "")

    # 2. Telegram Notifier
    notifier = TelegramNotifier(token=tg_token, chat_id=tg_chat)

    # 3. Broker setup with bulletproof fallback
    broker = None
    try:
        if mode == "LIVE" and api_key and secret_key:
            logger.info("Connecting to Groww LIVE Broker with API Key & Secret Key...")
            broker = GrowwBroker(api_key=api_key, secret_key=secret_key, access_token=token)
            if broker.access_token and broker.access_token != token:
                db.set_setting("groww_access_token", broker.access_token)
                logger.info("New Groww access token auto-generated and saved to DB.")
        elif mode == "LIVE" and token:
            logger.info("Connecting to Groww LIVE Broker with existing access token...")
            broker = GrowwBroker(api_key=api_key, secret_key=secret_key, access_token=token)
    except Exception as e:
        logger.error(f"Live broker initialization error: {e}")

    if not broker:
        logger.info("Using PAPER SIMULATION Broker fallback...")
        broker = PaperBroker(initial_balance=100000.0, simulated_ltp=649.60)

    # 4. Grid Engine
    engine = GridEngine(broker=broker, notifier=notifier)

    # Pass instances to Dashboard API
    set_engine_and_broker(engine, broker)

    # 5. Background Engine Polling Loop
    last_eod_date = None

    while True:
        try:
            current_mode = db.get_setting("trading_mode", "PAPER")
            current_symbol = db.get_setting("trading_symbol", "BANKBEES")

            # Check market hours (9:15 AM - 3:30 PM IST, Mon-Fri) for all modes
            if not is_market_hours():
                today_date = datetime.now().date()
                if last_eod_date != today_date and datetime.now().hour >= 15 and datetime.now().minute >= 30:
                    trades = db.get_all_trades()
                    active = [s for s in db.get_all_slots() if s["status"] == "ACTIVE"]
                    total_pnl = sum(t["pnl_amount"] for t in trades)
                    notifier.notify_daily_summary(len(trades), total_pnl, len(active))
                    last_eod_date = today_date
                time.sleep(30)
                continue

            # Fetch LTP & Evaluate tick
            ltp = engine.broker.get_ltp(current_symbol)
            if ltp and ltp > 0:
                engine.evaluate_tick(ltp)

            time.sleep(POLL_INTERVAL_SECONDS)

        except KeyboardInterrupt:
            logger.info("Stopping engine gracefully...")
            break
        except Exception as e:
            logger.error(f"Error in engine tick: {e}", exc_info=True)
            time.sleep(5)

if __name__ == "__main__":
    main()
