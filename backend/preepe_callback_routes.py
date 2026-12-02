"""
Preepe Callback & Webhook Routes
Handles incoming server-to-server (S2S) payout notifications from Preepe,
updates payout_transactions, manages merchant wallet refunds on failure,
and forwards callbacks to merchants in Nxtbanking format.

Endpoint for Preepe configuration:
https://api.payflux.online/api/callback/preepe/payout
"""

import os
import json
import logging
from datetime import datetime
from flask import Blueprint, request, jsonify
from database import get_db_connection
from callback_forwarder import forward_payout_callback

logger = logging.getLogger(__name__)

preepe_callback_bp = Blueprint('preepe_callback', __name__, url_prefix='/api/callback')


def get_log_file_path():
    log_dir = os.path.join(os.path.dirname(__file__), 'logs')
    os.makedirs(log_dir, exist_ok=True)
    return os.path.join(log_dir, f'preepe_callbacks_{datetime.now().strftime("%Y%m%d")}.log')


def append_callback_log(msg):
    try:
        log_file = get_log_file_path()
        with open(log_file, 'a', encoding='utf-8') as f:
            f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception as e:
        print(f"Error appending Preepe callback log: {e}")


def forward_merchant_payout_callback(cursor, txn, mapped_status, utr='', message=''):
    """Forward payout callback to merchant in Nxtbanking format"""
    merchant_id = txn.get('merchant_id')
    if not merchant_id:
        return

    merchant_callback_url = txn.get('callback_url')
    if not merchant_callback_url:
        cursor.execute("SELECT payout_callback_url FROM merchant_callbacks WHERE merchant_id = %s", (merchant_id,))
        cb_row = cursor.fetchone()
        if cb_row and cb_row.get('payout_callback_url'):
            merchant_callback_url = cb_row['payout_callback_url']

    if not merchant_callback_url:
        return

    # Prevent loopbacks
    if 'api.payflux.online/api/callback' in merchant_callback_url or 'payflux.online/api/callback' in merchant_callback_url:
        return

    amount_val = float(txn['amount']) - float(txn.get('charge_amount') or 0.0)

    # Nxtbanking Payout Callback Format
    merchant_callback_data = {
        "txn_id": txn['txn_id'],
        "order_id": txn.get('order_id') or txn['txn_id'],
        "reference_id": txn.get('reference_id') or '',
        "amount": round(amount_val, 2),
        "status": mapped_status,
        "utr": utr or txn.get('utr', '') or '',
        "message": message or ("Payout Successful" if mapped_status == 'SUCCESS' else "Payout Failed")
    }

    append_callback_log(f"Forwarding payout callback in Nxtbanking format to {merchant_callback_url}: {json.dumps(merchant_callback_data)}")
    print(f"[Preepe] Forwarding payout callback in Nxtbanking format to: {merchant_callback_url}")
    fwd_res = forward_payout_callback(txn['txn_id'], merchant_id, merchant_callback_url, merchant_callback_data)
    append_callback_log(f"Forward result: {fwd_res}")


def process_preepe_payout_success(cursor, txn, utr, pg_txn_id, source="webhook"):
    """
    Process SUCCESS payout:
    - Update payout_transactions status to SUCCESS
    - Ensure wallet is debited if not yet debited
    - Forward callback to merchant in Nxtbanking format
    """
    txn_id = txn['txn_id']
    merchant_id = txn.get('merchant_id')
    saved_pg_txn_id = pg_txn_id or txn.get('pg_txn_id') or txn_id

    # If merchant payout, ensure wallet debit exists
    if merchant_id:
        cursor.execute("SELECT settled_balance FROM merchant_wallet WHERE merchant_id = %s FOR UPDATE", (merchant_id,))
        wallet_row = cursor.fetchone()

        if wallet_row:
            cursor.execute("""
                SELECT COUNT(*) as count FROM merchant_wallet_transactions
                WHERE reference_id = %s AND txn_type = 'DEBIT'
            """, (txn_id,))
            debit_count = cursor.fetchone()['count']

            if debit_count == 0:
                from wallet_service import WalletService
                wallet_svc = WalletService()
                wallet_svc.debit_merchant_wallet(
                    merchant_id=merchant_id,
                    amount=float(txn['amount']),
                    description=f"Payout completed {txn_id} via Preepe",
                    reference_id=txn_id
                )

    cursor.execute("""
        UPDATE payout_transactions
        SET status = 'SUCCESS',
            utr = %s,
            pg_txn_id = %s,
            completed_at = CASE WHEN completed_at IS NULL THEN NOW() ELSE completed_at END,
            updated_at = NOW()
        WHERE txn_id = %s
    """, (utr, saved_pg_txn_id, txn_id))

    append_callback_log(f"✓ Processed SUCCESS payout for {txn_id} (UTR: {utr}, Source: {source})")
    print(f"[Preepe] ✓ Processed SUCCESS payout for {txn_id} (UTR: {utr})")

    # Forward callback to merchant in Nxtbanking format
    forward_merchant_payout_callback(cursor, txn, 'SUCCESS', utr)


