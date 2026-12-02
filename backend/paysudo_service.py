import time
import requests
import json
from datetime import datetime
from config import Config
from database import get_db_connection
from simple_cache import cache_for_seconds


class PaysudoService:
    def __init__(self):
        self.base_url = Config.PAYSUDO_BASE_URL.rstrip('/') if hasattr(Config, 'PAYSUDO_BASE_URL') and Config.PAYSUDO_BASE_URL else 'https://api.paysudo.tech'
        self.merchant_id = str(Config.PAYSUDO_MERCHANT_ID).strip() if hasattr(Config, 'PAYSUDO_MERCHANT_ID') and Config.PAYSUDO_MERCHANT_ID else ''
        self.password = str(Config.PAYSUDO_PASSWORD).strip() if hasattr(Config, 'PAYSUDO_PASSWORD') and Config.PAYSUDO_PASSWORD else ''
        self.auth_key = str(Config.PAYSUDO_AUTH_KEY).strip() if hasattr(Config, 'PAYSUDO_AUTH_KEY') and Config.PAYSUDO_AUTH_KEY else ''
        self.module_secret = str(Config.PAYSUDO_MODULE_SECRET).strip() if hasattr(Config, 'PAYSUDO_MODULE_SECRET') and Config.PAYSUDO_MODULE_SECRET else ''
        self.tpin = str(Config.PAYSUDO_TPIN).strip() if hasattr(Config, 'PAYSUDO_TPIN') and Config.PAYSUDO_TPIN else ''
        
        self.token = None
        self.token_expiry = 0

    def generate_token(self, force_refresh=False):
        """
        Obtain Bearer JWT by calling POST /api/merchant/login
        Caches token in server-side memory with auto-refresh logic.
        """
        now = time.time()
        if not force_refresh and self.token and now < self.token_expiry:
            return {'success': True, 'token': self.token}

        try:
            url = f"{self.base_url}/api/merchant/login"
            payload = {
                'merchantId': self.merchant_id,
                'password': self.password
            }
            headers = {
                'Content-Type': 'application/json'
            }

            print(f"[Paysudo] Generating token from {url} for merchantId: {self.merchant_id}")
            response = requests.post(url, json=payload, headers=headers, timeout=25)
            
            try:
                data = response.json()
            except Exception:
                print(f"[Paysudo] Login response not JSON ({response.status_code}): {response.text[:200]}")
                return {'success': False, 'message': f"Login failed: status {response.status_code}"}

            if response.status_code in [200, 201] and data.get('success'):
                self.token = data.get('token')
                # Cache token for 20 minutes (1200 seconds)
                self.token_expiry = now + 1200
                print("[Paysudo] Token acquired successfully.")
                return {'success': True, 'token': self.token}
            else:
                err_msg = data.get('message', 'Login failed with Paysudo gateway')
                print(f"[Paysudo] Token generation error: {err_msg}")
                return {'success': False, 'message': err_msg}

        except Exception as e:
            print(f"[Paysudo] Token generation exception: {e}")
            return {'success': False, 'message': str(e)}

    def get_headers(self, force_refresh=False):
        """
        Returns the 3 mandatory HTTP headers:
        - Authorization: Bearer <token>
        - X-Authorization-Key: <auth_key>
        - X-Module-Secret: <module_secret>
        """
        token_res = self.generate_token(force_refresh=force_refresh)
        if not token_res.get('success'):
            raise Exception(f"Failed to authenticate with Paysudo: {token_res.get('message')}")

        return {
            'Authorization': f"Bearer {self.token}",
            'X-Authorization-Key': self.auth_key,
            'X-Module-Secret': self.module_secret,
            'Content-Type': 'application/json'
        }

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
            print(f"[Paysudo] Calculate charges error: {e}")
            return None, None, None
        finally:
            if conn:
                conn.close()

    def create_payin_order(self, merchant_id, order_data):
        """
        Create PayIn order via Paysudo API
        Endpoint: POST https://api.paysudo.tech/api/payin/order/create
        Prefix required: PS_..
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

                order_id = str(order_data.get('orderid', '')).strip()
                # Required prefix: PS_..
                timestamp_str = int(time.time())
                txn_id = f"PS_{merchant_id}_{order_id}_{timestamp_str}"

                # Base callback url on api.payflux.online
                base_api_url = Config.API_BASE_URL.rstrip('/') if hasattr(Config, 'API_BASE_URL') and Config.API_BASE_URL else 'https://api.payflux.online'
                gateway_callback_url = f"{base_api_url}/api/callback/paysudo/payin"

                merchant_callback_url = order_data.get('callbackurl', order_data.get('callback_url', ''))

                # Customer name handling
                payee_fname = str(order_data.get('payee_fname', '')).strip()
                payee_lname = str(order_data.get('payee_lname', '')).strip()
                if not payee_lname:
                    if ' ' in payee_fname:
                        parts = payee_fname.split(' ', 1)
                        payee_fname = parts[0]
                        payee_lname = parts[1]
                    else:
                        payee_lname = '.'
                if not payee_fname:
                    payee_fname = 'Customer'

                payee_mobile = str(order_data.get('payee_mobile', '9876543210')).strip()
                payee_email = str(order_data.get('payee_email', 'customer@example.com')).strip()

                # Insert initiated transaction
                cursor.execute("""
                    INSERT INTO payin_transactions (
                        txn_id, order_id, merchant_id, amount, charge_amount, net_amount,
                        status, pg_partner, payee_name, payee_email, payee_mobile,
                        payment_mode, callback_url, created_at, updated_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, 'INITIATED', 'PAYSUDO', %s, %s, %s, 'UPI', %s, NOW(), NOW())
                """, (
                    txn_id, order_id, merchant_id, amount, charge_amount, net_amount,
                    f"{payee_fname} {payee_lname}".strip(), payee_email, payee_mobile,
                    merchant_callback_url
                ))
                conn.commit()

                endpoint = f"{self.base_url}/api/payin/order/create"

                # Standard plain JSON request body - no AES encryption
                payload = {
                    "amount": round(amount, 2),
                    "orderid": txn_id,
                    "payee_fname": payee_fname,
                    "payee_lname": payee_lname,
                    "payee_mobile": payee_mobile,
                    "payee_email": payee_email,
                    "callbackurl": gateway_callback_url
                }

                print(f"[Paysudo] PayIn Request URL: {endpoint}")
                print(f"[Paysudo] PayIn Payload: {payload}")

                headers = self.get_headers()
                response = requests.post(endpoint, json=payload, headers=headers, timeout=30)

                # Auto-retry once on 401 Unauthorized
                if response.status_code == 401:
                    print("[Paysudo] 401 received, refreshing token and retrying...")
                    headers = self.get_headers(force_refresh=True)
                    response = requests.post(endpoint, json=payload, headers=headers, timeout=30)

                try:
                    data = response.json()
                except Exception:
                    print(f"[Paysudo] PayIn API Error (Not JSON): {response.status_code} - {response.text}")
                    cursor.execute("UPDATE payin_transactions SET status='FAILED' WHERE txn_id=%s", (txn_id,))
                    conn.commit()
                    return {'success': False, 'message': f"Gateway error ({response.status_code}): {response.text[:200]}"}

                print(f"[Paysudo] PayIn Response: {data}")

                if data.get('success') and 'data' in data:
                    resp_data = data['data']
                    pg_txn_id = resp_data.get('txn_id', '')
                    intent_url = resp_data.get('intent_url', '')
                    upi_link = resp_data.get('upi_link', '')
                    payment_link = resp_data.get('payment_link', '')
                    qr_code_url = resp_data.get('qr_code_url', '')
                    qr_string = resp_data.get('qr_string', '')
                    
                    primary_url = upi_link or intent_url or payment_link or qr_code_url

                    cursor.execute("""
                        UPDATE payin_transactions 
                        SET pg_txn_id = %s, updated_at = NOW() 
                        WHERE txn_id = %s
                    """, (pg_txn_id, txn_id))
                    conn.commit()

                    return {
                        'success': True,
                        'payment_url': primary_url,
                        'payment_link': payment_link or primary_url,
                        'upi_link': upi_link or primary_url,
                        'intent_url': intent_url or primary_url,
                        'qr_string': qr_string or primary_url,
                        'qr_code_url': qr_code_url or primary_url,
                        'txn_id': txn_id,
                        'order_id': order_id,
                        'amount': amount,
                        'charge_amount': charge_amount,
                        'net_amount': net_amount,
                        'pg_txn_id': pg_txn_id,
                        'paytm': resp_data.get('Paytm', ''),
                        'phonepe': resp_data.get('phonepe', ''),
                        'cred': resp_data.get('cred', ''),
                        'bharatpe': resp_data.get('bharatpe', ''),
                        'mobikwik': resp_data.get('mobikwik', ''),
                        'pg_partner': resp_data.get('pg_partner', 'PAYSUDO')
                    }
                else:
                    err_msg = data.get('message', 'Failed to create order on Paysudo')
                    cursor.execute("UPDATE payin_transactions SET status='FAILED' WHERE txn_id=%s", (txn_id,))
                    conn.commit()
                    return {
                        'success': False,
                        'message': err_msg
                    }

        except Exception as e:
            print(f"[Paysudo] create_payin_order exception: {e}")
            import traceback
            traceback.print_exc()
            return {'success': False, 'message': str(e)}
        finally:
            if conn:
                conn.close()

    def verify_payin_payment(self, merchant_order_id=None, transaction_id=None):
        """
        Verify payment status via POST /api/payin/verify-payment
        Send request payload as standard JSON with merchant_order_id or transaction_id.
        """
        try:
            endpoint = f"{self.base_url}/api/payin/verify-payment"
            payload = {}
            if merchant_order_id:
                payload['merchant_order_id'] = str(merchant_order_id)
            if transaction_id:
                payload['transaction_id'] = str(transaction_id)

            if not payload:
                return {'success': False, 'message': 'merchant_order_id or transaction_id required'}

            headers = self.get_headers()
            response = requests.post(endpoint, json=payload, headers=headers, timeout=25)

            if response.status_code == 401:
                headers = self.get_headers(force_refresh=True)
                response = requests.post(endpoint, json=payload, headers=headers, timeout=25)

            return response.json()
        except Exception as e:
            print(f"[Paysudo] verify_payin_payment error: {e}")
            return {'success': False, 'message': str(e)}

    def initiate_payout(self, merchant_id, payout_data, admin_id=None):
        """
        Direct Payout via Paysudo API
        Endpoint: POST https://api.paysudo.tech/api/payout/client/direct-payout
        Prefix required: PS_TXN_..
        """
        conn = None
        try:
            conn = get_db_connection()
            if not conn:
                return {'success': False, 'message': 'Database connection failed'}

            amount = float(payout_data['amount'])
            bank_account = str(payout_data.get('bene_account') or payout_data.get('account_number', '')).strip()
            ifsc = str(payout_data.get('bene_ifsc') or payout_data.get('ifsc_code', '')).strip().upper()
            user_name = str(payout_data.get('bene_name') or payout_data.get('account_holder_name', 'Customer')).strip()
            bank_name = str(payout_data.get('bank_name', 'Bank')).strip() or 'Bank'
            payment_type = payout_data.get('payment_type', 'IMPS')
            if payment_type not in ['IMPS', 'NEFT', 'RTGS']:
                payment_type = 'IMPS'
            purpose = str(payout_data.get('purpose', 'Vendor Payment')).strip() or 'Vendor Payment'
            bene_email = str(payout_data.get('bene_email', 'beneficiary@example.com')).strip() or 'beneficiary@example.com'
            bene_mobile = str(payout_data.get('bene_mobile', '9876543210')).strip() or '9876543210'

            db_txn_id = payout_data.get('txn_id', '')

            base_api_url = Config.API_BASE_URL.rstrip('/') if hasattr(Config, 'API_BASE_URL') and Config.API_BASE_URL else 'https://api.payflux.online'
            callback_url = f"{base_api_url}/api/callback/paysudo/payout"

            with conn.cursor() as cursor:
                cursor.execute("""
                    UPDATE payout_transactions
                    SET pg_partner = 'PAYSUDO', updated_at = NOW()
                    WHERE txn_id = %s
                """, (db_txn_id,))
                conn.commit()

            endpoint = f"{self.base_url}/api/payout/client/direct-payout"

            tpin_val = str(self.tpin or payout_data.get('tpin', '1234'))

            payload = {
                "order_id": str(db_txn_id),
                "amount": round(amount, 2),
                "tpin": tpin_val,
                "account_holder_name": user_name,
                "account_number": bank_account,
                "ifsc_code": ifsc,
                "bank_name": bank_name,
                "payment_type": payment_type,
                "purpose": purpose,
                "bene_email": bene_email,
                "bene_mobile": bene_mobile,
                "callback_url": callback_url
            }

            print(f"[Paysudo] Payout Request URL: {endpoint}")
            print(f"[Paysudo] Payout Payload: {payload}")

            headers = self.get_headers()
            response = requests.post(endpoint, json=payload, headers=headers, timeout=30)

            if response.status_code == 401:
                print("[Paysudo] 401 received during payout, refreshing token and retrying...")
                headers = self.get_headers(force_refresh=True)
                response = requests.post(endpoint, json=payload, headers=headers, timeout=30)

            try:
                data = response.json()
            except Exception:
                print(f"[Paysudo] Payout API Error (Not JSON): {response.status_code} - {response.text}")
                return {'success': False, 'message': f"API Error ({response.status_code}): {response.text[:200]}"}

            print(f"[Paysudo] Payout Response: {data}")

            if data.get('success'):
                resp_data = data.get('data') if isinstance(data.get('data'), dict) else {}
                pg_txn_id = resp_data.get('txn_id') or data.get('txn_id', '')
                status_val = resp_data.get('status') or data.get('status', 'QUEUED')
                order_id_val = resp_data.get('order_id') or data.get('order_id', db_txn_id)
                ref_id_val = resp_data.get('reference_id') or data.get('reference_id', '')

                with conn.cursor() as cursor:
                    cursor.execute("""
                        UPDATE payout_transactions
                        SET pg_txn_id = %s, updated_at = NOW()
                        WHERE txn_id = %s
                    """, (pg_txn_id, db_txn_id))
                    conn.commit()

                return {
                    'success': True,
                    'status': status_val,
                    'orderId': order_id_val,
                    'pg_txn_id': pg_txn_id,
                    'reference_id': ref_id_val,
                    'message': data.get('message', 'Payout initiated successfully')
                }
            else:
                return {
                    'success': False,
                    'message': data.get('message', 'Payout failed at gateway')
                }

        except Exception as e:
            print(f"[Paysudo] initiate_payout exception: {e}")
            import traceback
            traceback.print_exc()
            return {'success': False, 'message': str(e)}
        finally:
            if conn:
                conn.close()

    def check_payout_status(self, order_id):
        """
        Check payout status via GET /api/payout/client/check-status-by-order-id/{ORDER_ID}
        """
        try:
            endpoint = f"{self.base_url}/api/payout/client/check-status-by-order-id/{order_id}"
            headers = self.get_headers()

            response = requests.get(endpoint, headers=headers, timeout=25)

            if response.status_code == 401:
                headers = self.get_headers(force_refresh=True)
                response = requests.get(endpoint, headers=headers, timeout=25)

            data = response.json()
            if data.get('success') and 'data' in data:
                p_data = data['data']
                return {
                    'success': True,
                    'status': p_data.get('status'),
                    'utr': p_data.get('utr'),
                    'txn_id': p_data.get('txn_id'),
                    'order_id': p_data.get('order_id'),
                    'created_at': p_data.get('created_at'),
                    'completed_at': p_data.get('completed_at'),
                    'raw': data
                }
            return data
        except Exception as e:
            print(f"[Paysudo] check_payout_status error: {e}")
            return {'success': False, 'message': str(e)}


paysudo_service = PaysudoService()
