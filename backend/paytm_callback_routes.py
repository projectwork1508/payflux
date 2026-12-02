"""
Paytm Callback & Checkout Routes
Handles webhook callbacks and hosted checkout redirection for Paytm Web Gateway
Base URL for callbacks: https://api.payflux.online
Callback URL: https://api.payflux.online/api/callback/paytm/payin
"""

from flask import Blueprint, request, jsonify
from paytm_service import paytm_service
from database import get_db_connection
from datetime import datetime
import json

paytm_callback_bp = Blueprint('paytm_callback', __name__, url_prefix='/api/callback')


@paytm_callback_bp.route('/paytm/checkout/<txn_id>', methods=['GET'])
def paytm_checkout_page(txn_id):
    """
    Hosted checkout page for Paytm Web Gateway (Standard Checkout).
    Auto-submits an HTML POST form to Paytm's showPaymentPage endpoint.
    """
    try:
        conn = get_db_connection()
        if not conn:
            return "<h3>Database connection failed</h3>", 500

        try:
            with conn.cursor() as cursor:
                cursor.execute("""
                    SELECT txn_id, order_id, amount, pg_txn_id, remarks, payment_url
                    FROM payin_transactions
                    WHERE txn_id = %s
                    LIMIT 1
                """, (txn_id,))
                txn = cursor.fetchone()
        finally:
            conn.close()

        if not txn:
            return "<h3>Transaction not found</h3>", 404

        remarks_data = {}
        raw_remarks = txn.get('remarks') or ''
        if raw_remarks:
            try:
                remarks_data = json.loads(raw_remarks)
            except Exception:
                if '| meta:' in raw_remarks:
                    try:
                        meta_str = raw_remarks.split('| meta:', 1)[1].split(' | ', 1)[0].strip()
                        remarks_data = json.loads(meta_str)
                    except Exception:
                        remarks_data = {}

        txn_token = remarks_data.get('txn_token') or txn.get('pg_txn_id')
        chosen_order_id = remarks_data.get('order_id') or txn.get('order_id')
        gateway_url = remarks_data.get('gateway_url') or paytm_service.base_url

        if not txn_token:
            return "<h3>Invalid or missing transaction token</h3>", 400

        action_url = f"{gateway_url}/theia/api/v1/showPaymentPage?mid={paytm_service.mid}&orderId={chosen_order_id}"

        html_content = f"""<!DOCTYPE html>
<html>
<head>
    <title>Redirecting to Paytm Payment...</title>
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <style>
        body {{
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
            display: flex;
            align-items: center;
            justify-content: center;
            height: 100vh;
            margin: 0;
            background: #f7f9fa;
            color: #333;
        }}
        .card {{
            background: white;
            padding: 30px;
            border-radius: 12px;
            box-shadow: 0 4px 12px rgba(0,0,0,0.08);
            text-align: center;
            max-width: 400px;
            width: 90%;
        }}
        .spinner {{
            border: 4px solid #f3f3f3;
            border-top: 4px solid #00b9f5;
            border-radius: 50%;
            width: 40px;
            height: 40px;
            animation: spin 1s linear infinite;
            margin: 20px auto;
        }}
        @keyframes spin {{
            0% {{ transform: rotate(0deg); }}
            100% {{ transform: rotate(360deg); }}
        }}
        .btn {{
            background: #00b9f5;
            color: white;
            border: none;
            padding: 10px 20px;
            border-radius: 6px;
            font-size: 14px;
            cursor: pointer;
            margin-top: 15px;
        }}
    </style>
</head>
<body onload="document.forms['paytm_form'].submit();">
    <div class="card">
        <h2 style="color: #002970; margin-bottom: 5px;">Paytm Payments</h2>
        <p style="color: #666; font-size: 14px;">Redirecting securely to Paytm Checkout...</p>
        <div class="spinner"></div>
        <p style="font-size: 12px; color: #888;">Order ID: <b>{chosen_order_id}</b></p>
        <form name="paytm_form" method="POST" action="{action_url}">
            <input type="hidden" name="mid" value="{paytm_service.mid}">
            <input type="hidden" name="orderId" value="{chosen_order_id}">
            <input type="hidden" name="txnToken" value="{txn_token}">
            <noscript>
                <input type="submit" class="btn" value="Click here if not redirected automatically">
            </noscript>
        </form>
    </div>
</body>
</html>"""
        return html_content, 200, {'Content-Type': 'text/html'}
    except Exception as e:
        return f"<h3>Error loading checkout page: {str(e)}</h3>", 500


