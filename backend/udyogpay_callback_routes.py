"""
UdyogPay Callback & Webhook Routes (Multi-Account)
Handles incoming server-to-server (S2S) notices from UdyogPay across accounts:
- Account 1: https://api.payflux.online/api/callback/udyogpay/payin
- Account 2: https://api.payflux.online/api/callback/udyogpay2/payin
- Account 3: https://api.payflux.online/api/callback/udyogpay3/payin
- Account 4: https://api.payflux.online/api/callback/udyogpay4/payin
- Account 5: https://api.payflux.online/api/callback/udyogpay5/payin

Verifies HMAC-SHA256 signatures per account, credits wallets idempotently,
and forwards payment confirmations to merchants in Nxtbanking format.
"""

import os
import json
import logging
from datetime import datetime
from flask import Blueprint, request, jsonify
from database import get_db_connection
from callback_forwarder import forward_payin_callback
from wallet_service import wallet_service

logger = logging.getLogger(__name__)

# Blueprints for all 5 UdyogPay endpoints
udyogpay_callback_bp = Blueprint('udyogpay_callback', __name__, url_prefix='/api/callback/udyogpay')
udyogpay2_callback_bp = Blueprint('udyogpay2_callback', __name__, url_prefix='/api/callback/udyogpay2')
udyogpay3_callback_bp = Blueprint('udyogpay3_callback', __name__, url_prefix='/api/callback/udyogpay3')
udyogpay4_callback_bp = Blueprint('udyogpay4_callback', __name__, url_prefix='/api/callback/udyogpay4')
udyogpay5_callback_bp = Blueprint('udyogpay5_callback', __name__, url_prefix='/api/callback/udyogpay5')


def get_log_file_path(account_key='udyogpay'):
    log_dir = os.path.join(os.path.dirname(__file__), 'logs')
    os.makedirs(log_dir, exist_ok=True)
    return os.path.join(log_dir, f'{account_key}_callbacks_{datetime.now().strftime("%Y%m%d")}.log')


def append_callback_log(msg, account_key='udyogpay'):
    try:
        log_file = get_log_file_path(account_key)
        with open(log_file, 'a', encoding='utf-8') as f:
            f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception as e:
        print(f"Error appending UdyogPay ({account_key}) callback log: {e}")


