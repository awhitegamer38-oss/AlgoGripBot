import requests
import logging
import threading
from datetime import datetime

logger = logging.getLogger("telegram_notifier")

class TelegramNotifier:
    def __init__(self, token: str = "", chat_id: str = ""):
        self.token = (token or "").strip()
        self.chat_id = (chat_id or "").strip()
        self._session = requests.Session()

    def update_credentials(self, token: str, chat_id: str):
        self.token = (token or "").strip()
        self.chat_id = (chat_id or "").strip()

    def send_message(self, text: str) -> bool:
        if not self.token or not self.chat_id:
            logger.info(f"[TELEGRAM LOG ONLY (No credentials configured)]: {text}")
            return False

        try:
            url = f"https://api.telegram.org/bot{self.token}/sendMessage"
            payload = {
                "chat_id": self.chat_id,
                "text": text,
                "parse_mode": "HTML"
            }
            res = self._session.post(url, json=payload, timeout=5)
            if res.status_code == 200:
                logger.info("Telegram notification sent successfully.")
                return True
            else:
                logger.error(f"Failed to send telegram message: {res.text}")
                return False
        except Exception as e:
            logger.error(f"Telegram alert error: {e}")
            return False

    def send_test_notification(self) -> dict:
        if not self.token or not self.chat_id:
            return {"success": False, "message": "Bot Token or Chat ID is missing."}

        msg = (
            f"🚀 <b>[INTHRIAL ALGO GRIP — TEST ALERT]</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"✅ <b>Telegram connection verified successfully!</b>\n"
            f"You will receive instant alerts for:\n"
            f"• 🟢 Grid Slot Buys (S1 to S5)\n"
            f"• 🎯 Target Profit Exits (+2.0% / +2.5%)\n"
            f"• 📊 Daily 03:30 PM Market Close Summaries\n\n"
            f"⏰ <i>Connected: {datetime.now().strftime('%Y-%m-%d %H:%M:%S IST')}</i>"
        )
        ok = self.send_message(msg)
        if ok:
            return {"success": True, "message": "Test notification delivered to your Telegram!"}
        return {"success": False, "message": "Telegram API rejected message. Check your Bot Token and Chat ID."}

    def notify_buy(self, slot_id: int, symbol: str, price: float, quantity: int, target_price: float, trigger_desc: str):
        invested = price * quantity
        message = (
            f"🟢 <b>[INTHRIAL BUY EXECUTED] — Grid Slot {slot_id}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"<b>Instrument:</b> {symbol}\n"
            f"<b>Trigger Condition:</b> {trigger_desc}\n"
            f"<b>Buy Price:</b> ₹{price:.2f}\n"
            f"<b>Order Quantity:</b> {quantity} shares\n"
            f"<b>Total Investment:</b> ₹{invested:,.2f}\n"
            f"<b>Target Exit:</b> ₹{target_price:.2f}\n"
            f"<b>Holding Mode:</b> CNC Delivery Swing Hold (Zero Stop-Loss)\n"
            f"<b>Time:</b> {datetime.now().strftime('%Y-%m-%d %H:%M:%S IST')}"
        )
        self.send_async(message)

    def notify_sell(self, slot_id: int, symbol: str, buy_price: float, sell_price: float, quantity: int):
        pnl = (sell_price - buy_price) * quantity
        pnl_pct = ((sell_price - buy_price) / buy_price) * 100.0 if buy_price else 0.0
        message = (
            f"🎯 <b>[INTHRIAL TARGET ACHIEVED] — Slot {slot_id} EXIT</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"<b>Instrument:</b> {symbol}\n"
            f"<b>Buy Price:</b> ₹{buy_price:.2f}\n"
            f"<b>Sell Exit Price:</b> ₹{sell_price:.2f}\n"
            f"<b>Quantity Sold:</b> {quantity} shares\n"
            f"<b>Booked Profit:</b> +₹{pnl:,.2f} (+{pnl_pct:.2f}%)\n"
            f"<b>Slot Status:</b> Slot {slot_id} now FREE for re-accumulation\n"
            f"<b>Time:</b> {datetime.now().strftime('%Y-%m-%d %H:%M:%S IST')}"
        )
        self.send_async(message)

    def send_async(self, text: str):
        threading.Thread(target=self.send_message, args=(text,), daemon=True).start()

    def notify_max_limit_reached(self):
        message = (
            f"⚠️ <b>[GRID PORTIONS FULL (5/5)]</b>\n"
            f"All 5 slots are currently active.\n"
            f"New buys halted until existing slot reaches profit target."
        )
        self.send_async(message)

    def notify_warning(self, title: str, details: str):
        message = (
            f"🚨 <b>[WARNING: {title}]</b>\n"
            f"{details}\n"
            f"Time: {datetime.now().strftime('%H:%M:%S IST')}"
        )
        self.send_async(message)

    def notify_daily_summary(self, closed_trades_count: int, total_pnl: float, active_slots_count: int):
        message = (
            f"📊 <b>[INTHRIAL DAILY EOD SUMMARY]</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━\n"
            f"<b>Trades Closed Today:</b> {closed_trades_count}\n"
            f"<b>Booked Profit:</b> ₹{total_pnl:,.2f}\n"
            f"<b>Active Slots Holding:</b> {active_slots_count} / 5\n"
            f"<b>Strategy:</b> Delivery Swing Accumulation"
        )
        self.send_async(message)
