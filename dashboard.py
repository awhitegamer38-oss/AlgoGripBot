import csv
import io
import socket
import time
from datetime import datetime
from pathlib import Path
from fastapi import FastAPI, Response, Request
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
from pydantic import BaseModel
from typing import Optional

import database as db
from broker import (
    GrowwBroker, PaperBroker, fetch_candles, record_spark_point,
    get_spark_series, fetch_all_market_stocks, lookup_custom_stock
)
from telegram_notifier import TelegramNotifier

app = FastAPI(title="INTHRIAL ALGO GRIP Terminal")

live_engine = None
live_broker = None
live_notifier = None

def set_engine_and_broker(engine, broker):
    global live_engine, live_broker, live_notifier
    live_engine = engine
    live_broker = broker
    if engine and hasattr(engine, 'notifier'):
        live_notifier = engine.notifier

def get_server_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"

class SettingsPayload(BaseModel):
    trading_mode: str
    trading_symbol: str
    index_symbol: str
    capital_per_slot: float
    lots_per_slot: int = 1
    lot_size: int = 25
    groww_api_key: Optional[str] = ""
    groww_secret_key: Optional[str] = ""
    groww_access_token: Optional[str] = ""
    groww_totp_secret: Optional[str] = ""
    telegram_bot_token: Optional[str] = ""
    telegram_chat_id: Optional[str] = ""
    reference_high: Optional[float] = None

class GrowwConnectPayload(BaseModel):
    api_key: str
    secret_key: str

class TestConnPayload(BaseModel):
    api_key: Optional[str] = ""
    access_token: Optional[str] = ""

class TelegramTestPayload(BaseModel):
    token: str
    chat_id: str

@app.get("/api/settings")
def get_settings():
    return db.get_all_settings()

@app.post("/api/settings")
def update_settings(payload: SettingsPayload):
    global live_broker, live_engine, live_notifier
    db.set_setting("trading_mode", payload.trading_mode.upper())
    db.set_setting("trading_symbol", payload.trading_symbol.upper())
    db.set_setting("index_symbol", payload.index_symbol.upper())
    db.set_setting("capital_per_slot", str(payload.capital_per_slot))
    db.set_setting("lots_per_slot", str(max(1, payload.lots_per_slot)))
    db.set_setting("lot_size", str(max(1, payload.lot_size)))
    db.set_setting("groww_api_key", payload.groww_api_key or "")
    db.set_setting("groww_secret_key", payload.groww_secret_key or "")
    db.set_setting("groww_access_token", payload.groww_access_token or "")
    db.set_setting("telegram_bot_token", payload.telegram_bot_token or "")
    db.set_setting("telegram_chat_id", payload.telegram_chat_id or "")

    if payload.reference_high:
        db.set_setting("reference_high", str(round(payload.reference_high, 2)))

    # Hot reload broker
    if payload.trading_mode.upper() == "LIVE":
        live_broker = GrowwBroker(
            api_key=payload.groww_api_key or "",
            secret_key=payload.groww_secret_key or "",
            access_token=payload.groww_access_token or ""
        )
    else:
        live_broker = PaperBroker(initial_balance=100000.0)

    if live_engine:
        live_engine.broker = live_broker

    if live_notifier:
        live_notifier.update_credentials(payload.telegram_bot_token or "", payload.telegram_chat_id or "")

    return {"status": "SUCCESS", "message": "Settings updated successfully"}

@app.post("/api/connect-groww")
def connect_groww_account(payload: GrowwConnectPayload):
    global live_broker, live_engine
    api_key = payload.api_key.strip()
    secret_key = payload.secret_key.strip()

    if not api_key or not secret_key:
        return {"success": False, "message": "Both Groww API Key and Secret Key are required."}

    res = GrowwBroker.connect_with_keys(api_key=api_key, secret_key=secret_key)
    if res.get("success"):
        token = res.get("token", "")
        db.set_setting("groww_api_key", api_key)
        db.set_setting("groww_secret_key", secret_key)
        db.set_setting("groww_access_token", token)
        db.set_setting("trading_mode", "LIVE")

        live_broker = GrowwBroker(api_key=api_key, secret_key=secret_key, access_token=token)
        if live_engine:
            live_engine.broker = live_broker

        return res
    else:
        return res

class PinVerifyPayload(BaseModel):
    pin: str

class PinSetPayload(BaseModel):
    old_pin: str
    new_pin: str

@app.get("/api/pin-status")
def get_pin_status():
    return {"pin_enabled": True}

@app.post("/api/verify-pin")
def verify_pin(payload: PinVerifyPayload):
    saved_pin = db.get_setting("app_pin", "9220").strip()
    if payload.pin.strip() == saved_pin:
        return {"success": True}
    return {"success": False, "message": "Incorrect PIN. Please try again."}

@app.post("/api/set-pin")
def set_pin(payload: PinSetPayload):
    saved_pin = db.get_setting("app_pin", "9220").strip()
    if payload.old_pin.strip() != saved_pin:
        return {"success": False, "message": "Current PIN is incorrect."}
    new_pin = payload.new_pin.strip()
    if len(new_pin) < 4 or len(new_pin) > 8 or not new_pin.isdigit():
        return {"success": False, "message": "New PIN must be 4 to 8 digits."}
    db.set_setting("app_pin", new_pin)
    return {"success": True, "message": "Security PIN updated successfully!"}

@app.post("/api/reset-pin")
def reset_pin_to_default():
    db.set_setting("app_pin", "9220")
    return {"success": True, "message": "Security PIN has been reset to 9220!"}

@app.post("/api/test-telegram")
def test_telegram_alert(payload: TelegramTestPayload):
    token = payload.token.strip()
    chat_id = payload.chat_id.strip()
    if not token or not chat_id:
        return {"success": False, "message": "Please enter both Telegram Bot Token and Chat ID."}

    notifier = TelegramNotifier(token=token, chat_id=chat_id)
    return notifier.send_test_notification()

@app.post("/api/reset-data")
def reset_all_data():
    db.clear_all_trade_data()
    return {"status": "SUCCESS", "message": "All past trade history and slots reset to 0!"}

@app.post("/api/test-groww")
def test_groww_connection(payload: Optional[TestConnPayload] = None):
    global live_broker
    api_key = (payload.api_key if payload and payload.api_key else db.get_setting("groww_api_key", "")).strip()
    token = (payload.access_token if payload and payload.access_token else db.get_setting("groww_access_token", "")).strip()
    mode = db.get_setting("trading_mode", "PAPER")

    if not token and mode == "PAPER":
        return {
            "success": True,
            "mode": "PAPER",
            "message": "Paper Simulation Mode is Active. Virtual funds and synthetic feeds enabled."
        }

    if not token:
        return {
            "success": False,
            "message": "Access Token is empty. Please enter your Groww Daily Access Token."
        }

    secret_key = db.get_setting("groww_secret_key", "").strip()
    test_broker = GrowwBroker(api_key=api_key, secret_key=secret_key, access_token=token)
    result = test_broker.test_connection()
    # If token was auto-refreshed, save the new token to DB
    if result.get("success") and result.get("token") and result["token"] != token:
        db.set_setting("groww_access_token", result["token"])
        if live_broker and hasattr(live_broker, 'access_token'):
            live_broker.access_token = result["token"]
    return result

_balance_cache = 0.0
_balance_last_fetch = 0.0

@app.get("/api/status")
def get_status():
    global live_broker, live_engine, _balance_cache, _balance_last_fetch
    symbol = db.get_setting("trading_symbol", "BANKBEES")
    index_sym = db.get_setting("index_symbol", "BANK NIFTY")
    mode = db.get_setting("trading_mode", "PAPER")

    ltp = 649.60
    index_ltp = 62585.35
    target_quote = {"ltp": ltp, "day_high": ltp, "day_low": ltp, "prev_close": ltp, "pct_change": 0.0, "trend": "UP"}
    index_quote = {"ltp": index_ltp, "day_high": index_ltp, "day_low": index_ltp, "prev_close": index_ltp, "pct_change": 0.0, "trend": "UP"}
    groww_cash_balance = _balance_cache
    is_groww_connected = False

    if live_broker:
        target_quote = live_broker.get_quote(symbol)
        if target_quote.get("ltp", 0) > 0:
            ltp = target_quote["ltp"]

        index_quote = live_broker.get_quote(index_sym)
        if index_quote.get("ltp", 0) > 0:
            index_ltp = index_quote["ltp"]

        now_ts = time.time()
        if now_ts - _balance_last_fetch > 10.0:
            _balance_cache = live_broker.get_available_balance()
            _balance_last_fetch = now_ts
        groww_cash_balance = _balance_cache

        if mode == "LIVE" and hasattr(live_broker, 'client') and live_broker.client is not None:
            is_groww_connected = True

    ref_high = float(db.get_setting("reference_high", "660.00") or 660.00)
    if ltp > ref_high:
        ref_high = ltp
        db.set_setting("reference_high", str(round(ref_high, 2)))

    slots = db.get_all_slots()
    trades = db.get_all_trades()
    total_booked_pnl = sum(t["pnl_amount"] for t in trades)

    # Compute grid projection safely
    if live_engine:
        grid_calc = live_engine.compute_projected_grid(ref_high)
    else:
        s1 = ref_high * (1 - 0.0189)
        s2 = s1 * (1 - 0.01)
        s3 = s2 * (1 - 0.01)
        s4 = s3 * (1 - 0.01)
        s5 = s4 * (1 - 0.01)
        grid_calc = {
            "triggers": {1: s1, 2: s2, 3: s3, 4: s4, 5: s5},
            "targets": {1: s1 * 1.02, 2: s2 * 1.025, 3: s3 * 1.025, 4: s4 * 1.025, 5: s5 * 1.025}
        }

    # Next slot
    next_slot = 1
    for s in slots:
        if s["status"] == "EMPTY":
            next_slot = s["slot_id"]
            break

    target_accumulate_price = grid_calc["triggers"].get(next_slot, ltp)
    drop_pct = max(0.0, ((ltp - target_accumulate_price) / ltp) * 100.0) if ltp > target_accumulate_price else 0.0

    lots = int(db.get_setting("lots_per_slot", "1") or 1)
    lot_size = int(db.get_setting("lot_size", "25") or 25)
    total_lot_qty = lots * lot_size
    total_lot_price = round(total_lot_qty * ltp, 2)

    total_invested = sum((s["buy_price"] or 0) * (s["quantity"] or 0) for s in slots if s["status"] == "ACTIVE")
    roi_pct = 0.0
    if total_invested > 0:
        roi_pct = round((total_booked_pnl / total_invested) * 100.0, 2)
    elif total_booked_pnl > 0 and total_lot_price > 0:
        roi_pct = round((total_booked_pnl / total_lot_price) * 100.0, 2)

    winning_trades = len([t for t in trades if t["pnl_amount"] > 0])
    win_rate = round((winning_trades / len(trades) * 100.0), 1) if len(trades) > 0 else 0.0

    enhanced_slots = []
    for s in slots:
        sd = dict(s)
        if sd["status"] == "ACTIVE" and sd.get("buy_price"):
            bp = float(sd["buy_price"])
            qty = int(sd.get("quantity") or 0)
            tp = float(sd.get("target_price") or (bp * 1.02))
            cap = bp * qty
            unrealized = (ltp - bp) * qty
            roi = ((ltp - bp) / bp) * 100.0 if bp else 0.0
            diff = max(0.0, tp - ltp)
            pct_left = ((tp - ltp) / ltp) * 100.0 if ltp else 0.0

            days_held = 1
            if sd.get("buy_time"):
                try:
                    bt = datetime.fromisoformat(sd["buy_time"])
                    days_held = max(1, (datetime.now() - bt).days)
                except Exception:
                    days_held = 1

            est_return = round((tp - bp) * qty * 0.85, 2)

            sd["capital_deployed"] = round(cap, 2)
            sd["unrealized_pnl"] = round(unrealized, 2)
            sd["unrealized_roi"] = round(roi, 2)
            sd["target_diff"] = round(diff, 2)
            sd["target_pct_left"] = round(pct_left, 2)
            sd["holding_days"] = days_held
            sd["est_return_post_tax"] = est_return
        enhanced_slots.append(sd)

    # Liquid parking asset estimate
    liquid_units = int(db.get_setting("liquid_parking_units", "0") or 0)
    if liquid_units <= 0 and groww_cash_balance > 0:
        liquid_units = int(groww_cash_balance / 1000)

    # Record live sparkline points
    record_spark_point(symbol, ltp)
    record_spark_point(index_sym, index_ltp)

    # Compute dynamic bot age from creation date
    created_str = db.get_setting("bot_created_date", "2026-11-16") or "2026-11-16"
    try:
        created_dt = datetime.fromisoformat(created_str[:10])
    except Exception:
        created_dt = datetime(2026, 11, 16)
    elapsed_days = max(0, (datetime.now() - created_dt).days)
    since_label = created_dt.strftime("%d %b %Y")
    if elapsed_days < 30:
        bot_age_label = f"{elapsed_days} Days (Since {since_label})"
    else:
        months = round(elapsed_days / 30.44, 1)
        bot_age_label = f"{months} Months (Since {since_label})"

    return {
        "symbol": symbol,
        "index_symbol": index_sym,
        "mode": mode,
        "ltp": ltp,
        "day_high": target_quote.get("day_high", ltp),
        "day_low": target_quote.get("day_low", ltp),
        "pct_change": target_quote.get("pct_change", 0.0),
        "trend": target_quote.get("trend", "UP"),
        "target_spark": get_spark_series(symbol, ltp),
        "index_ltp": index_ltp,
        "index_high": index_quote.get("day_high", index_ltp),
        "index_low": index_quote.get("day_low", index_ltp),
        "index_pct_change": index_quote.get("pct_change", 0.0),
        "index_trend": index_quote.get("trend", "UP"),
        "index_spark": get_spark_series(index_sym, index_ltp),
        "bot_age_label": bot_age_label,
        "reference_high": ref_high,
        "server_ip": get_server_ip(),
        "groww_cash_balance": groww_cash_balance,
        "liquid_units": liquid_units,
        "is_groww_connected": is_groww_connected,
        "booked_pnl": total_booked_pnl,
        "roi_pct": roi_pct,
        "win_rate": win_rate,
        "slots": enhanced_slots,
        "grid_calc": grid_calc,
        "next_slot": next_slot,
        "accumulate_price": target_accumulate_price,
        "drop_required_pct": round(drop_pct, 2),
        "lots_per_slot": lots,
        "lot_size": lot_size,
        "total_lot_qty": total_lot_qty,
        "total_lot_price": total_lot_price,
        "total_trades": len(trades)
    }

@app.get("/api/trades")
def get_trades():
    return db.get_all_trades()

@app.get("/api/export-csv")
def export_csv():
    trades = db.get_all_trades()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["ID", "Slot", "Symbol", "Buy Price", "Sell Price", "Quantity", "Net PnL (₹)", "PnL (%)", "Buy Time", "Sell Time", "Order ID"])
    for t in trades:
        writer.writerow([
            t["id"], f"Slot {t['slot_id']}", t["symbol"], t["buy_price"], t["sell_price"],
            t["quantity"], round(t["pnl_amount"], 2), f"{round(t['pnl_percent'], 2)}%",
            t["buy_time"], t["sell_time"], t["sell_order_id"]
        ])
    return Response(
        content=output.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=inthrial_algo_trade_ledger.csv"}
    )

@app.get("/api/candles")
def get_candles(symbol: str = "BANKBEES", tf: str = "1D"):
    candles = fetch_candles(symbol, tf)
    return {"symbol": symbol, "tf": tf, "candles": candles}

@app.get("/api/stocks")
def get_all_stocks(force: bool = False):
    data = fetch_all_market_stocks(force=force)
    data["active_bot_symbol"] = db.get_setting("trading_symbol", "BANKBEES")
    return data

@app.get("/api/stock-lookup")
def stock_lookup(symbol: str, market: str = "AUTO"):
    return lookup_custom_stock(symbol, market)

_portfolio_cache = {"ts": 0.0, "data": None}

@app.get("/api/portfolio")
def get_portfolio():
    global live_broker
    now_ts = time.time()
    if _portfolio_cache["data"] is not None and (now_ts - _portfolio_cache["ts"] < 15.0):
        groww_data = _portfolio_cache["data"]
    else:
        groww_data = live_broker.get_portfolio() if live_broker else {
            "connected": False, "holdings": [], "positions": [],
            "total_invested": 0.0, "total_current": 0.0, "total_pnl": 0.0
        }
        _portfolio_cache["ts"] = now_ts
        _portfolio_cache["data"] = groww_data

    slots = [s for s in db.get_all_slots() if s.get("status") == "ACTIVE"]
    bot_invested = round(sum((s.get("buy_price") or 0) * (s.get("quantity") or 0) for s in slots), 2)
    return {
        "groww": groww_data,
        "bot_slots": slots,
        "bot_invested": bot_invested,
    }

@app.get("/api/download-portfolio-pdf")
def download_portfolio_pdf():
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle

    port = get_portfolio()
    trades = db.get_all_trades()
    g = port.get("groww", {})
    holdings = g.get("holdings", [])
    bot_slots = port.get("bot_slots", [])

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, rightMargin=36, leftMargin=36, topMargin=36, bottomMargin=36)
    styles = getSampleStyleSheet()
    title_st = ParagraphStyle("T", parent=styles["Heading1"], fontSize=15, textColor=colors.HexColor("#0284c7"), spaceAfter=6)
    h2_st = ParagraphStyle("H2", parent=styles["Heading2"], fontSize=11.5, textColor=colors.HexColor("#0f172a"), spaceBefore=10, spaceAfter=4)
    body_st = ParagraphStyle("B", parent=styles["Normal"], fontSize=9.5, textColor=colors.HexColor("#1e293b"))

    story = [
        Paragraph("INTHRIAL ALGO GRIP — Portfolio &amp; Trade Report", title_st),
        Paragraph(f"Generated: {datetime.now().strftime('%d %b %Y %H:%M IST')}", body_st),
        Spacer(1, 8),
        Paragraph(f"Groww Invested: Rs.{g.get('total_invested', 0):,.2f} | Current Value: Rs.{g.get('total_current', 0):,.2f} | Bot Active Invested: Rs.{port.get('bot_invested', 0):,.2f}", body_st),
        Paragraph("1. Groww Demat Holdings (Stocks &amp; ETFs)", h2_st),
    ]

    if holdings:
        rows = [["Symbol", "Qty", "Avg Price", "LTP", "Invested", "Current", "P&L"]]
        for h in holdings:
            rows.append([
                h["symbol"], str(h["quantity"]), f"Rs.{h['avg_price']:.2f}", f"Rs.{h['ltp']:.2f}",
                f"Rs.{h['invested']:,.2f}", f"Rs.{h['current_value']:,.2f}", f"Rs.{h['pnl']:+,.2f} ({h['pnl_pct']}%)"
            ])
        t = Table(rows, repeatRows=1)
        t.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f172a")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, -1), 8.5),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
        ]))
        story.append(t)
    else:
        story.append(Paragraph("No active Groww holdings found.", body_st))

    story.append(Paragraph("2. Bot Active Grid Slots", h2_st))
    if bot_slots:
        rows = [["Slot", "Qty", "Buy Price", "Target Price", "Invested"]]
        for s in bot_slots:
            inv = (s.get("buy_price") or 0) * (s.get("quantity") or 0)
            rows.append([f"Slot {s['slot_id']}", str(s["quantity"]), f"Rs.{s['buy_price']:.2f}", f"Rs.{s['target_price']:.2f}", f"Rs.{inv:,.2f}"])
        t2 = Table(rows, repeatRows=1)
        t2.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#059669")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, -1), 8.5),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
        ]))
        story.append(t2)
    else:
        story.append(Paragraph("No active bot grid slots.", body_st))

    story.append(Paragraph(f"3. Complete Trade History ({len(trades)} Trades)", h2_st))
    if trades:
        rows = [["Slot", "Symbol", "Buy", "Sell", "Qty", "Net P&L"]]
        for tr in trades[:40]:
            rows.append([f"S{tr['slot_id']}", tr["symbol"], f"Rs.{tr['buy_price']:.2f}", f"Rs.{tr['sell_price']:.2f}", str(tr["quantity"]), f"Rs.{tr['pnl_amount']:+,.2f}"])
        t3 = Table(rows, repeatRows=1)
        t3.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0284c7")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTSIZE", (0, 0), (-1, -1), 8.5),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#cbd5e1")),
        ]))
        story.append(t3)
    else:
        story.append(Paragraph("No closed trades recorded yet.", body_st))

    doc.build(story)
    return Response(
        content=buf.getvalue(),
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="INTHRIAL_PORTFOLIO_REPORT.pdf"', "Cache-Control": "no-store"}
    )

@app.post("/api/send-portfolio-telegram")
def send_portfolio_telegram():
    token = db.get_setting("telegram_bot_token", "").strip()
    chat_id = db.get_setting("telegram_chat_id", "").strip()
    if not token or not chat_id:
        return {"success": False, "message": "Telegram Bot Token ya Chat ID missing hai."}

    port = get_portfolio()
    trades = db.get_all_trades()
    g = port.get("groww", {})
    holdings = g.get("holdings", [])
    bot_slots = port.get("bot_slots", [])
    total_pnl = sum(t.get("pnl_amount", 0) for t in trades)

    lines = [
        "💼 <b>[INTHRIAL PORTFOLIO &amp; TRADE REPORT]</b>",
        "━━━━━━━━━━━━━━━━━━━━━",
        f"• <b>Groww Invested:</b> ₹{g.get('total_invested', 0):,.2f}",
        f"• <b>Groww Current:</b> ₹{g.get('total_current', 0):,.2f}",
        f"• <b>Bot Active Invested:</b> ₹{port.get('bot_invested', 0):,.2f}",
        f"• <b>Closed Trades:</b> {len(trades)} (Net P&amp;L: ₹{total_pnl:+,.2f})",
    ]
    if holdings:
        lines.append("\n<b>Holdings:</b>")
        for h in holdings[:15]:
            lines.append(f"  - {h['symbol']}: {h['quantity']} Qty @ ₹{h['avg_price']} | LTP ₹{h['ltp']} ({h['pnl']:+,.0f})")
    if bot_slots:
        lines.append("\n<b>Bot Active Slots:</b>")
        for s in bot_slots:
            lines.append(f"  - Slot {s['slot_id']}: {s['quantity']} Qty @ ₹{s['buy_price']:.2f} (Target ₹{s['target_price']:.2f})")

    notifier = TelegramNotifier(token=token, chat_id=chat_id)
    ok = notifier.send_message("\n".join(lines))
    return {"success": ok, "message": "Portfolio report Telegram par bhej diya gaya!" if ok else "Telegram send failed."}

