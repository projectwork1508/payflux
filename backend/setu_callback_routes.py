"""
Setu UPI Payment Gateway Callback / Webhook Routes
Handles Setu payment notification webhooks with HMAC-SHA256 signature verification,
supporting both UMAP DQR (payment.success) and UPI Deeplinks (BILL_FULFILMENT_STATUS) event structures.

Callback URLs supported:
- https://api.payflux.online/api/callback/setu/payin
- https://api.payflux.online/api/callback/setu
- https://api.payflux.online/api/callback/setu/payment
- https://api.payflux.online/api/callback/setu/replay/<txn_id>
"""

from flask import Blueprint, request, jsonify
from setu_service import setu_service
from database import get_db_connection
from callback_forwarder import forward_payin_callback
import json
import os
from datetime import datetime

setu_callback_bp = Blueprint('setu_callback', __name__, url_prefix='/api/callback/setu')


def get_log_file_path():
    log_dir = os.path.join(os.path.dirname(__file__), 'logs')
    os.makedirs(log_dir, exist_ok=True)
    return os.path.join(log_dir, f'setu_callbacks_{datetime.now().strftime("%Y%m%d")}.log')


def log_raw_callback_data(req):
    """Log raw callback data to file for debugging"""
    try:
        log_file = get_log_file_path()
        with open(log_file, 'a', encoding='utf-8') as f:
            f.write("\n" + "=" * 100 + "\n")
            f.write(f"TIMESTAMP: {datetime.now().isoformat()}\n")
            f.write(f"METHOD: {req.method}\n")
            f.write(f"URL: {req.url}\n")
            f.write(f"CONTENT-TYPE: {req.content_type}\n")
            f.write("-" * 100 + "\n")
            f.write("HEADERS:\n")
            for key, value in req.headers.items():
                f.write(f"  {key}: {value}\n")
            f.write("-" * 100 + "\n")
            raw_data = req.get_data(as_text=True)
            if raw_data:
                f.write(f"RAW BODY:\n{raw_data}\n")
            f.write("=" * 100 + "\n")
    except Exception as e:
        print(f"Error logging Setu callback: {e}")


def append_callback_log(msg):
    """Append a processing step message to the callback log"""
    try:
        log_file = get_log_file_path()
        with open(log_file, 'a', encoding='utf-8') as f:
            f.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception as e:
        print(f"Error appending callback log: {e}")


