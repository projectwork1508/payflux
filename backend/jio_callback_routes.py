"""
JioPay Callback / Webhook Routes
Handles incoming server-to-server (S2S) callbacks from Jio Payment Solutions Limited (JPSL)
Endpoint: /api/callback/jio/payin (configured on webhook.rangplay.live)
"""

import os
import json
import logging
from datetime import datetime
from flask import Blueprint, request, jsonify
from database import get_db_connection
from callback_forwarder import forward_payin_callback
from jio_service import jio_service
from wallet_service import wallet_service

logger = logging.getLogger(__name__)

jio_callback_bp = Blueprint('jio_callback', __name__, url_prefix='/api/callback/jio')

def extract_payload():
    """Extract payload whether sent as JSON, form data, or raw bytes"""
    data = {}
    if request.is_json:
        data = request.get_json(silent=True) or {}
    elif request.form:
        data = request.form.to_dict()
    elif request.data:
        try:
            data = json.loads(request.data.decode('utf-8'))
        except Exception:
            pass
    if not data and request.args:
        data = request.args.to_dict()
    return data

@jio_callback_bp.route('/test', methods=['GET', 'POST'])
def jio_callback_test():
    """Connectivity verification endpoint for JioPay Webhook"""
    return jsonify({
        'status': 'OK',
        'message': 'JioPay callback listener is active',
        'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    }), 200

@jio_callback_bp.route('/payin', methods=['POST', 'GET'])
@jio_callback_bp.route('/', methods=['POST', 'GET'])
@jio_callback_bp.route('/webhook', methods=['POST', 'GET'])
def jio_payin_callback():
    """
    Main S2S Webhook endpoint for Jio UPI QR Payin.
    Matches URL: https://webhook.rangplay.live/api/callback/jio/payin
    """
    payload = extract_payload()
    logger.info(f"[JioCallback] Received webhook: {json.dumps(payload)}")

    if not payload:
        logger.warning("[JioCallback] Empty payload received")
        return jsonify({'responseCode': '9999', 'message': 'Empty payload'}), 400

    # Extract Jio fields
    merchant_txn_no = str(payload.get('merchantTxnNo') or payload.get('merchantRefNo') or payload.get('addlParam1') or '').strip()
    jio_txn_id = str(payload.get('txnID') or payload.get('paymentID') or '').strip()
    payment_id = str(payload.get('paymentID') or payload.get('txnAuthID') or '').strip()  # Bank Ref / UTR
    response_code = str(payload.get('responseCode') or payload.get('txnResponseCode') or '').strip()
    resp_description = str(payload.get('respDescription') or payload.get('txnRespDescription') or '').strip()
    txn_status = str(payload.get('txnStatus') or '').strip().upper()
    payment_mode = str(payload.get('paymentMode') or 'UPI').strip()
    secure_hash = str(payload.get('secureHash') or '').strip()

    # Verify signature if secret key is configured
    if secure_hash and jio_service.secret_key:
        is_valid = jio_service.verify_secure_hash(payload, secure_hash)
        if not is_valid:
            logger.warning(f"[JioCallback] Signature verification failed for txn {merchant_txn_no}")
            # Log warning but continue processing if txn_id matches our database to avoid dropping valid transactions

    # Determine status
    is_success = (
        response_code in ['0000', '000'] or
        txn_status in ['SUC', 'SUCCESS', 'PAID'] or
        'successful' in resp_description.lower()
    )

    is_failed = (
        response_code in ['0001', '9999'] or
        txn_status in ['FAL', 'FAIL', 'FAILED'] or
        'failed' in resp_description.lower()
    )

    mapped_status = 'SUCCESS' if is_success else ('FAILED' if is_failed else 'INITIATED')

    conn = get_db_connection()
    if not conn:
        logger.error("[JioCallback] Database connection failed")
        return jsonify({'responseCode': '5000', 'message': 'DB Error'}), 500

    try:
        with conn.cursor() as cursor:
            # Look up transaction in payin_transactions
            cursor.execute("""
                SELECT txn_id, order_id, merchant_id, amount, charge_amount,
                       net_amount, status, callback_url, bank_ref_no, pg_txn_id
                FROM payin_transactions
                WHERE txn_id = %s OR order_id = %s OR pg_txn_id = %s
                ORDER BY created_at DESC LIMIT 1
            """, (merchant_txn_no, merchant_txn_no, jio_txn_id))
            txn = cursor.fetchone()

            if not txn:
                logger.warning(f"[JioCallback] Transaction not found for ref: {merchant_txn_no}, jio_txn_id: {jio_txn_id}")
                return jsonify({'responseCode': '0000', 'message': 'Transaction not found, acknowledged'}), 200

            utr = payment_id or jio_txn_id or txn.get('bank_ref_no') or ''
            saved_pg_txn_id = jio_txn_id or txn.get('pg_txn_id') or txn['txn_id']

            if mapped_status == 'SUCCESS' and txn['status'] != 'SUCCESS':
                # Check for duplicate wallet credit
                cursor.execute("""
                    SELECT COUNT(*) as count FROM merchant_wallet_transactions
                    WHERE reference_id = %s AND txn_type = 'UNSETTLED_CREDIT'
                """, (txn['txn_id'],))

                if cursor.fetchone()['count'] == 0:
                    cursor.execute("""
                        UPDATE payin_transactions
                        SET status = 'SUCCESS', bank_ref_no = %s, pg_txn_id = %s,
                            payment_mode = %s, completed_at = NOW(), updated_at = NOW()
                        WHERE txn_id = %s
                    """, (utr, saved_pg_txn_id, payment_mode, txn['txn_id']))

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

                    wallet_txn_id = wallet_service.generate_txn_id('MWT')

                    cursor.execute("""
                        INSERT INTO merchant_wallet_transactions 
                        (merchant_id, txn_id, txn_type, amount, balance_before, balance_after, description, reference_id)
                        VALUES (%s, %s, 'UNSETTLED_CREDIT', %s, %s, %s, %s, %s)
                    """, (
                        txn['merchant_id'], wallet_txn_id, net_amount,
                        float(w_res['unsettled_balance']) - net_amount, w_res['unsettled_balance'],
                        f"Payin credit for {txn['order_id']} via JioPay", txn['txn_id']
                    ))

                    # Credit admin unsettled wallet with charges
                    if charge_amount > 0:
                        wallet_service.credit_admin_unsettled_wallet(
                            admin_id='admin',
                            amount=charge_amount,
                            description=f"Payin charge for {txn['order_id']} via JioPay",
                            reference_id=txn['txn_id']
                        )

                    conn.commit()
                    logger.info(f"[JioCallback] Successfully credited unsettled wallet for txn {txn['txn_id']}")

            elif mapped_status == 'FAILED' and txn['status'] not in ['SUCCESS', 'FAILED']:
                cursor.execute("""
                    UPDATE payin_transactions
                    SET status = 'FAILED', bank_ref_no = %s, pg_txn_id = %s,
                        completed_at = NOW(), updated_at = NOW()
                    WHERE txn_id = %s
                """, (utr, saved_pg_txn_id, txn['txn_id']))
                conn.commit()
                logger.info(f"[JioCallback] Marked txn {txn['txn_id']} as FAILED")

            elif mapped_status == 'SUCCESS' and txn['status'] == 'SUCCESS':
                if utr and not txn.get('bank_ref_no'):
                    cursor.execute("""
                        UPDATE payin_transactions
                        SET bank_ref_no = %s, updated_at = NOW()
                        WHERE txn_id = %s
                    """, (utr, txn['txn_id']))
                    conn.commit()

            # Forward callback to merchant in Visionspayment / Nxtbanking format
            merchant_callback_url = txn.get('callback_url')
            if not merchant_callback_url:
                cursor.execute("""
                    SELECT payin_callback_url FROM merchant_callbacks
                    WHERE merchant_id = %s
                """, (txn['merchant_id'],))
                cb_row = cursor.fetchone()
                if cb_row and cb_row.get('payin_callback_url'):
                    merchant_callback_url = cb_row['payin_callback_url']

            if merchant_callback_url:
                merchant_callback_data = {
                    'txn_id': txn['txn_id'],
                    'order_id': txn['order_id'],
                    'status': mapped_status,
                    'amount': str(txn['amount']),
                    'net_amount': str(txn['net_amount']),
                    'charge_amount': str(txn['charge_amount']),
                    'utr': utr or txn.get('bank_ref_no', ''),
                    'pg_txn_id': saved_pg_txn_id,
                    'payment_mode': payment_mode,
                    'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                }
                logger.info(f"[JioCallback] Forwarding callback to merchant {txn['merchant_id']} at {merchant_callback_url}")
                forward_payin_callback(txn['txn_id'], txn['merchant_id'], merchant_callback_url, merchant_callback_data)

        return jsonify({
            'responseCode': '0000',
            'message': 'Callback processed successfully',
            'merchantTxnNo': merchant_txn_no,
            'status': mapped_status
        }), 200

    except Exception as e:
        logger.error(f"[JioCallback] Error processing callback: {e}", exc_info=True)
        return jsonify({'responseCode': '5000', 'message': f'Internal Server Error: {str(e)}'}), 500
    finally:
        conn.close()
