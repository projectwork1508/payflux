"""
Paysudo Callback Routes
Handles Payin and Payout webhooks/notifications from Paysudo Gateway
Base URL for callbacks: https://api.payflux.online
"""

from flask import Blueprint, request, jsonify, Response
from database import get_db_connection
from callback_forwarder import forward_payin_callback, forward_payout_callback
from datetime import datetime
import json

paysudo_callback_bp = Blueprint('paysudo_callback', __name__, url_prefix='/api/callback')


@paysudo_callback_bp.route('/paysudo', methods=['POST'])
def paysudo_universal_callback():
    """
    Universal callback endpoint for both payin and payout
    URL: https://api.payflux.online/api/callback/paysudo
    """
    try:
        if request.is_json:
            data = request.json or {}
        else:
            try:
                data = json.loads(request.data)
            except Exception:
                data = request.form.to_dict()

        print("=" * 80)
        print("Paysudo Universal Callback Received")
        print(f"Data: {json.dumps(data, indent=2)}")

        order_id = data.get('order_id') or data.get('orderid')
        txn_id = data.get('txn_id') or data.get('transaction_id')
        status = str(data.get('status', ''))
        utr = data.get('utr', '')

        search_key = order_id or txn_id
        if not search_key:
            print("Paysudo Universal Callback: Missing order_id and txn_id")
            return jsonify({'success': False, 'message': 'Missing order_id or txn_id'}), 400

        # Determine whether this is payin or payout
        conn = get_db_connection()
        is_payin = False
        is_payout = False
        if conn:
            try:
                with conn.cursor() as cursor:
                    # Check payin
                    cursor.execute("""
                        SELECT txn_id FROM payin_transactions 
                        WHERE txn_id = %s OR order_id = %s OR pg_txn_id = %s
                        LIMIT 1
                    """, (order_id, order_id, txn_id))
                    if cursor.fetchone():
                        is_payin = True
                    else:
                        # Check payout
                        cursor.execute("""
                            SELECT txn_id FROM payout_transactions 
                            WHERE txn_id = %s OR order_id = %s OR reference_id = %s OR pg_txn_id = %s
                            LIMIT 1
                        """, (order_id, order_id, order_id, txn_id))
                        if cursor.fetchone():
                            is_payout = True
            finally:
                conn.close()

        if is_payin:
            process_payin_callback(order_id, status, utr, data)
        elif is_payout:
            process_payout_callback(order_id, status, utr, data)
        else:
            # Fallback based on ID prefix or fields
            if str(order_id).startswith('PS_TXN_') or 'bene_email' in data or 'beneficiary' in data:
                process_payout_callback(order_id, status, utr, data)
            else:
                process_payin_callback(order_id, status, utr, data)

        return jsonify({'success': True, 'message': 'Callback processed successfully'}), 200

    except Exception as e:
        print(f"Error processing Paysudo universal callback: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'message': str(e)}), 500


@paysudo_callback_bp.route('/paysudo/payin', methods=['POST'])
def paysudo_payin_callback():
    """
    Dedicated Payin Callback endpoint
    URL: https://api.payflux.online/api/callback/paysudo/payin
    """
    try:
        if request.is_json:
            data = request.json or {}
        else:
            try:
                data = json.loads(request.data)
            except Exception:
                data = request.form.to_dict()

        print("=" * 80)
        print("Paysudo Payin Callback Received")
        print(f"Data: {json.dumps(data, indent=2)}")

        order_id = data.get('order_id') or data.get('orderid')
        status = str(data.get('status', ''))
        utr = data.get('utr', '')

        process_payin_callback(order_id, status, utr, data)

        return jsonify({'success': True, 'message': 'Payin callback processed successfully'}), 200

    except Exception as e:
        print(f"Error processing Paysudo payin callback: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'message': str(e)}), 500


@paysudo_callback_bp.route('/paysudo/payout', methods=['POST'])
def paysudo_payout_callback():
    """
    Dedicated Payout Callback endpoint
    URL: https://api.payflux.online/api/callback/paysudo/payout
    """
    try:
        if request.is_json:
            data = request.json or {}
        else:
            try:
                data = json.loads(request.data)
            except Exception:
                data = request.form.to_dict()

        print("=" * 80)
        print("Paysudo Payout Callback Received")
        print(f"Data: {json.dumps(data, indent=2)}")

        order_id = data.get('order_id') or data.get('orderid')
        status = str(data.get('status', ''))
        utr = data.get('utr', '')

        process_payout_callback(order_id, status, utr, data)

        return jsonify({'success': True, 'message': 'Payout callback processed successfully'}), 200

    except Exception as e:
        print(f"Error processing Paysudo payout callback: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'message': str(e)}), 500


def process_payin_callback(order_id, status_code, utr, data):
    """
    Process Payin Callback:
    Update payin_transactions, credit unsettled wallet balance, and forward callback to merchant.
    """
    status_lower = str(status_code).lower()
    if status_lower in ['success', 'completed']:
        mapped_status = 'SUCCESS'
    elif status_lower in ['failed', 'failure', 'rejected', 'refunded', 'revoke']:
        mapped_status = 'FAILED'
    else:
        mapped_status = 'INITIATED'

    conn = get_db_connection()
    if not conn:
        print("process_payin_callback: Database connection failed")
        return

    try:
        with conn.cursor() as cursor:
            pg_txn_id = data.get('txn_id') or data.get('pg_txn_id')

            cursor.execute("""
                SELECT txn_id, status, merchant_id, amount as txn_amount, order_id, 
                       net_amount, charge_amount, callback_url, bank_ref_no, pg_txn_id
                FROM payin_transactions
                WHERE order_id = %s OR txn_id = %s OR pg_txn_id = %s
                ORDER BY created_at DESC LIMIT 1
            """, (order_id, order_id, pg_txn_id))

            txn = cursor.fetchone()
            if not txn:
                print(f"[Paysudo] Payin transaction not found for order_id: {order_id}, txn_id: {pg_txn_id}")
                return

            saved_pg_txn_id = pg_txn_id or txn.get('pg_txn_id') or txn['txn_id']

            if mapped_status == 'SUCCESS' and txn['status'] != 'SUCCESS':
                # Check for duplicate wallet credit
                cursor.execute("""
                    SELECT COUNT(*) as count FROM merchant_wallet_transactions
                    WHERE reference_id = %s AND txn_type = 'UNSETTLED_CREDIT'
                """, (txn['txn_id'],))

                if cursor.fetchone()['count'] == 0:
                    cursor.execute("""
                        UPDATE payin_transactions
                        SET status = %s, bank_ref_no = %s, pg_txn_id = %s, payment_mode = 'UPI', 
                            completed_at = NOW(), updated_at = NOW()
                        WHERE txn_id = %s
                    """, (mapped_status, utr, saved_pg_txn_id, txn['txn_id']))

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
                        f"Payin credit for {txn['order_id']} via Paysudo", txn['txn_id']
                    ))

                    # Credit admin unsettled wallet with charges
                    if charge_amount > 0:
                        wallet_service.credit_admin_unsettled_wallet(
                            admin_id='admin',
                            amount=charge_amount,
                            description=f"Payin charge for {txn['order_id']} via Paysudo",
                            reference_id=txn['txn_id']
                        )

                    conn.commit()
                    print(f"[Paysudo] Processed SUCCESS payin for {order_id}")

            elif mapped_status == 'FAILED' and txn['status'] != 'FAILED':
                cursor.execute("""
                    UPDATE payin_transactions
                    SET status = %s, bank_ref_no = %s, pg_txn_id = %s, completed_at = NOW(), updated_at = NOW()
                    WHERE txn_id = %s
                """, (mapped_status, utr, saved_pg_txn_id, txn['txn_id']))
                conn.commit()
                print(f"[Paysudo] Processed FAILED payin for {order_id}")

            elif mapped_status == 'SUCCESS' and txn['status'] == 'SUCCESS':
                if utr and not txn.get('bank_ref_no'):
                    cursor.execute("""
                        UPDATE payin_transactions
                        SET bank_ref_no = %s, pg_txn_id = %s, updated_at = NOW()
                        WHERE txn_id = %s
                    """, (utr, saved_pg_txn_id, txn['txn_id']))
                    conn.commit()
                    print(f"[Paysudo] Updated UTR for already SUCCESS payin {order_id}")

            # Forward callback to merchant in XFNN format
            merchant_callback_url = txn.get('callback_url')
            if not merchant_callback_url:
                cursor.execute("""
                    SELECT payin_callback_url
                    FROM merchant_callbacks
                    WHERE merchant_id = %s
                """, (txn['merchant_id'],))
                callback_config = cursor.fetchone()
                if callback_config and callback_config['payin_callback_url']:
                    merchant_callback_url = callback_config['payin_callback_url']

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
                    'payment_mode': 'UPI',
                    'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                }
                print(f"[Paysudo] Forwarding payin callback in XFNN format to: {merchant_callback_url}")
                forward_payin_callback(txn['txn_id'], txn['merchant_id'], merchant_callback_url, merchant_callback_data)

    finally:
        conn.close()


def process_payout_callback(order_id, status_code, utr, data):
    """
    Process Payout Callback:
    Update payout_transactions, manage wallet debit/refund, and forward callback to merchant in XFNN format.
    """
    status_lower = str(status_code).lower()
    if status_lower in ['success', 'completed']:
        mapped_status = 'SUCCESS'
    elif status_lower in ['failed', 'failure', 'rejected', 'refunded', 'revoke']:
        mapped_status = 'FAILED'
    else:
        mapped_status = 'PROCESSING'

    conn = get_db_connection()
    if not conn:
        print("process_payout_callback: Database connection failed")
        return

    try:
        with conn.cursor() as cursor:
            pg_txn_id = data.get('txn_id') or data.get('reference_id')

            cursor.execute("""
                SELECT txn_id, status, merchant_id, amount, charge_amount, callback_url, 
                       reference_id, order_id, utr, pg_txn_id
                FROM payout_transactions
                WHERE order_id = %s OR txn_id = %s OR reference_id = %s OR pg_txn_id = %s
                ORDER BY created_at DESC LIMIT 1
            """, (order_id, order_id, order_id, pg_txn_id))

            txn = cursor.fetchone()
            if not txn:
                print(f"[Paysudo] Payout Transaction not found for order_id: {order_id}, txn_id: {pg_txn_id}")
                return

            saved_pg_txn_id = pg_txn_id or txn.get('pg_txn_id') or txn['txn_id']

            if mapped_status == 'SUCCESS' and txn['status'] != 'SUCCESS':
                # Acquire lock on merchant wallet (only if merchant payout)
                if txn.get('merchant_id'):
                    cursor.execute("SELECT settled_balance FROM merchant_wallet WHERE merchant_id = %s FOR UPDATE", (txn['merchant_id'],))
                    wallet_row = cursor.fetchone()

                    if wallet_row:
                        # Check if it was ever debited
                        cursor.execute("""
                            SELECT COUNT(*) as count FROM merchant_wallet_transactions
                            WHERE reference_id = %s AND txn_type = 'DEBIT'
                        """, (txn['txn_id'],))
                        debit_count = cursor.fetchone()['count']

                        if debit_count == 0:
                            from wallet_service import WalletService
                            wallet_svc = WalletService()
                            total_deduction = float(txn['amount'])

                            debit_result = wallet_svc.debit_merchant_wallet(
                                merchant_id=txn['merchant_id'],
                                amount=total_deduction,
                                description=f"Payout completed {txn['txn_id']}",
                                reference_id=txn['txn_id']
                            )
                            if not debit_result['success']:
                                print(f"[Paysudo] Failed to debit wallet for SUCCESS payout {txn['txn_id']}: {debit_result['message']}")
                            else:
                                print(f"[Paysudo] Deducted wallet for SUCCESS payout {txn['txn_id']} via callback.")

                cursor.execute("""
                    UPDATE payout_transactions
                    SET status = %s, utr = %s, pg_txn_id = %s, completed_at = NOW(), updated_at = NOW()
                    WHERE txn_id = %s
                """, (mapped_status, utr, saved_pg_txn_id, txn['txn_id']))
                conn.commit()
                print(f"[Paysudo] Processed SUCCESS payout for {order_id}")

            elif mapped_status == 'FAILED':
                print(f"[Paysudo] Payout callback received FAILED for {order_id}. Current DB status: {txn['status']}")

                if txn.get('merchant_id'):
                    cursor.execute("SELECT settled_balance FROM merchant_wallet WHERE merchant_id = %s FOR UPDATE", (txn['merchant_id'],))
                    wallet_row = cursor.fetchone()

                    if wallet_row:
                        # 1. Check if wallet was debited
                        cursor.execute("""
                            SELECT COUNT(*) as count FROM merchant_wallet_transactions
                            WHERE reference_id = %s AND txn_type = 'DEBIT'
                        """, (txn['txn_id'],))
                        debit_count = cursor.fetchone()['count']

                        # 2. Check if already refunded
                        cursor.execute("""
                            SELECT COUNT(*) as count FROM merchant_wallet_transactions
                            WHERE reference_id = %s AND txn_type = 'CREDIT'
                        """, (txn['txn_id'],))
                        credit_count = cursor.fetchone()['count']

                        if debit_count > 0 and credit_count == 0:
                            print(f"[Paysudo] Proceeding with refund for {order_id}...")
                            total_deduction = float(txn['amount'])

                            cursor.execute("""
                                UPDATE merchant_wallet
                                SET balance = balance + %s, settled_balance = settled_balance + %s, last_updated = NOW()
                                WHERE merchant_id = %s
                            """, (total_deduction, total_deduction, txn['merchant_id']))

                            cursor.execute("SELECT balance, settled_balance FROM merchant_wallet WHERE merchant_id = %s", (txn['merchant_id'],))
                            w_res = cursor.fetchone()

                            from wallet_service import WalletService
                            wallet_svc = WalletService()
                            wallet_txn_id = wallet_svc.generate_txn_id('MWT')

                            cursor.execute("""
                                INSERT INTO merchant_wallet_transactions
                                (merchant_id, txn_id, txn_type, amount, balance_before, balance_after, reference_id, description)
                                VALUES (%s, %s, 'CREDIT', %s, %s, %s, %s, %s)
                            """, (
                                txn['merchant_id'], wallet_txn_id, total_deduction, 
                                float(w_res['settled_balance']) - total_deduction, w_res['settled_balance'],
                                txn['txn_id'], f"Refund for failed payout {txn['txn_id']}"
                            ))
                            print(f"[Paysudo] Refunded {total_deduction} successfully for {order_id}.")
                        else:
                            print(f"[Paysudo] Skipping refund for {order_id}. Debit count: {debit_count}, Credit count: {credit_count}")

                if txn['status'] != 'FAILED':
                    cursor.execute("""
                        UPDATE payout_transactions
                        SET status = %s, utr = %s, pg_txn_id = %s, completed_at = NOW(), updated_at = NOW()
                        WHERE txn_id = %s
                    """, (mapped_status, utr, saved_pg_txn_id, txn['txn_id']))
                    conn.commit()
                    print(f"[Paysudo] Updated status to FAILED for payout {order_id}")

            elif mapped_status == 'SUCCESS' and txn['status'] == 'SUCCESS':
                if utr and not txn.get('utr'):
                    cursor.execute("""
                        UPDATE payout_transactions
                        SET utr = %s, pg_txn_id = %s, updated_at = NOW()
                        WHERE txn_id = %s
                    """, (utr, saved_pg_txn_id, txn['txn_id']))
                    conn.commit()
                    print(f"[Paysudo] Updated UTR for already SUCCESS payout {order_id}")

            # Forward callback to merchant in XFNN format
            merchant_callback_url = txn.get('callback_url')
            if not merchant_callback_url and txn.get('merchant_id'):
                cursor.execute("""
                    SELECT payout_callback_url
                    FROM merchant_callbacks
                    WHERE merchant_id = %s
                """, (txn['merchant_id'],))
                callback_config = cursor.fetchone()
                if callback_config and callback_config['payout_callback_url']:
                    merchant_callback_url = callback_config['payout_callback_url']

            if merchant_callback_url and txn.get('merchant_id'):
                merchant_callback_data = {
                    "txn_id": txn['txn_id'],
                    "order_id": txn.get('order_id', order_id),
                    "reference_id": txn.get('reference_id', ''),
                    "amount": float(txn['amount']) - float(txn['charge_amount'] or 0),
                    "status": mapped_status,
                    "utr": utr or txn.get('utr', ''),
                    "message": "Payout Successful" if mapped_status == 'SUCCESS' else f"Payout {mapped_status.capitalize()}"
                }
                print(f"[Paysudo] Forwarding payout callback in XFNN format to: {merchant_callback_url}")
                forward_payout_callback(txn['txn_id'], txn['merchant_id'], merchant_callback_url, merchant_callback_data)

    finally:
        conn.close()
