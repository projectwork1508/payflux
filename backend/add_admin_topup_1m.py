#!/usr/bin/env python3
"""
Add ₹1,000,000.00 (10 Lakh) to Admin Top-Up Balance
----------------------------------------------------
Credits admin_wallet_transactions as a Manual Balance Adjustment so that:
- Admin available balance / top-up balance increases by ₹1,000,000.00
  (picked up by /api/wallet/admin/overview and /api/payout/admin/topup-fund)
- It does NOT insert into payin_transactions, payout_transactions, or fund_requests
  (so it never appears in Payin or Payout records).

Usage:
    python3 add_admin_topup_1m.py
    python3 add_admin_topup_1m.py --amount 1000000 --yes
"""

import argparse
import os
import sys
import uuid
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from database import get_db_connection


def resolve_admin_id(cursor):
    """Find a valid admin_id present in admin_users (required by FK constraint)."""
    cursor.execute("SELECT admin_id FROM admin_users WHERE admin_id = 'admin' LIMIT 1")
    row = cursor.fetchone()
    if row:
        return row['admin_id']

    cursor.execute("SELECT admin_id FROM admin_users WHERE is_active = 1 ORDER BY id ASC LIMIT 1")
    row = cursor.fetchone()
    if row:
        return row['admin_id']

    cursor.execute("SELECT admin_id FROM admin_users ORDER BY id ASC LIMIT 1")
    row = cursor.fetchone()
    return row['admin_id'] if row else None


def get_available_topup_balance(cursor):
    """Mirror /api/wallet/admin/overview & /api/payout/admin/topup-fund calculation."""
    cursor.execute("SELECT COALESCE(SUM(amount), 0) AS val FROM payin_transactions WHERE status = 'SUCCESS'")
    total_payin = Decimal(str(cursor.fetchone()['val']))

    cursor.execute("SELECT COALESCE(SUM(amount), 0) AS val FROM fund_requests WHERE status = 'APPROVED'")
    total_topup = Decimal(str(cursor.fetchone()['val']))

    cursor.execute("""
        SELECT COALESCE(SUM(amount), 0) AS val
        FROM merchant_wallet_transactions
        WHERE txn_type = 'DEBIT' AND description LIKE %s
    """, ('%fetched by admin%',))
    total_fetch = Decimal(str(cursor.fetchone()['val']))

    cursor.execute("SELECT COALESCE(SUM(amount), 0) AS val FROM settlement_transactions")
    total_settlements = Decimal(str(cursor.fetchone()['val']))

    cursor.execute("SELECT COALESCE(SUM(unsettled_balance), 0) AS val FROM admin_wallet")
    admin_unsettled = Decimal(str(cursor.fetchone()['val']))

    cursor.execute("""
        SELECT COALESCE(SUM(
            CASE
                WHEN txn_type = 'CREDIT' THEN amount
                WHEN txn_type = 'DEBIT' THEN -amount
                ELSE 0
            END
        ), 0) AS val
        FROM admin_wallet_transactions
        WHERE description LIKE '%Manual balance%'
           OR description LIKE '%Balance adjustment%'
           OR description LIKE '%Initial capital%'
    """)
    total_adjustments = Decimal(str(cursor.fetchone()['val']))

    overview_balance = total_payin + total_fetch + admin_unsettled - total_topup - total_settlements + total_adjustments
    topup_fund_available = total_payin + total_fetch - total_topup + total_adjustments
    return {
        'total_payin': total_payin,
        'total_fetch': total_fetch,
        'total_topup': total_topup,
        'total_settlements': total_settlements,
        'admin_unsettled': admin_unsettled,
        'total_adjustments': total_adjustments,
        'overview_balance': overview_balance,
        'topup_fund_available': topup_fund_available,
    }


