import logging
import time
from typing import Dict, Any, Optional, List
import database as db
from config import SLOT_CONFIGS, MAX_SLOTS
from broker import BaseBroker
from telegram_notifier import TelegramNotifier

logger = logging.getLogger("grid_engine")

class GridEngine:
    def __init__(self, broker: BaseBroker, notifier: TelegramNotifier):
        self.broker = broker
        self.notifier = notifier

    def get_symbol(self) -> str:
        return db.get_setting("trading_symbol", "BANKBEES")

    def get_reference_high(self) -> float:
        val = db.get_setting("reference_high", "636.99")
        try:
            return float(val)
        except (ValueError, TypeError):
            return 636.99

    def set_reference_high(self, price: float):
        db.set_setting("reference_high", str(round(price, 2)))

    def get_lot_settings(self) -> (int, int, int):
        """
        Returns (lots_per_slot, lot_size, total_quantity)
        """
        try:
            lots = int(db.get_setting("lots_per_slot", "1") or 1)
        except ValueError:
            lots = 1

        try:
            lot_size = int(db.get_setting("lot_size", "25") or 25)
        except ValueError:
            lot_size = 25

        total_qty = max(1, lots * lot_size)
        return lots, lot_size, total_qty

    def compute_projected_grid(self, ref_high: float) -> Dict[str, Any]:
        """
        Computes all 5 theoretical buy triggers and targets based on Reference High.
        S1: -1.85% from Ref High -> Target: +2.00%
        S2: -1.00% from S1 Buy  -> Target: +2.50%
        S3: -1.00% from S2 Buy  -> Target: +2.50%
        S4: -1.00% from S3 Buy  -> Target: +2.50%
        S5: -1.00% from S4 Buy  -> Target: +2.50%
        """
        s1_buy = ref_high * (1.0 - (1.89 / 100.0))
        s2_buy = s1_buy * (1.0 - (1.00 / 100.0))
        s3_buy = s2_buy * (1.0 - (1.00 / 100.0))
        s4_buy = s3_buy * (1.0 - (1.00 / 100.0))
        s5_buy = s4_buy * (1.0 - (1.00 / 100.0))

        s1_target = s1_buy * (1.0 + (2.00 / 100.0))
        s2_target = s2_buy * (1.0 + (2.50 / 100.0))
        s3_target = s3_buy * (1.0 + (2.50 / 100.0))
        s4_target = s4_buy * (1.0 + (2.50 / 100.0))
        s5_target = s5_buy * (1.0 + (2.50 / 100.0))

        return {
            "ref_high": ref_high,
            "triggers": {1: s1_buy, 2: s2_buy, 3: s3_buy, 4: s4_buy, 5: s5_buy},
            "targets": {1: s1_target, 2: s2_target, 3: s3_target, 4: s4_target, 5: s5_target}
        }

    def evaluate_tick(self, ltp: float) -> Dict[str, Any]:
        symbol = self.get_symbol()
        slots = db.get_all_slots()
        slots_map = {s["slot_id"]: s for s in slots}

        active_slots = [s for s in slots if s["status"] == "ACTIVE"]
        ref_high = self.get_reference_high()

        # Update Reference High when no positions are active and price breaks higher
        if len(active_slots) == 0 and ltp > ref_high:
            ref_high = ltp
            self.set_reference_high(ref_high)

        # -------------------------------------------------------------
        # STEP 1: Check Exits for all active slots
        # -------------------------------------------------------------
        for slot in active_slots:
            slot_id = slot["slot_id"]
            buy_price = slot["buy_price"]
            target_price = slot["target_price"]
            qty = slot["quantity"]

            if ltp >= target_price:
                logger.info(f"Target HIT for Slot {slot_id}! LTP: {ltp} >= Target: {target_price}")
                order_res = self.broker.place_cnc_sell(symbol, qty, ltp)
                if order_res.get("status") == "SUCCESS":
                    db.record_closed_trade(
                        slot_id=slot_id,
                        symbol=symbol,
                        buy_price=buy_price,
                        sell_price=ltp,
                        quantity=qty,
                        buy_time=slot["buy_time"],
                        sell_order_id=order_res.get("order_id", "N/A")
                    )
                    db.clear_slot(slot_id)
                    self.notifier.notify_sell(slot_id, symbol, buy_price, ltp, qty)

                    # Refresh slots
                    slots = db.get_all_slots()
                    slots_map = {s["slot_id"]: s for s in slots}
                    active_slots = [s for s in slots if s["status"] == "ACTIVE"]

        # -------------------------------------------------------------
        # STEP 2: Determine Next Buy Trigger
        # -------------------------------------------------------------
        next_slot_id = None
        for i in range(1, MAX_SLOTS + 1):
            if slots_map[i]["status"] == "EMPTY":
                next_slot_id = i
                break

        grid_calc = self.compute_projected_grid(ref_high)
        buy_trigger_price = None
        trigger_desc = ""

        if next_slot_id is not None:
            if next_slot_id == 1:
                buy_trigger_price = grid_calc["triggers"][1]
                trigger_desc = f"-1.85% from Ref High (₹{ref_high:.2f})"
            else:
                prev_slot = slots_map[next_slot_id - 1]
                if prev_slot["status"] == "ACTIVE":
                    prev_buy = prev_slot["buy_price"]
                    dip_pct = SLOT_CONFIGS[next_slot_id]["dip_pct"]
                    buy_trigger_price = prev_buy * (1.0 - (dip_pct / 100.0))
                    trigger_desc = f"-{dip_pct}% dip below S{next_slot_id - 1} (₹{prev_buy:.2f})"
                else:
                    buy_trigger_price = None

            # Execute Buy if Trigger Hit
            if buy_trigger_price is not None and ltp <= buy_trigger_price:
                # Use user configured Lot sizing
                lots, lot_size, quantity = self.get_lot_settings()
                target_pct = SLOT_CONFIGS[next_slot_id]["profit_target_pct"]
                target_price = ltp * (1.0 + (target_pct / 100.0))

                logger.info(f"Executing BUY for Slot {next_slot_id} at ₹{ltp:.2f} ({lots} Lots = {quantity} Qty, Trigger: ₹{buy_trigger_price:.2f})")
                order_res = self.broker.place_cnc_buy(symbol, quantity, ltp)

                if order_res.get("status") == "SUCCESS":
                    db.set_slot_active(
                        slot_id=next_slot_id,
                        buy_price=ltp,
                        target_price=target_price,
                        quantity=quantity,
                        order_id=order_res.get("order_id", "N/A")
                    )
                    self.notifier.notify_buy(
                        slot_id=next_slot_id,
                        symbol=symbol,
                        price=ltp,
                        quantity=quantity,
                        target_price=target_price,
                        trigger_desc=trigger_desc
                    )

                    if next_slot_id == MAX_SLOTS:
                        self.notifier.notify_max_limit_reached()
                else:
                    reason = order_res.get("reason", "Unknown order error")
                    logger.warning(f"BUY FAILED for Slot {next_slot_id} ({symbol}) @ ₹{ltp:.2f}: {reason}")
                    now_ts = time.time()
                    fail_key = f"BUY_{next_slot_id}_{reason}"
                    last_ts = getattr(self, "_last_fail_alert", {}).get(fail_key, 0)
                    if now_ts - last_ts >= 300:
                        if not hasattr(self, "_last_fail_alert"):
                            self._last_fail_alert = {}
                        self._last_fail_alert[fail_key] = now_ts
                        msg = (
                            f"⚠️ <b>BUY TRIGGER HIT — ORDER FAILED</b>\n"
                            f"Asset: <b>{symbol}</b> | Slot: <b>S{next_slot_id}</b>\n"
                            f"Price: <b>₹{ltp:.2f}</b> (Trigger: ₹{buy_trigger_price:.2f})\n"
                            f"Qty: <b>{quantity}</b>\n"
                            f"Reason: <code>{reason}</code>\n"
                            f"💡 <i>Please add funds or check Groww API connection.</i>"
                        )
                        if hasattr(self.notifier, "send_async"):
                            self.notifier.send_async(msg)
                        elif hasattr(self.notifier, "send_message"):
                            self.notifier.send_message(msg)

        # Telemetry
        drop_req_pct = 0.0
        if buy_trigger_price and ltp > buy_trigger_price:
            drop_req_pct = ((ltp - buy_trigger_price) / ltp) * 100.0

        lots, lot_size, configured_qty = self.get_lot_settings()

        return {
            "symbol": symbol,
            "ltp": ltp,
            "reference_high": ref_high,
            "next_slot_id": next_slot_id,
            "next_buy_trigger_price": buy_trigger_price,
            "drop_required_pct": round(drop_req_pct, 2),
            "grid_calc": grid_calc,
            "lots_per_slot": lots,
            "lot_size": lot_size,
            "configured_qty": configured_qty,
            "total_lot_price": round(configured_qty * ltp, 2),
            "slots": db.get_all_slots()
        }
