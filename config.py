import os
from pathlib import Path
from dotenv import load_dotenv

# Load .env if present
env_path = Path(__file__).parent / ".env"
if env_path.exists():
    load_dotenv(dotenv_path=env_path)

TRADING_MODE = os.getenv("TRADING_MODE", "PAPER").upper()  # PAPER or LIVE
TRADING_SYMBOL = os.getenv("TRADING_SYMBOL", "NIFTYBEES")
EXCHANGE = os.getenv("EXCHANGE", "NSE")
CAPITAL_PER_SLOT = float(os.getenv("CAPITAL_PER_SLOT", "10000.0"))

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

GROWW_API_KEY = os.getenv("GROWW_API_KEY", "")
GROWW_ACCESS_TOKEN = os.getenv("GROWW_ACCESS_TOKEN", "")

DASHBOARD_PORT = int(os.getenv("DASHBOARD_PORT", "8000"))
POLL_INTERVAL_SECONDS = float(os.getenv("POLL_INTERVAL_SECONDS", "1.0"))

# Grid Configuration according to Technical Blueprint:
# S1: -1.85% from Reference High, Target: +2.00%
# S2: -1.00% from S1 Buy, Target: +2.50%
# S3: -1.00% from S2 Buy, Target: +2.50%
# S4: -1.00% from S3 Buy, Target: +2.50%
# S5: -1.00% from S4 Buy, Target: +2.50%
SLOT_CONFIGS = {
    1: {"dip_pct": 1.89, "profit_target_pct": 2.00},
    2: {"dip_pct": 1.00, "profit_target_pct": 2.50},
    3: {"dip_pct": 1.00, "profit_target_pct": 2.50},
    4: {"dip_pct": 1.00, "profit_target_pct": 2.50},
    5: {"dip_pct": 1.00, "profit_target_pct": 2.50},
}
MAX_SLOTS = 5
