"""
TechPayOne Callback & Webhook Routes
Handles incoming server-to-server (S2S) payout notifications from TechPayOne,
updates payout_transactions, manages merchant wallet refunds on failure,
and forwards callbacks to merchants in Nxtbanking format.

Endpoint for TechPayOne configuration:
https://api.payflux.online/api/callback/techpayone/payout
"""

import os
import json
import logging
from datetime import datetime
from flask import Blueprint, request, jsonify
from database import get_db_connection
from callback_forwarder import forward_payout_callback

logger = logging.getLogger(__name__)

techpayone_callback_bp = Blueprint('techpayone_callback', __name__, url_prefix='/api/callback')


def get_log_file_path():
    log_dir = os.path.join(os.path.dirname(__file__), 'logs')
    os.makedirs(log_dir, exist_ok=True)
    return os.path.join(log_dir, f'techpayone_callbacks_{datetime.now().strftime("%Y%m%d")}.log')


def append_callback_log(msg):
    try:
        log_file = get_log_file_path()
        with open(log_file, 'a', encoding='utf-8') as f:
            f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception as e:
        print(f"Error appending TechPayOne callback log: {e}")


def process_techpayone_payout_success(cursor, txn, utr, pg_txn_id, source="webhook"):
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
                    description=f"Payout completed {txn_id} via TechPayOne",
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
    print(f"[TechPayOne] ✓ Processed SUCCESS payout for {txn_id} (UTR: {utr})")

    # Forward callback to merchant in Nxtbanking format
    forward_merchant_payout_callback(cursor, txn, 'SUCCESS', utr)


def process_techpayone_payout_failed(cursor, txn, pg_txn_id, message="Payout Failed", source="webhook"):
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
            cursor.execute("SELECT COUNT(*) as count FROM merchant_wallet_transactions WHERE reference_id = %s AND txn_type = 'DEBIT'", (txn_id,))
            debit_count = cursor.fetchone()['count']
            cursor.execute("SELECT COUNT(*) as count FROM merchant_wallet_transactions WHERE reference_id = %s AND txn_type = 'CREDIT'", (txn_id,))
            credit_count = cursor.fetchone()['count']

            if debit_count > 0 and credit_count == 0:
                from wallet_service import WalletService
                wallet_svc = WalletService()
                total_deduction = float(txn['amount'])
                wallet_svc.credit_merchant_wallet(
                    merchant_id=merchant_id,
                    amount=total_deduction,
                    description=f"Refund for failed payout {txn_id} via TechPayOne",
                    reference_id=txn_id
                )
                append_callback_log(f"✓ Refunded ₹{total_deduction} to merchant {merchant_id} for failed payout {txn_id}")
                print(f"[TechPayOne] ✓ Refunded ₹{total_deduction} to merchant {merchant_id} for failed payout {txn_id}")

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
    print(f"[TechPayOne] ✗ Processed FAILED payout for {txn_id} (Reason: {message})")

    # Forward callback to merchant in Nxtbanking format
    forward_merchant_payout_callback(cursor, txn, 'FAILED', utr='', message=message)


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
    print(f"[TechPayOne] Forwarding payout callback in Nxtbanking format to: {merchant_callback_url}")
    fwd_res = forward_payout_callback(txn['txn_id'], merchant_id, merchant_callback_url, merchant_callback_data)
    append_callback_log(f"Forward result: {fwd_res}")


