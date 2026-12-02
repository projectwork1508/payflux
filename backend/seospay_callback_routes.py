"""
SeosPay Callback & Webhook Routes
Handles Payout webhook callbacks from SeosPay Gateway
Base URL for callbacks: https://api.payflux.online
Callback URL: https://api.payflux.online/api/callback/seospay-payout
"""

from flask import Blueprint, request, jsonify
from database import get_db_connection
from callback_forwarder import forward_payout_callback
from datetime import datetime
import json

seospay_callback_bp = Blueprint('seospay_callback', __name__, url_prefix='/api/callback')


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


@seospay_callback_bp.route('/seospay-payout', methods=['POST', 'GET'])
@seospay_callback_bp.route('/seospay/payout', methods=['POST', 'GET'])
@seospay_callback_bp.route('/seospay', methods=['POST', 'GET'])
def seospay_payout_callback():
    """
    Webhook endpoint for SEOSPAY payout status updates
    Supports both standard SeosPay webhook payload shapes
    """
    try:
        if request.method == 'GET':
            return jsonify({'success': True, 'message': 'SeosPay callback endpoint is active'}), 200

        print("=" * 80)
        print("🔔 [SeosPay Payout Callback Received]")
        print(f"URL: {request.url}")

        payload = extract_request_data()
        print(f"Payload: {json.dumps(payload, default=str)}")

        if not payload:
            print("❌ ERROR: No valid JSON data received in SeosPay callback")
            return jsonify({'success': False, 'message': 'No data received'}), 400

        # Handle both payload structures:
        # Structure 1:
        # { "status": "SUCCESS", "message": "...", "data": { "payout_ref": "...", "TxnId": "...", "bank_ref": "..." } }
        # Structure 2:
        # { "data": { "Reference_id": "...", "merchant_order_id": "...", "status": "SUCCESS", "utr": "..." } }
        data_block = payload.get('data') if isinstance(payload.get('data'), dict) else payload

        raw_status = str(
            data_block.get('status') or 
            payload.get('status') or 
            ''
        ).upper().strip()

        # Extract transaction references
        ref_id = (
            data_block.get('Reference_id') or
            data_block.get('reference_id') or
            data_block.get('referenceNumber') or
            data_block.get('merchant_order_id') or
            data_block.get('TxnId') or
            data_block.get('payout_ref') or
            payload.get('referenceNumber') or
            payload.get('reference_id') or
            ''
        ).strip()

        payout_ref = str(data_block.get('payout_ref') or data_block.get('merchant_order_id') or '').strip()
        txn_id_from_pg = str(data_block.get('TxnId') or payout_ref).strip()
        bank_ref = str(data_block.get('bank_ref') or data_block.get('utr') or '').strip()
        message = str(payload.get('message') or data_block.get('message') or '').strip()

        if not ref_id and not txn_id_from_pg and not payout_ref:
            print("❌ Missing Transaction Reference in SeosPay callback")
            return jsonify({'success': False, 'message': 'Missing Transaction ID'}), 400

        # Status mapping
        if raw_status in ['SUCCESS', 'COMPLETED', 'PAID']:
            mapped_status = 'SUCCESS'
        elif raw_status in ['FAILED', 'FAILURE', 'CANCELLED', 'REJECTED']:
            mapped_status = 'FAILED'
        else:
            mapped_status = 'PENDING'

        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'message': 'Database connection failed'}), 500

        try:
            with conn.cursor() as cursor:
                # Find transaction in payout_transactions
                cursor.execute("""
                    SELECT txn_id, status, merchant_id, amount, charge_amount, callback_url,
                           reference_id, order_id, utr, pg_txn_id
                    FROM payout_transactions
                    WHERE txn_id = %s OR reference_id = %s OR pg_txn_id = %s 
                       OR txn_id = %s OR reference_id = %s OR pg_txn_id = %s
                       OR txn_id = %s OR reference_id = %s OR pg_txn_id = %s
                    ORDER BY created_at DESC LIMIT 1
                """, (
                    ref_id, ref_id, ref_id,
                    txn_id_from_pg, txn_id_from_pg, txn_id_from_pg,
                    payout_ref, payout_ref, payout_ref
                ))
                txn = cursor.fetchone()

                if not txn:
                    print(f"❌ Payout transaction not found for refs: {ref_id}, {txn_id_from_pg}, {payout_ref}")
                    return jsonify({'success': False, 'message': 'Transaction not found'}), 404

                saved_pg_txn_id = txn_id_from_pg or payout_ref or txn.get('pg_txn_id') or ref_id
                utr = bank_ref or txn.get('utr', '')

                if mapped_status == 'SUCCESS' and txn['status'] != 'SUCCESS':
                    # Ensure wallet deduction is recorded if not already done
                    if txn.get('merchant_id'):
                        cursor.execute("SELECT settled_balance FROM merchant_wallet WHERE merchant_id = %s FOR UPDATE", (txn['merchant_id'],))
                        wallet_row = cursor.fetchone()
                        if wallet_row:
                            cursor.execute("""
                                SELECT COUNT(*) as count FROM merchant_wallet_transactions
                                WHERE reference_id = %s AND txn_type = 'DEBIT'
                            """, (txn['txn_id'],))
                            if cursor.fetchone()['count'] == 0:
                                from wallet_service import WalletService
                                wallet_svc = WalletService()
                                wallet_svc.debit_merchant_wallet(
                                    merchant_id=txn['merchant_id'],
                                    amount=float(txn['amount']),
                                    description=f"Payout completed {txn['txn_id']} via SeosPay",
                                    reference_id=txn['txn_id']
                                )

                    cursor.execute("""
                        UPDATE payout_transactions
                        SET status = 'SUCCESS', utr = %s, pg_txn_id = %s, completed_at = NOW(), updated_at = NOW()
                        WHERE txn_id = %s
                    """, (utr, saved_pg_txn_id, txn['txn_id']))
                    conn.commit()
                    print(f"✓ [SeosPay] Updated status to SUCCESS for payout {txn['txn_id']}")

                elif mapped_status == 'FAILED':
                    # Refund merchant wallet if previously debited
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
                                wallet_svc.credit_merchant_wallet(
                                    merchant_id=txn['merchant_id'],
                                    amount=float(txn['amount']),
                                    description=f"Refund for failed payout {txn['txn_id']}",
                                    reference_id=txn['txn_id']
                                )

                    if txn['status'] != 'FAILED':
                        cursor.execute("""
                            UPDATE payout_transactions
                            SET status = 'FAILED', error_message = %s, pg_txn_id = %s, completed_at = NOW(), updated_at = NOW()
                            WHERE txn_id = %s
                        """, (message or 'Payout failed at bank', saved_pg_txn_id, txn['txn_id']))
                        conn.commit()
                        print(f"✓ [SeosPay] Updated status to FAILED for payout {txn['txn_id']}")

                elif mapped_status == 'SUCCESS' and txn['status'] == 'SUCCESS':
                    if utr and not txn.get('utr'):
                        cursor.execute("""
                            UPDATE payout_transactions
                            SET utr = %s, pg_txn_id = %s, updated_at = NOW()
                            WHERE txn_id = %s
                        """, (utr, saved_pg_txn_id, txn['txn_id']))
                        conn.commit()

                # Forward callback to merchant in Nxtbanking format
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
                        "message": message or ("Payout Successful" if mapped_status == 'SUCCESS' else f"Payout {mapped_status.capitalize()}")
                    }
                    print(f"[SeosPay] Forwarding payout callback in Nxtbanking format to: {merchant_callback_url}")
                    forward_payout_callback(txn['txn_id'], txn['merchant_id'], merchant_callback_url, merchant_callback_data)

            return jsonify({'success': True, 'message': 'Callback processed successfully'}), 200

        finally:
            conn.close()

    except Exception as e:
        print(f"❌ Error in SeosPay payout callback: {str(e)}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'message': str(e)}), 500
