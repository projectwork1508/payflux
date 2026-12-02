"""
Nxtbanking Payment Gateway Integration Service
Handles UPI Dynamic QR Payin (Collection) and Xpress Payout through Nxtbanking
Base URL: https://nxtbanking.ai
"""

import hashlib
import hmac
import json
import time
import uuid
import random
import requests
from datetime import datetime
from config import Config
from database import get_db_connection
from simple_cache import cache_for_seconds


class NxtbankingService:
    def __init__(self):
        self.base_url = getattr(Config, 'NXTBANKING_BASE_URL', 'https://nxtbanking.ai').rstrip('/')
        self.client_id = getattr(Config, 'NXTBANKING_CLIENT_ID', '').strip()
        self.secret_key = getattr(Config, 'NXTBANKING_SECRET_KEY', '').strip()
        self.webhook_secret = getattr(Config, 'NXTBANKING_WEBHOOK_SECRET', self.secret_key).strip()
        self.callback_base_url = getattr(Config, 'API_BASE_URL', 'https://api.payflux.online').rstrip('/')

    # ==========================================
    # Authentication & Signature Generation
    # ==========================================
    def generate_signature(self, method, path, timestamp, body_str):
        """
        Generate HMAC-SHA256 signature for Nxtbanking request:
        Canonical string: METHOD|PATH|TIMESTAMP|BODY
        - METHOD: uppercase (GET, POST, etc.)
        - PATH: excludes query string and base URL (e.g. /api/v1/...)
        - TIMESTAMP: Unix epoch seconds (str)
        - BODY: raw serialized JSON body with \n line endings, or empty string
        """
        try:
            canonical = f"{method.upper()}|{path}|{timestamp}|{body_str}"
            return hmac.new(
                self.secret_key.encode('utf-8'),
                canonical.encode('utf-8'),
                hashlib.sha256
            ).hexdigest()
        except Exception as e:
            print(f"[Nxtbanking] Error generating signature: {e}")
            return None

    def verify_webhook_signature(self, raw_body, signature):
        """
        Verify incoming webhook signature:
        X-Webhook-Signature is hex HMAC-SHA256 of raw JSON body keyed with webhook secret.
        """
        try:
            if not signature or not self.webhook_secret:
                return False

            if isinstance(raw_body, str):
                raw_body_bytes = raw_body.encode('utf-8')
            else:
                raw_body_bytes = raw_body

            expected_sig = hmac.new(
                self.webhook_secret.encode('utf-8'),
                raw_body_bytes,
                hashlib.sha256
            ).hexdigest()

            return hmac.compare_digest(expected_sig.lower(), str(signature).lower().strip())
        except Exception as e:
            print(f"[Nxtbanking] Webhook signature verification error: {e}")
            return False

    def get_headers(self, method, path, body_str=""):
        """
        Build required Nxtbanking HTTP headers:
        - X-Client-ID: client identifier
        - X-Timestamp: Unix epoch seconds
        - X-Request-ID: UUID v4 nonce
        - X-Signature: HMAC-SHA256 signature
        - Content-Type: application/json
        - Accept: application/json
        """
        timestamp = str(int(time.time()))
        request_id = str(uuid.uuid4())
        signature = self.generate_signature(method, path, timestamp, body_str)

        return {
            'Content-Type': 'application/json',
            'Accept': 'application/json',
            'X-Client-ID': self.client_id,
            'X-Timestamp': timestamp,
            'X-Request-ID': request_id,
            'X-Signature': signature
        }

    # ==========================================
    # Charge Calculation
    # ==========================================
    @cache_for_seconds(60)
    def calculate_charges(self, amount, scheme_id, service_type='PAYIN'):
        """Calculate charges based on commercial scheme"""
        try:
            conn = get_db_connection()
            if not conn:
                return None, None, None

            with conn.cursor() as cursor:
                cursor.execute("""
                    SELECT charge_value, charge_type
                    FROM commercial_charges
                    WHERE scheme_id = %s 
                    AND service_type = %s
                    AND %s BETWEEN min_amount AND max_amount
                    ORDER BY min_amount DESC
                    LIMIT 1
                """, (scheme_id, service_type, amount))

                charge_config = cursor.fetchone()

                if not charge_config:
                    return 0.00, amount, 'FIXED'

                charge_type = charge_config['charge_type']
                charge_value = float(charge_config['charge_value'])

                if charge_type == 'PERCENTAGE':
                    charge_amount = (amount * charge_value) / 100
                else:
                    charge_amount = charge_value

                net_amount = amount - charge_amount
                return round(charge_amount, 2), round(net_amount, 2), charge_type

        except Exception as e:
            print(f"[Nxtbanking] Calculate charges error: {e}")
            return None, None, None
        finally:
            if conn:
                conn.close()

    # ==========================================
    # PayIn Order (UPI Dynamic QR Collection)
    # ==========================================
    def create_payin_order(self, merchant_id, order_data):
        """
        Create PayIn order via Nxtbanking Dynamic QR collection:
        Endpoint: POST /api/v1/collection/generate-dynamic-qr
        Prefix required: NX_...
        """
        conn = None
        try:
            conn = get_db_connection()
            if not conn:
                return {'success': False, 'message': 'Database connection failed'}

            with conn.cursor() as cursor:
                cursor.execute("""
                    SELECT merchant_id, full_name, email, scheme_id, is_active
                    FROM merchants
                    WHERE merchant_id = %s
                """, (merchant_id,))

                merchant = cursor.fetchone()
                if not merchant:
                    return {'success': False, 'message': 'Merchant not found'}
                if not merchant['is_active']:
                    return {'success': False, 'message': 'Merchant account is inactive'}

                amount = float(order_data.get('amount', 0))
                if amount <= 0:
                    return {'success': False, 'message': 'Invalid amount'}

                charge_amount, net_amount, charge_type = self.calculate_charges(amount, merchant['scheme_id'], 'PAYIN')
                if charge_amount is None:
                    return {'success': False, 'message': 'Failed to calculate charges'}

                raw_order_id = str(order_data.get('orderid', '')).strip()
                if not raw_order_id:
                    return {'success': False, 'message': 'Order ID is required'}

                clean_order_id = "".join(c for c in raw_order_id if c.isalnum() or c in ['-', '_'])
                timestamp_str = datetime.now().strftime('%Y%m%d%H%M%S')
                random_part = str(random.randint(100, 999))

                # Prefix required: NX_... (reference_id max 50 chars in Nxtbanking)
                # Form: NX_{merchant_id}_{order_id[:20]}_{timestamp}{rand}
                txn_id = f"NX_{merchant_id}_{clean_order_id[:20]}_{timestamp_str}{random_part}"
                if len(txn_id) > 50:
                    txn_id = txn_id[:50]

                payee_fname = str(order_data.get('payee_fname', 'Customer')).strip()
                payee_lname = str(order_data.get('payee_lname', '')).strip()
                customer_full_name = f"{payee_fname} {payee_lname}".strip() or "Customer"
                payee_mobile = str(order_data.get('payee_mobile', '9876543210')).strip()
                payee_email = str(order_data.get('payee_email', 'customer@example.com')).strip()

                merchant_callback_url = order_data.get('callbackurl', order_data.get('callback_url', ''))

                # Insert initiated transaction
                cursor.execute("""
                    INSERT INTO payin_transactions (
                        txn_id, order_id, merchant_id, amount, charge_amount, net_amount,
                        status, pg_partner, payee_name, payee_email, payee_mobile,
                        payment_mode, callback_url, created_at, updated_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, 'INITIATED', 'NXTBANKING', %s, %s, %s, 'UPI', %s, NOW(), NOW())
                """, (
                    txn_id, raw_order_id, merchant_id, amount, charge_amount, net_amount,
                    customer_full_name, payee_email, payee_mobile,
                    merchant_callback_url
                ))
                conn.commit()

                path = '/api/v1/collection/generate-dynamic-qr'
                endpoint = f"{self.base_url}{path}"

                payload = {
                    "amount": round(amount, 2),
                    "reference_id": txn_id,
                    "customer_name": customer_full_name,
                    "customer_mobile": payee_mobile if len(payee_mobile) == 10 and payee_mobile.isdigit() else "9876543210",
                    "purpose": order_data.get('productinfo', 'Product Purchase')[:50],
                    "expiry_minutes": int(order_data.get('expiry_minutes', 30))
                }

                # Normalize CRLF to LF before signing and transmitting
                body_str = json.dumps(payload, separators=(',', ':'))
                body_str = body_str.replace('\r\n', '\n').replace('\r', '\n')

                headers = self.get_headers('POST', path, body_str)
                print(f"[Nxtbanking] Calling Dynamic QR: {endpoint}")
                print(f"[Nxtbanking] Payload: {body_str}")

                response = requests.post(endpoint, headers=headers, data=body_str, timeout=30)
                print(f"[Nxtbanking] Response Status: {response.status_code}")

                try:
                    data = response.json()
                except Exception:
                    print(f"[Nxtbanking] Payin Error (Not JSON): {response.status_code} - {response.text}")
                    cursor.execute("UPDATE payin_transactions SET status='FAILED' WHERE txn_id=%s", (txn_id,))
                    conn.commit()
                    return {'success': False, 'message': f"Gateway error ({response.status_code}): {response.text[:200]}"}

                print(f"[Nxtbanking] Payin Response: {data}")

                if response.status_code == 200 and data.get('success'):
                    resp_data = data.get('data', {})
                    collection_id = str(resp_data.get('collection_id') or resp_data.get('order_id') or '')
                    qr_code = resp_data.get('qr_code', '')
                    qr_string = resp_data.get('qr_string', '')
                    upi_intent = resp_data.get('upi_intent') or resp_data.get('upi_deep_link') or qr_string
                    upi_deep_link = resp_data.get('upi_deep_link') or upi_intent
                    phonepe_link = resp_data.get('phonepe_link', '')
                    paytm_link = resp_data.get('paytm_link', '')
                    googlepay_link = resp_data.get('googlepay_link', '')
                    bhim_link = resp_data.get('bhim_link', '')

                    cursor.execute("""
                        UPDATE payin_transactions
                        SET pg_txn_id = %s, payment_url = %s, updated_at = NOW()
                        WHERE txn_id = %s
                    """, (collection_id, upi_intent, txn_id))
                    conn.commit()

                    return {
                        'success': True,
                        'message': 'Order created successfully',
                        'txn_id': txn_id,
                        'order_id': raw_order_id,
                        'amount': amount,
                        'charge_amount': charge_amount,
                        'net_amount': net_amount,
                        'qr_string': qr_string or upi_intent,
                        'qr_code_url': qr_code,
                        'upi_link': upi_intent,
                        'intent_url': upi_intent,
                        'payment_link': upi_deep_link,
                        'phonepe_link': phonepe_link,
                        'paytm_link': paytm_link,
                        'googlepay_link': googlepay_link,
                        'bhim_link': bhim_link,
                        'collection_id': collection_id,
                        'expires_in': resp_data.get('expires_in_seconds', 1800),
                        'pg_partner': 'NXTBANKING'
                    }
                else:
                    err_msg = data.get('message') or data.get('error', {}).get('message') or 'Dynamic QR generation failed'
                    cursor.execute("""
                        UPDATE payin_transactions
                        SET status = 'FAILED', error_message = %s, updated_at = NOW()
                        WHERE txn_id = %s
                    """, (err_msg, txn_id))
                    conn.commit()
                    return {
                        'success': False,
                        'message': err_msg,
                        'raw_response': data
                    }

        except Exception as e:
            print(f"[Nxtbanking] create_payin_order error: {e}")
            import traceback
            traceback.print_exc()
            return {'success': False, 'message': str(e)}
        finally:
            if conn:
                conn.close()

    # ==========================================
    # Check PayIn Status
    # ==========================================
    def check_payin_status(self, txn_id):
        """
        Check PayIn status via POST /api/v1/collection/status
        collection_id param in request can accept reference_id or collection_id.
        """
        conn = None
        try:
            conn = get_db_connection()
            if not conn:
                return {'success': False, 'message': 'Database connection failed'}

            with conn.cursor() as cursor:
                cursor.execute("""
                    SELECT txn_id, merchant_id, order_id, amount, charge_amount,
                           net_amount, callback_url, bank_ref_no, pg_txn_id, status
                    FROM payin_transactions
                    WHERE (txn_id = %s OR order_id = %s OR pg_txn_id = %s)
                      AND pg_partner = 'NXTBANKING'
                    ORDER BY created_at DESC LIMIT 1
                """, (txn_id, txn_id, txn_id))
                txn = cursor.fetchone()

                if not txn:
                    return {'success': False, 'message': 'Payin transaction not found'}

                # Terminal states check
                if txn['status'] in ['SUCCESS', 'FAILED']:
                    return {
                        'success': True,
                        'status': txn['status'],
                        'utr': txn.get('bank_ref_no', ''),
                        'pg_txn_id': txn.get('pg_txn_id', ''),
                        'message': f"Transaction already in terminal state: {txn['status']}"
                    }

                path = '/api/v1/collection/status'
                endpoint = f"{self.base_url}{path}"

                # Query using our reference_id (txn_id) or pg_txn_id
                query_id = txn['txn_id']
                payload = {'collection_id': query_id}
                body_str = json.dumps(payload, separators=(',', ':'))
                body_str = body_str.replace('\r\n', '\n').replace('\r', '\n')

                headers = self.get_headers('POST', path, body_str)
                print(f"[Nxtbanking] Checking Payin Status: {endpoint} | ID: {query_id}")

                res = requests.post(endpoint, headers=headers, data=body_str, timeout=25)
                try:
                    data = res.json()
                except Exception:
                    return {'success': False, 'message': f"HTTP {res.status_code}: {res.text[:200]}"}

                print(f"[Nxtbanking] Status Check Response: {data}")

                if res.status_code == 200 and data.get('success'):
                    resp_data = data.get('data', {})
                    raw_status = str(resp_data.get('status', '')).lower().strip()
                    payment_details = resp_data.get('payment_details', {}) or {}
                    txn_info = resp_data.get('transaction_info', {}) or {}
                    utr = payment_details.get('utr_number') or txn_info.get('bank_reference') or ''
                    pg_txn_id = str(resp_data.get('collection_id') or resp_data.get('order_id') or txn.get('pg_txn_id', ''))

                    if raw_status == 'success':
                        mapped_status = 'SUCCESS'
                    elif raw_status in ['failed', 'expired']:
                        mapped_status = 'FAILED'
                    else:
                        mapped_status = 'INITIATED'

                    if mapped_status == 'SUCCESS' and txn['status'] != 'SUCCESS':
                        cursor.execute("""
                            UPDATE payin_transactions
                            SET status = 'SUCCESS', bank_ref_no = %s, pg_txn_id = %s, payment_mode = 'UPI',
                                completed_at = NOW(), updated_at = NOW()
                            WHERE txn_id = %s
                        """, (utr, pg_txn_id, txn['txn_id']))

                        # Credit merchant unsettled wallet if not credited yet
                        cursor.execute("""
                            SELECT COUNT(*) as count FROM merchant_wallet_transactions
                            WHERE reference_id = %s AND txn_type = 'UNSETTLED_CREDIT'
                        """, (txn['txn_id'],))

                        if cursor.fetchone()['count'] == 0:
                            from wallet_service import wallet_service as wallet_svc
                            wallet_svc.credit_unsettled_wallet(
                                merchant_id=txn['merchant_id'],
                                amount=float(txn['net_amount']),
                                description=f"PayIn received (Nxtbanking) - {txn['order_id']}",
                                reference_id=txn['txn_id']
                            )
                            wallet_svc.credit_admin_unsettled_wallet(
                                admin_id='admin',
                                amount=float(txn['charge_amount']),
                                description=f"PayIn charge (Nxtbanking) - {txn['order_id']}",
                                reference_id=txn['txn_id']
                            )

                        conn.commit()

                        # Forward callback in Visionpayment format
                        self.send_merchant_payin_webhook(txn, mapped_status, utr, pg_txn_id)

                    elif mapped_status == 'FAILED' and txn['status'] != 'FAILED':
                        cursor.execute("""
                            UPDATE payin_transactions
                            SET status = 'FAILED', pg_txn_id = %s, completed_at = NOW(), updated_at = NOW()
                            WHERE txn_id = %s
                        """, (pg_txn_id, txn['txn_id']))
                        conn.commit()
                        self.send_merchant_payin_webhook(txn, mapped_status, utr, pg_txn_id)

                    return {
                        'success': True,
                        'status': mapped_status,
                        'utr': utr,
                        'pg_txn_id': pg_txn_id,
                        'message': data.get('message', 'Status retrieved successfully')
                    }
                else:
                    return {
                        'success': False,
                        'message': data.get('message', 'Failed to retrieve payment status')
                    }

        except Exception as e:
            print(f"[Nxtbanking] check_payin_status error: {e}")
            return {'success': False, 'message': str(e)}
        finally:
            if conn:
                conn.close()

    # ==========================================
    # Payout (Xpress Payout Initiate)
    # ==========================================
    def initiate_payout(self, merchant_id, payout_data, admin_id=None):
        """
        Direct Payout via Nxtbanking Xpress Payout:
        Endpoint: POST /api/v1/xpress-payout/initiate
        Prefix required: NX_TXN_... (in DB)
        Nxtbanking requirement: transaction_id must be letters and digits only, max 20 chars!
        """
        conn = None
        try:
            conn = get_db_connection()
            if not conn:
                return {'success': False, 'message': 'Database connection failed'}

            amount = float(payout_data['amount'])
            bank_account = str(payout_data.get('bene_account') or payout_data.get('account_number', '')).strip()
            # Digits only for account number
            bank_account = "".join(c for c in bank_account if c.isdigit())
            ifsc = str(payout_data.get('bene_ifsc') or payout_data.get('ifsc_code', '')).strip().upper()
            user_name = str(payout_data.get('bene_name') or payout_data.get('account_holder_name', 'Customer')).strip()
            # Letters and spaces only for beneficiary name
            user_name_clean = "".join(c for c in user_name if c.isalpha() or c == ' ').strip() or "Beneficiary"
            bene_mobile = str(payout_data.get('bene_mobile', '9876543210')).strip()
            if not (len(bene_mobile) == 10 and bene_mobile.isdigit()):
                bene_mobile = '9876543210'

            db_txn_id = str(payout_data.get('txn_id', '')).strip()
            if not db_txn_id:
                db_txn_id = f"NX_TXN_{uuid.uuid4().hex[:12].upper()}"

            # Nxtbanking parameter: Letters and digits only, max 20 chars!
            # We generate an alphanumeric ID: NX + 10-digit epoch timestamp + 4-digit random = 16 characters
            nxt_payout_id = f"NX{int(time.time())}{random.randint(1000, 9999)}"

            with conn.cursor() as cursor:
                cursor.execute("""
                    UPDATE payout_transactions
                    SET pg_partner = 'NXTBANKING', pg_txn_id = %s, updated_at = NOW()
                    WHERE txn_id = %s
                """, (nxt_payout_id, db_txn_id))
                conn.commit()

            path = '/api/v1/xpress-payout/initiate'
            endpoint = f"{self.base_url}{path}"

            payload = {
                "transaction_id": nxt_payout_id,
                "account_holder_name": user_name_clean,
                "account_number": bank_account,
                "ifsc_code": ifsc,
                "amount": round(amount, 2),
                "mode": str(payout_data.get('mode', payout_data.get('payment_type', 'IMPS'))).upper(),
                "mobile": bene_mobile,
                "remarks": "Vendor / Supplier Payment",
                "purpose": "Payment for services",
                "purpose_code": "VENDOR_PAYMENT"
            }

            body_str = json.dumps(payload, separators=(',', ':'))
            body_str = body_str.replace('\r\n', '\n').replace('\r', '\n')

            headers = self.get_headers('POST', path, body_str)
            print(f"[Nxtbanking] Initiating Payout: {endpoint}")
            print(f"[Nxtbanking] Payout Payload: {body_str}")

            response = requests.post(endpoint, headers=headers, data=body_str, timeout=30)
            print(f"[Nxtbanking] Payout Response Code: {response.status_code}")

            try:
                data = response.json()
            except Exception:
                print(f"[Nxtbanking] Payout Error (Not JSON): {response.status_code} - {response.text}")
                return {'success': False, 'message': f"API Error ({response.status_code}): {response.text[:200]}"}

            print(f"[Nxtbanking] Payout Response: {data}")

            if response.status_code in [200, 201] and data.get('success'):
                resp_data = data.get('data', {})
                raw_status = str(resp_data.get('status') or data.get('status', 'QUEUED')).upper()
                utr = resp_data.get('utr_number') or resp_data.get('bank_ref_num') or ''

                if raw_status in ['SUCCESS', 'COMPLETED']:
                    mapped_status = 'SUCCESS'
                elif raw_status in ['FAILED', 'FAILURE']:
                    mapped_status = 'FAILED'
                else:
                    mapped_status = 'QUEUED'

                with conn.cursor() as cursor:
                    cursor.execute("""
                        UPDATE payout_transactions
                        SET status = %s, utr = %s, pg_txn_id = %s, updated_at = NOW()
                        WHERE txn_id = %s
                    """, (mapped_status, utr, nxt_payout_id, db_txn_id))
                    conn.commit()

                return {
                    'success': True,
                    'status': mapped_status,
                    'txn_id': db_txn_id,
                    'pg_txn_id': nxt_payout_id,
                    'reference_id': nxt_payout_id,
                    'utr': utr,
                    'message': data.get('message', 'Payout initiated successfully')
                }
            else:
                err_msg = data.get('message') or data.get('error', {}).get('message') or 'Payout initiation failed'
                return {
                    'success': False,
                    'message': err_msg,
                    'raw_response': data
                }

        except Exception as e:
            print(f"[Nxtbanking] initiate_payout error: {e}")
            import traceback
            traceback.print_exc()
            return {'success': False, 'message': str(e)}
        finally:
            if conn:
                conn.close()

    # ==========================================
    # Check Payout Status
    # ==========================================
    def check_payout_status(self, txn_id):
        """
        Check Payout status via POST /api/v1/xpress-payout/status
        """
        conn = None
        try:
            conn = get_db_connection()
            if not conn:
                return {'success': False, 'message': 'Database connection failed'}

            with conn.cursor() as cursor:
                cursor.execute("""
                    SELECT txn_id, merchant_id, amount, charge_amount, callback_url,
                           reference_id, order_id, utr, pg_txn_id, status
                    FROM payout_transactions
                    WHERE (txn_id = %s OR order_id = %s OR reference_id = %s OR pg_txn_id = %s)
                      AND pg_partner = 'NXTBANKING'
                    ORDER BY created_at DESC LIMIT 1
                """, (txn_id, txn_id, txn_id, txn_id))
                txn = cursor.fetchone()

                if not txn:
                    return {'success': False, 'message': 'Payout transaction not found'}

                # Terminal state check
                if txn['status'] in ['SUCCESS', 'FAILED']:
                    return {
                        'success': True,
                        'status': txn['status'],
                        'utr': txn.get('utr', ''),
                        'pg_txn_id': txn.get('pg_txn_id', ''),
                        'message': f"Transaction already in terminal state: {txn['status']}"
                    }

                path = '/api/v1/xpress-payout/status'
                endpoint = f"{self.base_url}{path}"

                # Query using the Nxtbanking transaction_id stored in pg_txn_id or reference_id
                query_id = txn.get('pg_txn_id') or txn.get('reference_id') or txn['txn_id']
                # If query_id contains underscores, get alphanumeric part
                if '_' in query_id:
                    query_id = ''.join(c for c in query_id if c.isalnum())[-20:]

                payload = {'transaction_id': query_id}
                body_str = json.dumps(payload, separators=(',', ':'))
                body_str = body_str.replace('\r\n', '\n').replace('\r', '\n')

                headers = self.get_headers('POST', path, body_str)
                print(f"[Nxtbanking] Checking Payout Status: {endpoint} | ID: {query_id}")

                res = requests.post(endpoint, headers=headers, data=body_str, timeout=25)
                try:
                    data = res.json()
                except Exception:
                    return {'success': False, 'message': f"HTTP {res.status_code}: {res.text[:200]}"}

                print(f"[Nxtbanking] Payout Status Check Response: {data}")

                if res.status_code == 200 and data.get('success'):
                    resp_data = data.get('data', {})
                    raw_status = str(resp_data.get('status', '')).lower().strip()
                    utr = resp_data.get('utr_number') or resp_data.get('bank_ref_num') or ''
                    pg_txn_id = str(resp_data.get('transaction_id') or query_id)

                    if raw_status in ['success', 'completed']:
                        mapped_status = 'SUCCESS'
                    elif raw_status in ['failed', 'failure', 'declined']:
                        mapped_status = 'FAILED'
                    else:
                        mapped_status = 'QUEUED'

                    if mapped_status == 'SUCCESS' and txn['status'] != 'SUCCESS':
                        # Debit merchant wallet if not debited yet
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
                                        description=f"Payout completed {txn['txn_id']}",
                                        reference_id=txn['txn_id']
                                    )

                        cursor.execute("""
                            UPDATE payout_transactions
                            SET status = 'SUCCESS', utr = %s, pg_txn_id = %s, completed_at = NOW(), updated_at = NOW()
                            WHERE txn_id = %s
                        """, (utr, pg_txn_id, txn['txn_id']))
                        conn.commit()

                        self.send_merchant_payout_webhook(txn, mapped_status, utr)

                    elif mapped_status == 'FAILED' and txn['status'] != 'FAILED':
                        # Refund merchant wallet if debited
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

                        cursor.execute("""
                            UPDATE payout_transactions
                            SET status = 'FAILED', pg_txn_id = %s, completed_at = NOW(), updated_at = NOW()
                            WHERE txn_id = %s
                        """, (pg_txn_id, txn['txn_id']))
                        conn.commit()

                        self.send_merchant_payout_webhook(txn, mapped_status, utr)

                    return {
                        'success': True,
                        'status': mapped_status,
                        'utr': utr,
                        'pg_txn_id': pg_txn_id,
                        'message': data.get('message', 'Payout status checked successfully')
                    }
                else:
                    return {
                        'success': False,
                        'message': data.get('message', 'Failed to retrieve payout status')
                    }

        except Exception as e:
            print(f"[Nxtbanking] check_payout_status error: {e}")
            return {'success': False, 'message': str(e)}
        finally:
            if conn:
                conn.close()

    # ==========================================
    # Webhook Forwarding to Merchant (Visionpayment Format)
    # ==========================================
    def send_merchant_payin_webhook(self, txn, mapped_status, utr, pg_txn_id=None):
        """
        Forward payin callback to merchant callback_url in Visionspayment format
        """
        try:
            merchant_id = txn.get('merchant_id')
            if not merchant_id:
                return

            merchant_callback_url = txn.get('callback_url')
            if not merchant_callback_url:
                conn = get_db_connection()
                if conn:
                    try:
                        with conn.cursor() as cursor:
                            cursor.execute("SELECT payin_callback_url FROM merchant_callbacks WHERE merchant_id = %s", (merchant_id,))
                            row = cursor.fetchone()
                            if row and row.get('payin_callback_url'):
                                merchant_callback_url = row['payin_callback_url']
                    finally:
                        conn.close()

            if not merchant_callback_url:
                print(f"[Nxtbanking] No callback URL found for merchant {merchant_id}, skipping forwarding.")
                return

            saved_pg_txn_id = pg_txn_id or txn.get('pg_txn_id') or txn['txn_id']
            saved_utr = utr or txn.get('bank_ref_no') or ''

            # Exact Visionspayment Payin callback format
            merchant_callback_data = {
                'txn_id': txn['txn_id'],
                'order_id': txn['order_id'],
                'status': mapped_status,
                'amount': str(txn.get('amount') or txn.get('txn_amount', '')),
                'net_amount': str(txn.get('net_amount', '')),
                'charge_amount': str(txn.get('charge_amount', '')),
                'utr': saved_utr,
                'pg_txn_id': saved_pg_txn_id,
                'payment_mode': 'UPI',
                'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            }

            from callback_forwarder import forward_payin_callback
            print(f"[Nxtbanking] Forwarding payin callback in Visionspayment format to: {merchant_callback_url}")
            forward_payin_callback(txn['txn_id'], merchant_id, merchant_callback_url, merchant_callback_data)
        except Exception as e:
            print(f"[Nxtbanking] Error forwarding payin callback: {e}")

    def send_merchant_payout_webhook(self, txn, mapped_status, utr):
        """
        Forward payout callback to merchant callback_url in Visionspayment format
        """
        try:
            merchant_id = txn.get('merchant_id')
            if not merchant_id:
                return

            merchant_callback_url = txn.get('callback_url')
            if not merchant_callback_url:
                conn = get_db_connection()
                if conn:
                    try:
                        with conn.cursor() as cursor:
                            cursor.execute("SELECT payout_callback_url FROM merchant_callbacks WHERE merchant_id = %s", (merchant_id,))
                            row = cursor.fetchone()
                            if row and row.get('payout_callback_url'):
                                merchant_callback_url = row['payout_callback_url']
                    finally:
                        conn.close()

            if not merchant_callback_url:
                print(f"[Nxtbanking] No callback URL found for merchant {merchant_id}, skipping forwarding.")
                return

            saved_utr = utr or txn.get('utr') or ''
            charge_val = float(txn.get('charge_amount') or 0)
            amount_val = float(txn.get('amount') or 0)
            net_transferred = round(amount_val - charge_val, 2)

            # Exact Visionspayment Payout callback format
            merchant_callback_data = {
                "txn_id": txn['txn_id'],
                "order_id": txn.get('order_id', txn.get('reference_id', '')),
                "reference_id": txn.get('reference_id', ''),
                "amount": net_transferred,
                "status": mapped_status,
                "utr": saved_utr,
                "message": "Payout Successful" if mapped_status == 'SUCCESS' else f"Payout {mapped_status.capitalize()}"
            }

            from callback_forwarder import forward_payout_callback
            print(f"[Nxtbanking] Forwarding payout callback in Visionspayment format to: {merchant_callback_url}")
            forward_payout_callback(txn['txn_id'], merchant_id, merchant_callback_url, merchant_callback_data)
        except Exception as e:
            print(f"[Nxtbanking] Error forwarding payout callback: {e}")

    # ==========================================
    # Bank Account Verification (Penny Drop / Verification)
    # ==========================================
    def verify_beneficiary(self, account_number, ifsc_code, name=""):
        """
        Verify beneficiary bank account via Nxtbanking Account Verification API.
        Endpoint: POST /api/v1/verification/account
        Body: {"account_number": "<account>", "ifsc_code": "<ifsc>", "account_name": "<optional>"}
        """
        try:
            if not self.client_id or not self.secret_key:
                return {
                    "success": False,
                    "message": "Nxtbanking credentials are not configured in environment."
                }

            clean_account = str(account_number or '').strip()
            clean_ifsc = str(ifsc_code or '').strip().upper()

            if not clean_account or not clean_ifsc:
                return {
                    "success": False,
                    "message": "Beneficiary account number and IFSC code are required."
                }

            path = '/api/v1/verification/account'
            endpoint = f"{self.base_url}{path}"

            payload = {
                "account_number": clean_account,
                "ifsc_code": clean_ifsc
            }
            if name and str(name).strip():
                payload["account_name"] = str(name).strip()

            body_str = json.dumps(payload, separators=(',', ':'))
            body_str = body_str.replace('\r\n', '\n').replace('\r', '\n')

            headers = self.get_headers('POST', path, body_str)
            print(f"[Nxtbanking] Verifying Account: {clean_account}, IFSC: {clean_ifsc} at {endpoint}")

            response = requests.post(endpoint, headers=headers, data=body_str, timeout=30)
            print(f"[Nxtbanking] Account Verify Status: {response.status_code}")

            try:
                data = response.json()
            except Exception:
                print(f"[Nxtbanking] Account Verify Non-JSON response: {response.text}")
                return {
                    "success": False,
                    "message": f"Bank gateway returned status {response.status_code}"
                }

            print(f"[Nxtbanking] Account Verify Response: {data}")

            if response.status_code == 200 and data.get('success'):
                res_data = data.get('data') or {}
                verification_inner = res_data.get('verification') or {}
                account_holder = (
                    res_data.get('account_name') or
                    verification_inner.get('registered_name') or
                    res_data.get('account_holder') or
                    res_data.get('account_holder_name') or
                    res_data.get('name') or
                    ''
                )
                bank_name = res_data.get('bank_name') or res_data.get('bank') or ''
                if not bank_name and len(clean_ifsc) >= 4:
                    ifsc_prefix = clean_ifsc[:4].upper()
                    known_banks = {
                        'HDFC': 'HDFC Bank', 'SBIN': 'State Bank of India', 'ICIC': 'ICICI Bank',
                        'KKBK': 'Kotak Mahindra Bank', 'UTIB': 'Axis Bank', 'PUNB': 'Punjab National Bank',
                        'BARB': 'Bank of Baroda', 'CNRB': 'Canara Bank', 'UBIN': 'Union Bank of India',
                        'IDIB': 'Indian Bank', 'IOBA': 'Indian Overseas Bank', 'YESB': 'Yes Bank',
                        'INDB': 'IndusInd Bank', 'FDRL': 'Federal Bank', 'IDFB': 'IDFC First Bank',
                        'PYTM': 'Paytm Payments Bank', 'AIRP': 'Airtel Payments Bank', 'JIOP': 'Jio Payments Bank'
                    }
                    bank_name = known_banks.get(ifsc_prefix, '')

                return {
                    "success": True,
                    "message": str(data.get('message', 'Account verified successfully')),
                    "data": {
                        "account_holder": account_holder,
                        "bank_name": bank_name,
                        "account_number": res_data.get('account_number') or clean_account,
                        "ifsc": res_data.get('ifsc_code') or res_data.get('ifsc') or clean_ifsc,
                        "verification_status": res_data.get('verification_status', 'verified'),
                        "txn_id": res_data.get('txn_id', '')
                    }
                }
            else:
                raw_err = data.get('error') or data.get('message')
                if isinstance(raw_err, dict):
                    err_msg = raw_err.get('message') or raw_err.get('debug') or raw_err.get('code') or str(raw_err)
                elif isinstance(raw_err, str) and raw_err.strip():
                    err_msg = raw_err
                elif data.get('code'):
                    code_val = data.get('code')
                    msg_val = data.get('message') or data.get('debug') or ''
                    err_msg = f"{code_val}: {msg_val}" if msg_val else str(code_val)
                else:
                    err_msg = f"Account verification failed (HTTP {response.status_code})"

                return {
                    "success": False,
                    "message": str(err_msg),
                    "data": data.get('data')
                }
        except requests.exceptions.Timeout:
            print("[Nxtbanking] Account Verify timeout")
            return {
                "success": False,
                "message": "Verification request timed out. Please enter name and bank manually."
            }
        except Exception as e:
            print(f"[Nxtbanking] Account Verify exception: {e}")
            return {
                "success": False,
                "message": f"Verification failed: {str(e)}"
            }


nxtbanking_service = NxtbankingService()

