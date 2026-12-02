#!/usr/bin/env python3
"""
Cron Job: Check Pending UdyogPay Payin Transactions
Reconciles pending UdyogPay transactions against the UdyogPay Status API.
If received SUCCESS and UTR, credits wallets and forwards callback to merchant in Nxtbanking format.

Usage:
    python cron_check_udyogpay_payins.py

Crontab Entry (runs every 2 minutes):
    */2 * * * * cd /var/www/payflux/payflux/backend && /var/www/payflux/payflux/backend/venv/bin/python3 cron_check_udyogpay_payins.py >> logs/cron_udyogpay.log 2>&1
"""

import sys
import os
from datetime import datetime

# Add parent directory to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from udyogpay_callback_routes import sync_all_pending_udyogpay_transactions

def main():
    print("=" * 80)
    print(f"CRON JOB: Check Pending UdyogPay Payins - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 80)

    try:
        res = sync_all_pending_udyogpay_transactions()
        print(f"Result: {res}")
    except Exception as e:
        print(f"❌ Error running UdyogPay cron reconciliation: {e}")
        import traceback
        traceback.print_exc()

    print(f"Finished at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")

if __name__ == '__main__':
    main()
