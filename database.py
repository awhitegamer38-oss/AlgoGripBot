import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional, List, Dict, Any

DB_PATH = Path(__file__).parent / "xolia_trading.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()

    # Table for grid slots (Slots 1 to 5)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS grid_slots (
            slot_id INTEGER PRIMARY KEY,
            status TEXT NOT NULL DEFAULT 'EMPTY',  -- 'EMPTY', 'ACTIVE'
            buy_price REAL,
            target_price REAL,
            quantity INTEGER DEFAULT 0,
            buy_order_id TEXT,
            buy_time TEXT,
            updated_at TEXT
        )
    """)

    # Populate 5 slots if not present
    for i in range(1, 6):
        cursor.execute("SELECT slot_id FROM grid_slots WHERE slot_id = ?", (i,))
        if not cursor.fetchone():
            cursor.execute(
                "INSERT INTO grid_slots (slot_id, status, updated_at) VALUES (?, 'EMPTY', ?)",
                (i, datetime.now().isoformat())
            )

    # Table for persistent settings & system state
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT,
            updated_at TEXT
        )
    """)

    # Default settings
    default_settings = {
        "trading_mode": "LIVE",
        "trading_symbol": "BANKBEES",
        "index_symbol": "BANK NIFTY",
        "exchange": "NSE",
        "capital_per_slot": "25000",
        "lots_per_slot": "1",          # Kitne lot ek baar mein buy honge
        "lot_size": "25",              # Ek lot mein kitne shares (e.g. 25 shares per lot)
        "groww_api_key": "",
        "groww_secret_key": "",
        "groww_access_token": "",
        "telegram_bot_token": "",
        "telegram_chat_id": "",
        "reference_high": "660.00",
        "liquid_parking_units": "0",
        "liquid_parking_limit": "999.99",
        "bot_created_date": "2026-11-16"
    }
    for k, v in default_settings.items():
        cursor.execute("SELECT key FROM app_settings WHERE key = ?", (k,))
        if not cursor.fetchone():
            cursor.execute(
                "INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)",
                (k, v, datetime.now().isoformat())
            )

    # Table for completed trades audit ledger
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS trade_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slot_id INTEGER,
            symbol TEXT,
            buy_price REAL,
            sell_price REAL,
            quantity INTEGER,
            pnl_amount REAL,
            pnl_percent REAL,
            buy_time TEXT,
            sell_time TEXT,
            sell_order_id TEXT
        )
    """)

    conn.commit()
    conn.close()

def clear_all_trade_data():
    """
    Clears all past trade history and resets all 5 grid slots to EMPTY.
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM trade_history")
    now_str = datetime.now().isoformat()
    cursor.execute("""
        UPDATE grid_slots
        SET status = 'EMPTY',
            buy_price = NULL,
            target_price = NULL,
            quantity = 0,
            buy_order_id = NULL,
            buy_time = NULL,
            updated_at = ?
    """, (now_str,))
    conn.commit()
    conn.close()

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def get_setting(key: str, default: Optional[str] = None) -> Optional[str]:
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT value FROM app_settings WHERE key = ?", (key,))
    row = cursor.fetchone()
    conn.close()
    if row and row[0] is not None:
        return row[0]
    return default

def set_setting(key: str, value: str):
    conn = get_db()
    cursor = conn.cursor()
    now_str = datetime.now().isoformat()
    cursor.execute("""
        INSERT INTO app_settings (key, value, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
    """, (key, str(value), now_str))
    conn.commit()
    conn.close()

def get_all_settings() -> Dict[str, str]:
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT key, value FROM app_settings")
    rows = cursor.fetchall()
    conn.close()
    return {r["key"]: r["value"] for r in rows}

def get_all_slots() -> List[Dict[str, Any]]:
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM grid_slots ORDER BY slot_id ASC")
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]

def set_slot_active(slot_id: int, buy_price: float, target_price: float, quantity: int, order_id: str):
    conn = get_db()
    cursor = conn.cursor()
    now_str = datetime.now().isoformat()
    cursor.execute("""
        UPDATE grid_slots
        SET status = 'ACTIVE',
            buy_price = ?,
            target_price = ?,
            quantity = ?,
            buy_order_id = ?,
            buy_time = ?,
            updated_at = ?
        WHERE slot_id = ?
    """, (buy_price, target_price, quantity, order_id, now_str, now_str, slot_id))
    conn.commit()
    conn.close()

def clear_slot(slot_id: int):
    conn = get_db()
    cursor = conn.cursor()
    now_str = datetime.now().isoformat()
    cursor.execute("""
        UPDATE grid_slots
        SET status = 'EMPTY',
            buy_price = NULL,
            target_price = NULL,
            quantity = 0,
            buy_order_id = NULL,
            buy_time = NULL,
            updated_at = ?
        WHERE slot_id = ?
    """, (now_str, slot_id))
    conn.commit()
    conn.close()

def record_closed_trade(slot_id: int, symbol: str, buy_price: float, sell_price: float,
                        quantity: int, buy_time: str, sell_order_id: str):
    pnl_amount = (sell_price - buy_price) * quantity
    pnl_percent = ((sell_price - buy_price) / buy_price) * 100.0 if buy_price else 0.0
    now_str = datetime.now().isoformat()

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO trade_history (slot_id, symbol, buy_price, sell_price, quantity, pnl_amount, pnl_percent, buy_time, sell_time, sell_order_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (slot_id, symbol, buy_price, sell_price, quantity, pnl_amount, pnl_percent, buy_time, now_str, sell_order_id))
    conn.commit()
    conn.close()

def get_all_trades() -> List[Dict[str, Any]]:
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM trade_history ORDER BY id DESC")
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]

init_db()