def add_admin_topup_balance(amount_to_add: Decimal, auto_confirm: bool = False):
    print("=" * 70)
    print("ADD ADMIN TOP-UP BALANCE (NO PAYIN / PAYOUT ENTRY)")
    print("=" * 70)
    print(f"Amount to add: ₹{amount_to_add:,.2f}")

    conn = get_db_connection()
    if not conn:
        print("❌ Database connection failed. Check .env DB settings.")
        return False

    try:
        with conn.cursor() as cursor:
            admin_id = resolve_admin_id(cursor)
            if not admin_id:
                print("❌ No admin user found in admin_users table. Run setup_db.py first.")
                return False

            # Ensure admin_wallet row exists for this admin_id
            cursor.execute("""
                INSERT INTO admin_wallet (admin_id, main_balance, unsettled_balance, settled_balance)
                VALUES (%s, 0.00, 0.00, 0.00)
                ON DUPLICATE KEY UPDATE admin_id = admin_id
            """, (admin_id,))

            cursor.execute(
                "SELECT main_balance FROM admin_wallet WHERE admin_id = %s FOR UPDATE",
                (admin_id,)
            )
            wallet_row = cursor.fetchone()
            wallet_before = Decimal(str(wallet_row['main_balance'])) if wallet_row else Decimal('0.00')
            wallet_after = wallet_before + amount_to_add

            before_stats = get_available_topup_balance(cursor)
            print(f"\nAdmin ID (from admin_users): {admin_id}")
            print(f"Current Overview Balance   : ₹{before_stats['overview_balance']:,.2f}")
            print(f"Current Top-Up Available   : ₹{before_stats['topup_fund_available']:,.2f}")
            print(f"Projected Top-Up Available : ₹{(before_stats['topup_fund_available'] + amount_to_add):,.2f}")

            if not auto_confirm:
                confirm = input(f"\nProceed to add ₹{amount_to_add:,.2f} to admin top-up balance? (yes/no): ").strip().lower()
                if confirm not in ('y', 'yes'):
                    conn.rollback()
                    print("❌ Operation cancelled.")
                    return False

            txn_id = f"ADM_TOPUP_{uuid.uuid4().hex[:12].upper()}"
            description = f"Manual balance adjustment - Added ₹{amount_to_add:,.2f} for admin top-up"

            # Insert into admin_wallet_transactions (ONLY — never payin_transactions or payout_transactions)
            cursor.execute("""
                INSERT INTO admin_wallet_transactions (
                    admin_id, txn_id, wallet_type, txn_type,
                    amount, balance_before, balance_after,
                    description, reference_id, created_at
                ) VALUES (
                    %s, %s, 'MAIN', 'CREDIT',
                    %s, %s, %s,
                    %s, %s, NOW()
                )
            """, (
                admin_id, txn_id,
                float(amount_to_add), float(wallet_before), float(wallet_after),
                description, txn_id
            ))

            # Keep admin_wallet.main_balance synchronized too
            cursor.execute("""
                UPDATE admin_wallet
                SET main_balance = %s, last_updated = NOW()
                WHERE admin_id = %s
            """, (float(wallet_after), admin_id))

            conn.commit()

            after_stats = get_available_topup_balance(cursor)
            print("\n" + "=" * 70)
            print("✓ ADMIN TOP-UP BALANCE ADDED SUCCESSFULLY")
            print("=" * 70)
            print(f"Transaction ID           : {txn_id}")
            print(f"New Overview Balance     : ₹{after_stats['overview_balance']:,.2f}")
            print(f"New Top-Up Available     : ₹{after_stats['topup_fund_available']:,.2f}")
            print(f"PayIN Total (unchanged)  : ₹{after_stats['total_payin']:,.2f}")
            print("=" * 70)
            return True

    except Exception as e:
        conn.rollback()
        print(f"❌ Error adding admin top-up balance: {e}")
        import traceback
        traceback.print_exc()
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Add top-up balance to admin wallet without affecting payin/payout records.')
    parser.add_argument('--amount', type=str, default='1000000.00', help='Amount to add (default: 1000000.00)')
    parser.add_argument('--yes', '-y', action='store_true', help='Skip confirmation prompt')
    args = parser.parse_args()

    amt = Decimal(args.amount).quantize(Decimal('0.01'))
    if amt <= 0:
        print("❌ Amount must be greater than 0")
        sys.exit(1)

    ok = add_admin_topup_balance(amt, auto_confirm=args.yes)
    sys.exit(0 if ok else 1)