@techpayone_callback_bp.route('/techpayone/payout', methods=['POST', 'GET'])
@techpayone_callback_bp.route('/techpayone', methods=['POST', 'GET'])
@techpayone_callback_bp.route('/techpayone/', methods=['POST', 'GET'])
def techpayone_payout_webhook():
    """
    Main S2S Webhook endpoint for TechPayOne Payout
    URL: https://api.payflux.online/api/callback/techpayone/payout
    """
    if request.method == 'GET':
        return jsonify({
            'status': 'OK',
            'message': 'TechPayOne payout webhook listener is active',
            'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        }), 200

    raw_body = request.get_data()
    payload = request.get_json(silent=True) or {}
    if not payload and raw_body:
        try:
            payload = json.loads(raw_body.decode('utf-8'))
        except Exception:
            payload = {}

    append_callback_log(f"Incoming TechPayOne webhook: {json.dumps(payload)}")
    print(f"[TechPayOne Webhook] Payload: {json.dumps(payload)}")

    if not payload:
        return jsonify({'ErrorCode': '1', 'ErrorMessage': 'Empty payload', 'StatusCode': '0'}), 400

    error_code = str(payload.get('ErrorCode', '1')).strip()
    status_code = str(payload.get('StatusCode', '0')).strip()
    error_message = payload.get('ErrorMessage', '') or ''
    res_obj = payload.get('Response') if isinstance(payload.get('Response'), dict) else {}

    statuscode = str(res_obj.get('statuscode', '')).upper().strip()
    status_str = str(res_obj.get('status', '')).lower().strip()
    apitxnid = str(res_obj.get('apitxnid', '')).strip()
    txnid = str(res_obj.get('txnid', '')).strip()
    utr = str(res_obj.get('utr', '')).strip()
    message = res_obj.get('message', '') or error_message or 'Webhook received'

    target_ref = apitxnid or txnid
    if not target_ref:
        return jsonify({'ErrorCode': '1', 'ErrorMessage': 'Missing apitxnid in Response', 'StatusCode': '0'}), 400

    conn = get_db_connection()
    if not conn:
        return jsonify({'ErrorCode': '1', 'ErrorMessage': 'Database connection failed', 'StatusCode': '0'}), 500

    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT txn_id, status, merchant_id, amount, charge_amount, callback_url,
                       reference_id, order_id, utr, pg_txn_id
                FROM payout_transactions
                WHERE txn_id = %s OR reference_id = %s OR order_id = %s OR pg_txn_id = %s
                ORDER BY created_at DESC LIMIT 1
            """, (target_ref, target_ref, target_ref, txnid))

            txn = cursor.fetchone()
            if not txn:
                append_callback_log(f"❌ Payout transaction not found for ref: {target_ref}")
                return jsonify({'ErrorCode': '1', 'ErrorMessage': 'Transaction not found', 'StatusCode': '0'}), 404

            # Determine status
            if (error_code == "0" and status_code == "1") and (statuscode == "TXN" or status_str in ["success", "completed"]):
                process_techpayone_payout_success(cursor, txn, utr, txnid, source="webhook")
                conn.commit()

            elif statuscode in ["TXF", "ERR"] or status_str in ["failed", "failure"]:
                process_techpayone_payout_failed(cursor, txn, txnid, message=message, source="webhook")
                conn.commit()

            elif statuscode == "TUP" or status_str in ["pending", "queued", "processing"]:
                cursor.execute("""
                    UPDATE payout_transactions
                    SET status = 'PROCESSING', pg_txn_id = %s, updated_at = NOW()
                    WHERE txn_id = %s
                """, (txnid, txn['txn_id']))
                conn.commit()

            return jsonify({
                'ErrorCode': '0',
                'ErrorMessage': '',
                'StatusCode': '1',
                'message': 'Callback processed successfully'
            }), 200

    finally:
        conn.close()


@techpayone_callback_bp.route('/techpayone/sync-pending', methods=['GET', 'POST'])
def techpayone_sync_pending():
    """Endpoint to reconcile pending TechPayOne payout transactions"""
    from techpayone_service import techpayone_service

    conn = get_db_connection()
    if not conn:
        return jsonify({'success': False, 'message': 'Database connection failed'}), 500

    checked = 0
    updated_success = 0
    updated_failed = 0

    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT txn_id, status
                FROM payout_transactions
                WHERE status IN ('INITIATED', 'PENDING', 'PROCESSING', 'QUEUED')
                  AND pg_partner = 'TECHPAYONE'
                  AND created_at > DATE_SUB(NOW(), INTERVAL 24 HOUR)
                ORDER BY created_at ASC
            """)
            pending = cursor.fetchall()
            checked = len(pending)

        for item in pending:
            res = techpayone_service.check_payout_status(item['txn_id'])
            if res.get('status') == 'SUCCESS':
                updated_success += 1
            elif res.get('status') == 'FAILED':
                updated_failed += 1

        return jsonify({
            'success': True,
            'total_checked': checked,
            'updated_success': updated_success,
            'updated_failed': updated_failed
        }), 200

    finally:
        conn.close()


@techpayone_callback_bp.route('/techpayone/test', methods=['GET', 'POST'])
def techpayone_test():
    """Health check endpoint"""
    return jsonify({
        'status': 'OK',
        'gateway': 'TechPayOne',
        'callback_url': 'https://api.payflux.online/api/callback/techpayone/payout',
        'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    }), 200