@app.get("/api/download-strategy")
def download_strategy_file(format: str = "pdf"):
    base_dir = Path(__file__).parent
    fmt = (format or "pdf").lower().strip()
    if fmt == "txt":
        txt_path = base_dir / "INTHRIAL_ALGO_STRATEGY_BLUEPRINT.txt"
        if txt_path.exists():
            return Response(
                content=txt_path.read_bytes(),
                media_type="text/plain; charset=utf-8",
                headers={
                    "Content-Disposition": 'attachment; filename="INTHRIAL_ALGO_STRATEGY_BLUEPRINT.txt"',
                    "Cache-Control": "no-store"
                }
            )
    pdf_path = base_dir / "INTHRIAL_ALGO_STRATEGY_BLUEPRINT.pdf"
    if not pdf_path.exists():
        try:
            import subprocess, sys
            gen_script = base_dir / "generate_blueprint_pdf.py"
            if gen_script.exists():
                subprocess.run([sys.executable, str(gen_script)], check=True)
        except Exception:
            pass
    if pdf_path.exists():
        return Response(
            content=pdf_path.read_bytes(),
            media_type="application/pdf",
            headers={
                "Content-Disposition": 'attachment; filename="INTHRIAL_ALGO_STRATEGY_BLUEPRINT.pdf"',
                "Cache-Control": "no-store"
            }
        )
    return JSONResponse({"error": "Strategy document not found"}, status_code=404)

