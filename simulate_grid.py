"""
XOLIA / INTHRIAL GRIP ALGO — Phase 5 Sandbox Validation & Simulation Script
Simulates realistic market price dips and target recoveries to test:
- 5-Step sequential accumulation
- Order sizing and execution
- Max limit halt
- Independent target profit booking
- Database state persistence & CSV ledger
"""

import time
import database as db
from broker import PaperBroker
from telegram_notifier import TelegramNotifier
from grid_engine import GridEngine

def run_simulation():
    print("==================================================")
    print("   RUNNING XOLIA 5-SLOT GRID SIMULATION TEST      ")
    print("==================================================")

    # 1. Reset DB for clean test
    for i in range(1, 6):
        db.clear_slot(i)
    db.set_state("reference_high", "0.0")

    broker = PaperBroker(initial_balance=100000.0, simulated_ltp=250.0)
    notifier = TelegramNotifier()  # Console fallback if token empty
    engine = GridEngine(symbol="NIFTYBEES", broker=broker, notifier=notifier)

    # Simulated Market Sequence:
    # 1. High established at 250.00
    # 2. Dip -1.85% -> 245.37 (Triggers S1)
    # 3. Dip further -1.0% -> 242.92 (Triggers S2)
    # 4. Dip further -1.0% -> 240.49 (Triggers S3)
    # 5. Dip further -1.0% -> 238.08 (Triggers S4)
    # 6. Dip further -1.0% -> 235.70 (Triggers S5)
    # 7. Price bounces up to 241.60 (+2.5% on S5, triggers S5 target exit)
    # 8. Price bounces up to 250.30 (+2.0% on S1, triggers S1 target exit)

    sim_steps = [
        {"desc": "Establish Reference High", "price": 250.00},
        {"desc": "Minor fluctuation", "price": 248.00},
        {"desc": "Dip to S1 Trigger (-1.85%)", "price": 245.30},
        {"desc": "Dip to S2 Trigger (-1.00% below S1)", "price": 242.80},
        {"desc": "Dip to S3 Trigger (-1.00% below S2)", "price": 240.30},
        {"desc": "Dip to S4 Trigger (-1.00% below S3)", "price": 237.80},
        {"desc": "Dip to S5 Trigger (-1.00% below S4)", "price": 235.40},
        {"desc": "Severe dip beyond S5 (Max Limit Check)", "price": 232.00},
        {"desc": "Recovery: S5 Target Hit (+2.5%)", "price": 241.30},
        {"desc": "Recovery: S4 Target Hit (+2.5%)", "price": 243.80},
        {"desc": "Full Recovery: S1 Target Hit (+2.0%)", "price": 250.50},
    ]

    for step in sim_steps:
        print(f"\n---> [SIMULATION EVENT]: {step['desc']} | Price: ₹{step['price']:.2f}")
        broker.set_simulated_ltp(step["price"])
        telemetry = engine.evaluate_tick(step["price"])

        # Display active slots
        active = [s for s in db.get_all_slots() if s['status'] == 'ACTIVE']
        print(f"Active Slots ({len(active)}/5):")
        for s in active:
            print(f"  • Slot {s['slot_id']}: Buy ₹{s['buy_price']:.2f} | Target ₹{s['target_price']:.2f} | Qty {s['quantity']}")

        time.sleep(0.5)

    print("\n==================================================")
    print("   SIMULATION COMPLETE - TRADE AUDIT LEDGER       ")
    print("==================================================")
    trades = db.get_all_trades()
    total_profit = 0.0
    for t in trades:
        total_profit += t['pnl_amount']
        print(f"Trade #{t['id']} | Slot {t['slot_id']} | Buy: ₹{t['buy_price']:.2f} -> Exit: ₹{t['sell_price']:.2f} | PnL: +₹{t['pnl_amount']:.2f} (+{t['pnl_percent']:.2f}%)")

    print(f"\nTotal Booked Profit: +₹{total_profit:.2f}")
    print(f"Final Broker Cash Balance: ₹{broker.get_available_balance():.2f}")

if __name__ == "__main__":
    run_simulation()