def process_preepe_payout_failed(cursor, txn, pg_txn_id, message="Payout Failed", source="webhook"):
    """
    Process FAILED payout:
    - Update payout_transactions status to FAILED
    - Refund merchant wallet if previously deducted
    - Forward callback to merchant in Nxtbanking format
    """
    txn_id = txn['txn_id']
    merchant_id = txn.get('merchant_id')
    saved_pg_txn_id = pg_txn_id or txn.get('pg_txn_id') or txn_id

    # Refund wallet if previously deducted
    if merchant_id:
        cursor.execute("SELECT settled_balance FROM merchant_wallet WHERE merchant_id = %s FOR UPDATE", (merchant_id,))
        wallet_row = cursor.fetchone()

        if wallet_row:
            cursor.execute("""
                SELECT COUNT(*) as count FROM merchant_wallet_transactions
                WHERE reference_id = %s AND txn_type = 'REFUND'
            """, (txn_id,))
            refund_count = cursor.fetchone()['count']

            cursor.execute("""
                SELECT COUNT(*) as count FROM merchant_wallet_transactions
                WHERE reference_id = %s AND txn_type = 'DEBIT'
            """, (txn_id,))
            debit_count = cursor.fetchone()['count']

            # If deducted and not yet refunded, refund immediately
            if debit_count > 0 and refund_count == 0:
                from wallet_service import WalletService
                wallet_svc = WalletService()
                wallet_svc.credit_merchant_wallet(
                    merchant_id=merchant_id,
                    amount=float(txn['amount']),
                    description=f"Refund for failed payout {txn_id} via Preepe",
                    reference_id=txn_id,
                    txn_type='REFUND'
                )
                append_callback_log(f"Refunded {txn['amount']} to merchant {merchant_id} for failed {txn_id}")

    cursor.execute("""
        UPDATE payout_transactions
        SET status = 'FAILED',
            pg_txn_id = %s,
            error_message = %s,
            completed_at = CASE WHEN completed_at IS NULL THEN NOW() ELSE completed_at END,
            updated_at = NOW()
        WHERE txn_id = %s
    """, (saved_pg_txn_id, message, txn_id))

    append_callback_log(f"✗ Processed FAILED payout for {txn_id} (Reason: {message}, Source: {source})")
    print(f"[Preepe] ✗ Processed FAILED payout for {txn_id}: {message}")

    # Forward callback to merchant in Nxtbanking format
    forward_merchant_payout_callback(cursor, txn, 'FAILED', utr='', message=message)