@app.get("/", response_class=HTMLResponse)
def index():
    return """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>INTHRIAL ALGO GRIP — by Starlo Industries</title>
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@500;700;800&family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap" rel="stylesheet">
    <style>
        :root {
            --bg-page: #090b0f;
            --bg-card: rgba(18, 22, 31, 0.94);
            --bg-card-hover: rgba(24, 30, 42, 0.98);
            --bg-card-sub: rgba(26, 32, 44, 0.88);
            --border-color: rgba(245, 158, 11, 0.16);
            --border-glow: rgba(245, 158, 11, 0.48);
            --text-main: #f8fafc;
            --text-dim: #9ca3af;
            --neon-blue: #f59e0b;
            --neon-cyan: #fbbf24;
            --neon-green: #22c55e;
            --neon-red: #ef4444;
            --neon-purple: #ec4899;
            --neon-amber: #fbbf24;
            --card-radius: 16px;
            --drawer-bg: #0e121a;
            --input-bg: #171d28;
            --input-border: #2d3748;
            --side-line-dark: #f59e0b;
            --card-shadow: 0 12px 32px rgba(0, 0, 0, 0.55), 0 0 1px rgba(245, 158, 11, 0.12);
        }

        body.light-mode {
            --bg-page: #f4f1ea;
            --bg-card: rgba(255, 255, 255, 0.96);
            --bg-card-hover: #ffffff;
            --bg-card-sub: #ebe6dc;
            --border-color: #d6cfc2;
            --border-glow: rgba(217, 119, 6, 0.4);
            --text-main: #111827;
            --text-dim: #4b5563;
            --neon-blue: #d97706;
            --neon-cyan: #b45309;
            --neon-green: #15803d;
            --neon-red: #dc2626;
            --neon-purple: #be185d;
            --neon-amber: #d97706;
            --drawer-bg: #ffffff;
            --input-bg: #faf8f5;
            --input-border: #d6cfc2;
            --side-line-dark: #d97706;
            --card-shadow: 0 8px 24px rgba(17, 24, 39, 0.08);
        }

        * {
            box-sizing: border-box;
            margin: 0;
            padding: 0;
            font-family: 'Plus Jakarta Sans', -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
        }

        body {
            background-color: var(--bg-page);
            background-image: 
                radial-gradient(circle at 15% 15%, rgba(245, 158, 11, 0.12) 0%, transparent 45%),
                radial-gradient(circle at 85% 20%, rgba(34, 197, 94, 0.10) 0%, transparent 45%),
                radial-gradient(circle at 50% 85%, rgba(245, 158, 11, 0.08) 0%, transparent 55%);
            background-attachment: fixed;
            color: var(--text-main);
            padding: 16px 26px;
            overflow-x: hidden;
            min-height: 100vh;
        }

        /* Top Navigation Header */
        .top-nav {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 20px;
        }

        .brand-logo {
            font-size: 22px;
            font-weight: 900;
            letter-spacing: 1px;
            display: flex;
            align-items: center;
            gap: 8px;
            color: var(--text-main);
        }

        .brand-logo-icon {
            width: 36px;
            height: 36px;
            background: linear-gradient(135deg, #38bdf8, #a855f7);
            border-radius: 8px;
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 18px;
            box-shadow: 0 0 18px rgba(56, 189, 248, 0.6), 0 0 32px rgba(168, 85, 247, 0.3);
        }

        .brand-logo-text {
            display: flex;
            flex-direction: column;
            line-height: 1;
        }

        .brand-logo-main {
            font-size: 18px;
            font-weight: 900;
            letter-spacing: 1.5px;
            color: var(--text-main);
        }

        .brand-logo-main span {
            color: var(--neon-blue);
            text-shadow: 0 0 20px rgba(56, 189, 248, 0.9), 0 0 40px rgba(56, 189, 248, 0.4);
        }

        .brand-logo-sub {
            font-size: 9px;
            font-weight: 700;
            letter-spacing: 3px;
            color: var(--text-dim);
            text-transform: uppercase;
            margin-top: 2px;
        }

        .nav-right {
            display: flex;
            align-items: center;
            gap: 14px;
            font-size: 13px;
            color: var(--text-dim);
        }

        .live-dot {
            width: 8px;
            height: 8px;
            background: var(--neon-green);
            border-radius: 50%;
            display: inline-block;
            margin-right: 6px;
            box-shadow: 0 0 8px rgba(16, 185, 129, 0.7);
        }

        .ip-badge {
            background: var(--bg-card-sub);
            padding: 4px 10px;
            border-radius: 6px;
            font-family: monospace;
            font-size: 12px;
            color: var(--text-main);
            border: 1px solid var(--border-color);
        }

        .btn-theme-toggle {
            background: var(--bg-card);
            color: var(--text-main);
            border: 1px solid var(--border-color);
            padding: 7px 12px;
            border-radius: 8px;
            cursor: pointer;
            font-size: 13px;
            font-weight: 600;
            display: flex;
            align-items: center;
            gap: 6px;
        }
        .btn-theme-toggle:hover {
            border-color: var(--neon-blue);
            transform: translateY(-1px);
        }

        .btn-settings {
            background: linear-gradient(135deg, var(--neon-blue), #0284c7);
            color: #fff;
            border: none;
            padding: 8px 16px;
            border-radius: 8px;
            cursor: pointer;
            font-size: 13px;
            font-weight: 700;
            display: flex;
            align-items: center;
            gap: 6px;
            box-shadow: 0 4px 15px rgba(56, 189, 248, 0.35);
        }
        .btn-settings:hover {
            filter: brightness(1.12);
            transform: translateY(-1px);
            box-shadow: 0 6px 20px rgba(56, 189, 248, 0.5);
        }

        /* Top 4 Cards Grid with Glowing Borders */
        .top-row-grid {
            display: grid;
            grid-template-columns: 1.55fr 1.65fr 1.05fr 1.25fr;
            gap: 16px;
            margin-bottom: 22px;
        }
        @media (max-width: 1200px) {
            .top-row-grid {
                grid-template-columns: 1fr 1fr;
            }
        }

        .top-card {
            background: var(--bg-card);
            backdrop-filter: blur(18px);
            -webkit-backdrop-filter: blur(18px);
            border: 1px solid var(--border-color);
            border-left: 5px solid var(--side-line-dark);
            border-radius: var(--card-radius);
            padding: 16px 20px;
            position: relative;
            display: flex;
            flex-direction: column;
            justify-content: space-between;
            min-height: 158px;
            box-shadow: var(--card-shadow), 0 0 0 1px rgba(255,255,255,0.03) inset;
            overflow: hidden;
        }

        .index-card {
            border-color: rgba(148, 163, 184, 0.22);
            border-left: 5px solid var(--side-line-dark);
        }

        .trading-target-card {
            border-color: rgba(6, 182, 212, 0.65);
            border-left: 5px solid var(--side-line-dark);
            background: linear-gradient(155deg, var(--bg-card), rgba(6, 182, 212, 0.09));
        }

        .trading-asset-tag {
            background: linear-gradient(135deg, rgba(16, 185, 129, 0.22), rgba(6, 182, 212, 0.22));
            color: #34d399;
            font-size: 9px;
            font-weight: 800;
            padding: 2px 7px;
            border-radius: 4px;
            border: 1px solid rgba(16, 185, 129, 0.5);
            letter-spacing: 0.6px;
            text-transform: uppercase;
        }

        .index-tracker-tag {
            background: rgba(148, 163, 184, 0.14);
            color: var(--text-dim);
            font-size: 9px;
            font-weight: 800;
            padding: 2px 7px;
            border-radius: 4px;
            border: 1px solid rgba(148, 163, 184, 0.25);
            letter-spacing: 0.6px;
            text-transform: uppercase;
        }

        .top-card::before {
            content: '';
            position: absolute;
            top: -40%;
            left: -20%;
            width: 60%;
            height: 180%;
            background: radial-gradient(ellipse, rgba(56,189,248,0.07) 0%, transparent 70%);
            pointer-events: none;
        }

        .top-card:hover {
            transform: translateY(-3px);
            border-color: var(--border-glow);
            border-left-color: var(--side-line-dark);
            box-shadow: 0 16px 40px rgba(0, 0, 0, 0.45), 0 0 24px rgba(56, 189, 248, 0.22), 0 0 1px rgba(255,255,255,0.08) inset;
        }

        @keyframes cardFadeIn {
            from { opacity: 0; transform: translateY(8px); }
            to { opacity: 1; transform: translateY(0); }
        }

        .card-header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 8px;
            font-size: 12px;
            font-weight: 800;
            color: var(--text-dim);
            letter-spacing: 0.5px;
            text-transform: uppercase;
            gap: 6px;
            background: rgba(15, 23, 42, 0.55);
            border: 1px solid rgba(148, 163, 184, 0.16);
            border-radius: 8px;
            padding: 6px 10px;
        }
        body.light-mode .card-header,
        body.light-mode .slot-header,
        body.light-mode .liquid-header,
        body.light-mode .history-header {
            background: rgba(226, 232, 240, 0.65);
            border-color: rgba(100, 116, 139, 0.25);
        }

        .groww-badge {
            background: rgba(56, 189, 248, 0.15);
            color: var(--neon-blue);
            font-size: 10px;
            padding: 3px 8px;
            border-radius: 4px;
            font-weight: 800;
            border: 1px solid rgba(56, 189, 248, 0.35);
            letter-spacing: 0.5px;
        }

        .price-val {
            font-family: 'JetBrains Mono', monospace;
            font-variant-numeric: tabular-nums;
            font-size: 31px;
            font-weight: 800;
            color: var(--text-main);
            letter-spacing: -0.8px;
            line-height: 1.15;
        }

        .sub-stat {
            font-size: 12px;
            margin-top: 5px;
            font-weight: 600;
        }

        .sparkline-svg {
            width: 100%;
            height: 56px;
            fill: none;
            margin-top: 8px;
            overflow: visible;
        }

        @keyframes borderGlow {
            0%   { box-shadow: 0 0 10px rgba(56,189,248,0.3), 0 0 30px rgba(56,189,248,0.1); }
            50%  { box-shadow: 0 0 20px rgba(56,189,248,0.6), 0 0 50px rgba(56,189,248,0.2); }
            100% { box-shadow: 0 0 10px rgba(56,189,248,0.3), 0 0 30px rgba(56,189,248,0.1); }
        }

        /* Algo Decision Card (Compact & Clickable) */
        .algo-card {
            border-color: rgba(56, 189, 248, 0.4);
            border-left: 5px solid var(--side-line-dark);
            background: linear-gradient(145deg, var(--bg-card), rgba(56, 189, 248, 0.06));
            padding: 13px 15px;
            cursor: pointer;
        }
        .algo-title {
            font-size: 14px;
            font-weight: 800;
            color: var(--neon-blue);
            text-shadow: 0 0 12px rgba(56, 189, 248, 0.5);
            margin-bottom: 5px;
        }
        .badge-pill {
            background: var(--bg-card-sub);
            color: var(--text-dim);
            font-size: 10px;
            padding: 2px 7px;
            border-radius: 5px;
            font-weight: 700;
            margin-right: 4px;
            border: 1px solid var(--border-color);
        }
        .matrix-text {
            font-family: 'JetBrains Mono', monospace;
            font-size: 10px;
            color: var(--text-dim);
            line-height: 1.6;
            margin-top: 8px;
            border-top: 1px solid var(--border-color);
            padding-top: 6px;
        }

        .profit-card {
            border-color: rgba(16, 185, 129, 0.45);
            background: linear-gradient(145deg, var(--bg-card), rgba(16, 185, 129, 0.08));
        }
        .profit-card .roi-badge {
            color: var(--neon-green);
            font-size: 12px;
            font-weight: 800;
            margin-left: 8px;
            text-shadow: 0 0 10px rgba(16, 185, 129, 0.5);
        }
        .profit-card .audit-notes {
            font-size: 11px;
            color: var(--text-dim);
            display: flex;
            justify-content: space-between;
            border-top: 1px solid var(--border-color);
            padding-top: 8px;
            margin-top: 8px;
        }

        /* Workspace Grid: Left 5 Slots + Right History */
        .workspace-grid {
            display: grid;
            grid-template-columns: 1.6fr 1.25fr;
            gap: 20px;
        }

        /* Slots Column (2-Column Modern Grid) */
        .slots-column {
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 14px;
            align-content: start;
        }
        .slots-column > .slot-portion:last-child {
            grid-column: 1 / -1;
        }

        .slot-portion {
            background: var(--bg-card);
            backdrop-filter: blur(16px);
            -webkit-backdrop-filter: blur(16px);
            border: 1px solid var(--border-color);
            border-left: 5px solid var(--side-line-dark);
            border-radius: var(--card-radius);
            padding: 18px 22px;
            position: relative;
            min-height: 120px;
            display: flex;
            flex-direction: column;
            justify-content: space-between;
            box-shadow: var(--card-shadow);
        }

        .slot-portion:hover {
            border-color: rgba(56, 189, 248, 0.35);
            box-shadow: 0 8px 30px rgba(0, 0, 0, 0.4), 0 0 15px rgba(56, 189, 248, 0.15);
        }

        .slot-portion.active {
            border-color: rgba(16, 185, 129, 0.55);
            box-shadow: 0 0 20px rgba(16, 185, 129, 0.2), 0 8px 30px rgba(0, 0, 0, 0.45);
        }

        .slot-header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            background: rgba(15, 23, 42, 0.55);
            border: 1px solid rgba(148, 163, 184, 0.16);
            border-radius: 8px;
            padding: 7px 11px;
            margin-bottom: 6px;
        }

        .slot-title {
            font-size: 13px;
            font-weight: 800;
            letter-spacing: 0.5px;
            text-transform: uppercase;
            color: var(--text-main);
        }

        .slot-status-pill {
            font-size: 11px;
            font-weight: 700;
            padding: 4px 10px;
            border-radius: 999px;
            background: var(--bg-card-sub);
            color: var(--text-dim);
            border: 1px solid var(--border-color);
        }

        .slot-status-pill.active {
            background: rgba(16, 185, 129, 0.15);
            color: var(--neon-green);
            border-color: var(--neon-green);
            box-shadow: 0 0 12px rgba(16, 185, 129, 0.3);
        }

        .slot-content-idle {
            display: flex;
            flex-direction: column;
            align-items: center;
            justify-content: center;
            text-align: center;
            margin: 12px 0;
        }

        .idle-dollar-icon {
            width: 38px;
            height: 38px;
            border-radius: 50%;
            border: 1.5px dashed var(--neon-blue);
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 15px;
            color: var(--neon-blue);
            margin-bottom: 6px;
            box-shadow: 0 0 15px rgba(56, 189, 248, 0.25);
        }

        .capital-ready-text {
            font-size: 14px;
            font-weight: 800;
            color: var(--text-main);
        }

        .waiting-desc {
            font-size: 12px;
            color: var(--text-dim);
            margin-top: 3px;
        }

        /* Right Column */
        .right-column {
            display: flex;
            flex-direction: column;
            gap: 16px;
        }

        .liquid-card {
            background: var(--bg-card);
            backdrop-filter: blur(16px);
            -webkit-backdrop-filter: blur(16px);
            border: 1px solid var(--border-color);
            border-left: 5px solid var(--side-line-dark);
            border-radius: var(--card-radius);
            padding: 10px 16px;
            box-shadow: var(--card-shadow);
        }
        .liquid-card:hover {
            border-color: rgba(56, 189, 248, 0.35);
            border-left-color: var(--side-line-dark);
        }

        .liquid-header {
            font-size: 12px;
            font-weight: 800;
            color: var(--text-dim);
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 8px;
            background: rgba(15, 23, 42, 0.55);
            border: 1px solid rgba(148, 163, 184, 0.16);
            border-radius: 8px;
            padding: 6px 10px;
        }

        .liquid-val {
            font-family: 'JetBrains Mono', monospace;
            font-variant-numeric: tabular-nums;
            font-size: 20px;
            font-weight: 800;
            color: var(--neon-blue);
            text-shadow: 0 0 12px rgba(56, 189, 248, 0.4);
            margin-bottom: 4px;
        }

        .liquid-sub {
            display: flex;
            justify-content: space-between;
            font-size: 11px;
            color: var(--text-dim);
        }

        .history-card {
            background: var(--bg-card);
            backdrop-filter: blur(16px);
            -webkit-backdrop-filter: blur(16px);
            border: 1px solid var(--border-color);
            border-left: 5px solid var(--side-line-dark);
            border-radius: var(--card-radius);
            padding: 18px 20px;
            flex-grow: 1;
            display: flex;
            flex-direction: column;
            box-shadow: var(--card-shadow);
        }

        .history-header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 14px;
            background: rgba(15, 23, 42, 0.55);
            border: 1px solid rgba(148, 163, 184, 0.16);
            border-radius: 8px;
            padding: 7px 11px;
        }

        .history-title {
            font-size: 14px;
            font-weight: 800;
            display: flex;
            align-items: center;
            gap: 6px;
            color: var(--text-main);
        }

        .btn-export {
            background: var(--bg-card-sub);
            color: var(--text-main);
            border: 1px solid var(--border-color);
            padding: 5px 12px;
            border-radius: 6px;
            font-size: 11px;
            font-weight: 700;
            text-decoration: none;
            cursor: pointer;
        }
        .btn-export:hover {
            background: var(--neon-blue);
            color: #fff;
            border-color: var(--neon-blue);
            box-shadow: 0 0 12px rgba(56, 189, 248, 0.4);
        }

        .trades-list {
            overflow-y: auto;
            max-height: 480px;
            display: flex;
            flex-direction: column;
            gap: 10px;
            padding-right: 4px;
        }

        .trade-item {
            background: var(--bg-card-sub);
            border: 1px solid var(--border-color);
            border-radius: 8px;
            padding: 12px 14px;
            display: flex;
            justify-content: space-between;
            align-items: center;
            font-size: 13px;
        }
        .trade-item:hover {
            border-color: rgba(56, 189, 248, 0.3);
            background: rgba(30, 41, 59, 0.8);
        }

        .trade-meta {
            font-family: monospace;
            font-size: 11px;
            color: var(--text-dim);
            margin-top: 3px;
        }

        .trade-profit {
            font-weight: 800;
            color: var(--neon-green);
            font-size: 15px;
            text-align: right;
            text-shadow: 0 0 10px rgba(16, 185, 129, 0.4);
        }

        .trade-cash-lbl {
            font-size: 9px;
            font-weight: 700;
            text-transform: uppercase;
            color: var(--neon-green);
        }

        /* Slide-over Settings Drawer */
        .drawer-overlay {
            position: fixed;
            inset: 0;
            background: rgba(0,0,0,0.7);
            backdrop-filter: blur(5px);
            z-index: 100;
            opacity: 0;
            pointer-events: none;
            transition: 0.3s ease;
        }
        .drawer-overlay.open { opacity: 1; pointer-events: auto; }
        .drawer {
            position: fixed;
            top: 0;
            right: -480px;
            width: 450px;
            height: 100vh;
            background: var(--drawer-bg);
            border-left: 1px solid var(--border-color);
            box-shadow: -10px 0 35px rgba(0,0,0,0.6);
            z-index: 101;
            transition: 0.3s cubic-bezier(0.4, 0, 0.2, 1);
            display: flex;
            flex-direction: column;
        }
        .drawer.open { right: 0; }
        
        .drawer-header {
            padding: 20px;
            border-bottom: 1px solid var(--border-color);
            display: flex;
            justify-content: space-between;
            align-items: center;
        }
        .drawer-body {
            padding: 20px;
            overflow-y: auto;
            flex-grow: 1;
            display: flex;
            flex-direction: column;
            gap: 16px;
        }
        .form-group { display: flex; flex-direction: column; gap: 6px; }
        .form-label { font-size: 12px; font-weight: 800; color: var(--text-dim); text-transform: uppercase; }
        .form-input {
            background: var(--input-bg);
            border: 1px solid var(--input-border);
            border-radius: 8px;
            padding: 10px 12px;
            color: var(--text-main);
            font-size: 13px;
            outline: none;
        }
        .form-input:focus {
            border-color: var(--neon-blue);
            box-shadow: 0 0 10px rgba(56, 189, 248, 0.3);
        }
        .form-select {
            background: var(--input-bg);
            border: 1px solid var(--input-border);
            border-radius: 8px;
            padding: 10px 12px;
            color: var(--text-main);
            font-size: 13px;
            outline: none;
        }
        
        .lot-calculator-box {
            background: rgba(56, 189, 248, 0.08);
            border: 1px solid var(--neon-blue);
            border-radius: 10px;
            padding: 12px 14px;
            margin-top: 4px;
        }
        .calc-title { font-size: 11px; text-transform: uppercase; color: var(--text-dim); font-weight: 700; }
        .calc-price { font-size: 24px; font-weight: 900; color: var(--neon-blue); margin: 4px 0; text-shadow: 0 0 10px rgba(56, 189, 248, 0.4); }
        .calc-breakdown { font-size: 11px; color: var(--text-main); font-family: monospace; }

        .token-box {
            background: rgba(16, 185, 129, 0.08);
            border: 1px solid rgba(16, 185, 129, 0.35);
            border-radius: 10px;
            padding: 14px;
            display: flex;
            flex-direction: column;
            gap: 10px;
        }
        .btn-gen-token {
            background: #059669;
            color: #fff;
            border: none;
            padding: 12px;
            border-radius: 8px;
            font-size: 13px;
            font-weight: 700;
            cursor: pointer;
            transition: 0.2s;
            box-shadow: 0 0 15px rgba(16, 185, 129, 0.35);
        }
        .btn-gen-token:hover { background: #047857; filter: brightness(1.1); }

        .btn-save-conn {
            background: linear-gradient(135deg, var(--neon-blue), #0284c7);
            color: #fff;
            border: none;
            padding: 12px;
            border-radius: 8px;
            font-size: 14px;
            font-weight: 700;
            cursor: pointer;
            transition: 0.2s;
            margin-top: 8px;
            box-shadow: 0 4px 15px rgba(56, 189, 248, 0.35);
        }
        .btn-save-conn:hover { filter: brightness(1.1); }
        .btn-telegram-test { background: #0284c7; color: #fff; border: none; padding: 8px; border-radius: 6px; font-size: 12px; font-weight: 700; cursor: pointer; margin-top: 4px; }
        .btn-reset-data { background: rgba(244, 63, 94, 0.15); color: var(--neon-red); border: 1px solid var(--neon-red); padding: 10px; border-radius: 8px; font-size: 12px; font-weight: 700; cursor: pointer; margin-top: 6px; }
        .btn-reset-data:hover { background: rgba(244, 63, 94, 0.3); }

        .toast-box { font-size: 12px; padding: 10px; border-radius: 6px; display: none; }
        .toast-success { background: rgba(16, 185, 129, 0.15); color: var(--neon-green); border: 1px solid var(--neon-green); }
        .toast-error { background: rgba(244, 63, 94, 0.15); color: var(--neon-red); border: 1px solid var(--neon-red); }

        /* Candlestick Modal Overlay */
        .chart-modal-overlay {
            position: fixed;
            inset: 0;
            background: rgba(3, 7, 18, 0.85);
            backdrop-filter: blur(8px);
            z-index: 200;
            display: none;
            align-items: center;
            justify-content: center;
            padding: 20px;
        }
        .chart-modal-overlay.open { display: flex; }
        .chart-modal-card {
            background: rgba(13, 22, 35, 0.96);
            border: 1px solid rgba(56, 189, 248, 0.4);
            border-radius: 16px;
            width: 100%;
            max-width: 980px;
            box-shadow: 0 0 50px rgba(56, 189, 248, 0.25), 0 25px 50px rgba(0, 0, 0, 0.8);
            display: flex;
            flex-direction: column;
            overflow: hidden;
        }
        .chart-modal-header {
            padding: 16px 20px;
            border-bottom: 1px solid var(--border-color);
            display: flex;
            justify-content: space-between;
            align-items: center;
            background: rgba(15, 23, 42, 0.7);
        }
        .tf-btn-group {
            display: flex;
            background: rgba(15, 23, 42, 0.8);
            border: 1px solid var(--border-color);
            border-radius: 8px;
            padding: 2px;
        }
        .btn-tf {
            background: transparent;
            border: none;
            color: var(--text-dim);
            padding: 6px 12px;
            font-size: 11px;
            font-weight: 700;
            border-radius: 6px;
            cursor: pointer;
            transition: 0.2s;
        }
        .btn-tf.active, .btn-tf:hover {
            background: var(--neon-blue);
            color: #030712;
        }
        .btn-view-toggle {
            background: rgba(56, 189, 248, 0.15);
            color: var(--neon-blue);
            border: 1px solid rgba(56, 189, 248, 0.4);
            padding: 6px 12px;
            font-size: 11px;
            font-weight: 700;
            border-radius: 6px;
            cursor: pointer;
            transition: 0.2s;
        }
        .btn-view-toggle:hover {
            background: rgba(56, 189, 248, 0.3);
        }
        .btn-modal-close {
            background: transparent;
            border: none;
            color: var(--text-dim);
            font-size: 24px;
            cursor: pointer;
            padding: 0 4px;
            line-height: 1;
            transition: 0.2s;
        }
        .btn-modal-close:hover { color: var(--neon-red); }
        .chart-ohlc-bar {
            display: flex;
            flex-wrap: wrap;
            gap: 16px;
            padding: 10px 20px;
            background: rgba(8, 14, 26, 0.6);
            border-bottom: 1px solid var(--border-color);
            font-size: 11px;
            color: var(--text-dim);
        }
        .chart-ohlc-bar span b { color: #f1f5f9; }
        .chart-canvas-wrapper {
            position: relative;
            width: 100%;
            height: 420px;
            background: #080f1a;
            overflow: hidden;
            cursor: crosshair;
        }
        #candlestickCanvas {
            width: 100%;
            height: 100%;
            display: block;
        }
        .chart-tooltip {
            position: absolute;
            display: none;
            pointer-events: none;
            background: rgba(13, 22, 35, 0.95);
            border: 1px solid var(--neon-blue);
            box-shadow: 0 4px 20px rgba(0,0,0,0.7), 0 0 15px rgba(56, 189, 248, 0.3);
            border-radius: 8px;
            padding: 10px 14px;
            font-size: 12px;
            color: #f1f5f9;
            z-index: 10;
            min-width: 180px;
            backdrop-filter: blur(6px);
        }
    </style>
</head>
<body>

    <!-- PIN Security Lock Overlay -->
    <div id="pinLockOverlay" style="display:none; position:fixed; inset:0; z-index:99999; background:rgba(9,11,15,0.97); backdrop-filter:blur(12px); align-items:center; justify-content:center; flex-direction:column;">
        <div style="background:#11151d; border:1px solid rgba(245,158,11,0.45); border-radius:16px; padding:32px 28px; width:90%; max-width:360px; text-align:center; box-shadow:0 20px 50px rgba(0,0,0,0.7);">
            <div style="font-size:2.2rem; margin-bottom:10px;">🔐</div>
            <div style="font-size:1.15rem; font-weight:800; color:#f59e0b; letter-spacing:0.6px;">INTHRIAL ALGO GRIP</div>
            <div style="font-size:0.8rem; color:#94a3b8; margin:4px 0 18px;">Enter Security PIN to unlock terminal</div>
            <input type="password" id="pinLockInput" maxlength="8" inputmode="numeric" placeholder="••••"
                onkeydown="if(event.key==='Enter') verifyPinLock()"
                style="width:100%; text-align:center; font-size:1.4rem; letter-spacing:8px; padding:10px 14px; border-radius:10px; border:1px solid rgba(245,158,11,0.4); background:#090b0f; color:#fff; outline:none; margin-bottom:12px;">
            <div id="pinLockErr" style="color:#ef4444; font-size:0.8rem; min-height:18px; margin-bottom:10px;"></div>
            <button onclick="verifyPinLock()" style="width:100%; padding:11px; border-radius:10px; border:none; background:linear-gradient(135deg,#f59e0b,#d97706); color:#090b0f; font-weight:800; font-size:0.95rem; cursor:pointer;">UNLOCK TERMINAL</button>
            <div style="display:flex; justify-content:flex-end; align-items:center; margin-top:12px; font-size:0.74rem; color:#64748b;">
                <button onclick="changeSecurityPin()" style="background:none; border:none; color:#f59e0b; cursor:pointer; font-size:0.74rem; text-decoration:underline; padding:0;">Change / Reset PIN</button>
            </div>
        </div>
    </div>

    <!-- Top Nav -->
    <div class="top-nav">
        <div class="brand-logo">
            <div class="brand-logo-icon">📊</div>
            <div class="brand-logo-text">
                <div class="brand-logo-main">INTHRIAL <span>ALGO GRIP</span></div>
                <div class="brand-logo-sub">by Starlo Industries</div>
            </div>
        </div>
        <div class="nav-right">
            <span id="navLiveTime">--</span>
            <span style="display:flex; align-items:center;">
                <span class="live-dot" id="liveDot"></span>
                <span id="navSyncLabel" style="font-weight:700;">Groww LTP Sync</span>
            </span>
            <span class="ip-badge" id="navIpDisplay">IP: 127.0.0.1</span>
            
            <button class="btn-theme-toggle" id="themeToggleBtn" onclick="toggleTheme()">
                🌙 Dark Mode
            </button>

            <button class="btn-theme-toggle" onclick="lockTerminal()" title="Lock Terminal with PIN" style="border-color:rgba(245,158,11,0.45); color:#fbbf24;">
                🔒 Lock
            </button>

            <a href="/stocks" class="btn-theme-toggle" id="allStocksNavBtn" style="text-decoration:none; border-color:rgba(56,189,248,0.45);" title="View All Indian & US Stocks in a separate page">
                🌐 All Stocks (IN &amp; US)
            </a>

            <button class="btn-settings" onclick="openDrawer()">
                ⚙️ API & Settings
            </button>
        </div>
    </div>

    <!-- Top Row: 4 Metric Cards -->
    <div class="top-row-grid">
        <!-- 1. Index Card -->
        <div class="top-card index-card" id="cardIndex" onclick="openChartModal('BANK NIFTY', 'NSE:BANKNIFTY', currentIndexLTP)" style="cursor:pointer;" title="Click to view full Live Candlestick Chart">
            <div class="card-header">
                <span style="display:flex; align-items:center; gap:6px;">
                    <span id="lblIndexSymbol">BANK NIFTY</span>
                    <span class="index-tracker-tag">INDEX TRACKER</span>
                </span>
                <span style="display:flex; align-items:center; gap:6px;">
                    <span id="dispIndexTrendBadge" style="font-size:10px; font-weight:800; padding:2px 6px; border-radius:4px; background:rgba(16,185,129,0.15); color:var(--neon-green);">▲ UPTREND</span>
                    <span class="groww-badge">GROWW 📈</span>
                </span>
            </div>
            <div>
                <div class="price-val" id="dispIndexLTP">62,585.35</div>
                <div class="sub-stat" style="display:flex; justify-content:space-between; align-items:center; color:var(--text-dim);">
                    <span style="color:var(--neon-green); font-weight:700;" id="dispIndexChange">▲ +0.00% Today</span>
                    <span style="font-size:11px;" id="dispIndexHL">H: -- L: --</span>
                </div>
            </div>
            <svg class="sparkline-svg" id="indexSparkline" viewBox="0 0 220 56" preserveAspectRatio="none">
                <defs>
                    <linearGradient id="indexGrad" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stop-color="#10b981" stop-opacity="0.28" />
                        <stop offset="100%" stop-color="#10b981" stop-opacity="0.0" />
                    </linearGradient>
                </defs>
                <path id="indexSparkArea" d="M0,45 L220,45 L220,56 L0,56 Z" fill="url(#indexGrad)" stroke="none" />
                <g id="indexSparkSegments"></g>
                <path id="indexSparkPath" d="" stroke="none" fill="none" />
                <circle id="indexSparkDot" cx="220" cy="45" r="3.5" fill="#10b981" />
            </svg>
        </div>

        <!-- 2. Target ETF Card (Active Trading Asset) -->
        <div class="top-card trading-target-card" id="cardTarget" onclick="openChartModal('BANKBEES', 'NSE:BANKBEES', currentLTP)" style="cursor:pointer;" title="Click to view full Live Candlestick Chart">
            <div class="card-header">
                <span style="display:flex; align-items:center; gap:6px;">
                    <span id="lblTargetSymbol">BANKBEES</span>
                    <span class="trading-asset-tag">⚡ TRADING ASSET</span>
                </span>
                <span style="display:flex; align-items:center; gap:6px;">
                    <span id="dispTargetTrendBadge" style="font-size:10px; font-weight:800; padding:2px 6px; border-radius:4px; background:rgba(16,185,129,0.15); color:var(--neon-green);">▲ UPTREND</span>
                    <span class="groww-badge">GROWW ⚡</span>
                </span>
            </div>
            <div>
                <div class="price-val" id="dispTargetLTP" style="color:#ffffff; text-shadow:0 0 14px rgba(56,189,248,0.4);">₹649.60</div>
                <div class="sub-stat" style="display:flex; justify-content:space-between; align-items:center; color:var(--text-dim);">
                    <span style="color:var(--neon-green); font-weight:700;" id="dispTargetChange">▲ +0.00% Today</span>
                    <span style="font-size:11px;" id="dispTargetHL">H: -- | OH: ₹660.00</span>
                </div>
            </div>
            <svg class="sparkline-svg" id="targetSparkline" viewBox="0 0 220 56" preserveAspectRatio="none">
                <defs>
                    <linearGradient id="targetGrad" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stop-color="#10b981" stop-opacity="0.34" />
                        <stop offset="100%" stop-color="#10b981" stop-opacity="0.0" />
                    </linearGradient>
                </defs>
                <path id="targetSparkArea" d="M0,45 L220,45 L220,56 L0,56 Z" fill="url(#targetGrad)" stroke="none" />
                <g id="targetSparkSegments"></g>
                <path id="targetSparkPath" d="" stroke="none" fill="none" />
                <circle id="targetSparkDot" cx="220" cy="45" r="4" fill="#10b981" />
            </svg>
        </div>

        <!-- 3. Algo Decision Card (Compact & Clickable) -->
        <div class="top-card algo-card" id="cardAlgoDecision" onclick="openAlgoModal()" title="Click to inspect full 5-Step Grid Matrix & Algo Rules">
            <div class="card-header">
                <span>ALGO DECISION</span>
                <span id="dispDropRequired" style="color:var(--neon-amber); font-weight:800; font-size:10px;">-- Drop req.</span>
            </div>
            <div>
                <div class="algo-title" id="dispNextAction">Accumulate S1 @ ₹--</div>
                <div style="margin-top:3px; display:flex; flex-wrap:wrap; gap:4px;">
                    <span class="badge-pill" id="dispBadgeQty">📦 25 QTY</span>
                    <span class="badge-pill" id="dispBadgeFund">₹16,240 FUND</span>
                </div>
            </div>
            <div class="matrix-text" id="dispMatrixSummary">
                OH: ₹660.00 &nbsp; S1: ₹647.53 &nbsp; S2: ₹641.05<br>
                TARGETS ➔ S1: ₹660.48 &nbsp; S2: ₹657.08
            </div>
            <div style="font-size:9px; color:var(--neon-blue); font-weight:700; margin-top:4px; opacity:0.85;">🔍 Click for Full Grid Popup ➔</div>
        </div>

        <!-- 4. Account Net Profit Card -->
        <div class="top-card profit-card" style="border-color:rgba(245,158,11,0.45); background:linear-gradient(145deg, rgba(245,158,11,0.08), rgba(16,185,129,0.06));">
            <div class="card-header" style="border-color:rgba(245,158,11,0.3);">
                <span style="color:#f59e0b; font-weight:800; letter-spacing:0.5px;">REALIZED NET P&amp;L</span>
                <span class="roi-badge" id="dispRoiBadge" style="background:rgba(245,158,11,0.18); color:#fbbf24; border:1px solid rgba(245,158,11,0.4);">ROI +0.00%</span>
            </div>
            <div>
                <div class="price-val" id="dispTotalBooked" style="color:#fbbf24;">₹0</div>
            </div>
            <div class="audit-notes" style="border-top:1px solid rgba(245,158,11,0.2); padding-top:8px;">
                <span id="dispLiveTradesDone" style="color:var(--text-secondary);">Live Booked Trades: 0</span>
                <span id="dispWinRate" style="color:#34d399;">Net After Charges &amp; Tax</span>
                <span id="dispAvgMonthly" style="color:#fbbf24;">AVG +0.00% / MO</span>
            </div>
        </div>
    </div>

    <!-- Main Workspace -->
    <div class="workspace-grid">
        
        <!-- Left: 5 Grid Portions -->
        <div class="slots-column" id="slotsPortionsContainer">
            <!-- Rendered by JS -->
        </div>

        <!-- Right: Liquid Parking Asset + Trade History -->
        <div class="right-column">
            <!-- Liquid Parking Asset Card (Slim) -->
            <div class="liquid-card">
                <div class="liquid-header">
                    <span style="display:flex; align-items:center; gap:6px;">
                        <span>🏦</span>
                        <span>Liquid Parking Asset</span>
                    </span>
                    <span id="dispGrowwConnTag" class="groww-badge">GROWW LTP SYNC</span>
                </div>
                <div style="display:flex; justify-content:space-between; align-items:baseline;">
                    <div>
                        <div style="font-size:10px; font-weight:700; color:var(--text-dim); text-transform:uppercase;">LIVE VALUATION</div>
                        <div class="liquid-val" id="dispGrowwCash">₹0.00</div>
                    </div>
                    <div style="text-align:right; font-size:11px; color:var(--text-dim);">
                        <div>Units: <span id="dispAllocUnits" style="font-weight:800; color:var(--text-main);">0</span></div>
                        <div>Limit: <span style="font-weight:800; color:var(--text-main);">₹999.99</span></div>
                    </div>
                </div>
            </div>

            <!-- Portfolio Card (Groww Demat Holdings & Bot Active Slots) -->
            <div class="history-card" id="portfolioCard" style="flex-grow:0;">
                <div class="history-header" style="margin-bottom:10px;">
                    <span class="history-title">
                        <span>💼</span> My Portfolio (Groww &amp; Bot)
                    </span>
                    <span class="badge-pill" id="dispPortfolioStatusBadge" style="background:rgba(16,185,129,0.15); color:var(--neon-green); border-color:rgba(16,185,129,0.3);">Syncing...</span>
                </div>
                <div style="display:grid; grid-template-columns:1fr 1fr 1fr; gap:8px; margin-bottom:10px; font-size:11px;">
                    <div style="background:var(--bg-card-sub); padding:8px 10px; border-radius:8px; border:1px solid var(--border-color);">
                        <div style="color:var(--text-dim); font-size:9px; font-weight:800;">GROWW INVESTED</div>
                        <div id="dispPortInvested" style="font-family:'JetBrains Mono',monospace; font-weight:800; font-size:13px; color:var(--text-main);">₹0</div>
                    </div>
                    <div style="background:var(--bg-card-sub); padding:8px 10px; border-radius:8px; border:1px solid var(--border-color);">
                        <div style="color:var(--text-dim); font-size:9px; font-weight:800;">CURRENT VALUE</div>
                        <div id="dispPortCurrent" style="font-family:'JetBrains Mono',monospace; font-weight:800; font-size:13px; color:var(--neon-blue);">₹0</div>
                    </div>
                    <div style="background:var(--bg-card-sub); padding:8px 10px; border-radius:8px; border:1px solid var(--border-color);">
                        <div style="color:var(--text-dim); font-size:9px; font-weight:800;">BOT INVESTED</div>
                        <div id="dispPortBotInvested" style="font-family:'JetBrains Mono',monospace; font-weight:800; font-size:13px; color:var(--neon-green);">₹0</div>
                    </div>
                </div>
                <div id="portfolioListElem" style="max-height:210px; overflow-y:auto; display:flex; flex-direction:column; gap:6px; font-size:12px;">
                    <div style="color:var(--text-dim); text-align:center; padding:12px 0;">Loading Groww holdings &amp; positions...</div>
                </div>
                <div style="font-size:10px; color:var(--text-dim); margin-top:8px; border-top:1px solid var(--border-color); padding-top:6px;">
                    ℹ️ Groww Trading API shows Stocks &amp; ETFs holdings/positions (Mutual Funds are not exposed by Groww's trading SDK).
                </div>
            </div>

            <!-- Trade History -->
            <div class="history-card">
                <div class="history-header">
                    <span class="history-title">
                        <span>📘</span> Complete Trade History
                    </span>
                    <div style="display:flex; gap:8px; align-items:center;">
                        <a href="/api/export-csv" class="btn-export">📥 Export CSV</a>
                        <span class="badge-pill" id="dispTradesCountBadge" style="background:rgba(56,189,248,0.15); color:var(--neon-blue); border-color:rgba(56,189,248,0.3);">0 Trades</span>
                    </div>
                </div>
                <div id="dispTradeSummaryBar" style="display:none; background:rgba(16,185,129,0.08); border:1px solid rgba(16,185,129,0.2); border-radius:8px; padding:8px 12px; margin-bottom:10px; justify-content:space-between; align-items:center; font-size:12px;">
                    <span style="color:var(--text-dim); font-weight:700;">Total Booked P&amp;L:</span>
                    <span id="dispTradeTotalPnl" style="font-weight:900; color:var(--neon-green); font-size:14px;">₹0</span>
                </div>

                <div class="trades-list" id="tradesListElem">
                    <div style="text-align:center; color:var(--text-dim); padding:40px 0; font-size:13px;">
                        No trades executed yet.<br>
                        New live orders will automatically appear here.
                    </div>
                </div>
            </div>
        </div>

    </div>

    <!-- Interactive Candlestick Chart Modal -->
    <div class="chart-modal-overlay" id="chartModalOverlay" onclick="closeChartModal(event)">
        <div class="chart-modal-card" id="chartModalCard" onclick="event.stopPropagation()">
            <!-- Modal Header -->
            <div class="chart-modal-header">
                <div style="display:flex; align-items:center; gap:12px;">
                    <div style="font-size:18px; font-weight:800; color:#fff;" id="chartModalSymbolTitle">BANK NIFTY</div>
                    <span class="groww-badge" style="background:rgba(56,189,248,0.2); color:var(--neon-blue); border:1px solid rgba(56,189,248,0.4);" id="chartModalExchange">NSE SPOT</span>
                    <span class="live-dot" style="width:8px; height:8px; background:var(--neon-green); box-shadow:0 0 10px var(--neon-green);"></span>
                    <span style="font-size:16px; font-weight:800; color:var(--neon-green);" id="chartModalLivePrice">₹--</span>
                </div>
                
                <div style="display:flex; align-items:center; gap:8px;">
                    <div class="tf-btn-group">
                        <button class="btn-tf active" onclick="setChartTimeframe('1D', this)">1D</button>
                        <button class="btn-tf" onclick="setChartTimeframe('5D', this)">5D</button>
                        <button class="btn-tf" onclick="setChartTimeframe('1M', this)">1M</button>
                        <button class="btn-tf" onclick="setChartTimeframe('1Y', this)">1Y</button>
                    </div>

                    <button class="btn-view-toggle" id="btnToggleTvView" onclick="toggleTradingViewMode()">
                        📊 TradingView Live
                    </button>

                    <button class="btn-modal-close" onclick="closeChartModal(event)">&times;</button>
                </div>
            </div>

            <!-- Candlestick Sub-Bar (OHLC & Live Hover Details) -->
            <div class="chart-ohlc-bar" id="chartOhlcBar">
                <span id="chartHoverTime">🕒 <b>Time:</b> Live Bar</span>
                <span id="chartHoverOpen">🟢 <b>Open:</b> ₹--</span>
                <span id="chartHoverHigh">🔺 <b>High:</b> ₹--</span>
                <span id="chartHoverLow">🔻 <b>Low:</b> ₹--</span>
                <span id="chartHoverClose">🏁 <b>Close:</b> ₹--</span>
                <span id="chartHoverPriceNote" style="color:var(--neon-blue); font-weight:800;">📍 Hover cursor on any candle</span>
            </div>

            <!-- Canvas View Area -->
            <div class="chart-canvas-wrapper" id="chartCanvasWrapper">
                <canvas id="candlestickCanvas" width="940" height="420"></canvas>
                <div class="chart-tooltip" id="chartTooltip"></div>
            </div>

            <!-- TradingView Live Embedded Widget (Alternative Mode) -->
            <div id="chartTradingViewWrapper" style="display:none; width:100%; height:440px; border-radius:10px; overflow:hidden;"></div>
        </div>
    </div>

    <!-- Algo Decision Grid Matrix Popup Modal -->
    <div class="chart-modal-overlay" id="algoModalOverlay" onclick="closeAlgoModal(event)">
        <div class="chart-modal-card" style="max-width:760px; border-left:5px solid var(--side-line-dark);" onclick="event.stopPropagation()">
            <div class="chart-modal-header">
                <div style="display:flex; align-items:center; gap:10px;">
                    <span style="font-size:20px;">🧠</span>
                    <div>
                        <div style="font-size:16px; font-weight:800; color:#fff;">ALGO DECISION — 5-Step Grid Matrix</div>
                        <div style="font-size:11px; color:var(--text-dim);">Live CNC Delivery Dip-Accumulation Engine (BANKBEES)</div>
                    </div>
                </div>
                <button class="btn-modal-close" onclick="closeAlgoModal(event)">&times;</button>
            </div>
            <div style="padding:18px 22px; display:flex; flex-direction:column; gap:14px;">
                <div style="display:grid; grid-template-columns:repeat(4, 1fr); gap:10px;">
                    <div style="background:rgba(56,189,248,0.08); border:1px solid rgba(56,189,248,0.25); border-radius:10px; padding:10px 12px;">
                        <div style="font-size:10px; color:var(--text-dim); font-weight:700;">CURRENT LTP</div>
                        <div id="algoPopLtp" style="font-family:'JetBrains Mono',monospace; font-size:18px; font-weight:800; color:#fff;">₹--</div>
                    </div>
                    <div style="background:rgba(245,158,11,0.08); border:1px solid rgba(245,158,11,0.25); border-radius:10px; padding:10px 12px;">
                        <div style="font-size:10px; color:var(--text-dim); font-weight:700;">REFERENCE HIGH (OH)</div>
                        <div id="algoPopRefHigh" style="font-family:'JetBrains Mono',monospace; font-size:18px; font-weight:800; color:var(--neon-amber);">₹--</div>
                    </div>
                    <div style="background:rgba(16,185,129,0.08); border:1px solid rgba(16,185,129,0.25); border-radius:10px; padding:10px 12px;">
                        <div style="font-size:10px; color:var(--text-dim); font-weight:700;">NEXT BUY TRIGGER</div>
                        <div id="algoPopNextBuy" style="font-family:'JetBrains Mono',monospace; font-size:18px; font-weight:800; color:var(--neon-green);">₹--</div>
                    </div>
                    <div style="background:rgba(168,85,247,0.08); border:1px solid rgba(168,85,247,0.25); border-radius:10px; padding:10px 12px;">
                        <div style="font-size:10px; color:var(--text-dim); font-weight:700;">DROP REQUIRED</div>
                        <div id="algoPopDropReq" style="font-family:'JetBrains Mono',monospace; font-size:18px; font-weight:800; color:var(--neon-purple);">--%</div>
                    </div>
                </div>
                <div style="background:rgba(15,23,42,0.7); border:1px solid var(--border-color); border-radius:10px; overflow:hidden;">
                    <table style="width:100%; border-collapse:collapse; font-size:12px;">
                        <thead>
                            <tr style="background:rgba(255,255,255,0.04); color:var(--text-dim); text-align:left; font-size:10px; text-transform:uppercase;">
                                <th style="padding:10px 12px;">Slot</th>
                                <th style="padding:10px 12px;">Status</th>
                                <th style="padding:10px 12px;">Dip Rule</th>
                                <th style="padding:10px 12px;">Buy Trigger</th>
                                <th style="padding:10px 12px;">Target Sell</th>
                                <th style="padding:10px 12px;">Lot Qty / Fund</th>
                            </tr>
                        </thead>
                        <tbody id="algoPopTableBody"></tbody>
                    </table>
                </div>
                <div style="font-size:11px; color:var(--text-dim); display:flex; justify-content:space-between; align-items:center;">
                    <span>🛡️ Zero Stop-Loss CNC Delivery Grid &bull; Automatic Target Exit</span>
                    <span id="algoPopModeTag" style="color:var(--neon-blue); font-weight:800;">MODE: LIVE</span>
                </div>
            </div>
        </div>
    </div>

    <!-- Side Settings Drawer -->
    <div class="drawer-overlay" id="drawerOverlay" onclick="closeDrawer()"></div>
    <div class="drawer" id="settingsDrawer">
        <div class="drawer-header">
            <h3>⚙️ API & Lot Sizing Settings</h3>
            <button onclick="closeDrawer()" style="background:none; border:none; color:var(--text-dim); font-size:24px; cursor:pointer;">&times;</button>
        </div>
        <div class="drawer-body">
            <div id="toastMessage" class="toast-box"></div>

            <div class="form-group">
                <label class="form-label">Trading Execution Mode</label>
                <select id="cfgMode" class="form-select">
                    <option value="LIVE">LIVE (Groww API Real Orders)</option>
                    <option value="PAPER">PAPER (Simulation / Zero Risk)</option>
                </select>
            </div>

            <!-- LOT SIZING CONFIGURATION -->
            <div style="background:var(--bg-card-sub); padding:14px; border-radius:10px; border:1px solid var(--border-color);">
                <div style="font-size:12px; font-weight:800; color:var(--neon-blue); margin-bottom:10px; text-transform:uppercase;">
                    📦 Lot Sizing / Order Quantity
                </div>
                
                <div style="display:grid; grid-template-columns:1fr 1fr; gap:10px;">
                    <div class="form-group">
                        <label class="form-label">Lots Per Buy (Qty)</label>
                        <input type="number" min="1" id="cfgLots" class="form-input" value="1" oninput="calculateDynamicLotPrice()" />
                    </div>
                    <div class="form-group">
                        <label class="form-label">Shares Per Lot</label>
                        <input type="number" min="1" id="cfgLotSize" class="form-input" value="25" oninput="calculateDynamicLotPrice()" />
                    </div>
                </div>

                <div class="lot-calculator-box">
                    <div class="calc-title">Total Lot Price (Amount Per Buy):</div>
                    <div class="calc-price" id="dispCalcLotPrice">₹0.00</div>
                    <div class="calc-breakdown" id="dispCalcFormula">1 Lot × 25 Qty × ₹649.60</div>
                </div>
            </div>

            <!-- GROWW API LOGIN (2 KEYS) -->
            <div class="token-box">
                <div style="font-size:12px; font-weight:800; color:var(--neon-green); text-transform:uppercase; display:flex; justify-content:space-between; align-items:center;">
                    <span>🔑 Groww API Login (2 Keys)</span>
                    <span style="font-size:10px; background:#064e3b; color:#34d399; padding:2px 6px; border-radius:4px;">Direct Connect</span>
                </div>
                <div class="form-group">
                    <label class="form-label">Groww API Key</label>
                    <input type="text" id="cfgApiKey" class="form-input" placeholder="Paste your Groww API Key here" />
                </div>
                <div class="form-group">
                    <label class="form-label">Groww Secret Key</label>
                    <input type="password" id="cfgSecretKey" class="form-input" placeholder="Paste your Groww Secret Key here" />
                </div>
                <button type="button" class="btn-gen-token" onclick="connectGrowwAccount()">
                    ⚡ Connect Groww Account (Verify & Save)
                </button>
            </div>

            <div class="form-group">
                <label class="form-label">Target Trading Symbol (NSE)</label>
                <input type="text" id="cfgSymbol" class="form-input" value="BANKBEES" />
            </div>

            <div class="form-group">
                <label class="form-label">Spot Index Symbol</label>
                <input type="text" id="cfgIndexSymbol" class="form-input" value="BANK NIFTY" />
            </div>

            <div class="form-group">
                <label class="form-label">Reference High (Manual Override ₹)</label>
                <input type="number" step="0.05" id="cfgRefHigh" class="form-input" value="660.00" />
            </div>

            <!-- TELEGRAM NOTIFICATIONS -->
            <div style="background:var(--bg-card-sub); padding:14px; border-radius:10px; border:1px solid var(--border-color);">
                <div style="font-size:12px; font-weight:800; color:var(--neon-blue); margin-bottom:8px; text-transform:uppercase;">
                    📱 Telegram Trade Alerts
                </div>
                <div class="form-group">
                    <label class="form-label">Telegram Bot Token</label>
                    <input type="text" id="cfgTelegramToken" class="form-input" placeholder="From @BotFather" />
                </div>
                <div class="form-group">
                    <label class="form-label">Telegram Chat ID</label>
                    <input type="text" id="cfgTelegramChatId" class="form-input" placeholder="Your Chat or Channel ID" />
                </div>
                <button type="button" class="btn-telegram-test" onclick="testTelegramAlert()">📨 Send Test Telegram Alert</button>
            </div>

            <button type="button" class="btn-save-conn" onclick="saveSettings()">💾 Save & Apply Instantly</button>

            <!-- STRATEGY BLUEPRINT DOWNLOAD -->
            <div style="background:rgba(56, 189, 248, 0.08); border:1px solid rgba(56,189,248,0.3); border-radius:10px; padding:14px; margin-top:8px;">
                <div style="font-size:12px; font-weight:800; color:var(--neon-blue); margin-bottom:6px; text-transform:uppercase;">
                    📘 Algorithm Strategy Blueprint
                </div>
                <p style="font-size:11px; color:var(--text-dim); margin-bottom:10px; line-height:1.5;">
                    Download the complete official strategy document (5-step dip grid, CNC swing rules, lot sizing, risk rules & Groww execution).
                </p>
                <div style="display:grid; grid-template-columns:1fr 1fr; gap:8px;">
                    <a href="/api/download-strategy?format=pdf" download="INTHRIAL_ALGO_STRATEGY_BLUEPRINT.pdf" target="_blank" style="display:flex; align-items:center; justify-content:center; gap:6px; background:linear-gradient(135deg, #0284c7, #0369a1); color:#fff; text-decoration:none; padding:11px 8px; border-radius:8px; font-size:12px; font-weight:800; box-shadow:0 0 15px rgba(2,132,199,0.35); text-align:center;">
                        📥 Download PDF
                    </a>
                    <a href="/api/download-strategy?format=txt" download="INTHRIAL_ALGO_STRATEGY_BLUEPRINT.txt" target="_blank" style="display:flex; align-items:center; justify-content:center; gap:6px; background:rgba(56,189,248,0.15); color:var(--neon-blue); border:1px solid rgba(56,189,248,0.4); text-decoration:none; padding:11px 8px; border-radius:8px; font-size:12px; font-weight:800; text-align:center;">
                        📄 Download TXT
                    </a>
                </div>
                <button type="button" onclick="window.location.href='/api/download-portfolio-pdf'" style="width:100%; margin-top:8px; display:flex; align-items:center; justify-content:center; gap:8px; background:linear-gradient(135deg, #059669, #047857); color:#fff; border:none; padding:11px; border-radius:8px; font-size:12px; font-weight:800; cursor:pointer;">
                    💼 Download Portfolio &amp; Trades (PDF)
                </button>
                <button type="button" onclick="sendPortfolioTelegram()" style="width:100%; margin-top:8px; display:flex; align-items:center; justify-content:center; gap:8px; background:rgba(56,189,248,0.15); color:var(--neon-blue); border:1px solid rgba(56,189,248,0.4); padding:10px; border-radius:8px; font-size:12px; font-weight:800; cursor:pointer;">
                    📨 Send Portfolio Report to Telegram
                </button>
            </div>

            <button type="button" class="btn-reset-data" onclick="resetTradeData()">🗑️ Clear All Past Data & Reset Slots</button>
        </div>
    </div>

    <script>
        let currentLTP = 649.60;

        // --- PIN Security Lock ---
        let isTerminalUnlocked = false;
        function checkPinLock() {
            const overlay = document.getElementById('pinLockOverlay');
            if (!overlay) return;
            if (!isTerminalUnlocked) {
                overlay.style.display = 'flex';
                setTimeout(() => {
                    const inp = document.getElementById('pinLockInput');
                    if (inp) inp.focus();
                }, 100);
            } else {
                overlay.style.display = 'none';
            }
        }

        async function verifyPinLock() {
            const inp = document.getElementById('pinLockInput');
            const err = document.getElementById('pinLockErr');
            const pin = (inp ? inp.value : '').trim();
            if (!pin) {
                err.innerText = 'Please enter your PIN.';
                return;
            }
            try {
                const res = await fetch('/api/verify-pin', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ pin })
                });
                const data = await res.json();
                if (data.success) {
                    isTerminalUnlocked = true;
                    document.getElementById('pinLockOverlay').style.display = 'none';
                    err.innerText = '';
                    if (inp) inp.value = '';
                } else {
                    err.innerText = data.message || 'Incorrect PIN';
                    if (inp) { inp.value = ''; inp.focus(); }
                }
            } catch (e) {
                err.innerText = 'Connection error. Try again.';
            }
        }

        function lockTerminal() {
            isTerminalUnlocked = false;
            checkPinLock();
        }

        async function resetPinToDefault() {
            if (!confirm('Reset Security PIN back to 9220?')) return;
            try {
                const res = await fetch('/api/reset-pin', { method: 'POST' });
                const data = await res.json();
                alert(data.message || 'PIN reset to 9220!');
            } catch (e) {
                alert('Error resetting PIN.');
            }
        }

        async function changeSecurityPin() {
            const oldPin = prompt('Enter Old PIN:');
            if (oldPin === null) return;
            const newPin = prompt('Enter New PIN (4 to 8 digits):');
            if (newPin === null) return;
            try {
                const res = await fetch('/api/set-pin', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ old_pin: oldPin, new_pin: newPin })
                });
                const data = await res.json();
                alert(data.message || (data.success ? 'PIN updated!' : 'Failed'));
            } catch (e) {
                alert('Error updating PIN.');
            }
        }

        window.addEventListener('DOMContentLoaded', checkPinLock);

        function toggleTheme() {
            const body = document.body;
            const btn = document.getElementById('themeToggleBtn');
            if (body.classList.contains('light-mode')) {
                body.classList.remove('light-mode');
                btn.innerText = '🌙 Dark Mode';
                localStorage.setItem('theme', 'dark');
            } else {
                body.classList.add('light-mode');
                btn.innerText = '☀️ Light Mode';
                localStorage.setItem('theme', 'light');
            }
        }

        if (localStorage.getItem('theme') === 'light') {
            document.body.classList.add('light-mode');
            setTimeout(() => {
                const btn = document.getElementById('themeToggleBtn');
                if (btn) btn.innerText = '☀️ Light Mode';
            }, 100);
        }

        function openDrawer() {
            document.getElementById('settingsDrawer').classList.add('open');
            document.getElementById('drawerOverlay').classList.add('open');
            loadSettingsIntoForm();
        }

        function closeDrawer() {
            document.getElementById('settingsDrawer').classList.remove('open');
            document.getElementById('drawerOverlay').classList.remove('open');
        }

        function calculateDynamicLotPrice() {
            const lots = parseInt(document.getElementById('cfgLots').value) || 1;
            const lotSize = parseInt(document.getElementById('cfgLotSize').value) || 25;
            const totalQty = lots * lotSize;
            const totalPrice = totalQty * currentLTP;

            document.getElementById('dispCalcLotPrice').innerText = '₹' + totalPrice.toLocaleString('en-IN', {minimumFractionDigits: 2, maximumFractionDigits: 2});
            document.getElementById('dispCalcFormula').innerText = `${lots} Lot(s) × ${lotSize} Shares = ${totalQty} Qty × ₹${currentLTP.toFixed(2)}`;
        }

        async function loadSettingsIntoForm() {
            try {
                const res = await fetch('/api/settings');
                const data = await res.json();
                document.getElementById('cfgMode').value = data.trading_mode || 'LIVE';
                document.getElementById('cfgApiKey').value = data.groww_api_key || '';
                document.getElementById('cfgSecretKey').value = data.groww_secret_key || '';
                document.getElementById('cfgSymbol').value = data.trading_symbol || 'BANKBEES';
                document.getElementById('cfgIndexSymbol').value = data.index_symbol || 'BANK NIFTY';
                document.getElementById('cfgLots').value = data.lots_per_slot || 1;
                document.getElementById('cfgLotSize').value = data.lot_size || 25;
                document.getElementById('cfgRefHigh').value = data.reference_high || 660.00;
                document.getElementById('cfgTelegramToken').value = data.telegram_bot_token || '';
                document.getElementById('cfgTelegramChatId').value = data.telegram_chat_id || '';
                calculateDynamicLotPrice();
            } catch(e) {
                console.error(e);
            }
        }

        async function connectGrowwAccount() {
            const apiKey = document.getElementById('cfgApiKey').value.trim();
            const secretKey = document.getElementById('cfgSecretKey').value.trim();
            const toast = document.getElementById('toastMessage');

            if (!apiKey) {
                alert("Please enter your Groww API Key.");
                return;
            }
            if (!secretKey) {
                alert("Please enter your Groww Secret Key.");
                return;
            }

            toast.style.display = 'block';
            toast.className = 'toast-box';
            toast.style.background = 'rgba(16, 185, 129, 0.15)';
            toast.style.color = 'var(--neon-green)';
            toast.innerText = 'Connecting to Groww with API Key & Secret Key...';

            try {
                const res = await fetch('/api/connect-groww', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({ api_key: apiKey, secret_key: secretKey })
                });
                const data = await res.json();
                if (data.success) {
                    toast.className = 'toast-box toast-success';
                    toast.innerText = data.message;
                    refreshUI();
                } else {
                    toast.className = 'toast-box toast-error';
                    toast.innerText = '❌ ' + data.message;
                }
            } catch(e) {
                toast.className = 'toast-box toast-error';
                toast.innerText = '❌ Error connecting Groww: ' + e;
            }
        }

        async function testTelegramAlert() {
            const token = document.getElementById('cfgTelegramToken').value.trim();
            const chat_id = document.getElementById('cfgTelegramChatId').value.trim();
            const toast = document.getElementById('toastMessage');

            if (!token || !chat_id) {
                alert("Please enter both Telegram Bot Token and Chat ID first.");
                return;
            }

            toast.style.display = 'block';
            toast.className = 'toast-box';
            toast.style.background = 'rgba(56, 189, 248, 0.15)';
            toast.style.color = 'var(--neon-blue)';
            toast.innerText = 'Sending test alert to Telegram...';

            try {
                const res = await fetch('/api/test-telegram', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({ token, chat_id })
                });
                const data = await res.json();
                if (data.success) {
                    toast.className = 'toast-box toast-success';
                    toast.innerText = '✅ ' + data.message;
                } else {
                    toast.className = 'toast-box toast-error';
                    toast.innerText = '❌ ' + data.message;
                }
            } catch(e) {
                toast.className = 'toast-box toast-error';
                toast.innerText = '❌ Error testing Telegram: ' + e;
            }
        }

        async function saveSettings() {
            const lots = parseInt(document.getElementById('cfgLots').value) || 1;
            const lotSize = parseInt(document.getElementById('cfgLotSize').value) || 25;
            const totalQty = lots * lotSize;
            const capitalEstimate = totalQty * currentLTP;

            const payload = {
                trading_mode: document.getElementById('cfgMode').value,
                groww_api_key: document.getElementById('cfgApiKey').value.trim(),
                groww_secret_key: document.getElementById('cfgSecretKey').value.trim(),
                trading_symbol: document.getElementById('cfgSymbol').value,
                index_symbol: document.getElementById('cfgIndexSymbol').value,
                lots_per_slot: lots,
                lot_size: lotSize,
                capital_per_slot: capitalEstimate,
                reference_high: parseFloat(document.getElementById('cfgRefHigh').value) || null,
                telegram_bot_token: document.getElementById('cfgTelegramToken').value.trim(),
                telegram_chat_id: document.getElementById('cfgTelegramChatId').value.trim()
            };

            const toast = document.getElementById('toastMessage');
            try {
                const res = await fetch('/api/settings', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify(payload)
                });
                const data = await res.json();
                toast.style.display = 'block';
                toast.className = 'toast-box toast-success';
                toast.innerText = '✅ ' + data.message + ` (${lots} Lots = ${totalQty} Qty | ₹${totalPriceDisplay(capitalEstimate)})`;
                setTimeout(() => { toast.style.display = 'none'; }, 4000);
                refreshUI();
            } catch(err) {
                toast.style.display = 'block';
                toast.className = 'toast-box toast-error';
                toast.innerText = '❌ Failed to save: ' + err;
            }
        }

        function totalPriceDisplay(val) {
            return Number(val).toLocaleString('en-IN', {maximumFractionDigits: 2});
        }

        async function resetTradeData() {
            if (!confirm("Are you sure you want to clear all trade history and reset all 5 slots?")) return;
            try {
                const res = await fetch('/api/reset-data', {method: 'POST'});
                const data = await res.json();
                alert(data.message);
                refreshUI();
            } catch(e) {
                alert("Error resetting data: " + e);
            }
        }

        // Live Clock
        setInterval(() => {
            const now = new Date();
            const dateStr = now.toLocaleDateString('en-GB', { day: '2-digit', month: 'short' });
            const timeStr = now.toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: true }).toLowerCase();
            document.getElementById('navLiveTime').innerText = `${dateStr} ${timeStr}`;
        }, 1000);

        let lastStatusData = null;

        function showToast(msg, type) {
            const toast = document.getElementById('toastMessage');
            if (!toast) return;
            toast.className = 'toast-box ' + (type === 'error' ? 'toast-error' : 'toast-success');
            toast.innerText = msg;
            toast.style.display = 'block';
            setTimeout(() => { toast.style.display = 'none'; }, 4000);
        }

        function downloadStrategyFile(fmt) {
            const f = (fmt || 'pdf').toLowerCase();
            window.location.href = `/api/download-strategy?format=${f}`;
        }

        async function sendPortfolioTelegram() {
            try {
                const res = await fetch('/api/send-portfolio-telegram', { method: 'POST' });
                const data = await res.json();
                showToast(data.message || 'Done', data.success ? 'success' : 'error');
            } catch (e) {
                showToast('Telegram send failed: ' + e.message, 'error');
            }
        }

        function renderLiveSparkline(series, isUp, isTradingAsset, areaEl, segGroupEl, dotEl, gradId) {
            const upColor = '#10b981';
            const downColor = '#f43f5e';
            const dayColor = isUp ? upColor : downColor;

            let pts = Array.isArray(series) && series.length > 0 ? series.slice(-90) : [100, 100];
            if (pts.length === 1) pts = [pts[0], pts[0]];

            const W = 220, H = 56, padY = 6;
            const minV = Math.min(...pts);
            const maxV = Math.max(...pts);
            const range = maxV - minV;

            const coords = pts.map((v, i) => {
                const x = (i / (pts.length - 1)) * (W - 8) + 2;
                const y = range === 0 ? H / 2 : padY + (1 - (v - minV) / range) * (H - padY * 2);
                return [Number(x.toFixed(1)), Number(y.toFixed(1)), v];
            });

            let linePath = `M${coords[0][0]},${coords[0][1]}`;
            for (let i = 1; i < coords.length; i++) {
                linePath += ` L${coords[i][0]},${coords[i][1]}`;
            }
            const lastPt = coords[coords.length - 1];
            if (areaEl) areaEl.setAttribute('d', '');

            // Crisp Zerodha/Groww-style intraday line + subtle dashed reference line
            const sw = isTradingAsset ? '1.9' : '1.6';
            const refY = coords[0][1];
            const refLine = `<line x1="0" y1="${refY}" x2="${W}" y2="${refY}" stroke="rgba(148,163,184,0.28)" stroke-width="1" stroke-dasharray="3,3" />`;
            const lineSvg = `${refLine}<path d="${linePath}" stroke="${dayColor}" stroke-width="${sw}" stroke-linecap="round" stroke-linejoin="round" fill="none" />`;
            if (segGroupEl) segGroupEl.innerHTML = lineSvg;

            dotEl.setAttribute('cx', lastPt[0]);
            dotEl.setAttribute('cy', lastPt[1]);
            dotEl.setAttribute('fill', dayColor);

            // Hover tooltip on sparkline SVG to show exact price at cursor
            const svgEl = dotEl.closest('svg');
            if (svgEl) {
                svgEl._sparkCoords = coords;
                if (!svgEl._hoverBound) {
                    svgEl._hoverBound = true;
                    svgEl.addEventListener('mousemove', (ev) => {
                        const cList = svgEl._sparkCoords;
                        if (!cList || !cList.length) return;
                        const rect = svgEl.getBoundingClientRect();
                        const relX = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
                        const idx = Math.round(relX * (cList.length - 1));
                        const pt = cList[idx];
                        if (!pt) return;
                        let tip = document.getElementById('sparkHoverTip');
                        if (!tip) {
                            tip = document.createElement('div');
                            tip.id = 'sparkHoverTip';
                            tip.style.cssText = 'position:fixed;z-index:999;pointer-events:none;background:rgba(15,23,42,0.95);color:#fff;border:1px solid #38bdf8;padding:4px 8px;border-radius:6px;font-size:11px;font-family:"JetBrains Mono",monospace;font-weight:700;';
                            document.body.appendChild(tip);
                        }
                        const tNow = new Date(Date.now() - (cList.length - 1 - idx) * 60000);
                        const tStr = tNow.toLocaleTimeString('en-IN', {hour:'2-digit', minute:'2-digit', hour12:true});
                        tip.innerText = `🕒 ${tStr} | Price: ${Number(pt[2]).toLocaleString('en-IN', {minimumFractionDigits:2})}`;
                        tip.style.left = (ev.clientX + 10) + 'px';
                        tip.style.top = (ev.clientY - 28) + 'px';
                        tip.style.display = 'block';
                    });
                    svgEl.addEventListener('mouseleave', () => {
                        const tip = document.getElementById('sparkHoverTip');
                        if (tip) tip.style.display = 'none';
                    });
                }
            }

            const grad = document.getElementById(gradId);
            if (grad) {
                const stops = grad.querySelectorAll('stop');
                if (stops.length >= 2) {
                    stops[0].setAttribute('stop-color', dayColor);
                    stops[1].setAttribute('stop-color', dayColor);
                }
            }
        }

        async function refreshUI() {
            try {
                const res = await fetch('/api/status');
                const data = await res.json();
                lastStatusData = data;

                currentLTP = data.ltp || 649.60;
                currentIndexLTP = data.index_ltp || 62585.35;

                // Helper to update Trend Badge & % Change
                function applyTrendUI(isUp, pct, badgeEl, changeEl, labelSuffix) {
                    const color = isUp ? 'var(--neon-green)' : 'var(--neon-red)';
                    const bg = isUp ? 'rgba(16,185,129,0.15)' : 'rgba(244,63,94,0.15)';
                    const arrow = isUp ? '▲' : '▼';
                    const sign = pct >= 0 ? '+' : '';
                    badgeEl.innerText = isUp ? '▲ UPTREND' : '▼ DOWNTREND';
                    badgeEl.style.color = color;
                    badgeEl.style.background = bg;
                    changeEl.innerText = `${arrow} ${sign}${pct.toFixed(2)}% ${labelSuffix}`;
                    changeEl.style.color = color;
                }

                // 1. Index Card Update (BANK NIFTY)
                document.getElementById('lblIndexSymbol').innerText = data.index_symbol;
                document.getElementById('dispIndexLTP').innerText = (currentIndexLTP).toLocaleString('en-IN', {minimumFractionDigits: 2});
                const idxPct = data.index_pct_change || 0;
                const idxUp = (data.index_trend || 'UP') === 'UP';
                applyTrendUI(
                    idxUp, idxPct,
                    document.getElementById('dispIndexTrendBadge'),
                    document.getElementById('dispIndexChange'),
                    'Today'
                );
                renderLiveSparkline(
                    data.index_spark, idxUp, false,
                    document.getElementById('indexSparkArea'),
                    document.getElementById('indexSparkSegments'),
                    document.getElementById('indexSparkDot'),
                    'indexGrad'
                );
                const idxH = (data.index_high || currentIndexLTP).toLocaleString('en-IN', {maximumFractionDigits: 1});
                const idxL = (data.index_low || currentIndexLTP).toLocaleString('en-IN', {maximumFractionDigits: 1});
                document.getElementById('dispIndexHL').innerText = `H: ${idxH} L: ${idxL}`;

                // 2. Target ETF Card Update (BANKBEES - Active Trading Asset)
                document.getElementById('lblTargetSymbol').innerText = data.symbol;
                document.getElementById('dispTargetLTP').innerText = '₹' + currentLTP.toFixed(2);
                const tgtPct = data.pct_change || 0;
                const tgtUp = (data.trend || 'UP') === 'UP';
                applyTrendUI(
                    tgtUp, tgtPct,
                    document.getElementById('dispTargetTrendBadge'),
                    document.getElementById('dispTargetChange'),
                    'Today'
                );
                renderLiveSparkline(
                    data.target_spark, tgtUp, true,
                    document.getElementById('targetSparkArea'),
                    document.getElementById('targetSparkSegments'),
                    document.getElementById('targetSparkDot'),
                    'targetGrad'
                );
                const tgtH = (data.day_high || currentLTP).toFixed(2);
                document.getElementById('dispTargetHL').innerText = `H: ₹${tgtH} | OH: ₹${data.reference_high.toFixed(2)}`;
                document.getElementById('navIpDisplay').innerText = 'IP: ' + data.server_ip;

                // Update Live Modal Price & Last Candle if Chart Modal is open
                if (document.getElementById('chartModalOverlay').classList.contains('open')) {
                    const modalP = chartSymbol === 'BANK NIFTY' ? currentIndexLTP : currentLTP;
                    const mPrefix = chartSymbol === 'BANK NIFTY' ? '' : '₹';
                    document.getElementById('chartModalLivePrice').innerText = mPrefix + Number(modalP).toLocaleString('en-IN', {minimumFractionDigits: 2});
                    if (!isTvMode && candleDataset.length > 0) {
                        const lastC = candleDataset[candleDataset.length - 1];
                        lastC.close = Number(modalP);
                        if (modalP > lastC.high) lastC.high = Number(modalP);
                        if (modalP < lastC.low) lastC.low = Number(modalP);
                        drawCandles();
                    }
                }

                // Update Algo Modal if open
                if (document.getElementById('algoModalOverlay').classList.contains('open')) {
                    renderAlgoModal();
                }

                if (data.mode === 'LIVE') {
                    if (data.is_groww_connected) {
                        document.getElementById('navSyncLabel').innerText = 'Groww LTP Sync';
                        document.getElementById('liveDot').style.background = 'var(--neon-green)';
                    } else {
                        document.getElementById('navSyncLabel').innerText = 'Live Feed (NSE)';
                        document.getElementById('liveDot').style.background = 'var(--neon-blue)';
                    }
                } else {
                    document.getElementById('navSyncLabel').innerText = 'Simulation Mode';
                    document.getElementById('liveDot').style.background = 'var(--neon-blue)';
                }

                // Algo Decision
                document.getElementById('dispNextAction').innerText = `Accumulate S${data.next_slot} @ ₹${data.accumulate_price.toFixed(2)}`;
                document.getElementById('dispDropRequired').innerText = `${data.drop_required_pct}% Drop required`;
                document.getElementById('dispBadgeQty').innerText = `📦 ${data.total_lot_qty} QTY`;
                document.getElementById('dispBadgeFund').innerText = `₹${data.total_lot_price.toLocaleString('en-IN')} FUND`;

                if (data.grid_calc) {
                    const t = data.grid_calc.triggers;
                    const tg = data.grid_calc.targets;
                    document.getElementById('dispMatrixSummary').innerHTML = `
                        <div style="white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">OH: ₹${data.reference_high.toFixed(2)} &bull; S1: ₹${t[1].toFixed(2)} &bull; S2: ₹${t[2].toFixed(2)} &bull; S3: ₹${t[3].toFixed(2)}</div>
                        <div style="white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">TARGETS ➔ S1: ₹${tg[1].toFixed(2)} &bull; S2: ₹${tg[2].toFixed(2)} &bull; S3: ₹${tg[3].toFixed(2)}</div>
                    `;
                }

                // Net Profit Card
                if (data.total_trades > 0) {
                    document.getElementById('dispTotalBooked').innerText = '₹' + Math.round(data.booked_pnl).toLocaleString('en-IN');
                    document.getElementById('dispRoiBadge').innerText = `CAPITAL ROI ${data.roi_pct >= 0 ? '+' : ''}${data.roi_pct.toFixed(2)}%`;
                } else {
                    document.getElementById('dispTotalBooked').innerText = '₹0';
                    document.getElementById('dispRoiBadge').innerText = 'CAPITAL ROI +0.00%';
                }
                document.getElementById('dispLiveTradesDone').innerText = data.bot_age_label || '0 Days (Since 16 Nov 2026)';
                document.getElementById('dispWinRate').innerText = '100% Tax Deducted & Verified';
                document.getElementById('dispAvgMonthly').innerText = 'AVG MONTHLY +0.99%';

                // Real Groww Cash / Liquid Parking Valuation
                const cashBal = data.groww_cash_balance || 0;
                document.getElementById('dispGrowwCash').innerText = '₹' + cashBal.toLocaleString('en-IN', {minimumFractionDigits: 2, maximumFractionDigits: 2});
                document.getElementById('dispAllocUnits').innerText = data.liquid_units || Math.round(cashBal / 1000) || 0;

                if (data.is_groww_connected) {
                    document.getElementById('dispGrowwConnTag').innerText = 'GROWW LTP SYNC';
                    document.getElementById('dispGrowwConnTag').style.background = 'rgba(16, 185, 129, 0.2)';
                    document.getElementById('dispGrowwConnTag').style.color = 'var(--neon-green)';
                } else {
                    document.getElementById('dispGrowwConnTag').innerText = 'LIVE NSE FEED';
                    document.getElementById('dispGrowwConnTag').style.background = 'rgba(56, 189, 248, 0.2)';
                    document.getElementById('dispGrowwConnTag').style.color = 'var(--neon-blue)';
                }

                // Render 5 Grid Portions (Matching uploaded photos)
                const portionsContainer = document.getElementById('slotsPortionsContainer');
                portionsContainer.innerHTML = '';

                data.slots.forEach(slot => {
                    const id = slot.slot_id;
                    const isActive = slot.status === 'ACTIVE';
                    const triggerPrice = data.grid_calc ? data.grid_calc.triggers[id] : 0;
                    const targetPrice = data.grid_calc ? data.grid_calc.targets[id] : 0;

                    let portionHtml = '';
                    if (isActive) {
                        const buyP = slot.buy_price || 0;
                        const unPnl = slot.unrealized_pnl || ((currentLTP - buyP) * (slot.quantity || 0));
                        const unRoi = slot.unrealized_roi || (((currentLTP - buyP) / buyP) * 100);
                        const isGain = unPnl >= 0;
                        const pnlColor = isGain ? 'var(--neon-green)' : 'var(--neon-red)';
                        const pnlGlow = isGain ? 'rgba(16, 185, 129, 0.45)' : 'rgba(244, 63, 94, 0.45)';
                        const tp = slot.target_price || targetPrice;
                        const diff = slot.target_diff || Math.max(0, tp - currentLTP);
                        const pctLeft = slot.target_pct_left || (((tp - currentLTP) / currentLTP) * 100);
                        const capDep = slot.capital_deployed || (buyP * (slot.quantity || 0));
                        const estNet = slot.est_return_post_tax || Math.round((tp - buyP) * (slot.quantity || 0) * 0.85);
                        const daysHeld = slot.holding_days || 1;

                        portionHtml = `
                            <div class="slot-portion active">
                                <div class="slot-header">
                                    <span class="slot-title">GRID PORTION ${id}</span>
                                    <span class="slot-status-pill active">🟢 LIVE - Holding for ${daysHeld} Days</span>
                                </div>

                                <div style="background:rgba(255,255,255,0.03); border:1px solid rgba(255,255,255,0.07); border-radius:10px; padding:12px 16px; margin:12px 0; display:flex; justify-content:space-between; align-items:center;">
                                    <div>
                                        <div style="font-size:10px; font-weight:800; color:var(--text-dim); text-transform:uppercase;">UNREALIZED P&L</div>
                                        <div style="font-size:24px; font-weight:900; color:${pnlColor}; text-shadow:0 0 15px ${pnlGlow};">
                                            ${isGain ? '+' : ''}₹${Math.round(unPnl).toLocaleString('en-IN')}
                                        </div>
                                    </div>
                                    <div style="text-align:right;">
                                        <div style="font-size:16px; font-weight:800; color:${pnlColor};">${unRoi >= 0 ? '+' : ''}${unRoi.toFixed(2)}%</div>
                                        <div style="font-size:10px; color:var(--text-dim); font-weight:700;">Current ROI</div>
                                    </div>
                                </div>

                                <div style="margin-bottom:12px;">
                                    <div style="display:flex; justify-content:space-between; font-size:11px; font-weight:700; color:var(--text-dim); margin-bottom:4px;">
                                        <span>TARGET PROGRESS</span>
                                        <span style="color:var(--text-main);">SELL AT: ${tp.toFixed(2)} <span style="color:var(--neon-amber);">(${diff.toFixed(2)} / ${pctLeft.toFixed(2)}% left)</span></span>
                                    </div>
                                    <div style="width:100%; height:4px; background:rgba(255,255,255,0.08); border-radius:4px; overflow:hidden;">
                                        <div style="width:${Math.min(100, Math.max(5, 100 - pctLeft))}%; height:100%; background:linear-gradient(90deg, var(--neon-blue), var(--neon-green)); border-radius:4px; box-shadow:0 0 8px var(--neon-blue);"></div>
                                    </div>
                                </div>

                                <div style="display:grid; grid-template-columns:1fr 1fr 1.3fr; gap:10px; padding-top:10px; border-top:1px solid rgba(255,255,255,0.06); font-size:11px;">
                                    <div>
                                        <div style="color:var(--text-dim); font-size:10px; font-weight:700;">CAPITAL DEPLOYED</div>
                                        <div style="font-weight:800; color:var(--text-main); font-size:13px; margin-top:2px;">₹${Math.round(capDep).toLocaleString('en-IN')}</div>
                                    </div>
                                    <div>
                                        <div style="color:var(--text-dim); font-size:10px; font-weight:700;">UNITS / AVG BUY</div>
                                        <div style="font-weight:800; color:var(--text-main); font-size:13px; margin-top:2px;">${slot.quantity} @ ${buyP.toFixed(2)}</div>
                                    </div>
                                    <div style="text-align:right;">
                                        <div style="color:var(--text-dim); font-size:10px; font-weight:700;">ESTIMATED NET RETURN (POST-TAX)</div>
                                        <div style="font-weight:800; color:var(--neon-blue); font-size:13px; margin-top:2px; text-shadow:0 0 10px rgba(56,189,248,0.5);">+₹${Math.round(estNet).toLocaleString('en-IN')}</div>
                                    </div>
                                </div>
                            </div>
                        `;
                    } else {
                        portionHtml = `
                            <div class="slot-portion">
                                <div class="slot-header">
                                    <span class="slot-title">GRID PORTION ${id}</span>
                                    <span class="slot-status-pill">STANDBY IDLE</span>
                                </div>
                                <div class="slot-content-idle">
                                    <div class="idle-dollar-icon">$</div>
                                    <div class="capital-ready-text">Capital Ready</div>
                                    <div class="waiting-desc">Algorithm waiting to buy ${data.total_lot_qty} shares (${data.lots_per_slot} Lots) upon reaching ₹${triggerPrice.toFixed(2)}</div>
                                </div>
                            </div>
                        `;
                    }
                    portionsContainer.innerHTML += portionHtml;
                });

                const tradesRes = await fetch('/api/trades');
                const trades = await tradesRes.json();
                document.getElementById('dispTradesCountBadge').innerText = `${trades.length} Trades`;
                
                // Update trade summary bar
                const summaryBar = document.getElementById('dispTradeSummaryBar');
                if (trades.length > 0) {
                    const totalPnl = trades.reduce((s, t) => s + (t.pnl_amount || 0), 0);
                    const pnlColor = totalPnl >= 0 ? 'var(--neon-green)' : 'var(--neon-red)';
                    document.getElementById('dispTradeTotalPnl').innerText = `${totalPnl >= 0 ? '+' : ''}₹${Math.round(totalPnl).toLocaleString('en-IN')}`;
                    document.getElementById('dispTradeTotalPnl').style.color = pnlColor;
                    summaryBar.style.display = 'flex';
                    summaryBar.style.borderColor = totalPnl >= 0 ? 'rgba(16,185,129,0.25)' : 'rgba(244,63,94,0.25)';
                    summaryBar.style.background = totalPnl >= 0 ? 'rgba(16,185,129,0.07)' : 'rgba(244,63,94,0.07)';
                } else {
                    summaryBar.style.display = 'none';
                }
                
                const listElem = document.getElementById('tradesListElem');
                if (trades.length > 0) {
                    listElem.innerHTML = '';
                    trades.forEach(t => {
                        const isPos = t.pnl_amount >= 0;
                        const pnlColor = isPos ? 'var(--neon-green)' : 'var(--neon-red)';
                        const pnlGlow = isPos ? 'rgba(16,185,129,0.45)' : 'rgba(244,63,94,0.45)';
                        // Calculate Held Days
                        let heldDays = '-';
                        if (t.buy_time && t.sell_time) {
                            try {
                                const buyD = new Date(t.buy_time);
                                const sellD = new Date(t.sell_time);
                                const diff = Math.round((sellD - buyD) / (1000 * 60 * 60 * 24));
                                heldDays = diff <= 0 ? '1 Day' : `${diff} Days`;
                            } catch(ex) { heldDays = '-'; }
                        }
                        const pnlPct = t.pnl_percent ? `${t.pnl_percent >= 0 ? '+' : ''}${Number(t.pnl_percent).toFixed(2)}%` : '';
                        const buyDateStr = (t.buy_time || '').slice(0, 16).replace('T', ' ');
                        const sellDateStr = (t.sell_time || '').slice(0, 16).replace('T', ' ');
                        listElem.innerHTML += `
                            <div class="trade-item" style="border-left:3px solid ${pnlColor}; border-radius:0 10px 10px 0; background:linear-gradient(90deg, ${isPos ? 'rgba(16,185,129,0.04)' : 'rgba(244,63,94,0.04)'}, transparent);">
                                <div style="flex:1;">
                                    <div style="font-weight:800; font-size:13px; color:var(--text-main); display:flex; gap:10px; align-items:center; flex-wrap:wrap;">
                                        <span>B: <span style="color:var(--neon-blue);">${Number(t.buy_price).toFixed(2)}</span></span>
                                        <span style="color:var(--text-dim);">→</span>
                                        <span>S: <span style="color:${pnlColor};">${Number(t.sell_price).toFixed(2)}</span></span>
                                        <span style="font-size:11px; background:rgba(56,189,248,0.1); color:var(--neon-blue); padding:1px 6px; border-radius:4px; border:1px solid rgba(56,189,248,0.2);">${t.quantity} Qty</span>
                                    </div>
                                    <div class="trade-meta" style="margin-top:4px; display:flex; gap:8px; flex-wrap:wrap;">
                                        <span>📅 ${buyDateStr}</span>
                                        <span style="color:var(--text-dim);">•</span>
                                        <span>Slot ${t.slot_id}</span>
                                        <span style="color:var(--text-dim);">•</span>
                                        <span style="color:var(--neon-amber);">Held: ${heldDays}</span>
                                        ${sellDateStr ? `<span style="color:var(--text-dim);">• Sold: ${sellDateStr}</span>` : ''}
                                    </div>
                                </div>
                                <div style="text-align:right; min-width:80px;">
                                    <div class="trade-profit" style="color:${pnlColor}; text-shadow:0 0 10px ${pnlGlow};">
                                        ${isPos ? '+' : ''}₹${Math.round(t.pnl_amount).toLocaleString('en-IN')}
                                    </div>
                                    ${pnlPct ? `<div style="font-size:10px; font-weight:800; color:${pnlColor}; opacity:0.8;">${pnlPct}</div>` : ''}
                                    <div class="trade-cash-lbl" style="color:${pnlColor};">NET CASH</div>
                                </div>
                            </div>
                        `;
                    });
                } else {
                    listElem.innerHTML = `
                        <div style="text-align:center; color:var(--text-dim); padding:40px 0; font-size:13px;">
                            No trades executed yet.<br>
                            New live orders will automatically appear here.
                        </div>
                    `;
                }
            } catch(e) {
                console.error("Poll error:", e);
            }
        }

        async function refreshPortfolio() {
            try {
                const res = await fetch('/api/portfolio');
                const p = await res.json();
                const g = p.groww || {};
                const holdings = g.holdings || [];
                const positions = g.positions || [];
                const botSlots = p.bot_slots || [];

                document.getElementById('dispPortInvested').innerText = '₹' + Math.round(g.total_invested || 0).toLocaleString('en-IN');
                document.getElementById('dispPortCurrent').innerText = '₹' + Math.round(g.total_current || 0).toLocaleString('en-IN');
                document.getElementById('dispPortBotInvested').innerText = '₹' + Math.round(p.bot_invested || 0).toLocaleString('en-IN');

                const badge = document.getElementById('dispPortfolioStatusBadge');
                if (g.connected) {
                    badge.innerText = `${holdings.length} Holdings`;
                    badge.style.color = 'var(--neon-green)';
                } else {
                    badge.innerText = `${botSlots.length} Bot Slots`;
                    badge.style.color = 'var(--neon-blue)';
                }

                const listEl = document.getElementById('portfolioListElem');
                let html = '';
                holdings.forEach(h => {
                    const clr = h.pnl >= 0 ? 'var(--neon-green)' : 'var(--neon-red)';
                    html += `<div style="display:flex; justify-content:space-between; align-items:center; background:var(--bg-card-sub); padding:7px 10px; border-radius:7px; border:1px solid var(--border-color);">
                        <div><b style="color:var(--text-main);">${h.symbol}</b> <span style="font-size:10px; color:var(--text-dim);">(${h.quantity} Qty @ ₹${h.avg_price})</span></div>
                        <div style="text-align:right; font-family:'JetBrains Mono',monospace;">
                            <div style="font-weight:800; color:var(--text-main);">₹${Math.round(h.current_value).toLocaleString('en-IN')}</div>
                            <div style="font-size:10px; color:${clr};">${h.pnl >= 0 ? '+' : ''}₹${Math.round(h.pnl)} (${h.pnl_pct}%)</div>
                        </div>
                    </div>`;
                });
                positions.forEach(pos => {
                    const clr = pos.pnl >= 0 ? 'var(--neon-green)' : 'var(--neon-red)';
                    html += `<div style="display:flex; justify-content:space-between; align-items:center; background:var(--bg-card-sub); padding:7px 10px; border-radius:7px; border:1px solid var(--border-color);">
                        <div><b style="color:var(--neon-blue);">${pos.symbol}</b> <span style="font-size:10px; color:var(--text-dim);">POS (${pos.quantity} Qty)</span></div>
                        <div style="font-family:'JetBrains Mono',monospace; color:${clr}; font-weight:800;">${pos.pnl >= 0 ? '+' : ''}₹${Math.round(pos.pnl)}</div>
                    </div>`;
                });
                botSlots.forEach(s => {
                    html += `<div style="display:flex; justify-content:space-between; align-items:center; background:rgba(16,185,129,0.06); padding:7px 10px; border-radius:7px; border:1px solid rgba(16,185,129,0.25);">
                        <div><b style="color:var(--neon-green);">BOT SLOT ${s.slot_id}</b> <span style="font-size:10px; color:var(--text-dim);">(${s.quantity} Qty @ ₹${Number(s.buy_price).toFixed(2)})</span></div>
                        <div style="font-family:'JetBrains Mono',monospace; color:var(--text-main); font-weight:800;">₹${Math.round((s.buy_price||0)*(s.quantity||0)).toLocaleString('en-IN')}</div>
                    </div>`;
                });
                listEl.innerHTML = html || '<div style="color:var(--text-dim); text-align:center; padding:12px 0;">No active Groww holdings or bot positions yet.</div>';
            } catch (e) {
                console.warn('Portfolio fetch error:', e);
            }
        }

        setInterval(refreshUI, 1000);
        refreshUI();
        setInterval(refreshPortfolio, 15000);
        refreshPortfolio();

        // ============================================================
        // INTERACTIVE CANDLESTICK CHART ENGINE
        // ============================================================
        let chartSymbol = 'BANKBEES';
        let chartTimeframe = '1D';
        let isTvMode = false;
        let candleDataset = [];
        let hoverCandleIdx = -1;
        let mouseCanvasX = -1;
        let mouseCanvasY = -1;

        function chartUnit() {
            return (chartSymbol === 'BANK NIFTY' || chartSymbol === 'NIFTY 50') ? '' : '₹';
        }

        function openChartModal(symbol, tvSymbol, price) {
            chartSymbol = symbol;
            const currentPrice = price || (symbol === 'BANK NIFTY' ? currentIndexLTP : currentLTP);
            document.getElementById('chartModalSymbolTitle').innerText = symbol;
            document.getElementById('chartModalExchange').innerText = symbol === 'BANK NIFTY' ? 'NSE SPOT INDEX' : 'NSE CASH ETF';
            document.getElementById('chartModalLivePrice').innerText = chartUnit() + Number(currentPrice).toLocaleString('en-IN', {minimumFractionDigits: 2});
            
            document.getElementById('chartModalOverlay').classList.add('open');
            isTvMode = false;
            document.getElementById('chartCanvasWrapper').style.display = 'block';
            document.getElementById('chartTradingViewWrapper').style.display = 'none';
            document.getElementById('btnToggleTvView').innerText = '📊 TradingView Live';

            candleDataset = [];
            hoverCandleIdx = -1;
            setTimeout(() => { resizeCanvasAndDraw(); }, 40);
            loadRealCandles(symbol, chartTimeframe, currentPrice);
        }

        function closeChartModal(e) {
            if (e) e.stopPropagation();
            document.getElementById('chartModalOverlay').classList.remove('open');
            document.getElementById('chartTooltip').style.display = 'none';
            hoverCandleIdx = -1;
        }

        function setChartTimeframe(tf, btn) {
            chartTimeframe = tf;
            document.querySelectorAll('.btn-tf').forEach(b => b.classList.remove('active'));
            if (btn) btn.classList.add('active');
            const p = chartSymbol === 'BANK NIFTY' ? currentIndexLTP : currentLTP;
            candleDataset = [];
            hoverCandleIdx = -1;
            drawCandles();
            loadRealCandles(chartSymbol, tf, p);
        }

        async function loadRealCandles(symbol, tf, basePrice) {
            try {
                const res = await fetch(`/api/candles?symbol=${encodeURIComponent(symbol)}&tf=${encodeURIComponent(tf)}`);
                const payload = await res.json();
                if (payload && Array.isArray(payload.candles) && payload.candles.length > 0) {
                    candleDataset = payload.candles.map(c => ({
                        time: new Date(c.time),
                        open: Number(c.open),
                        high: Number(c.high),
                        low: Number(c.low),
                        close: Number(c.close)
                    }));
                    if (basePrice > 0 && candleDataset.length > 0) {
                        const last = candleDataset[candleDataset.length - 1];
                        last.close = Number(basePrice);
                        if (basePrice > last.high) last.high = Number(basePrice);
                        if (basePrice < last.low) last.low = Number(basePrice);
                    }
                    resizeCanvasAndDraw();
                    return;
                }
            } catch (e) {
                console.warn('Real candles fetch error:', e);
            }
            // If offline, fall back to real live sparkline points rather than random noise
            const spark = lastStatusData ? (symbol === 'BANK NIFTY' ? lastStatusData.index_spark : lastStatusData.target_spark) : null;
            const pts = Array.isArray(spark) && spark.length > 0 ? spark : [basePrice || 0];
            const now = Date.now();
            candleDataset = pts.map((v, i) => ({
                time: new Date(now - (pts.length - 1 - i) * 60000),
                open: i > 0 ? Number(pts[i - 1]) : Number(v),
                high: Math.max(Number(v), i > 0 ? Number(pts[i - 1]) : Number(v)),
                low: Math.min(Number(v), i > 0 ? Number(pts[i - 1]) : Number(v)),
                close: Number(v)
            }));
            resizeCanvasAndDraw();
        }

        function openAlgoModal() {
            document.getElementById('algoModalOverlay').classList.add('open');
            renderAlgoModal();
        }

        function closeAlgoModal(e) {
            if (e) e.stopPropagation();
            document.getElementById('algoModalOverlay').classList.remove('open');
        }

        function renderAlgoModal() {
            const d = lastStatusData;
            if (!d) return;
            document.getElementById('algoPopLtp').innerText = '₹' + Number(d.ltp || 0).toFixed(2);
            document.getElementById('algoPopRefHigh').innerText = '₹' + Number(d.reference_high || 0).toFixed(2);
            document.getElementById('algoPopNextBuy').innerText = `S${d.next_slot} @ ₹${Number(d.accumulate_price || 0).toFixed(2)}`;
            document.getElementById('algoPopDropReq').innerText = `${d.drop_required_pct || 0}%`;
            document.getElementById('algoPopModeTag').innerText = `MODE: ${d.mode || 'LIVE'} (${d.symbol || 'BANKBEES'})`;

            const dipLabels = {
                1: '-1.89% from OH',
                2: '-1.00% below S1',
                3: '-1.00% below S2',
                4: '-1.00% below S3',
                5: '-1.00% below S4'
            };
            const tbody = document.getElementById('algoPopTableBody');
            tbody.innerHTML = '';
            const triggers = d.grid_calc ? d.grid_calc.triggers : {};
            const targets = d.grid_calc ? d.grid_calc.targets : {};

            (d.slots || []).forEach(slot => {
                const id = slot.slot_id;
                const isAct = slot.status === 'ACTIVE';
                const trig = Number(triggers[id] || 0);
                const targ = Number(slot.target_price || targets[id] || 0);
                const qty = isAct ? slot.quantity : d.total_lot_qty;
                const fund = Math.round(qty * (isAct ? (slot.buy_price || trig) : trig));
                const statusBadge = isAct
                    ? `<span style="background:rgba(16,185,129,0.18); color:var(--neon-green); padding:2px 8px; border-radius:999px; font-size:10px; font-weight:800;">🟢 ACTIVE (@ ₹${Number(slot.buy_price).toFixed(2)})</span>`
                    : `<span style="background:rgba(56,189,248,0.12); color:var(--neon-blue); padding:2px 8px; border-radius:999px; font-size:10px; font-weight:800;">⏳ STANDBY</span>`;

                tbody.innerHTML += `
                    <tr style="border-top:1px solid rgba(255,255,255,0.06);">
                        <td style="padding:10px 12px; font-weight:800; color:#fff;">Slot ${id}</td>
                        <td style="padding:10px 12px;">${statusBadge}</td>
                        <td style="padding:10px 12px; color:var(--text-dim);">${dipLabels[id] || ''}</td>
                        <td style="padding:10px 12px; font-family:'JetBrains Mono',monospace; font-weight:700; color:var(--neon-blue);">₹${trig.toFixed(2)}</td>
                        <td style="padding:10px 12px; font-family:'JetBrains Mono',monospace; font-weight:700; color:var(--neon-green);">₹${targ.toFixed(2)}</td>
                        <td style="padding:10px 12px; font-family:'JetBrains Mono',monospace; color:var(--text-main);">${qty} Qty (₹${fund.toLocaleString('en-IN')})</td>
                    </tr>
                `;
            });
        }

        function toggleTradingViewMode() {
            isTvMode = !isTvMode;
            const canvasWrap = document.getElementById('chartCanvasWrapper');
            const tvWrap = document.getElementById('chartTradingViewWrapper');
            const btn = document.getElementById('btnToggleTvView');

            if (isTvMode) {
                canvasWrap.style.display = 'none';
                tvWrap.style.display = 'block';
                btn.innerText = '🕯️ Candlestick View';
                const tvSym = chartSymbol === 'BANK NIFTY' ? 'NSE:BANKNIFTY' : 'BSE:BANKBEES';
                tvWrap.innerHTML = `
                    <iframe src="https://s.tradingview.com/widgetembed/?symbol=${tvSym}&interval=5&theme=dark&style=1&timezone=Asia%2FKolkata&withdateranges=1&hide_side_toolbar=0&allow_symbol_change=1&save_image=0"
                            style="width:100%; height:100%; border:none;"></iframe>
                `;
            } else {
                canvasWrap.style.display = 'block';
                tvWrap.style.display = 'none';
                btn.innerText = '📊 TradingView Live';
                resizeCanvasAndDraw();
            }
        }

        function resizeCanvasAndDraw() {
            const canvas = document.getElementById('candlestickCanvas');
            const wrapper = document.getElementById('chartCanvasWrapper');
            if (!canvas || !wrapper) return;
            const dpr = window.devicePixelRatio || 1;
            canvas.width = wrapper.clientWidth * dpr;
            canvas.height = wrapper.clientHeight * dpr;
            drawCandles();
        }

        function drawCandles() {
            const canvas = document.getElementById('candlestickCanvas');
            if (!canvas) return;
            const ctx = canvas.getContext('2d');
            const dpr = window.devicePixelRatio || 1;
            const W = canvas.width;
            const H = canvas.height;
            const unit = chartUnit();

            ctx.clearRect(0, 0, W, H);
            if (!candleDataset.length) {
                ctx.fillStyle = '#94a3b8';
                ctx.font = `${14 * dpr}px 'Plus Jakarta Sans', sans-serif`;
                ctx.textAlign = 'center';
                ctx.fillText('Loading live market chart...', W / 2, H / 2);
                return;
            }

            // Compute price bounds
            let minP = Infinity, maxP = -Infinity;
            candleDataset.forEach(c => {
                if (c.low < minP) minP = c.low;
                if (c.high > maxP) maxP = c.high;
            });
            const pRange = maxP - minP || (maxP * 0.01) || 1;
            const padTop = 30 * dpr;
            const padBottom = 35 * dpr;
            const padRight = 82 * dpr;
            const chartH = H - padTop - padBottom;
            const chartW = W - padRight;

            function getY(p) {
                return padTop + (1 - (p - minP) / pRange) * chartH;
            }

            // Draw Background Gridlines & Price labels
            ctx.strokeStyle = 'rgba(255, 255, 255, 0.06)';
            ctx.lineWidth = 1 * dpr;
            ctx.fillStyle = '#94a3b8';
            ctx.font = `${10 * dpr}px 'JetBrains Mono', monospace`;
            ctx.textAlign = 'left';

            const steps = 5;
            for (let i = 0; i <= steps; i++) {
                const priceLevel = minP + (pRange * (i / steps));
                const y = getY(priceLevel);
                ctx.beginPath();
                ctx.moveTo(0, y);
                ctx.lineTo(chartW, y);
                ctx.stroke();
                ctx.fillText(unit + priceLevel.toFixed(2), chartW + (8 * dpr), y + (3 * dpr));
            }

            // Draw Candles
            const n = candleDataset.length;
            const slotW = chartW / n;
            const candleW = Math.max(3 * dpr, slotW * 0.6);

            candleDataset.forEach((c, idx) => {
                const x = idx * slotW + (slotW / 2);
                const isBull = c.close >= c.open;
                const candleColor = isBull ? '#10b981' : '#f43f5e';
                const yOpen = getY(c.open);
                const yClose = getY(c.close);
                const yHigh = getY(c.high);
                const yLow = getY(c.low);

                // Wick
                ctx.strokeStyle = candleColor;
                ctx.lineWidth = 1.2 * dpr;
                ctx.beginPath();
                ctx.moveTo(x, yHigh);
                ctx.lineTo(x, yLow);
                ctx.stroke();

                // Body
                ctx.fillStyle = candleColor;
                const rectY = Math.min(yOpen, yClose);
                const rectH = Math.max(2 * dpr, Math.abs(yClose - yOpen));
                ctx.fillRect(x - (candleW / 2), rectY, candleW, rectH);

                // Highlight hovered candle
                if (idx === hoverCandleIdx) {
                    ctx.strokeStyle = '#ffffff';
                    ctx.lineWidth = 1.5 * dpr;
                    ctx.strokeRect(x - (candleW / 2) - (2 * dpr), rectY - (2 * dpr), candleW + (4 * dpr), rectH + (4 * dpr));
                }

                // Time label
                if (idx % Math.max(1, Math.floor(n / 6)) === 0 || idx === n - 1) {
                    const timeStr = c.time.toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit', hour12: false });
                    ctx.fillStyle = '#64748b';
                    ctx.textAlign = 'center';
                    ctx.fillText(timeStr, x, H - (12 * dpr));
                }
            });

            // Draw Segmented Green/Red Price Line connecting closes (Green up, Red down)
            if (n >= 2) {
                ctx.lineWidth = 2 * dpr;
                ctx.lineCap = 'round';
                for (let i = 1; i < n; i++) {
                    const prev = candleDataset[i - 1];
                    const curr = candleDataset[i];
                    const x1 = (i - 1) * slotW + (slotW / 2);
                    const y1 = getY(prev.close);
                    const x2 = i * slotW + (slotW / 2);
                    const y2 = getY(curr.close);
                    ctx.strokeStyle = curr.close >= prev.close ? '#10b981' : '#f43f5e';
                    ctx.beginPath();
                    ctx.moveTo(x1, y1);
                    ctx.lineTo(x2, y2);
                    ctx.stroke();
                }
            }

            // Draw Crosshair if hovering
            if (hoverCandleIdx >= 0 && hoverCandleIdx < n && mouseCanvasX >= 0) {
                const hoverCandle = candleDataset[hoverCandleIdx];
                const x = hoverCandleIdx * slotW + (slotW / 2);
                const y = getY(hoverCandle.close);
                const isUpHover = hoverCandle.close >= hoverCandle.open;

                ctx.strokeStyle = 'rgba(248, 250, 252, 0.35)';
                ctx.setLineDash([4 * dpr, 3 * dpr]);
                ctx.lineWidth = 1 * dpr;

                // Vertical Crosshair
                ctx.beginPath();
                ctx.moveTo(x, padTop);
                ctx.lineTo(x, H - padBottom);
                ctx.stroke();

                // Horizontal Crosshair
                ctx.beginPath();
                ctx.moveTo(0, y);
                ctx.lineTo(chartW, y);
                ctx.stroke();
                ctx.setLineDash([]);

                // Crosshair price tag on right axis
                ctx.fillStyle = isUpHover ? '#059669' : '#e11d48';
                ctx.fillRect(chartW, y - (9 * dpr), padRight, 18 * dpr);
                ctx.fillStyle = '#ffffff';
                ctx.textAlign = 'left';
                ctx.fillText(unit + hoverCandle.close.toFixed(2), chartW + (6 * dpr), y + (4 * dpr));
            }
        }

        // Attach Mouse Listeners to Canvas Wrapper
        const canvasWrapper = document.getElementById('chartCanvasWrapper');
        if (canvasWrapper) {
            canvasWrapper.addEventListener('mousemove', (e) => {
                if (isTvMode || !candleDataset.length) return;
                const rect = canvasWrapper.getBoundingClientRect();
                const mouseX = e.clientX - rect.left;
                const mouseY = e.clientY - rect.top;
                const dpr = window.devicePixelRatio || 1;
                const unit = chartUnit();

                const padRight = 82;
                const chartW = canvasWrapper.clientWidth - padRight;
                const slotW = chartW / candleDataset.length;
                const idx = Math.floor(mouseX / slotW);

                if (idx >= 0 && idx < candleDataset.length) {
                    hoverCandleIdx = idx;
                    mouseCanvasX = mouseX * dpr;
                    mouseCanvasY = mouseY * dpr;
                    const c = candleDataset[idx];

                    // Update Top Sub-Bar
                    const timeStr = c.time.toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit' });
                    document.getElementById('chartHoverTime').innerHTML = `🕒 <b>Time:</b> ${timeStr}`;
                    document.getElementById('chartHoverOpen').innerHTML = `🟢 <b>Open:</b> ${unit}${c.open.toFixed(2)}`;
                    document.getElementById('chartHoverHigh').innerHTML = `🔺 <b>High:</b> ${unit}${c.high.toFixed(2)}`;
                    document.getElementById('chartHoverLow').innerHTML = `🔻 <b>Low:</b> ${unit}${c.low.toFixed(2)}`;
                    document.getElementById('chartHoverClose').innerHTML = `🏁 <b>Close:</b> ${unit}${c.close.toFixed(2)}`;
                    document.getElementById('chartHoverPriceNote').innerHTML = `📍 <b>Hovered Price:</b> ${unit}${c.close.toFixed(2)} (Is time par itna price tha)`;

                    // Show Floating Tooltip
                    const tooltip = document.getElementById('chartTooltip');
                    tooltip.style.display = 'block';
                    tooltip.style.left = Math.min(rect.width - 200, mouseX + 15) + 'px';
                    tooltip.style.top = Math.min(rect.height - 130, mouseY + 15) + 'px';
                    const change = c.close - c.open;
                    const changePct = ((change / c.open) * 100).toFixed(2);
                    const changeColor = change >= 0 ? '#10b981' : '#f43f5e';

                    tooltip.innerHTML = `
                        <div style="font-weight:800; color:#38bdf8; margin-bottom:4px; font-size:11px;">📅 ${timeStr}</div>
                        <div style="font-size:15px; font-weight:800; color:#fff; margin-bottom:2px;">${unit}${c.close.toFixed(2)}</div>
                        <div style="font-size:11px; color:#94a3b8; margin-bottom:6px;">(Is time par itna price tha)</div>
                        <div style="display:grid; grid-template-columns:1fr 1fr; gap:4px; font-size:11px; border-top:1px solid rgba(255,255,255,0.1); padding-top:6px;">
                            <div>Open: <span style="color:#e2e8f0;">${unit}${c.open.toFixed(2)}</span></div>
                            <div>High: <span style="color:#10b981;">${unit}${c.high.toFixed(2)}</span></div>
                            <div>Low: <span style="color:#f43f5e;">${unit}${c.low.toFixed(2)}</span></div>
                            <div>Change: <span style="color:${changeColor}; font-weight:700;">${change >= 0 ? '+' : ''}${changePct}%</span></div>
                        </div>
                    `;
                } else {
                    hoverCandleIdx = -1;
                    document.getElementById('chartTooltip').style.display = 'none';
                }
                drawCandles();
            });

            canvasWrapper.addEventListener('mouseleave', () => {
                hoverCandleIdx = -1;
                document.getElementById('chartTooltip').style.display = 'none';
                drawCandles();
            });
        }

        window.addEventListener('resize', () => {
            if (!isTvMode && document.getElementById('chartModalOverlay').classList.contains('open')) {
                resizeCanvasAndDraw();
            }
        });
    </script>
</body>
</html>
    """


