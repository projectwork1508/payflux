"""
Nxtbanking Callback & Webhook Routes
Handles Payin and Payout webhooks/notifications from Nxtbanking Gateway
Base URL for callbacks: https://api.payflux.online
Callback URL: https://api.payflux.online/api/callback/nxtbanking
"""

from flask import Blueprint, request, jsonify
from database import get_db_connection
from nxtbanking_service import nxtbanking_service
from callback_forwarder import forward_payin_callback, forward_payout_callback
from datetime import datetime
import json

nxtbanking_callback_bp = Blueprint('nxtbanking_callback', __name__, url_prefix='/api/callback')


def extract_request_data():
    """Extract data from JSON or Form data"""
    data = {}
    if request.is_json:
        data = request.get_json(silent=True) or {}
    elif request.form:
        data = request.form.to_dict()
    else:
        try:
            data = json.loads(request.data.decode('utf-8'))
        except Exception:
            data = request.values.to_dict() if request.values else {}
    return data


@nxtbanking_callback_bp.route('/nxtbanking', methods=['POST', 'GET'])
@nxtbanking_callback_bp.route('/nxtbanking/webhook', methods=['POST', 'GET'])
def nxtbanking_universal_callback():
    """
    Universal Smart Callback endpoint for Nxtbanking (handles both PayIn and Payout)
    URL: https://api.payflux.online/api/callback/nxtbanking
    """
    try:
        raw_body = request.data or b''
        signature = request.headers.get('X-Webhook-Signature', '').strip()

        payload = extract_request_data()

        print("=" * 80)
        print("[Nxtbanking Webhook Received]")
        print(f"URL: {request.url}")
        print(f"Headers: X-Webhook-Signature={signature}")
        print(f"Payload: {json.dumps(payload, default=str)}")

        if not payload and not request.args:
            return jsonify({'success': False, 'message': 'No payload received'}), 400

        # Verify signature if secret configured and signature provided
        if signature and nxtbanking_service.webhook_secret:
            is_valid = nxtbanking_service.verify_webhook_signature(raw_body, signature)
            if not is_valid:
                print(f"[Nxtbanking Warning] Webhook signature mismatch: {signature}")
            else:
                print("[Nxtbanking] Webhook signature verified successfully.")

        event = str(payload.get('event', '')).lower().strip()
        data_block = payload.get('data') if isinstance(payload.get('data'), dict) else payload

        service_type = str(data_block.get('service', '')).lower().strip()

        # 1. Check by explicit event name or service
        if event.startswith('collection.') or service_type == 'collection' or 'collection_id' in data_block or 'collection_type' in data_block:
            process_payin_callback(event, data_block)
            return jsonify({'success': True, 'message': 'Collection callback processed'}), 200

        if event.startswith('payout.') or service_type == 'payout' or 'beneficiary' in data_block:
            process_payout_callback(event, data_block)
            return jsonify({'success': True, 'message': 'Payout callback processed'}), 200

        # 2. Check by reference identifiers in DB
        ref_id = (
            data_block.get('reference_id') or 
            data_block.get('transaction_id') or 
            data_block.get('order_id') or 
            data_block.get('collection_id') or 
            request.args.get('ref') or ''
        ).strip()

        if not ref_id:
            print("[Nxtbanking] Webhook received without reference identifier")
            return jsonify({'success': False, 'message': 'Missing reference identifier'}), 400

        conn = get_db_connection()
        is_payin = False
        is_payout = False

        if conn:
            try:
                with conn.cursor() as cursor:
                    # Check in payin
                    cursor.execute("""
                        SELECT txn_id FROM payin_transactions
                        WHERE txn_id = %s OR order_id = %s OR pg_txn_id = %s
                        LIMIT 1
                    """, (ref_id, ref_id, ref_id))
                    if cursor.fetchone():
                        is_payin = True
                    else:
                        # Check in payout
                        cursor.execute("""
                            SELECT txn_id FROM payout_transactions
                            WHERE txn_id = %s OR order_id = %s OR reference_id = %s OR pg_txn_id = %s
                            LIMIT 1
                        """, (ref_id, ref_id, ref_id, ref_id))
                        if cursor.fetchone():
                            is_payout = True
            finally:
                conn.close()

        if is_payin:
            process_payin_callback(event, data_block)
        elif is_payout:
            process_payout_callback(event, data_block)
        else:
            # Fallback by prefix
            if str(ref_id).startswith('NX_TXN_'):
                process_payout_callback(event, data_block)
            else:
                process_payin_callback(event, data_block)

        return jsonify({'success': True, 'message': 'Webhook processed successfully'}), 200

    except Exception as e:
        print(f"[Nxtbanking Webhook Error]: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'message': str(e)}), 500


@nxtbanking_callback_bp.route('/nxtbanking/payin', methods=['POST', 'GET'])
def nxtbanking_dedicated_payin_callback():
    """Dedicated Payin callback route"""
    try:
        payload = extract_request_data()
        event = str(payload.get('event', '')).lower().strip()
        data_block = payload.get('data') if isinstance(payload.get('data'), dict) else payload
        process_payin_callback(event, data_block)
        return jsonify({'success': True, 'message': 'Payin callback processed'}), 200
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@nxtbanking_callback_bp.route('/nxtbanking/payout', methods=['POST', 'GET'])
def nxtbanking_dedicated_payout_callback():
    """Dedicated Payout callback route"""
    try:
        payload = extract_request_data()
        event = str(payload.get('event', '')).lower().strip()
        data_block = payload.get('data') if isinstance(payload.get('data'), dict) else payload
        process_payout_callback(event, data_block)
        return jsonify({'success': True, 'message': 'Payout callback processed'}), 200
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


# ==========================================
# Payin Callback Processor
# ==========================================
def process_payin_callback(event, data):
    """
    Process Payin Callback:
    Update payin_transactions, credit merchant unsettled wallet, and forward callback in Visionspayment format.
    """
    ref_id = str(data.get('reference_id') or data.get('order_id') or data.get('collection_id') or '').strip()
    collection_id = str(data.get('collection_id') or data.get('order_id') or '').strip()
    status_str = str(data.get('status', '')).lower().strip()
    utr = str(data.get('utr') or data.get('utr_number') or data.get('bank_ref') or data.get('bank_reference') or '').strip()

    if event == 'collection.success' or status_str in ['paid', 'success', 'completed']:
        mapped_status = 'SUCCESS'
    elif event in ['collection.failed', 'collection.expired'] or status_str in ['failed', 'failure', 'expired', 'declined']:
        mapped_status = 'FAILED'
    else:
        mapped_status = 'INITIATED'

    conn = get_db_connection()
    if not conn:
        print("[Nxtbanking] Database connection failed in process_payin_callback")
        return

    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT txn_id, status, merchant_id, amount as txn_amount, order_id,
                       net_amount, charge_amount, callback_url, bank_ref_no, pg_txn_id
                FROM payin_transactions
                WHERE txn_id = %s OR order_id = %s OR pg_txn_id = %s
                ORDER BY created_at DESC LIMIT 1
            """, (ref_id, ref_id, collection_id))

            txn = cursor.fetchone()
            if not txn:
                print(f"[Nxtbanking] Payin transaction not found for ref_id: {ref_id}, collection_id: {collection_id}")
                return

            saved_pg_txn_id = collection_id or txn.get('pg_txn_id') or txn['txn_id']

            if mapped_status == 'SUCCESS' and txn['status'] != 'SUCCESS':
                # Check for duplicate wallet credit
                cursor.execute("""
                    SELECT COUNT(*) as count FROM merchant_wallet_transactions
                    WHERE reference_id = %s AND txn_type = 'UNSETTLED_CREDIT'
                """, (txn['txn_id'],))

                if cursor.fetchone()['count'] == 0:
                    cursor.execute("""
                        UPDATE payin_transactions
                        SET status = 'SUCCESS', bank_ref_no = %s, pg_txn_id = %s, payment_mode = 'UPI',
                            completed_at = NOW(), updated_at = NOW()
                        WHERE txn_id = %s
                    """, (utr, saved_pg_txn_id, txn['txn_id']))

                    net_amount = float(txn['net_amount'])
                    charge_amount = float(txn['charge_amount'] or 0)

                    # Update merchant unsettled wallet
                    cursor.execute("""
                        UPDATE merchant_wallet
                        SET unsettled_balance = unsettled_balance + %s, last_updated = NOW()
                        WHERE merchant_id = %s
                    """, (net_amount, txn['merchant_id']))
                    if cursor.rowcount == 0:
                        cursor.execute("""
                            INSERT INTO merchant_wallet (merchant_id, balance, settled_balance, unsettled_balance)
                            VALUES (%s, 0.00, 0.00, %s)
                        """, (txn['merchant_id'], net_amount))

                    cursor.execute("SELECT balance, unsettled_balance FROM merchant_wallet WHERE merchant_id = %s", (txn['merchant_id'],))
                    w_res = cursor.fetchone()

                    from wallet_service import wallet_service
                    wallet_txn_id = wallet_service.generate_txn_id('MWT')

                    cursor.execute("""
                        INSERT INTO merchant_wallet_transactions 
                        (merchant_id, txn_id, txn_type, amount, balance_before, balance_after, description, reference_id)
                        VALUES (%s, %s, 'UNSETTLED_CREDIT', %s, %s, %s, %s, %s)
                    """, (
                        txn['merchant_id'], wallet_txn_id, net_amount,
                        float(w_res['unsettled_balance']) - net_amount, w_res['unsettled_balance'],
                        f"Payin credit for {txn['order_id']} via Nxtbanking", txn['txn_id']
                    ))

                    # Credit admin unsettled wallet with charges
                    if charge_amount > 0:
                        wallet_service.credit_admin_unsettled_wallet(
                            admin_id='admin',
                            amount=charge_amount,
                            description=f"Payin charge for {txn['order_id']} via Nxtbanking",
                            reference_id=txn['txn_id']
                        )

                    conn.commit()
                    print(f"[Nxtbanking] Successfully processed SUCCESS payin for {txn['txn_id']}")

            elif mapped_status == 'FAILED' and txn['status'] != 'FAILED':
                cursor.execute("""
                    UPDATE payin_transactions
                    SET status = 'FAILED', bank_ref_no = %s, pg_txn_id = %s, completed_at = NOW(), updated_at = NOW()
                    WHERE txn_id = %s
                """, (utr, saved_pg_txn_id, txn['txn_id']))
                conn.commit()
                print(f"[Nxtbanking] Processed FAILED payin for {txn['txn_id']}")

            elif mapped_status == 'SUCCESS' and txn['status'] == 'SUCCESS':
                if utr and not txn.get('bank_ref_no'):
                    cursor.execute("""
                        UPDATE payin_transactions
                        SET bank_ref_no = %s, pg_txn_id = %s, updated_at = NOW()
                        WHERE txn_id = %s
                    """, (utr, saved_pg_txn_id, txn['txn_id']))
                    conn.commit()

            # Forward callback to merchant in Visionspayment format
            merchant_callback_url = txn.get('callback_url')
            if not merchant_callback_url:
                cursor.execute("SELECT payin_callback_url FROM merchant_callbacks WHERE merchant_id = %s", (txn['merchant_id'],))
                cb_row = cursor.fetchone()
                if cb_row and cb_row.get('payin_callback_url'):
                    merchant_callback_url = cb_row['payin_callback_url']

            if merchant_callback_url:
                merchant_callback_data = {
                    'txn_id': txn['txn_id'],
                    'order_id': txn['order_id'],
                    'status': mapped_status,
                    'amount': str(txn['txn_amount']),
                    'net_amount': str(txn['net_amount']),
                    'charge_amount': str(txn['charge_amount']),
                    'utr': utr or txn.get('bank_ref_no', ''),
                    'pg_txn_id': saved_pg_txn_id,
                    'payment_mode': data.get('payment_mode', 'UPI'),
                    'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                }
                print(f"[Nxtbanking] Forwarding payin callback in Visionspayment format to: {merchant_callback_url}")
                forward_payin_callback(txn['txn_id'], txn['merchant_id'], merchant_callback_url, merchant_callback_data)

    finally:
        conn.close()


# ==========================================
# Payout Callback Processor
# ==========================================
def process_payout_callback(event, data):
    """
    Process Payout Callback:
    Update payout_transactions, manage wallet debit/refund, and forward callback in Visionspayment format.
    """
    ref_id = str(data.get('transaction_id') or data.get('reference_id') or data.get('internal_id') or '').strip()
    status_str = str(data.get('status', '')).lower().strip()
    utr = str(data.get('utr') or data.get('bank_ref') or data.get('utr_number') or '').strip()

    if event == 'payout.success' or status_str in ['success', 'completed']:
        mapped_status = 'SUCCESS'
    elif event == 'payout.failed' or status_str in ['failed', 'failure', 'declined', 'reversed']:
        mapped_status = 'FAILED'
    else:
        mapped_status = 'PROCESSING'

    conn = get_db_connection()
    if not conn:
        print("[Nxtbanking] Database connection failed in process_payout_callback")
        return

    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                SELECT txn_id, status, merchant_id, amount, charge_amount, callback_url,
                       reference_id, order_id, utr, pg_txn_id
                FROM payout_transactions
                WHERE txn_id = %s OR order_id = %s OR reference_id = %s OR pg_txn_id = %s
                ORDER BY created_at DESC LIMIT 1
            """, (ref_id, ref_id, ref_id, ref_id))

            txn = cursor.fetchone()
            if not txn:
                print(f"[Nxtbanking] Payout transaction not found for ref_id: {ref_id}")
                return

            saved_pg_txn_id = ref_id or txn.get('pg_txn_id') or txn['txn_id']

            if mapped_status == 'SUCCESS' and txn['status'] != 'SUCCESS':
                if txn.get('merchant_id'):
                    cursor.execute("SELECT settled_balance FROM merchant_wallet WHERE merchant_id = %s FOR UPDATE", (txn['merchant_id'],))
                    wallet_row = cursor.fetchone()

                    if wallet_row:
                        cursor.execute("""
                            SELECT COUNT(*) as count FROM merchant_wallet_transactions
                            WHERE reference_id = %s AND txn_type = 'DEBIT'
                        """, (txn['txn_id'],))
                        debit_count = cursor.fetchone()['count']

                        if debit_count == 0:
                            from wallet_service import WalletService
                            wallet_svc = WalletService()
                            wallet_svc.debit_merchant_wallet(
                                merchant_id=txn['merchant_id'],
                                amount=float(txn['amount']),
                                description=f"Payout completed {txn['txn_id']} via Nxtbanking",
                                reference_id=txn['txn_id']
                            )

                cursor.execute("""
                    UPDATE payout_transactions
                    SET status = 'SUCCESS', utr = %s, pg_txn_id = %s, completed_at = NOW(), updated_at = NOW()
                    WHERE txn_id = %s
                """, (utr, saved_pg_txn_id, txn['txn_id']))
                conn.commit()
                print(f"[Nxtbanking] Processed SUCCESS payout for {txn['txn_id']}")

            elif mapped_status == 'FAILED':
                if txn.get('merchant_id'):
                    cursor.execute("SELECT settled_balance FROM merchant_wallet WHERE merchant_id = %s FOR UPDATE", (txn['merchant_id'],))
                    wallet_row = cursor.fetchone()

                    if wallet_row:
                        cursor.execute("SELECT COUNT(*) as count FROM merchant_wallet_transactions WHERE reference_id = %s AND txn_type = 'DEBIT'", (txn['txn_id'],))
                        debit_count = cursor.fetchone()['count']
                        cursor.execute("SELECT COUNT(*) as count FROM merchant_wallet_transactions WHERE reference_id = %s AND txn_type = 'CREDIT'", (txn['txn_id'],))
                        credit_count = cursor.fetchone()['count']

                        if debit_count > 0 and credit_count == 0:
                            from wallet_service import WalletService
                            wallet_svc = WalletService()
                            total_deduction = float(txn['amount'])
                            wallet_svc.credit_merchant_wallet(
                                merchant_id=txn['merchant_id'],
                                amount=total_deduction,
                                description=f"Refund for failed payout {txn['txn_id']}",
                                reference_id=txn['txn_id']
                            )

                if txn['status'] != 'FAILED':
                    cursor.execute("""
                        UPDATE payout_transactions
                        SET status = 'FAILED', pg_txn_id = %s, completed_at = NOW(), updated_at = NOW()
                        WHERE txn_id = %s
                    """, (saved_pg_txn_id, txn['txn_id']))
                    conn.commit()
                    print(f"[Nxtbanking] Updated status to FAILED for payout {txn['txn_id']}")

            elif mapped_status == 'SUCCESS' and txn['status'] == 'SUCCESS':
                if utr and not txn.get('utr'):
                    cursor.execute("""
                        UPDATE payout_transactions
                        SET utr = %s, pg_txn_id = %s, updated_at = NOW()
                        WHERE txn_id = %s
                    """, (utr, saved_pg_txn_id, txn['txn_id']))
                    conn.commit()

            # Forward callback in Visionspayment format
            merchant_callback_url = txn.get('callback_url')
            if not merchant_callback_url and txn.get('merchant_id'):
                cursor.execute("SELECT payout_callback_url FROM merchant_callbacks WHERE merchant_id = %s", (txn['merchant_id'],))
                cb_row = cursor.fetchone()
                if cb_row and cb_row.get('payout_callback_url'):
                    merchant_callback_url = cb_row['payout_callback_url']

            if merchant_callback_url and txn.get('merchant_id'):
                merchant_callback_data = {
                    "txn_id": txn['txn_id'],
                    "order_id": txn.get('order_id', ref_id),
                    "reference_id": txn.get('reference_id', ''),
                    "amount": float(txn['amount']) - float(txn['charge_amount'] or 0),
                    "status": mapped_status,
                    "utr": utr or txn.get('utr', ''),
                    "message": "Payout Successful" if mapped_status == 'SUCCESS' else f"Payout {mapped_status.capitalize()}"
                }
                print(f"[Nxtbanking] Forwarding payout callback in Visionspayment format to: {merchant_callback_url}")
                forward_payout_callback(txn['txn_id'], txn['merchant_id'], merchant_callback_url, merchant_callback_data)

    finally:
        conn.close()