def process_udyogpay_transaction_success(cursor, txn, utr, pg_txn_id, source="webhook"):
    """
    Process SUCCESS transaction:
    - Update payin_transactions record
    - Credit merchant unsettled wallet (based on main amount)
    - Credit admin unsettled wallet with charges
    - Forward callback to merchant in Nxtbanking format
    """
    txn_id = txn['txn_id']
    merchant_id = txn['merchant_id']
    order_id = txn['order_id']
    main_amount = float(txn['amount'])
    net_amount = float(txn.get('net_amount') if txn.get('net_amount') is not None else main_amount)
    charge_amount = float(txn.get('charge_amount') or 0.0)
    saved_pg_txn_id = pg_txn_id or txn.get('pg_txn_id') or txn_id

    # Append note to remarks
    existing_remarks = txn.get('remarks') or ''
    note = f"UdyogPay confirmed (source: {source}), Processed as: ₹{main_amount:.2f}"
    updated_remarks = f"{existing_remarks} | {note}".strip(" |")

    # Update database record
    cursor.execute("""
        UPDATE payin_transactions
        SET status = 'SUCCESS',
            bank_ref_no = %s,
            pg_txn_id = %s,
            payment_mode = 'UPI',
            remarks = %s,
            completed_at = CASE WHEN completed_at IS NULL THEN NOW() ELSE completed_at END,
            updated_at = NOW()
        WHERE txn_id = %s
    """, (utr, saved_pg_txn_id, updated_remarks, txn_id))

    # Idempotent wallet credit
    cursor.execute("""
        SELECT COUNT(*) as count FROM merchant_wallet_transactions
        WHERE reference_id = %s AND txn_type = 'UNSETTLED_CREDIT'
    """, (txn_id,))

    already_credited = cursor.fetchone()['count'] > 0

    if not already_credited:
        # Credit merchant unsettled wallet
        cursor.execute("""
            UPDATE merchant_wallet
            SET unsettled_balance = unsettled_balance + %s, last_updated = NOW()
            WHERE merchant_id = %s
        """, (net_amount, merchant_id))

        if cursor.rowcount == 0:
            cursor.execute("""
                INSERT INTO merchant_wallet (merchant_id, balance, settled_balance, unsettled_balance)
                VALUES (%s, 0.00, 0.00, %s)
            """, (merchant_id, net_amount))

        cursor.execute("SELECT balance, unsettled_balance FROM merchant_wallet WHERE merchant_id = %s", (merchant_id,))
        w_res = cursor.fetchone()
        unsettled_now = float(w_res['unsettled_balance']) if w_res else net_amount

        wallet_txn_id = wallet_service.generate_txn_id('MWT')
        cursor.execute("""
            INSERT INTO merchant_wallet_transactions 
            (merchant_id, txn_id, txn_type, amount, balance_before, balance_after, description, reference_id)
            VALUES (%s, %s, 'UNSETTLED_CREDIT', %s, %s, %s, %s, %s)
        """, (
            merchant_id, wallet_txn_id, net_amount,
            unsettled_now - net_amount, unsettled_now,
            f"Payin credit for {order_id} via UdyogPay", txn_id
        ))

        # Credit admin unsettled wallet
        if charge_amount > 0:
            wallet_service.credit_admin_unsettled_wallet(
                admin_id='admin',
                amount=charge_amount,
                description=f"Payin charge for {order_id} via UdyogPay",
                reference_id=txn_id
            )

        append_callback_log(f"✓ Wallets credited for {txn_id}: Net=₹{net_amount}, Charge=₹{charge_amount}")
        print(f"[UdyogPay] ✓ Wallets credited for {txn_id}: Net=₹{net_amount}, Charge=₹{charge_amount}")

    # Forward callback to merchant in Nxtbanking format
    merchant_callback_url = txn.get('callback_url')
    if not merchant_callback_url:
        cursor.execute("SELECT payin_callback_url FROM merchant_callbacks WHERE merchant_id = %s", (merchant_id,))
        cb_row = cursor.fetchone()
        if cb_row and cb_row.get('payin_callback_url'):
            merchant_callback_url = cb_row['payin_callback_url']

    # Prevent routing loops
    if merchant_callback_url and ('api.payflux.online/api/callback' in merchant_callback_url or 'payflux.online/api/callback' in merchant_callback_url):
        merchant_callback_url = None

    if merchant_callback_url:
        effective_order_id = order_id
        if effective_order_id and (effective_order_id.startswith('UD_') or effective_order_id.startswith('SU_')):
            parts = effective_order_id.split('_')
            if len(parts) >= 4:
                effective_order_id = "_".join(parts[2:-1])

        # Merchant callback payload in Nxtbanking format
        merchant_callback_data = {
            'txn_id': txn_id,
            'order_id': effective_order_id,
            'status': 'SUCCESS',
            'amount': str(main_amount),
            'net_amount': str(net_amount),
            'charge_amount': str(charge_amount),
            'utr': utr,
            'pg_txn_id': saved_pg_txn_id,
            'payment_mode': 'UPI',
            'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        }

        append_callback_log(f"Forwarding payin callback in Nxtbanking format to: {merchant_callback_url}")
        print(f"[UdyogPay] Forwarding callback in Nxtbanking format to {merchant_callback_url}: {json.dumps(merchant_callback_data)}")
        fwd_res = forward_payin_callback(txn_id, merchant_id, merchant_callback_url, merchant_callback_data)
        append_callback_log(f"Forward result: {fwd_res}")


def sync_all_pending_udyogpay_transactions():
    """
    Cron / background task to reconcile pending UdyogPay transactions:
    Calls UdyogPay Status API for every INITIATED/PENDING transaction within the last 24h.
    On SUCCESS with UTR, credits wallet and forwards callback to merchant in Nxtbanking format.
    Automatically handles UdyogPay Account 1, 2, and 3.
    """
    from udyogpay_service import udyogpay_service

    conn = get_db_connection()
    if not conn:
        print("[UdyogPay Cron] Database connection failed")
        return {'success': False, 'message': 'Database connection failed'}

    updated_success = 0
    updated_failed = 0
    total_checked = 0

    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT txn_id, order_id, merchant_id, amount, status, pg_txn_id,
                       net_amount, charge_amount, remarks, callback_url, created_at, pg_partner
                FROM payin_transactions
                WHERE status IN ('INITIATED', 'PENDING')
                AND (pg_partner IN ('UDYOGPAY', 'UdyogPay', 'UDYOG', 'UD', 'UDYOGPAY2', 'UDYOGPAY3', 'UDYOGPAY4', 'UDYOGPAY5') OR txn_id LIKE 'UD_%')
                AND created_at > DATE_SUB(NOW(), INTERVAL 24 HOUR)
                ORDER BY created_at ASC
            """)

            pending_txns = cursor.fetchall()
            total_checked = len(pending_txns)

            for txn in pending_txns:
                txn_id = txn['txn_id']
                try:
                    status_res = udyogpay_service.check_payment_status(
                        txn_id,
                        merchant_id=txn.get('merchant_id'),
                        pg_partner=txn.get('pg_partner')
                    )
                    if not status_res.get('success'):
                        continue

                    status = status_res.get('status')
                    utr = status_res.get('utr') or ''
                    pg_id = status_res.get('udyogpay_txn_id') or txn.get('pg_txn_id') or ''

                    if status == 'SUCCESS' and utr:
                        process_udyogpay_transaction_success(cursor, txn, utr, pg_id, source="cron")
                        conn.commit()
                        updated_success += 1
                        print(f"[UdyogPay Cron] ✓ Updated {txn_id} to SUCCESS with UTR {utr}")

                    elif status == 'FAILED':
                        cursor.execute("""
                            UPDATE payin_transactions
                            SET status = 'FAILED', pg_txn_id = %s, completed_at = NOW(), updated_at = NOW()
                            WHERE txn_id = %s
                        """, (pg_id, txn_id))
                        conn.commit()
                        updated_failed += 1
                        print(f"[UdyogPay Cron] ✗ Updated {txn_id} to FAILED")

                except Exception as ex:
                    print(f"[UdyogPay Cron] Error checking {txn_id}: {ex}")

        return {
            'success': True,
            'total_checked': total_checked,
            'updated_success': updated_success,
            'updated_failed': updated_failed
        }

    finally:
        conn.close()


def generic_udyogpay_notice_handler(account_key='udyogpay'):
    """Generic notice handler for any of the UdyogPay accounts"""
    if request.method == 'GET':
        return jsonify({
            'status': 'OK',
            'account': account_key,
            'message': f'UdyogPay ({account_key}) callback listener is active and healthy',
            'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        }), 200

    raw_body = request.get_data()
    headers = dict(request.headers)
    append_callback_log(f"Incoming UdyogPay ({account_key}) notice: {raw_body.decode('utf-8', errors='ignore')}", account_key)

    from udyogpay_service import udyogpay_service

    # Verify signature for this specific account
    sig_valid, reason = udyogpay_service.verify_notice_signature(headers, raw_body, account_key=account_key)
    append_callback_log(f"Signature check ({account_key}): valid={sig_valid}, reason={reason}", account_key)

    if not sig_valid and reason not in ["ACCEPTED_NO_SECRET_CONFIGURED"]:
        return jsonify({'code': 'INVALID_SIGNATURE', 'error': reason}), 400

    payload = request.get_json(silent=True) or {}
    if not payload and raw_body:
        try:
            payload = json.loads(raw_body.decode('utf-8'))
        except Exception:
            pass

    merchant_order_id = str(payload.get('merchantOrderId') or '').strip()
    udyogpay_txn_id = str(payload.get('udyogpayTxnId') or '').strip()
    status_str = str(payload.get('status') or '').upper().strip()
    utr = str(payload.get('utr') or '').strip()

    if not merchant_order_id and not udyogpay_txn_id:
        return jsonify({'code': 'MISSING_FIELDS', 'error': 'merchantOrderId or udyogpayTxnId required'}), 400

    conn = get_db_connection()
    if not conn:
        return jsonify({'code': 'DB_ERROR', 'error': 'Database connection failed'}), 500

    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT txn_id, order_id, merchant_id, amount, status, pg_txn_id,
                       net_amount, charge_amount, remarks, callback_url
                FROM payin_transactions
                WHERE txn_id = %s OR order_id = %s OR pg_txn_id = %s
                ORDER BY created_at DESC
                LIMIT 1
            """, (merchant_order_id, merchant_order_id, udyogpay_txn_id))

            txn = cursor.fetchone()
            if not txn:
                append_callback_log(f"❌ Transaction not found for ref {merchant_order_id} / {udyogpay_txn_id}", account_key)
                return jsonify({'code': 'NOT_FOUND', 'error': 'Transaction not found'}), 404

            if status_str == 'SUCCESS' and txn['status'] != 'SUCCESS':
                process_udyogpay_transaction_success(cursor, txn, utr, udyogpay_txn_id, source=f"notice_{account_key}")
                conn.commit()

            elif status_str in ['FAILED', 'DROPPED'] and txn['status'] != 'FAILED':
                cursor.execute("""
                    UPDATE payin_transactions
                    SET status = 'FAILED', pg_txn_id = %s, completed_at = NOW(), updated_at = NOW()
                    WHERE txn_id = %s
                """, (udyogpay_txn_id, txn['txn_id']))
                conn.commit()

            return jsonify({
                'status': 'success',
                'account': account_key,
                'message': 'Notice processed successfully',
                'txn_id': txn['txn_id'],
                'status_applied': status_str
            }), 200

    finally:
        conn.close()