@preepe_callback_bp.route('/preepe/payout', methods=['POST', 'GET'])
@preepe_callback_bp.route('/preepe', methods=['POST', 'GET'])
@preepe_callback_bp.route('/preepe/', methods=['POST', 'GET'])
def preepe_payout_webhook():
    """
    Main S2S Webhook endpoint for Preepe Payout
    URL: https://api.payflux.online/api/callback/preepe/payout
    """
    if request.method == 'GET':
        return jsonify({
            'status': 'OK',
            'message': 'Preepe payout webhook listener is active',
            'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        }), 200

    raw_body = request.get_data()
    payload = request.get_json(silent=True) or {}
    if not payload and raw_body:
        try:
            payload = json.loads(raw_body.decode('utf-8'))
        except Exception:
            payload = {}

    append_callback_log(f"Incoming Preepe webhook: {json.dumps(payload)}")
    print(f"[Preepe Webhook] Payload: {json.dumps(payload)}")

    if not payload:
        return jsonify({'status': False, 'message': 'Empty payload'}), 400

    # Extract fields from Preepe callback structure:
    # {
    #   "event": "payout",
    #   "callback_data": {
    #     "status": true,
    #     "message": "Payout Success!",
    #     "data": {
    #       "txn_status": 1, // 0: Pending, 1: Success, 2: Failed
    #       "user_transaction_id": "PP_TXN_...",
    #       "transaction_id": "1871844335108961",
    #       "rrn": "AXIS0000123456788"
    #     }
    #   }
    # }
    cb_data = payload.get('callback_data') if isinstance(payload.get('callback_data'), dict) else payload
    status_flag = cb_data.get('status')
    msg = cb_data.get('message', '') or payload.get('message', '')

    data_obj = cb_data.get('data') if isinstance(cb_data.get('data'), dict) else cb_data

    user_transaction_id = str(
        data_obj.get('user_transaction_id') or
        cb_data.get('user_transaction_id') or
        payload.get('user_transaction_id') or
        ''
    ).strip()

    preepe_txn_id = str(
        data_obj.get('transaction_id') or
        cb_data.get('transaction_id') or
        payload.get('transaction_id') or
        ''
    ).strip()

    rrn = str(
        data_obj.get('rrn') or
        cb_data.get('rrn') or
        payload.get('rrn') or
        ''
    ).strip()

    txn_status_val = data_obj.get('txn_status', cb_data.get('txn_status', payload.get('txn_status')))

    if not user_transaction_id and not preepe_txn_id:
        append_callback_log(f"Ignoring callback: user_transaction_id / transaction_id missing in payload")
        return jsonify({'status': False, 'message': 'Missing user_transaction_id'}), 400

    # Determine status:
    # 1: Success, 2: Failed, 0: Pending
    status_str = str(txn_status_val).strip()
    if status_str == '1' or (status_flag is True and status_str not in ['2', '0']):
        mapped_status = 'SUCCESS'
    elif status_str == '2' or status_flag is False:
        mapped_status = 'FAILED'
    elif status_str == '0':
        mapped_status = 'PROCESSING'
    else:
        mapped_status = 'PROCESSING'

    conn = None
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'status': False, 'message': 'Database connection error'}), 500

        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT txn_id, merchant_id, amount, charge_amount, callback_url,
                       reference_id, order_id, utr, pg_txn_id, status
                FROM payout_transactions
                WHERE (txn_id = %s OR order_id = %s OR reference_id = %s OR pg_txn_id = %s)
                  AND pg_partner = 'PREEPE'
                ORDER BY created_at DESC LIMIT 1
            """, (user_transaction_id, user_transaction_id, user_transaction_id, preepe_txn_id or user_transaction_id))
            txn = cursor.fetchone()

            if not txn:
                # Also try without pg_partner constraint in case it was initiated with prefix PP_TXN_
                cursor.execute("""
                    SELECT txn_id, merchant_id, amount, charge_amount, callback_url,
                           reference_id, order_id, utr, pg_txn_id, status
                    FROM payout_transactions
                    WHERE txn_id = %s OR order_id = %s OR pg_txn_id = %s
                    ORDER BY created_at DESC LIMIT 1
                """, (user_transaction_id, user_transaction_id, preepe_txn_id or user_transaction_id))
                txn = cursor.fetchone()

            if not txn:
                append_callback_log(f"Transaction not found for {user_transaction_id} / {preepe_txn_id}")
                return jsonify({'status': False, 'message': 'Transaction not found'}), 404

            db_txn_id = txn['txn_id']

            # Already final success
            if txn['status'] == 'SUCCESS':
                if rrn and not txn.get('utr'):
                    cursor.execute("UPDATE payout_transactions SET utr = %s WHERE txn_id = %s", (rrn, db_txn_id))
                    conn.commit()
                return jsonify({'status': True, 'message': 'Already processed'}), 200

            # Already final failure
            if txn['status'] == 'FAILED' and mapped_status == 'FAILED':
                return jsonify({'status': True, 'message': 'Already marked failed'}), 200

            if mapped_status == 'SUCCESS':
                process_preepe_payout_success(cursor, txn, rrn, preepe_txn_id, source="webhook")
                conn.commit()
            elif mapped_status == 'FAILED':
                process_preepe_payout_failed(cursor, txn, preepe_txn_id, msg or "Payout failed", source="webhook")
                conn.commit()
            else:
                cursor.execute("""
                    UPDATE payout_transactions
                    SET pg_txn_id = %s, updated_at = NOW()
                    WHERE txn_id = %s
                """, (preepe_txn_id or db_txn_id, db_txn_id))
                conn.commit()

        return jsonify({'status': True, 'message': 'Callback processed successfully'}), 200

    except Exception as e:
        if conn:
            conn.rollback()
        append_callback_log(f"Error handling webhook: {e}")
        return jsonify({'status': False, 'message': str(e)}), 500

    finally:
        if conn:
            conn.close()


@preepe_callback_bp.route('/preepe/sync-pending', methods=['POST', 'GET'])
def preepe_sync_pending_payouts():
    """
    Sync all pending/processing Preepe payouts via checkStatus API
    """
    conn = None
    try:
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'message': 'Database error'}), 500

        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT txn_id, pg_txn_id
                FROM payout_transactions
                WHERE pg_partner = 'PREEPE'
                  AND status IN ('PENDING', 'PROCESSING')
                  AND created_at >= NOW() - INTERVAL 24 HOUR
                ORDER BY created_at DESC
                LIMIT 50
            """)
            pending_txns = cursor.fetchall()

        from preepe_service import preepe_service
        results = []
        for p in pending_txns:
            res = preepe_service.check_payout_status(p['txn_id'], p.get('pg_txn_id'))
            results.append({'txn_id': p['txn_id'], 'result': res})

        return jsonify({'success': True, 'synced_count': len(results), 'details': results}), 200

    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@preepe_callback_bp.route('/preepe/test', methods=['GET'])
def preepe_test_endpoint():
    """Diagnostic check for Preepe credentials and bank profiles"""
    from preepe_service import preepe_service
    profiles = preepe_service.get_bank_profiles(force_refresh=True)
    return jsonify({
        'status': 'OK',
        'gateway': 'PREEPE',
        'base_url': preepe_service.base_url,
        'client_id_configured': bool(preepe_service.client_id),
        'client_secret_configured': bool(preepe_service.client_secret),
        'bank_profiles_count': len(profiles),
        'sample_profiles': profiles[:5] if profiles else []
    }), 200