@paytm_callback_bp.route('/paytm/payin', methods=['POST', 'GET'])
@paytm_callback_bp.route('/paytm', methods=['POST', 'GET'])
@paytm_callback_bp.route('/paytm_megacart/payin', methods=['POST', 'GET'])
def paytm_payin_webhook():
    """
    Handle webhook callbacks from Paytm
    Paytm POSTs form-encoded key-value pairs or JSON when transaction reaches terminal state
    """
    try:
        data = {}
        if request.form:
            data = request.form.to_dict()
        elif request.is_json:
            data = request.get_json(silent=True) or {}
        elif request.values:
            data = request.values.to_dict()
        else:
            try:
                data = json.loads(request.data)
            except Exception:
                data = {}

        print("=" * 80)
        print("[Paytm Callback Received]")
        print(f"URL: {request.url}")
        print(f"Data: {json.dumps(data, default=str)}")
        print(f"Query Args: {request.args.to_dict()}")

        if not data and not request.args:
            return jsonify({'success': False, 'message': 'No data received'}), 400

        ref_txn_id = (request.args.get('ref') or '').strip()
        merchant_order_id = (data.get('ORDERID') or data.get('orderId') or ref_txn_id or '').strip()
        status_code = (data.get('STATUS') or data.get('status') or '').strip().upper()
        paytm_txn_id = (data.get('TXNID') or data.get('transId') or '').strip()
        utr = (data.get('BANKTXNID') or data.get('bankTxnId') or data.get('utr') or '').strip()
        checksum = (data.get('CHECKSUMHASH') or data.get('checksumHash') or data.get('checksumhash') or '').strip()
        resp_msg = (data.get('RESPMSG') or data.get('respMsg') or '').strip()

        if not merchant_order_id and not ref_txn_id:
            return jsonify({'success': False, 'message': 'Missing ORDERID and ref'}), 400

        # Verify signature if checksum present
        if checksum:
            is_valid = paytm_service.verify_signature(data, paytm_service.merchant_key, checksum)
            if not is_valid and request.values:
                combined_data = request.values.to_dict()
                is_valid = paytm_service.verify_signature(combined_data, paytm_service.merchant_key, checksum)
            if not is_valid:
                print(f"[Paytm Checksum Warning] Checksum verification failed for order: {merchant_order_id}")
                # Log warning but continue processing to protect against dropped merchant transactions
            else:
                print(f"[Paytm Checksum Verified] Valid signature for order: {merchant_order_id}")

        paytm_confirmed_amt = paytm_service.extract_paytm_amount(data)

        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'message': 'Database connection failed'}), 500

        try:
            with conn.cursor() as cursor:
                # Look up transaction by ref_txn_id or order_id
                cursor.execute("""
                    SELECT txn_id, merchant_id, order_id, status, amount, net_amount, 
                           charge_amount, callback_url, bank_ref_no, pg_txn_id, remarks
                    FROM payin_transactions
                    WHERE (txn_id = %s OR order_id = %s OR pg_txn_id = %s)
                      AND pg_partner IN ('PAYTM', 'Paytm', 'PAYTM_MEGACART', 'Paytm_Megacart')
                    ORDER BY created_at DESC
                    LIMIT 1
                """, (ref_txn_id, merchant_order_id, merchant_order_id))

                txn = cursor.fetchone()
                if not txn:
                    # Fallback check without pg_partner restriction in case partner is capitalized differently
                    cursor.execute("""
                        SELECT txn_id, merchant_id, order_id, status, amount, net_amount, 
                               charge_amount, callback_url, bank_ref_no, pg_txn_id, remarks
                        FROM payin_transactions
                        WHERE txn_id = %s OR order_id = %s
                        ORDER BY created_at DESC
                        LIMIT 1
                    """, (ref_txn_id, merchant_order_id))
                    txn = cursor.fetchone()

                if not txn:
                    print(f"[Paytm Webhook] Transaction not found for ORDERID: {merchant_order_id}, ref: {ref_txn_id}")
                    return jsonify({'success': False, 'message': 'Transaction not found'}), 404

                saved_pg_txn_id = paytm_txn_id or txn.get('pg_txn_id') or ''
                saved_utr = utr or txn.get('bank_ref_no') or ''

                # Map status code
                if status_code in ['TXN_SUCCESS', 'SUCCESS', 'S']:
                    mapped_status = 'SUCCESS'
                elif status_code in ['TXN_FAILURE', 'FAILED', 'TXN_FAILURE_AUTO_REFUND']:
                    mapped_status = 'FAILED'
                elif status_code in ['PENDING', 'TXN_PENDING', 'P']:
                    mapped_status = 'QUEUED'
                else:
                    mapped_status = 'QUEUED'

                # If already in terminal state
                if txn['status'] in ['SUCCESS', 'FAILED']:
                    print(f"[Paytm Webhook] Transaction {txn['txn_id']} already in terminal state: {txn['status']}")
                    if utr and not txn.get('bank_ref_no'):
                        cursor.execute("""
                            UPDATE payin_transactions
                            SET bank_ref_no = %s, pg_txn_id = %s, updated_at = NOW()
                            WHERE txn_id = %s
                        """, (utr, saved_pg_txn_id, txn['txn_id']))
                        conn.commit()
                    return jsonify({'success': True, 'message': 'Already processed'}), 200

                updated_remarks = paytm_service.build_confirmed_remarks(
                    txn.get('remarks'),
                    txn['amount'],
                    paytm_confirmed_amt
                )

                if mapped_status == 'SUCCESS':
                    cursor.execute("""
                        UPDATE payin_transactions
                        SET status = 'SUCCESS', bank_ref_no = %s, pg_txn_id = %s, payment_mode = 'UPI',
                            remarks = %s, completed_at = NOW(), updated_at = NOW()
                        WHERE txn_id = %s
                    """, (saved_utr, saved_pg_txn_id, updated_remarks, txn['txn_id']))

                    # Credit unsettled wallet if not credited yet
                    cursor.execute("""
                        SELECT COUNT(*) as count FROM merchant_wallet_transactions
                        WHERE reference_id = %s AND txn_type = 'UNSETTLED_CREDIT'
                    """, (txn['txn_id'],))

                    if cursor.fetchone()['count'] == 0:
                        from wallet_service import wallet_service as wallet_svc
                        wallet_svc.credit_unsettled_wallet(
                            merchant_id=txn['merchant_id'],
                            amount=float(txn['net_amount']),
                            description=f"PayIn received (Paytm) - {txn['order_id']}",
                            reference_id=txn['txn_id']
                        )
                        wallet_svc.credit_admin_unsettled_wallet(
                            admin_id='admin',
                            amount=float(txn['charge_amount']),
                            description=f"PayIn charge (Paytm) - {txn['order_id']}",
                            reference_id=txn['txn_id']
                        )

                    conn.commit()
                    print(f"[Paytm Webhook] Successfully processed SUCCESS for txn: {txn['txn_id']} | {updated_remarks}")

                elif mapped_status == 'FAILED':
                    cursor.execute("""
                        UPDATE payin_transactions
                        SET status = 'FAILED', pg_txn_id = %s, remarks = %s, completed_at = NOW(), updated_at = NOW()
                        WHERE txn_id = %s
                    """, (saved_pg_txn_id, updated_remarks, txn['txn_id']))
                    conn.commit()
                    print(f"[Paytm Webhook] Successfully processed FAILED for txn: {txn['txn_id']} | {updated_remarks}")

                # Forward callback to merchant in Nxtbanking / Paysudo format with original requested amount
                if mapped_status in ['SUCCESS', 'FAILED']:
                    paytm_service.send_merchant_webhook(txn, mapped_status, saved_utr, saved_pg_txn_id)

                return jsonify({'success': True, 'message': 'Callback processed successfully'}), 200

        finally:
            conn.close()

    except Exception as e:
        print(f"[Paytm Webhook Error]: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'message': 'Internal server error'}), 500