# -------------------------------------------------------------
# Account 1 Routes: /api/callback/udyogpay
# -------------------------------------------------------------
@udyogpay_callback_bp.route('/payin', methods=['POST', 'GET'])
@udyogpay_callback_bp.route('', methods=['POST', 'GET'])
@udyogpay_callback_bp.route('/', methods=['POST', 'GET'])
@udyogpay_callback_bp.route('/webhook', methods=['POST', 'GET'])
def udyogpay_webhook_listener():
    return generic_udyogpay_notice_handler(account_key='udyogpay')


@udyogpay_callback_bp.route('/cron', methods=['GET', 'POST'])
@udyogpay_callback_bp.route('/sync-pending', methods=['GET', 'POST'])
def udyogpay_cron_endpoint():
    result = sync_all_pending_udyogpay_transactions()
    return jsonify(result), 200


@udyogpay_callback_bp.route('/test', methods=['GET', 'POST'])
def udyogpay_test_endpoint():
    from udyogpay_service import udyogpay_service
    acc = udyogpay_service.accounts.get('udyogpay', {})
    return jsonify({
        'status': 'OK',
        'account': 'udyogpay',
        'name': acc.get('name'),
        'merchant_id': acc.get('merchant_id'),
        'client_id_configured': bool(acc.get('client_id')),
        'client_secret_configured': bool(acc.get('client_secret')),
        'notice_signing_secret_configured': bool(acc.get('notice_signing_secret')),
        'callback_url': 'https://api.payflux.online/api/callback/udyogpay/payin',
        'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    }), 200


# -------------------------------------------------------------
# Account 2 Routes: /api/callback/udyogpay2
# -------------------------------------------------------------
@udyogpay2_callback_bp.route('/payin', methods=['POST', 'GET'])
@udyogpay2_callback_bp.route('', methods=['POST', 'GET'])
@udyogpay2_callback_bp.route('/', methods=['POST', 'GET'])
@udyogpay2_callback_bp.route('/webhook', methods=['POST', 'GET'])
def udyogpay2_webhook_listener():
    return generic_udyogpay_notice_handler(account_key='udyogpay2')


@udyogpay2_callback_bp.route('/test', methods=['GET', 'POST'])
def udyogpay2_test_endpoint():
    from udyogpay_service import udyogpay_service
    acc = udyogpay_service.accounts.get('udyogpay2', {})
    return jsonify({
        'status': 'OK',
        'account': 'udyogpay2',
        'name': acc.get('name'),
        'merchant_id': acc.get('merchant_id'),
        'mapped_payflux_merchant_ids': acc.get('merchant_ids', []),
        'client_id_configured': bool(acc.get('client_id')),
        'client_secret_configured': bool(acc.get('client_secret')),
        'notice_signing_secret_configured': bool(acc.get('notice_signing_secret')),
        'callback_url': 'https://api.payflux.online/api/callback/udyogpay2/payin',
        'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    }), 200


# -------------------------------------------------------------
# Account 3 Routes: /api/callback/udyogpay3
# -------------------------------------------------------------
@udyogpay3_callback_bp.route('/payin', methods=['POST', 'GET'])
@udyogpay3_callback_bp.route('', methods=['POST', 'GET'])
@udyogpay3_callback_bp.route('/', methods=['POST', 'GET'])
@udyogpay3_callback_bp.route('/webhook', methods=['POST', 'GET'])
def udyogpay3_webhook_listener():
    return generic_udyogpay_notice_handler(account_key='udyogpay3')


@udyogpay3_callback_bp.route('/test', methods=['GET', 'POST'])
def udyogpay3_test_endpoint():
    from udyogpay_service import udyogpay_service
    acc = udyogpay_service.accounts.get('udyogpay3', {})
    return jsonify({
        'status': 'OK',
        'account': 'udyogpay3',
        'name': acc.get('name'),
        'merchant_id': acc.get('merchant_id'),
        'mapped_payflux_merchant_ids': acc.get('merchant_ids', []),
        'client_id_configured': bool(acc.get('client_id')),
        'client_secret_configured': bool(acc.get('client_secret')),
        'notice_signing_secret_configured': bool(acc.get('notice_signing_secret')),
        'callback_url': 'https://api.payflux.online/api/callback/udyogpay3/payin',
        'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    }), 200


# -------------------------------------------------------------
# Account 4 Routes: /api/callback/udyogpay4
# -------------------------------------------------------------
@udyogpay4_callback_bp.route('/payin', methods=['POST', 'GET'])
@udyogpay4_callback_bp.route('', methods=['POST', 'GET'])
@udyogpay4_callback_bp.route('/', methods=['POST', 'GET'])
@udyogpay4_callback_bp.route('/webhook', methods=['POST', 'GET'])
def udyogpay4_webhook_listener():
    return generic_udyogpay_notice_handler(account_key='udyogpay4')


@udyogpay4_callback_bp.route('/test', methods=['GET', 'POST'])
def udyogpay4_test_endpoint():
    from udyogpay_service import udyogpay_service
    acc = udyogpay_service.accounts.get('udyogpay4', {})
    return jsonify({
        'status': 'OK',
        'account': 'udyogpay4',
        'name': acc.get('name'),
        'merchant_id': acc.get('merchant_id'),
        'mapped_payflux_merchant_ids': acc.get('merchant_ids', []),
        'client_id_configured': bool(acc.get('client_id')),
        'client_secret_configured': bool(acc.get('client_secret')),
        'notice_signing_secret_configured': bool(acc.get('notice_signing_secret')),
        'callback_url': 'https://api.payflux.online/api/callback/udyogpay4/payin',
        'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    }), 200


# -------------------------------------------------------------
# Account 5 Routes: /api/callback/udyogpay5
# -------------------------------------------------------------
@udyogpay5_callback_bp.route('/payin', methods=['POST', 'GET'])
@udyogpay5_callback_bp.route('', methods=['POST', 'GET'])
@udyogpay5_callback_bp.route('/', methods=['POST', 'GET'])
@udyogpay5_callback_bp.route('/webhook', methods=['POST', 'GET'])
def udyogpay5_webhook_listener():
    return generic_udyogpay_notice_handler(account_key='udyogpay5')


@udyogpay5_callback_bp.route('/test', methods=['GET', 'POST'])
def udyogpay5_test_endpoint():
    from udyogpay_service import udyogpay_service
    acc = udyogpay_service.accounts.get('udyogpay5', {})
    return jsonify({
        'status': 'OK',
        'account': 'udyogpay5',
        'name': acc.get('name'),
        'merchant_id': acc.get('merchant_id'),
        'mapped_payflux_merchant_ids': acc.get('merchant_ids', []),
        'client_id_configured': bool(acc.get('client_id')),
        'client_secret_configured': bool(acc.get('client_secret')),
        'notice_signing_secret_configured': bool(acc.get('notice_signing_secret')),
        'callback_url': 'https://api.payflux.online/api/callback/udyogpay5/payin',
        'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    }), 200