@app.get("/stocks", response_class=HTMLResponse)
def stocks_page():
    return """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>All Stocks (India &amp; US) — INTHRIAL ALGO GRIP</title>
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@500;700;800&family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap" rel="stylesheet">
    <style>
        :root {
            --bg-page: #090b0f;
            --bg-card: rgba(18, 22, 31, 0.94);
            --bg-card-sub: rgba(26, 32, 44, 0.88);
            --border-color: rgba(245, 158, 11, 0.16);
            --border-glow: rgba(245, 158, 11, 0.48);
            --text-main: #f8fafc;
            --text-dim: #9ca3af;
            --neon-blue: #f59e0b;
            --neon-cyan: #fbbf24;
            --neon-green: #22c55e;
            --neon-red: #ef4444;
            --neon-purple: #ec4899;
            --neon-amber: #fbbf24;
            --side-line-dark: #f59e0b;
            --input-bg: #171d28;
            --input-border: #2d3748;
            --card-shadow: 0 12px 32px rgba(0, 0, 0, 0.55);
        }
        body.light-mode {
            --bg-page: #f4f1ea;
            --bg-card: rgba(255, 255, 255, 0.96);
            --bg-card-sub: #ebe6dc;
            --border-color: #d6cfc2;
            --border-glow: rgba(217, 119, 6, 0.4);
            --text-main: #111827;
            --text-dim: #4b5563;
            --neon-blue: #d97706;
            --neon-cyan: #b45309;
            --neon-green: #15803d;
            --neon-red: #dc2626;
            --neon-purple: #be185d;
            --neon-amber: #d97706;
            --side-line-dark: #d97706;
            --input-bg: #faf8f5;
            --input-border: #d6cfc2;
            --card-shadow: 0 8px 24px rgba(17, 24, 39, 0.08);
        }
        * {
            box-sizing: border-box;
            margin: 0;
            padding: 0;
            font-family: 'Plus Jakarta Sans', -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
        }
        body {
            background-color: var(--bg-page);
            background-image:
                radial-gradient(circle at 12% 12%, rgba(56, 189, 248, 0.18) 0%, transparent 42%),
                radial-gradient(circle at 88% 12%, rgba(168, 85, 247, 0.18) 0%, transparent 45%),
                radial-gradient(circle at 50% 85%, rgba(16, 185, 129, 0.09) 0%, transparent 55%);
            background-attachment: fixed;
            color: var(--text-main);
            padding: 16px 26px 40px 26px;
            min-height: 100vh;
        }
        .top-nav {
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 12px;
            margin-bottom: 20px;
        }
        .brand-logo {
            display: flex;
            align-items: center;
            gap: 10px;
        }
        .brand-logo-icon {
            width: 36px;
            height: 36px;
            background: linear-gradient(135deg, #38bdf8, #a855f7);
            border-radius: 8px;
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 18px;
            box-shadow: 0 0 18px rgba(56, 189, 248, 0.55);
        }
        .brand-logo-main { font-size: 18px; font-weight: 900; letter-spacing: 1.2px; }
        .brand-logo-main span { color: var(--neon-blue); }
        .brand-logo-sub { font-size: 9px; font-weight: 700; letter-spacing: 2.5px; color: var(--text-dim); text-transform: uppercase; margin-top: 2px; }

        .nav-right { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; font-size: 13px; color: var(--text-dim); }
        .live-dot {
            width: 8px; height: 8px; background: var(--neon-green); border-radius: 50%; display: inline-block; margin-right: 6px;
            box-shadow: 0 0 10px var(--neon-green);
        }
        .btn-pill {
            background: var(--bg-card);
            color: var(--text-main);
            border: 1px solid var(--border-color);
            padding: 8px 14px;
            border-radius: 8px;
            cursor: pointer;
            font-size: 13px;
            font-weight: 700;
            text-decoration: none;
            display: inline-flex;
            align-items: center;
            gap: 6px;
        }
        .btn-pill:hover { border-color: var(--neon-blue); transform: translateY(-1px); }
        .btn-primary {
            background: linear-gradient(135deg, var(--neon-blue), #0284c7);
            color: #fff;
            border: none;
            box-shadow: 0 4px 15px rgba(56, 189, 248, 0.35);
        }

        /* Toolbar: Market Tabs + Filter + Custom Ticker Lookup */
        .toolbar-card {
            background: var(--bg-card);
            backdrop-filter: blur(16px);
            border: 1px solid var(--border-color);
            border-left: 5px solid var(--side-line-dark);
            border-radius: 14px;
            padding: 16px 20px;
            margin-bottom: 20px;
            box-shadow: var(--card-shadow);
            display: flex;
            flex-wrap: wrap;
            justify-content: space-between;
            align-items: center;
            gap: 14px;
        }
        .tab-group { display: flex; gap: 8px; flex-wrap: wrap; }
        .tab-btn {
            background: var(--bg-card-sub);
            color: var(--text-dim);
            border: 1px solid var(--border-color);
            padding: 8px 14px;
            border-radius: 8px;
            font-size: 12px;
            font-weight: 800;
            cursor: pointer;
        }
        .tab-btn.active {
            background: rgba(56, 189, 248, 0.18);
            color: var(--neon-blue);
            border-color: var(--neon-blue);
            box-shadow: 0 0 12px rgba(56, 189, 248, 0.25);
        }
        .search-group { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
        .search-input, .search-select {
            background: var(--input-bg);
            border: 1px solid var(--input-border);
            color: var(--text-main);
            padding: 8px 12px;
            border-radius: 8px;
            font-size: 13px;
            outline: none;
        }
        .search-input:focus { border-color: var(--neon-blue); box-shadow: 0 0 10px rgba(56, 189, 248, 0.25); }

        body.light-mode .section-heading {
            background: rgba(226, 232, 240, 0.75);
            border-color: rgba(100, 116, 139, 0.25);
            color: #0f172a;
        }
        .section-heading {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin: 18px 0 12px 0;
            font-size: 13px;
            font-weight: 800;
            letter-spacing: 0.6px;
            text-transform: uppercase;
            color: var(--text-dim);
            background: rgba(15, 23, 42, 0.55);
            border: 1px solid rgba(148, 163, 184, 0.16);
            border-radius: 8px;
            padding: 8px 14px;
        }
        .stocks-grid {
            display: grid;
            grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
            gap: 14px;
            margin-bottom: 24px;
        }
        .stock-card {
            background: var(--bg-card);
            backdrop-filter: blur(16px);
            border: 1px solid var(--border-color);
            border-left: 5px solid var(--side-line-dark);
            border-radius: 14px;
            padding: 14px 16px;
            cursor: pointer;
            box-shadow: var(--card-shadow);
            display: flex;
            flex-direction: column;
            justify-content: space-between;
            gap: 10px;
        }
        .stock-card:hover {
            transform: translateY(-3px);
            border-color: var(--border-glow);
            border-left-color: var(--side-line-dark);
            box-shadow: 0 14px 30px rgba(0, 0, 0, 0.45), 0 0 20px rgba(56, 189, 248, 0.2);
        }
        .stock-card.bot-active {
            border-color: rgba(6, 182, 212, 0.65);
            background: linear-gradient(155deg, var(--bg-card), rgba(6, 182, 212, 0.1));
        }
        .stock-card.us-card {
            border-top: 2px solid rgba(168, 85, 247, 0.35);
        }
        .stock-top { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }
        .stock-sym { font-size: 16px; font-weight: 900; color: var(--text-main); display: flex; align-items: center; gap: 6px; }
        .stock-name { font-size: 12px; color: var(--text-dim); margin-top: 3px; line-height: 1.35; }
        .cat-badge {
            font-size: 9px; font-weight: 800; padding: 2px 6px; border-radius: 4px;
            background: rgba(56, 189, 248, 0.12); color: var(--neon-blue); border: 1px solid rgba(56, 189, 248, 0.28);
            text-transform: uppercase;
        }
        .us-badge {
            background: rgba(168, 85, 247, 0.15); color: var(--neon-purple); border-color: rgba(168, 85, 247, 0.35);
        }
        .bot-badge {
            background: rgba(16, 185, 129, 0.18); color: var(--neon-green); border: 1px solid rgba(16, 185, 129, 0.45);
            font-size: 9px; font-weight: 800; padding: 2px 6px; border-radius: 4px;
        }
        .stock-mid { display: flex; justify-content: space-between; align-items: baseline; }
        .stock-ltp {
            font-family: 'JetBrains Mono', monospace;
            font-variant-numeric: tabular-nums;
            font-size: 22px;
            font-weight: 800;
            color: var(--text-main);
        }
        .trend-pill { font-size: 11px; font-weight: 800; padding: 3px 8px; border-radius: 6px; }
        .stock-foot {
            display: flex; justify-content: space-between; align-items: center;
            font-size: 10px; color: var(--text-dim);
            border-top: 1px solid var(--border-color); padding-top: 8px;
            font-family: 'JetBrains Mono', monospace;
        }

        /* Chart Modal */
        .chart-modal-overlay {
            position: fixed; inset: 0; background: rgba(3, 7, 18, 0.85); backdrop-filter: blur(8px);
            z-index: 200; display: none; align-items: center; justify-content: center; padding: 20px;
        }
        .chart-modal-overlay.open { display: flex; }
        .chart-modal-card {
            background: rgba(13, 22, 35, 0.97);
            border: 1px solid rgba(56, 189, 248, 0.45);
            border-left: 5px solid var(--side-line-dark);
            border-radius: 16px;
            width: 100%; max-width: 960px;
            box-shadow: 0 0 50px rgba(56, 189, 248, 0.25);
            display: flex; flex-direction: column; overflow: hidden;
        }
        .chart-modal-header {
            padding: 14px 20px; border-bottom: 1px solid var(--border-color);
            display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px;
            background: rgba(15, 23, 42, 0.8);
        }
        .tf-btn-group { display: flex; background: rgba(15, 23, 42, 0.85); border: 1px solid var(--border-color); border-radius: 8px; padding: 2px; }
        .btn-tf {
            background: transparent; border: none; color: #94a3b8; padding: 6px 12px; font-size: 11px; font-weight: 700; border-radius: 6px; cursor: pointer;
        }
        .btn-tf.active, .btn-tf:hover { background: #38bdf8; color: #030712; }
        .btn-view-toggle {
            background: rgba(56, 189, 248, 0.15); color: #38bdf8; border: 1px solid rgba(56, 189, 248, 0.4);
            padding: 6px 12px; font-size: 11px; font-weight: 700; border-radius: 6px; cursor: pointer;
        }
        .btn-modal-close { background: transparent; border: none; color: #94a3b8; font-size: 24px; cursor: pointer; line-height: 1; }
        .btn-modal-close:hover { color: #f43f5e; }
        .chart-ohlc-bar {
            display: flex; flex-wrap: wrap; gap: 16px; padding: 10px 20px;
            background: rgba(8, 14, 26, 0.7); border-bottom: 1px solid var(--border-color);
            font-size: 11px; color: #94a3b8;
        }
        .chart-ohlc-bar span b { color: #f1f5f9; }
        .chart-canvas-wrapper { position: relative; width: 100%; height: 420px; background: #080f1a; cursor: crosshair; }
        #candlestickCanvas { width: 100%; height: 100%; display: block; }
        .chart-tooltip {
            position: absolute; display: none; pointer-events: none;
            background: rgba(13, 22, 35, 0.96); border: 1px solid #38bdf8; border-radius: 8px;
            padding: 10px 14px; font-size: 12px; color: #f1f5f9; z-index: 10; min-width: 180px;
        }
    </style>
</head>
<body>

    <!-- PIN Security Lock Overlay -->
    <div id="pinLockOverlay" style="display:none; position:fixed; inset:0; z-index:99999; background:rgba(9,11,15,0.97); backdrop-filter:blur(12px); align-items:center; justify-content:center; flex-direction:column;">
        <div style="background:#11151d; border:1px solid rgba(245,158,11,0.45); border-radius:16px; padding:32px 28px; width:90%; max-width:360px; text-align:center; box-shadow:0 20px 50px rgba(0,0,0,0.7);">
            <div style="font-size:2.2rem; margin-bottom:10px;">🔐</div>
            <div style="font-size:1.15rem; font-weight:800; color:#f59e0b; letter-spacing:0.6px;">INTHRIAL ALGO GRIP</div>
            <div style="font-size:0.8rem; color:#94a3b8; margin:4px 0 18px;">Enter Security PIN to unlock terminal</div>
            <input type="password" id="pinLockInput" maxlength="8" inputmode="numeric" placeholder="••••"
                onkeydown="if(event.key==='Enter') verifyPinLock()"
                style="width:100%; text-align:center; font-size:1.4rem; letter-spacing:8px; padding:10px 14px; border-radius:10px; border:1px solid rgba(245,158,11,0.4); background:#090b0f; color:#fff; outline:none; margin-bottom:12px;">
            <div id="pinLockErr" style="color:#ef4444; font-size:0.8rem; min-height:18px; margin-bottom:10px;"></div>
            <button onclick="verifyPinLock()" style="width:100%; padding:11px; border-radius:10px; border:none; background:linear-gradient(135deg,#f59e0b,#d97706); color:#090b0f; font-weight:800; font-size:0.95rem; cursor:pointer;">UNLOCK TERMINAL</button>
            <div style="display:flex; justify-content:flex-end; align-items:center; margin-top:12px; font-size:0.74rem; color:#64748b;">
                <button onclick="changeSecurityPin()" style="background:none; border:none; color:#f59e0b; cursor:pointer; font-size:0.74rem; text-decoration:underline; padding:0;">Change / Reset PIN</button>
            </div>
        </div>
    </div>
    <div class="top-nav">
        <div class="brand-logo">
            <div class="brand-logo-icon">🌐</div>
            <div>
                <div class="brand-logo-main">INTHRIAL <span>GLOBAL STOCKS</span></div>
                <div class="brand-logo-sub">by Starlo Industries &bull; India (NSE) &amp; US Markets</div>
            </div>
        </div>
        <div class="nav-right">
            <span><span class="live-dot"></span><span id="syncStatusLbl">Live Market Feed</span> (<span id="lastUpdatedLbl">--</span>)</span>
            <a href="/" class="btn-pill btn-primary">⬅️ Back to Algo Terminal</a>
            <button class="btn-pill" id="themeToggleBtn" onclick="toggleTheme()">🌙 Dark Mode</button>
            <button class="btn-pill" onclick="loadAllStocks(true)">🔄 Refresh</button>
        </div>
    </div>

    <div class="toolbar-card">
        <div class="tab-group">
            <button class="tab-btn active" onclick="setMarketTab('ALL', this)">All Markets</button>
            <button class="tab-btn" onclick="setMarketTab('IN', this)">India Stocks &amp; ETFs (NSE)</button>
            <button class="tab-btn" onclick="setMarketTab('US', this)">US Stocks &amp; ETFs (NASDAQ/NYSE)</button>
        </div>
        <div class="search-group">
            <input type="text" id="filterInput" class="search-input" placeholder="🔍 Filter stocks (e.g. NVDA, TCS)..." oninput="renderStocks()" style="width:210px;" />
            <select id="lookupMarket" class="search-select">
                <option value="AUTO">Auto Detect</option>
                <option value="IN">NSE India</option>
                <option value="US">US Market</option>
            </select>
            <input type="text" id="lookupSymbolInput" class="search-input" placeholder="Search any ticker (e.g. RELIANCE, NVDA)" style="width:225px;" onkeydown="if(event.key==='Enter') lookupAnyStock()" />
            <button class="btn-pill btn-primary" onclick="lookupAnyStock()">🔍 Lookup</button>
        </div>
    </div>

    <div id="customLookupContainer" style="display:none;">
        <div class="section-heading"><span>🔎 Custom Lookup Results</span></div>
        <div class="stocks-grid" id="customStocksGrid"></div>
    </div>

    <div id="indiaSection">
        <div class="section-heading">
            <span>INDIAN MARKET — NSE ETFs &amp; Bluechip Stocks (₹ INR)</span>
            <span id="indiaCountBadge">0 Stocks</span>
        </div>
        <div class="stocks-grid" id="indiaStocksGrid">
            <div style="color:var(--text-dim); padding:20px;">Loading Indian stocks &amp; ETFs...</div>
        </div>
    </div>

    <div id="usSection">
        <div class="section-heading">
            <span>US MARKET — NASDAQ &amp; NYSE Stocks / ETFs ($ USD)</span>
            <span id="usCountBadge">0 Stocks</span>
        </div>
        <div class="stocks-grid" id="usStocksGrid">
            <div style="color:var(--text-dim); padding:20px;">Loading US stocks &amp; ETFs...</div>
        </div>
    </div>

    <!-- Candlestick Modal -->
    <div class="chart-modal-overlay" id="chartModalOverlay" onclick="closeChartModal(event)">
        <div class="chart-modal-card" onclick="event.stopPropagation()">
            <div class="chart-modal-header">
                <div style="display:flex; align-items:center; gap:10px;">
                    <div style="font-size:18px; font-weight:800; color:#fff;" id="chartModalSymbolTitle">--</div>
                    <span style="font-size:10px; font-weight:800; padding:3px 8px; border-radius:4px; background:rgba(56,189,248,0.2); color:#38bdf8;" id="chartModalExchange">--</span>
                    <span style="font-size:16px; font-weight:800; color:#10b981; font-family:'JetBrains Mono',monospace;" id="chartModalLivePrice">--</span>
                </div>
                <div style="display:flex; align-items:center; gap:8px;">
                    <div class="tf-btn-group">
                        <button class="btn-tf active" onclick="setChartTimeframe('1D', this)">1D</button>
                        <button class="btn-tf" onclick="setChartTimeframe('5D', this)">5D</button>
                        <button class="btn-tf" onclick="setChartTimeframe('1M', this)">1M</button>
                        <button class="btn-tf" onclick="setChartTimeframe('1Y', this)">1Y</button>
                    </div>
                    <button class="btn-view-toggle" id="btnToggleTvView" onclick="toggleTradingViewMode()">📊 TradingView Live</button>
                    <button class="btn-modal-close" onclick="closeChartModal(event)">&times;</button>
                </div>
            </div>
            <div class="chart-ohlc-bar">
                <span id="chartHoverTime">🕒 <b>Time:</b> Live</span>
                <span id="chartHoverOpen">🟢 <b>Open:</b> --</span>
                <span id="chartHoverHigh">🔺 <b>High:</b> --</span>
                <span id="chartHoverLow">🔻 <b>Low:</b> --</span>
                <span id="chartHoverClose">🏁 <b>Close:</b> --</span>
                <span id="chartHoverPriceNote" style="color:#38bdf8; font-weight:800;">📍 Hover cursor on any candle</span>
            </div>
            <div class="chart-canvas-wrapper" id="chartCanvasWrapper">
                <canvas id="candlestickCanvas"></canvas>
                <div class="chart-tooltip" id="chartTooltip"></div>
            </div>
            <div id="chartTradingViewWrapper" style="display:none; width:100%; height:440px;"></div>
        </div>
    </div>

    <script>
        // --- PIN Security Lock ---
        let isTerminalUnlocked = false;
        function checkPinLock() {
            const overlay = document.getElementById('pinLockOverlay');
            if (!overlay) return;
            if (!isTerminalUnlocked) {
                overlay.style.display = 'flex';
                setTimeout(() => {
                    const inp = document.getElementById('pinLockInput');
                    if (inp) inp.focus();
                }, 100);
            } else {
                overlay.style.display = 'none';
            }
        }

        async function verifyPinLock() {
            const inp = document.getElementById('pinLockInput');
            const err = document.getElementById('pinLockErr');
            const pin = (inp ? inp.value : '').trim();
            if (!pin) {
                err.innerText = 'Please enter your PIN.';
                return;
            }
            try {
                const res = await fetch('/api/verify-pin', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ pin })
                });
                const data = await res.json();
                if (data.success) {
                    isTerminalUnlocked = true;
                    document.getElementById('pinLockOverlay').style.display = 'none';
                    err.innerText = '';
                    if (inp) inp.value = '';
                } else {
                    err.innerText = data.message || 'Incorrect PIN';
                    if (inp) { inp.value = ''; inp.focus(); }
                }
            } catch (e) {
                err.innerText = 'Connection error. Try again.';
            }
        }

        function lockTerminal() {
            isTerminalUnlocked = false;
            checkPinLock();
        }

        async function resetPinToDefault() {
            if (!confirm('Reset Security PIN back to 9220?')) return;
            try {
                const res = await fetch('/api/reset-pin', { method: 'POST' });
                const data = await res.json();
                alert(data.message || 'PIN reset to 9220!');
            } catch (e) {
                alert('Error resetting PIN.');
            }
        }

        async function changeSecurityPin() {
            const oldPin = prompt('Enter Old PIN:');
            if (oldPin === null) return;
            const newPin = prompt('Enter New PIN (4 to 8 digits):');
            if (newPin === null) return;
            try {
                const res = await fetch('/api/set-pin', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ old_pin: oldPin, new_pin: newPin })
                });
                const data = await res.json();
                alert(data.message || (data.success ? 'PIN updated!' : 'Failed'));
            } catch (e) {
                alert('Error updating PIN.');
            }
        }

        window.addEventListener('DOMContentLoaded', checkPinLock);

        function toggleTheme() {
            const body = document.body;
            const btn = document.getElementById('themeToggleBtn');
            if (body.classList.contains('light-mode')) {
                body.classList.remove('light-mode');
                btn.innerText = '🌙 Dark Mode';
                localStorage.setItem('theme', 'dark');
            } else {
                body.classList.add('light-mode');
                btn.innerText = '☀️ Light Mode';
                localStorage.setItem('theme', 'light');
            }
        }
        if (localStorage.getItem('theme') === 'light') {
            document.body.classList.add('light-mode');
            document.getElementById('themeToggleBtn').innerText = '☀️ Light Mode';
        }

        let allStocksPayload = { india: [], us: [], active_bot_symbol: 'BANKBEES' };
        let customLookupList = [];
        let activeTab = 'ALL';

        function setMarketTab(tab, btn) {
            activeTab = tab;
            document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
            if (btn) btn.classList.add('active');
            renderStocks();
        }

        function buildStockCard(st, activeBotSym) {
            const isUS = st.market === 'US';
            const curr = isUS ? '$' : '₹';
            const isUp = st.trend === 'UP';
            const clr = isUp ? 'var(--neon-green)' : 'var(--neon-red)';
            const bg = isUp ? 'rgba(16,185,129,0.15)' : 'rgba(244,63,94,0.15)';
            const arrow = isUp ? '▲' : '▼';
            const sign = st.pct_change >= 0 ? '+' : '';
            const isBotTarget = !isUS && st.symbol === activeBotSym;
            const mktTag = isUS ? 'US' : 'NSE';
            const apiSym = isUS ? ('US:' + st.symbol) : st.symbol;

            return `
                <div class="stock-card ${isBotTarget ? 'bot-active' : ''} ${isUS ? 'us-card' : ''}" onclick="openStockChart('${apiSym}', '${st.symbol}', '${st.market}', ${st.ltp})">
                    <div class="stock-top">
                        <div>
                            <div class="stock-sym" style="font-size:14px; font-weight:800; line-height:1.3;">
                                <span>${st.name}</span>
                                ${isBotTarget ? '<span class="bot-badge">⚡ BOT TARGET</span>' : ''}
                            </div>
                            <div class="stock-name" style="font-family:'JetBrains Mono',monospace; color:var(--neon-blue); font-weight:700; font-size:11px;" title="${st.symbol}">${st.symbol}</div>
                        </div>
                        <span class="cat-badge ${isUS ? 'us-badge' : ''}">${mktTag} &bull; ${st.category}</span>
                    </div>
                    <div class="stock-mid">
                        <div class="stock-ltp">${curr}${Number(st.ltp).toLocaleString(isUS ? 'en-US' : 'en-IN', {minimumFractionDigits: 2, maximumFractionDigits: 2})}</div>
                        <span class="trend-pill" style="color:${clr}; background:${bg};">${arrow} ${sign}${Number(st.pct_change).toFixed(2)}%</span>
                    </div>
                    <div class="stock-foot">
                        <span>H: ${curr}${Number(st.day_high).toFixed(2)}</span>
                        <span>L: ${curr}${Number(st.day_low).toFixed(2)}</span>
                        <span>Prev: ${curr}${Number(st.prev_close).toFixed(2)}</span>
                    </div>
                </div>
            `;
        }

        function renderStocks() {
            const q = (document.getElementById('filterInput').value || '').trim().toUpperCase();
            const activeBotSym = allStocksPayload.active_bot_symbol || 'BANKBEES';

            const filterFn = (st) => !q || st.symbol.toUpperCase().includes(q) || (st.name || '').toUpperCase().includes(q) || (st.category || '').toUpperCase().includes(q);
            const inList = (allStocksPayload.india || []).filter(filterFn);
            const usList = (allStocksPayload.us || []).filter(filterFn);

            document.getElementById('indiaSection').style.display = (activeTab === 'ALL' || activeTab === 'IN') ? 'block' : 'none';
            document.getElementById('usSection').style.display = (activeTab === 'ALL' || activeTab === 'US') ? 'block' : 'none';

            document.getElementById('indiaCountBadge').innerText = `${inList.length} Stocks`;
            document.getElementById('usCountBadge').innerText = `${usList.length} Stocks`;

            document.getElementById('indiaStocksGrid').innerHTML = inList.length
                ? inList.map(s => buildStockCard(s, activeBotSym)).join('')
                : '<div style="color:var(--text-dim); padding:16px;">No matching Indian stocks found.</div>';

            document.getElementById('usStocksGrid').innerHTML = usList.length
                ? usList.map(s => buildStockCard(s, activeBotSym)).join('')
                : '<div style="color:var(--text-dim); padding:16px;">No matching US stocks found.</div>';

            if (customLookupList.length > 0) {
                document.getElementById('customLookupContainer').style.display = 'block';
                document.getElementById('customStocksGrid').innerHTML = customLookupList.map(s => buildStockCard(s, activeBotSym)).join('');
            }
        }

        async function loadAllStocks(force = false) {
            try {
                const res = await fetch(`/api/stocks?force=${force ? 'true' : 'false'}`);
                const data = await res.json();
                allStocksPayload = data;
                document.getElementById('lastUpdatedLbl').innerText = data.updated_at || '--';
                renderStocks();
            } catch (e) {
                console.error('Stocks fetch failed:', e);
            }
        }

        async function lookupAnyStock() {
            const inp = document.getElementById('lookupSymbolInput');
            const mkt = document.getElementById('lookupMarket').value;
            const sym = (inp.value || '').trim().toUpperCase();
            if (!sym) return;
            try {
                const res = await fetch(`/api/stock-lookup?symbol=${encodeURIComponent(sym)}&market=${encodeURIComponent(mkt)}`);
                const data = await res.json();
                if (data && data.found && data.stock) {
                    customLookupList = [data.stock, ...customLookupList.filter(x => x.yf_symbol !== data.stock.yf_symbol)].slice(0, 8);
                    inp.value = '';
                    renderStocks();
                } else {
                    alert(data.message || `Could not find ticker: ${sym}`);
                }
            } catch (e) {
                alert('Lookup failed: ' + e.message);
            }
        }

        loadAllStocks(false);
        setInterval(() => loadAllStocks(false), 10000);

        // Candlestick Chart Modal on /stocks
        let chartApiSym = 'BANKBEES';
        let chartDisplaySym = 'BANKBEES';
        let chartMarket = 'IN';
        let chartCurr = '₹';
        let chartTimeframe = '1D';
        let isTvMode = false;
        let candleDataset = [];
        let hoverCandleIdx = -1;
        let mouseCanvasX = -1;

        function openStockChart(apiSym, displaySym, market, price) {
            chartApiSym = apiSym;
            chartDisplaySym = displaySym;
            chartMarket = market;
            chartCurr = market === 'US' ? '$' : '₹';
            document.getElementById('chartModalSymbolTitle').innerText = displaySym;
            document.getElementById('chartModalExchange').innerText = market === 'US' ? 'US NASDAQ / NYSE' : 'NSE INDIA';
            document.getElementById('chartModalLivePrice').innerText = chartCurr + Number(price).toLocaleString(market === 'US' ? 'en-US' : 'en-IN', {minimumFractionDigits: 2});
            document.getElementById('chartModalOverlay').classList.add('open');
            isTvMode = false;
            document.getElementById('chartCanvasWrapper').style.display = 'block';
            document.getElementById('chartTradingViewWrapper').style.display = 'none';
            document.getElementById('btnToggleTvView').innerText = '📊 TradingView Live';
            candleDataset = [];
            hoverCandleIdx = -1;
            setTimeout(resizeCanvasAndDraw, 30);
            loadModalCandles(apiSym, chartTimeframe, price);
        }

        function closeChartModal(e) {
            if (e) e.stopPropagation();
            document.getElementById('chartModalOverlay').classList.remove('open');
            document.getElementById('chartTooltip').style.display = 'none';
            hoverCandleIdx = -1;
        }

        function setChartTimeframe(tf, btn) {
            chartTimeframe = tf;
            document.querySelectorAll('.btn-tf').forEach(b => b.classList.remove('active'));
            if (btn) btn.classList.add('active');
            candleDataset = [];
            hoverCandleIdx = -1;
            drawCandles();
            loadModalCandles(chartApiSym, tf, 0);
        }

        function toggleTradingViewMode() {
            isTvMode = !isTvMode;
            const canvasWrap = document.getElementById('chartCanvasWrapper');
            const tvWrap = document.getElementById('chartTradingViewWrapper');
            const btn = document.getElementById('btnToggleTvView');
            if (isTvMode) {
                canvasWrap.style.display = 'none';
                tvWrap.style.display = 'block';
                btn.innerText = '🕯️ Candlestick View';
                const tvSym = chartMarket === 'US' ? chartDisplaySym : ('BSE:' + chartDisplaySym);
                tvWrap.innerHTML = `<iframe src="https://s.tradingview.com/widgetembed/?symbol=${tvSym}&interval=5&theme=dark&style=1&timezone=Asia%2FKolkata&withdateranges=1&hide_side_toolbar=0&allow_symbol_change=1&save_image=0" style="width:100%; height:100%; border:none;"></iframe>`;
            } else {
                canvasWrap.style.display = 'block';
                tvWrap.style.display = 'none';
                btn.innerText = '📊 TradingView Live';
                resizeCanvasAndDraw();
            }
        }

        async function loadModalCandles(apiSym, tf, basePrice) {
            candleDataset = [];
            try {
                const res = await fetch(`/api/candles?symbol=${encodeURIComponent(apiSym)}&tf=${encodeURIComponent(tf)}`);
                const payload = await res.json();
                if (payload && Array.isArray(payload.candles) && payload.candles.length > 0) {
                    candleDataset = payload.candles.map(c => ({
                        time: new Date(c.time),
                        open: Number(c.open),
                        high: Number(c.high),
                        low: Number(c.low),
                        close: Number(c.close)
                    }));
                } else if (basePrice > 0) {
                    candleDataset = [{ time: new Date(), open: basePrice, high: basePrice, low: basePrice, close: basePrice }];
                }
            } catch (e) {
                console.warn('Candles load error:', e);
                if (basePrice > 0) {
                    candleDataset = [{ time: new Date(), open: basePrice, high: basePrice, low: basePrice, close: basePrice }];
                }
            }
            setTimeout(resizeCanvasAndDraw, 40);
        }

        function resizeCanvasAndDraw() {
            const canvas = document.getElementById('candlestickCanvas');
            const wrapper = document.getElementById('chartCanvasWrapper');
            if (!canvas || !wrapper) return;
            const dpr = window.devicePixelRatio || 1;
            canvas.width = wrapper.clientWidth * dpr;
            canvas.height = wrapper.clientHeight * dpr;
            drawCandles();
        }

        function drawCandles() {
            const canvas = document.getElementById('candlestickCanvas');
            if (!canvas) return;
            const ctx = canvas.getContext('2d');
            const dpr = window.devicePixelRatio || 1;
            const W = canvas.width, H = canvas.height;
            ctx.clearRect(0, 0, W, H);
            if (!candleDataset.length) {
                ctx.fillStyle = '#94a3b8';
                ctx.font = `${14 * dpr}px 'Plus Jakarta Sans', sans-serif`;
                ctx.textAlign = 'center';
                ctx.fillText('Loading live market chart...', W / 2, H / 2);
                return;
            }

            let minP = Infinity, maxP = -Infinity;
            candleDataset.forEach(c => { if (c.low < minP) minP = c.low; if (c.high > maxP) maxP = c.high; });
            const pRange = maxP - minP || (maxP * 0.01) || 1;
            const padTop = 30 * dpr, padBottom = 35 * dpr, padRight = 80 * dpr;
            const chartH = H - padTop - padBottom, chartW = W - padRight;
            const getY = p => padTop + (1 - (p - minP) / pRange) * chartH;

            ctx.strokeStyle = 'rgba(255,255,255,0.06)';
            ctx.lineWidth = 1 * dpr;
            ctx.fillStyle = '#94a3b8';
            ctx.font = `${10 * dpr}px 'JetBrains Mono', monospace`;
            ctx.textAlign = 'left';
            for (let i = 0; i <= 5; i++) {
                const pl = minP + (pRange * (i / 5));
                const y = getY(pl);
                ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(chartW, y); ctx.stroke();
                ctx.fillText(chartCurr + pl.toFixed(2), chartW + (8 * dpr), y + (3 * dpr));
            }

            const n = candleDataset.length, slotW = chartW / n, candleW = Math.max(3 * dpr, slotW * 0.6);
            candleDataset.forEach((c, idx) => {
                const x = idx * slotW + slotW / 2;
                const clr = c.close >= c.open ? '#10b981' : '#f43f5e';
                const yO = getY(c.open), yC = getY(c.close), yH = getY(c.high), yL = getY(c.low);
                ctx.strokeStyle = clr; ctx.lineWidth = 1.2 * dpr;
                ctx.beginPath(); ctx.moveTo(x, yH); ctx.lineTo(x, yL); ctx.stroke();
                ctx.fillStyle = clr;
                ctx.fillRect(x - candleW / 2, Math.min(yO, yC), candleW, Math.max(2 * dpr, Math.abs(yC - yO)));
                if (idx % Math.max(1, Math.floor(n / 6)) === 0 || idx === n - 1) {
                    const ts = c.time.toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit', hour12: false });
                    ctx.fillStyle = '#64748b'; ctx.textAlign = 'center';
                    ctx.fillText(ts, x, H - (12 * dpr));
                }
            });

            // Segmented Green/Red Price Line (Green when up, Red when down)
            if (n >= 2) {
                ctx.lineWidth = 2 * dpr;
                ctx.lineCap = 'round';
                for (let i = 1; i < n; i++) {
                    const prev = candleDataset[i - 1];
                    const curr = candleDataset[i];
                    ctx.strokeStyle = curr.close >= prev.close ? '#10b981' : '#f43f5e';
                    ctx.beginPath();
                    ctx.moveTo((i - 1) * slotW + slotW / 2, getY(prev.close));
                    ctx.lineTo(i * slotW + slotW / 2, getY(curr.close));
                    ctx.stroke();
                }
            }

            if (hoverCandleIdx >= 0 && hoverCandleIdx < n && mouseCanvasX >= 0) {
                const hc = candleDataset[hoverCandleIdx];
                const x = hoverCandleIdx * slotW + slotW / 2, y = getY(hc.close);
                const isUpHover = hc.close >= hc.open;
                ctx.strokeStyle = 'rgba(248,250,252,0.35)';
                ctx.setLineDash([4 * dpr, 3 * dpr]); ctx.lineWidth = 1 * dpr;
                ctx.beginPath(); ctx.moveTo(x, padTop); ctx.lineTo(x, H - padBottom); ctx.stroke();
                ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(chartW, y); ctx.stroke();
                ctx.setLineDash([]);
                ctx.fillStyle = isUpHover ? '#059669' : '#e11d48'; ctx.fillRect(chartW, y - 9 * dpr, padRight, 18 * dpr);
                ctx.fillStyle = '#ffffff'; ctx.textAlign = 'left';
                ctx.fillText(chartCurr + hc.close.toFixed(2), chartW + 6 * dpr, y + 4 * dpr);
            }
        }

        const cw = document.getElementById('chartCanvasWrapper');
        cw.addEventListener('mousemove', e => {
            if (isTvMode || !candleDataset.length) return;
            const rect = cw.getBoundingClientRect();
            const mx = e.clientX - rect.left, my = e.clientY - rect.top;
            const dpr = window.devicePixelRatio || 1;
            const slotW = (cw.clientWidth - 75) / candleDataset.length;
            const idx = Math.floor(mx / slotW);
            if (idx >= 0 && idx < candleDataset.length) {
                hoverCandleIdx = idx; mouseCanvasX = mx * dpr;
                const c = candleDataset[idx];
                const ts = c.time.toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });
                document.getElementById('chartHoverTime').innerHTML = `🕒 <b>Time:</b> ${ts}`;
                document.getElementById('chartHoverOpen').innerHTML = `🟢 <b>Open:</b> ${chartCurr}${c.open.toFixed(2)}`;
                document.getElementById('chartHoverHigh').innerHTML = `🔺 <b>High:</b> ${chartCurr}${c.high.toFixed(2)}`;
                document.getElementById('chartHoverLow').innerHTML = `🔻 <b>Low:</b> ${chartCurr}${c.low.toFixed(2)}`;
                document.getElementById('chartHoverClose').innerHTML = `🏁 <b>Close:</b> ${chartCurr}${c.close.toFixed(2)}`;
                document.getElementById('chartHoverPriceNote').innerHTML = `📍 <b>Price:</b> ${chartCurr}${c.close.toFixed(2)}`;
                const tt = document.getElementById('chartTooltip');
                tt.style.display = 'block';
                tt.style.left = Math.min(rect.width - 200, mx + 15) + 'px';
                tt.style.top = Math.min(rect.height - 130, my + 15) + 'px';
                tt.innerHTML = `<div style="font-weight:800;color:#38bdf8;font-size:11px;margin-bottom:4px;">📅 ${ts}</div><div style="font-size:15px;font-weight:800;">${chartCurr}${c.close.toFixed(2)}</div><div style="font-size:11px;color:#94a3b8;margin-top:4px;">O: ${chartCurr}${c.open.toFixed(2)} | H: ${chartCurr}${c.high.toFixed(2)} | L: ${chartCurr}${c.low.toFixed(2)}</div>`;
            } else {
                hoverCandleIdx = -1;
                document.getElementById('chartTooltip').style.display = 'none';
            }
            drawCandles();
        });
        cw.addEventListener('mouseleave', () => {
            hoverCandleIdx = -1;
            document.getElementById('chartTooltip').style.display = 'none';
            drawCandles();
        });
        window.addEventListener('resize', () => {
            if (!isTvMode && document.getElementById('chartModalOverlay').classList.contains('open')) resizeCanvasAndDraw();
        });
    </script>
</body>
</html>
    """