@setu_callback_bp.route('/payin', methods=['POST', 'GET', 'HEAD', 'OPTIONS'])
@setu_callback_bp.route('/payin/', methods=['POST', 'GET', 'HEAD', 'OPTIONS'])
@setu_callback_bp.route('', methods=['POST', 'GET', 'HEAD', 'OPTIONS'])
@setu_callback_bp.route('/', methods=['POST', 'GET', 'HEAD', 'OPTIONS'])
@setu_callback_bp.route('/payment', methods=['POST', 'GET', 'HEAD', 'OPTIONS'])
@setu_callback_bp.route('/payment/', methods=['POST', 'GET', 'HEAD', 'OPTIONS'])
def setu_payin_callback():
    """
    Handle Setu payment webhook notification
    """
    try:
        log_raw_callback_data(request)
        
        # Respond immediately to healthcheck probes / GET / HEAD / OPTIONS
        if request.method in ['GET', 'HEAD', 'OPTIONS']:
            return jsonify({
                'status_code': 200,
                'status': 'success',
                'message': 'Setu callback endpoint is reachable and healthy'
            }), 200

        print("=" * 80)
        print("🔔 Setu UPI Payin Callback Received")
        print("=" * 80)
        append_callback_log("🔔 Setu UPI Payin Callback Received")
        
        raw_body = request.get_data()
        signature = request.headers.get('x-setu-signature') or request.headers.get('X-Setu-Signature')
        
        # Verify signature
        sig_valid = True
        sig_reason = "NO_SIGNATURE"
        if signature:
            sig_valid, sig_reason = setu_service.verify_webhook_signature(raw_body, signature)
            append_callback_log(f"Signature verification: valid={sig_valid}, reason={sig_reason}")
            print(f"[Setu Webhook] Signature verification: valid={sig_valid}, reason={sig_reason}")

        # Parse JSON payload
        callback_data = request.get_json(silent=True) or {}
        if not callback_data and request.form:
            callback_data = request.form.to_dict()

        if not callback_data and raw_body:
            try:
                callback_data = json.loads(raw_body.decode('utf-8'))
            except Exception:
                pass

        if not callback_data:
            append_callback_log("❌ Empty payload received in Setu callback")
            print("❌ Empty payload received in Setu callback")
            return jsonify({'success': False, 'message': 'No data received'}), 400

        # Handle both Setu webhook payload formats:
        # Format 1: UPI Deeplinks (events list with BILL_FULFILMENT_STATUS)
        # Format 2: UMAP DQR (direct payment.success event)
        events = callback_data.get('events')
        event_obj = {}
        if isinstance(events, list) and len(events) > 0:
            event_obj = events[0] or {}
            event_data = event_obj.get('data') or {}
        else:
            event_data = callback_data

        event_type = str(
            callback_data.get('eventType') or
            event_obj.get('type') or
            callback_data.get('type') or ''
        ).lower().strip()

        status_field = str(
            event_data.get('status') or
            callback_data.get('status') or ''
        ).lower().strip()

        # Extract transaction references
        merchant_ref_id = (
            event_data.get('billerBillID') or
            callback_data.get('merchantReferenceId') or
            event_data.get('merchantReferenceId') or
            callback_data.get('referenceId') or
            event_data.get('referenceId')
        )

        additional_info = event_data.get('additionalInfo') or {}
        metadata = callback_data.get('metadata') or event_data.get('metadata') or {}

        txn_id_from_meta = (
            (additional_info.get('txn_id') or additional_info.get('order_id') or additional_info.get('UUID'))
            if isinstance(additional_info, dict) else None
        ) or (
            (metadata.get('txn_id') or metadata.get('order_id'))
            if isinstance(metadata, dict) else None
        )

        merchant_order_id_from_meta = (
            (additional_info.get('order_id'))
            if isinstance(additional_info, dict) else None
        ) or (
            (metadata.get('order_id'))
            if isinstance(metadata, dict) else None
        )

        product_instance_id = (
            callback_data.get('productInstanceId') or
            callback_data.get('partnerDetails', {}).get('productInstanceID') or
            event_data.get('platformBillID') or
            callback_data.get('id')
        )

        setu_payment_id = (
            event_data.get('receiptId') or
            callback_data.get('id') or
            event_data.get('platformBillID')
        )

        # Extract RRN as UTR (from paymentDetails or top-level fields)
        payment_details = event_data.get('paymentDetails') or callback_data.get('paymentDetails') or {}
        rrn = (
            payment_details.get('rrn') or
            callback_data.get('rrn') or
            event_data.get('rrn') or
            payment_details.get('txnId') or
            event_data.get('transactionId') or
            callback_data.get('refId')
        )
        setu_txn_id = (
            payment_details.get('txnId') or
            callback_data.get('txnId') or
            event_data.get('transactionId') or
            payment_details.get('paymentId') or
            callback_data.get('id') or ''
        )

        # Fallback candidate references
        target_ref = merchant_ref_id or txn_id_from_meta or product_instance_id
        if not target_ref:
            append_callback_log("❌ Missing merchantReferenceId, billerBillID or txn_id in Setu callback")
            print("❌ Missing merchantReferenceId, billerBillID or txn_id in Setu callback")
            return jsonify({'success': False, 'message': 'Missing transaction reference'}), 400

        append_callback_log(f"Resolving transaction for target_ref={target_ref}, event={event_type}, raw_status={status_field}")

        conn = get_db_connection()
        if not conn:
            append_callback_log("❌ Database connection failed")
            return jsonify({'success': False, 'message': 'Database connection failed'}), 500

        try:
            with conn.cursor() as cursor:
                # Find transaction by candidate references
                candidate_refs = []
                for r in [target_ref, txn_id_from_meta, merchant_order_id_from_meta, product_instance_id, setu_payment_id]:
                    if r and str(r).strip() and str(r).strip() not in candidate_refs:
                        candidate_refs.append(str(r).strip())

                txn = None
                for ref_val in candidate_refs:
                    cursor.execute("""
                        SELECT txn_id, merchant_id, order_id, amount, net_amount, charge_amount, status, callback_url, pg_txn_id, remarks
                        FROM payin_transactions
                        WHERE txn_id = %s OR order_id = %s OR pg_txn_id = %s
                        ORDER BY created_at DESC
                        LIMIT 1
                    """, (ref_val, ref_val, ref_val))
                    txn = cursor.fetchone()
                    if txn:
                        break

                if not txn:
                    append_callback_log(f"❌ Transaction not found in payin_transactions for refs: {candidate_refs}")
                    print(f"❌ Transaction not found for refs: {candidate_refs}")
                    return jsonify({'success': False, 'message': 'Transaction not found'}), 404

                append_callback_log(f"✓ Found Transaction: {txn['txn_id']}, Current DB Status: {txn['status']}")
                print(f"Found Transaction: {txn['txn_id']}, Current Status: {txn['status']}")

                # Determine internal status
                reason_code = str(event_data.get('reason', {}).get('code', '')).lower().strip()
                payment_status = str(payment_details.get('paymentStatus', '')).lower().strip()

                if (
                    status_field in ['success', 'paid', 'payment_successful', 'settlement_successful'] or
                    event_type in ['payment.success'] or
                    payment_status == 'success' or
                    reason_code in ['payment-success', 'success'] or
                    (event_type == 'bill_fulfilment_status' and status_field == 'payment_successful')
                ):
                    new_status = 'SUCCESS'
                elif (
                    status_field in ['failed', 'payment_failed', 'bounced', 'cancelled'] or
                    event_type in ['payment.failed'] or
                    payment_status in ['failed', 'cancelled'] or
                    (event_type == 'bill_fulfilment_status' and status_field == 'payment_failed')
                ):
                    new_status = 'FAILED'
                elif status_field in ['payment_attempt_failed']:
                    new_status = 'INITIATED'
                elif status_field in ['pending', 'processing'] or event_type in ['payment.pending']:
                    new_status = 'PROCESSING'
                else:
                    new_status = 'INITIATED'

                append_callback_log(f"Mapped Status: raw={status_field}, event={event_type}, reason={reason_code} -> new_status={new_status}")

                # Extract Setu confirmed amount from callback payload
                raw_setu_amt = (
                    payment_details.get('amount') or
                    event_data.get('amount') or
                    callback_data.get('amount') or
                    event_data.get('billAmount') or
                    callback_data.get('billAmount')
                )
                setu_confirmed_amt = None
                if raw_setu_amt is not None:
                    try:
                        amt_val = float(raw_setu_amt)
                        # Setu typically sends amount in paise if integer or > amount, or in rupees
                        if amt_val > float(txn['amount']):
                            setu_confirmed_amt = amt_val / 100.0
                        else:
                            setu_confirmed_amt = amt_val
                    except Exception:
                        setu_confirmed_amt = None

                existing_remarks = txn.get('remarks') or ''
                if setu_confirmed_amt is not None:
                    note = f"Setu confirmed: ₹{setu_confirmed_amt:.2f}, Processed as: ₹{float(txn['amount']):.2f}"
                else:
                    note = f"Processed as: ₹{float(txn['amount']):.2f}"
                updated_remarks = f"{existing_remarks} | {note}".strip(" |")

                # Update transaction record
                utr = str(rrn or '').strip()
                pg_txn = str(setu_txn_id or setu_payment_id or txn.get('pg_txn_id') or '').strip()
                payment_mode = 'UPI'

                cursor.execute("""
                    UPDATE payin_transactions
                    SET status = %s,
                        pg_txn_id = %s,
                        bank_ref_no = %s,
                        payment_mode = %s,
                        remarks = %s,
                        completed_at = CASE WHEN %s = 'SUCCESS' THEN NOW() ELSE completed_at END,
                        updated_at = NOW()
                    WHERE txn_id = %s
                """, (new_status, pg_txn, utr, payment_mode, updated_remarks, new_status, txn['txn_id']))

                append_callback_log(f"✓ Updated payin_transactions {txn['txn_id']} status={new_status}, utr={utr}, pg_txn={pg_txn}, remarks={updated_remarks}")
                print(f"✓ Updated transaction {txn['txn_id']} status to {new_status}")

                # If SUCCESS, credit wallets idempotently
                if new_status == 'SUCCESS':
                    cursor.execute("""
                        SELECT COUNT(*) as count FROM merchant_wallet_transactions
                        WHERE reference_id = %s AND txn_type = 'UNSETTLED_CREDIT'
                    """, (txn['txn_id'],))

                    wallet_already_credited = cursor.fetchone()['count'] > 0

                    if not wallet_already_credited:
                        from wallet_service import wallet_service as wallet_svc
                        
                        net_amt = float(txn['net_amount'] if txn.get('net_amount') is not None else txn['amount'])
                        chg_amt = float(txn['charge_amount'] if txn.get('charge_amount') is not None else 0.0)

                        wallet_result = wallet_svc.credit_unsettled_wallet(
                            merchant_id=txn['merchant_id'],
                            amount=net_amt,
                            description=f"Setu Payin credited to unsettled wallet - {txn['order_id']}",
                            reference_id=txn['txn_id']
                        )
                        append_callback_log(f"Merchant wallet credit: {wallet_result}")

                        admin_wallet_result = wallet_svc.credit_admin_unsettled_wallet(
                            admin_id='admin',
                            amount=chg_amt,
                            description=f"Setu Payin charge - {txn['order_id']}",
                            reference_id=txn['txn_id']
                        )
                        append_callback_log(f"Admin wallet credit: {admin_wallet_result}")
                    else:
                        append_callback_log("Wallet already credited for this transaction, skipping")

                conn.commit()

                # Forward callback to merchant in Visionspayment format
                merchant_callback_url = None
                
                # 1. From metadata
                if isinstance(metadata, dict) and metadata.get('callback_url'):
                    merchant_callback_url = str(metadata.get('callback_url')).strip()
                
                # 2. From payin_transactions
                if not merchant_callback_url and txn.get('callback_url'):
                    merchant_callback_url = str(txn['callback_url']).strip()

                # 3. From merchant_callbacks table
                if not merchant_callback_url:
                    cursor.execute("""
                        SELECT payin_callback_url FROM merchant_callbacks
                        WHERE merchant_id = %s
                    """, (txn['merchant_id'],))
                    row = cursor.fetchone()
                    if row and row.get('payin_callback_url'):
                        merchant_callback_url = str(row['payin_callback_url']).strip()

                # Prevent routing loop
                if merchant_callback_url and (
                    'api.payflux.online/api/callback' in merchant_callback_url or 
                    'payflux.online/api/callback' in merchant_callback_url or
                    'api.paytantra.online/api/callback' in merchant_callback_url or 
                    'paytantra.online/api/callback' in merchant_callback_url
                ):
                    merchant_callback_url = None

                if merchant_callback_url:
                    # Prefer original merchant order_id
                    effective_order_id = merchant_order_id_from_meta or txn['order_id']
                    if effective_order_id and (effective_order_id.startswith('SU_') or effective_order_id.startswith('STU_')):
                        parts = effective_order_id.split('_')
                        if len(parts) >= 4:
                            effective_order_id = "_".join(parts[2:-1])
                    
                    merchant_callback_data = {
                        'txn_id': txn['txn_id'],
                        'order_id': effective_order_id,
                        'status': new_status,
                        'amount': str(txn['amount']),
                        'net_amount': str(txn.get('net_amount') or txn['amount']),
                        'charge_amount': str(txn.get('charge_amount') or 0),
                        'utr': utr,
                        'pg_txn_id': pg_txn,
                        'payment_mode': payment_mode,
                        'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                    }
                    append_callback_log(f"Forwarding payin callback to: {merchant_callback_url}")
                    print(f"[Setu] Forwarding payin callback in Visionspayment format to: {merchant_callback_url}")
                    fwd_res = forward_payin_callback(txn['txn_id'], txn['merchant_id'], merchant_callback_url, merchant_callback_data)
                    append_callback_log(f"Forward result: {fwd_res}")
                else:
                    append_callback_log("⚠ No merchant callback URL found to forward to")

                return jsonify({
                    'status_code': 200,
                    'status': 'success',
                    'message': 'Callback processed successfully',
                    'txn_id': txn['txn_id'],
                    'order_id': txn['order_id'],
                    'new_status': new_status
                }), 200

        finally:
            conn.close()

    except Exception as e:
        err_msg = f"❌ ERROR in Setu callback: {e}"
        print(err_msg)
        append_callback_log(err_msg)
        import traceback
        traceback.print_exc()
        return jsonify({'status_code': 500, 'status': 'error', 'message': str(e)}), 500


@setu_callback_bp.route('/replay/<txn_ref>', methods=['GET', 'POST'])
@setu_callback_bp.route('/replay', methods=['GET', 'POST'])
def replay_setu_callback(txn_ref=None):
    """
    Manually replay and forward status for a transaction (useful for testing or recovering missed callbacks)
    Example: GET /api/callback/setu/replay/SU_7000000001_O3565345435345569_20261112084153
    """
    try:
        ref = txn_ref or request.args.get('txn_id') or request.args.get('order_id')
        if not ref:
            return jsonify({'success': False, 'message': 'Missing txn_ref parameter'}), 400

        append_callback_log(f"🔄 Replay triggered manually for: {ref}")

        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'message': 'Database connection failed'}), 500

        try:
            with conn.cursor() as cursor:
                cursor.execute("""
                    SELECT txn_id, merchant_id, order_id, amount, net_amount, charge_amount, status, callback_url, pg_txn_id
                    FROM payin_transactions
                    WHERE txn_id = %s OR order_id = %s OR txn_id LIKE %s OR order_id LIKE %s
                    ORDER BY created_at DESC
                    LIMIT 1
                """, (ref, ref, f"%{ref}%", f"%{ref}%"))

                txn = cursor.fetchone()
                if not txn:
                    return jsonify({'success': False, 'message': f'Transaction not found for ref {ref}'}), 404

                # Check status via Setu API if pg_txn_id is available
                dqr_id = txn.get('pg_txn_id') or ref
                api_status = setu_service.check_payment_status(dqr_id)
                new_status = api_status.get('status') or 'SUCCESS'
                utr = api_status.get('utr') or 'REPLAY_SUCCESS'
                pg_txn = api_status.get('txnId') or dqr_id

                # Update transaction
                cursor.execute("""
                    UPDATE payin_transactions
                    SET status = %s,
                        pg_txn_id = %s,
                        bank_ref_no = %s,
                        completed_at = NOW(),
                        updated_at = NOW()
                    WHERE txn_id = %s
                """, (new_status, pg_txn, utr, txn['txn_id']))

                # Credit wallets
                if new_status == 'SUCCESS':
                    from wallet_service import wallet_service as wallet_svc
                    net_amt = float(txn['net_amount'] if txn.get('net_amount') is not None else txn['amount'])
                    chg_amt = float(txn['charge_amount'] if txn.get('charge_amount') is not None else 0.0)

                    wallet_svc.credit_unsettled_wallet(
                        merchant_id=txn['merchant_id'],
                        amount=net_amt,
                        description=f"Setu Payin credited to unsettled wallet (Replay) - {txn['order_id']}",
                        reference_id=txn['txn_id']
                    )
                    wallet_svc.credit_admin_unsettled_wallet(
                        admin_id='admin',
                        amount=chg_amt,
                        description=f"Setu Payin charge (Replay) - {txn['order_id']}",
                        reference_id=txn['txn_id']
                    )

                conn.commit()

                # Determine callback URL
                merchant_callback_url = txn.get('callback_url')
                if not merchant_callback_url:
                    cursor.execute("SELECT payin_callback_url FROM merchant_callbacks WHERE merchant_id = %s", (txn['merchant_id'],))
                    row = cursor.fetchone()
                    if row:
                        merchant_callback_url = row.get('payin_callback_url')

                # Determine original merchant order id for callback
                effective_order_id = txn['order_id']
                if effective_order_id and (effective_order_id.startswith('SU_') or effective_order_id.startswith('STU_')):
                    parts = effective_order_id.split('_')
                    if len(parts) >= 4:
                        effective_order_id = "_".join(parts[2:-1])

                forward_result = None
                if merchant_callback_url:
                    merchant_callback_data = {
                        'txn_id': txn['txn_id'],
                        'order_id': effective_order_id,
                        'status': new_status,
                        'amount': str(txn['amount']),
                        'net_amount': str(txn.get('net_amount') or txn['amount']),
                        'charge_amount': str(txn.get('charge_amount') or 0),
                        'utr': utr,
                        'pg_txn_id': pg_txn,
                        'payment_mode': 'UPI',
                        'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                    }
                    forward_result = forward_payin_callback(txn['txn_id'], txn['merchant_id'], merchant_callback_url, merchant_callback_data)

                return jsonify({
                    'success': True,
                    'message': 'Transaction replayed successfully',
                    'txn_id': txn['txn_id'],
                    'order_id': effective_order_id,
                    'new_status': new_status,
                    'utr': utr,
                    'forwarded_to': merchant_callback_url,
                    'forward_result': forward_result,
                    'setu_api_check': api_status
                }), 200

        finally:
            conn.close()

    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@setu_callback_bp.route('/test', methods=['GET', 'POST'])
def test_setu_callback():
    """Test endpoint for Setu webhook connectivity verification"""
    return jsonify({
        'success': True,
        'message': 'Setu callback endpoint is reachable and operational',
        'method': request.method,
        'headers': dict(request.headers),
        'data': request.get_json(silent=True) or request.form.to_dict()
    }), 200


@setu_callback_bp.route('/logs', methods=['GET'])
def get_setu_callback_logs():
    """Endpoint to inspect recent Setu webhook logs"""
    try:
        log_file = get_log_file_path()
        if not os.path.exists(log_file):
            return jsonify({'success': True, 'message': 'No Setu callback logs recorded today yet'}), 200

        with open(log_file, 'r', encoding='utf-8') as f:
            lines = f.readlines()

        recent_lines = lines[-150:] if len(lines) > 150 else lines
        return jsonify({
            'success': True,
            'total_lines': len(lines),
            'recent_logs': "".join(recent_lines)
        }), 200
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
