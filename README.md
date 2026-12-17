# XOLIA / INTHRIAL GRIP ALGO — Automated Delivery Swing Trading Bot

Automated Python trading engine implementing the **5-Step Grid Accumulation Strategy** with CNC (Cash & Carry) delivery, zero stop-loss, Groww API order routing, real-time Telegram alerts, and an interactive Web Terminal Dashboard.

---

## 📌 Strategy Rules Matrix

| Grid Slot | Buy Trigger Condition | Sell Target Exit | Stop-Loss & Holding Mode |
|---|---|---|---|
| **Slot 1 (S1)** | **-1.85%** dip from Reference High | **+2.00%** gain above S1 Buy Price | No Stop-Loss • CNC Delivery Swing Hold |
| **Slot 2 (S2)** | **-1.00%** further dip below S1 Buy Price | **+2.50%** gain above S2 Buy Price | No Stop-Loss • CNC Delivery Swing Hold |
| **Slot 3 (S3)** | **-1.00%** further dip below S2 Buy Price | **+2.50%** gain above S3 Buy Price | No Stop-Loss • CNC Delivery Swing Hold |
| **Slot 4 (S4)** | **-1.00%** further dip below S3 Buy Price | **+2.50%** gain above S4 Buy Price | No Stop-Loss • CNC Delivery Swing Hold |
| **Slot 5 (S5)** | **-1.00%** further dip below S4 Buy Price | **+2.50%** gain above S5 Buy Price | Max Limit Reached • Halt New Buys |

---

## 📂 File Structure

```
xolia_trading_bot/
│
├── config.py             # Configuration parameters & grid thresholds
├── database.py           # SQLite state machine & trade history ledger
├── broker.py             # Broker abstraction (PaperBroker & GrowwBroker)
├── grid_engine.py        # 5-Slot grid logic, dip evaluation & target exits
├── telegram_notifier.py  # Telegram alert dispatcher (Buy, Sell, Daily PnL)
├── dashboard.py          # FastAPI web dashboard & CSV export endpoint
├── simulate_grid.py      # Sandbox simulation script for testing all 5 slots
├── main.py               # Main bot runner with IST market hours verification
├── requirements.txt      # Python dependencies
└── .env.example          # Sample environment variables
```

---

## 🚀 Quick Setup & Installation

### 1. Requirements Install Karein
```bash
pip install -r requirements.txt
```

### 2. Environment Variables (.env) Configure Karein
`copy .env.example .env` karein aur apni details fill karein:

```env
# Execution Mode: PAPER (Simulation) or LIVE (Real Orders)
TRADING_MODE=PAPER

# Target ETF or Stock (e.g. NIFTYBEES, GOLDBEES, RELIANCE)
TRADING_SYMBOL=NIFTYBEES
EXCHANGE=NSE

# Har slot mein kitne rupees invest karne hain
CAPITAL_PER_SLOT=10000

# Telegram Bot Alerts (@BotFather se token aur userinfobot se Chat ID)
TELEGRAM_BOT_TOKEN=123456789:ABCdefGhIJKlmNoPQRsTUVwxyZ
TELEGRAM_CHAT_ID=987654321

# Groww API (Sirf LIVE mode ke liye zaroori hai)
GROWW_API_KEY=your_groww_api_key
GROWW_ACCESS_TOKEN=your_groww_access_token

DASHBOARD_PORT=8000
POLL_INTERVAL_SECONDS=2
```

---

## 🧪 1. Sandbox Simulation Test (Paper Testing)
Pehelay sabhi 5 slots aur target exits ko simulate karke verify karein:
```bash
python simulate_grid.py
```
Yeh script automatically:
1. Reference High establish karegi.
2. Price dips create karegi (-1.85%, -1.0%, -1.0%, etc.) taake Slots 1 to 5 fill hon.
3. Max limit halt check karegi.
4. Target recovery (+2.5% / +2.0%) simulate karke slots ko exit karegi.
5. SQLite ledger aur PnL calculate karegi.

---

## 🖥️ 2. Bot ko Run Karna (With Live Dashboard)
```bash
python main.py
```
Is command ko run karte hi:
- **Terminal Web Dashboard**: [http://127.0.0.1:8000](http://127.0.0.1:8000) par live open ho jayega.
- **Real-time Monitoring**: LTP, Reference High, 5 Slots status, Unrealized PnL, Booked PnL show honge.
- **1-Click CSV Export**: Trade ledger ko CSV format mein export kar sakte hain.
- **Telegram Alerts**: Har Buy, Sell aur Daily Summary par instant Telegram alert aayega.

---

## ☁️ 3. Linux VPS 24/7 Cloud Deployment (systemd)
Market hours (09:15 AM – 03:30 PM IST) mein unattended run karne ke liye systemd service create karein:

```ini
# /etc/systemd/system/xolia-bot.service
[Unit]
Description=XOLIA Trading Bot Service
After=network.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/xolia_trading_bot
ExecStart=/usr/bin/python3 /home/ubuntu/xolia_trading_bot/main.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

Enable aur start karne ke liye:
```bash
sudo systemctl daemon-reload
sudo systemctl enable xolia-bot
sudo systemctl start xolia-bot
```
