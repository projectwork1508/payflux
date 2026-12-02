import time
import requests
import json
import random
import uuid
from datetime import datetime
from config import Config
from database import get_db_connection
from simple_cache import cache_for_seconds


class VisionsPaymentService:
    def __init__(self):
        self.base_url = Config.VISIONSPAYMENT_BASE_URL.rstrip('/') if hasattr(Config, 'VISIONSPAYMENT_BASE_URL') and Config.VISIONSPAYMENT_BASE_URL else 'https://api.visionspayment.com'
        self.mid = str(Config.VISIONSPAYMENT_MID).strip() if hasattr(Config, 'VISIONSPAYMENT_MID') and Config.VISIONSPAYMENT_MID else ''
        self.email = str(Config.VISIONSPAYMENT_EMAIL).strip() if hasattr(Config, 'VISIONSPAYMENT_EMAIL') and Config.VISIONSPAYMENT_EMAIL else ''
        self.secret_key = str(Config.VISIONSPAYMENT_SECRET_KEY).strip() if hasattr(Config, 'VISIONSPAYMENT_SECRET_KEY') and Config.VISIONSPAYMENT_SECRET_KEY else ''

        self.token = None
        self.token_expiry = 0

    def generate_token(self, force_refresh=False):
        """
        Obtain Bearer JWT by calling POST /api/v1/jwt/token/generate
        Caches token in server-side memory with auto-refresh logic.
        """
        now = time.time()
        if not force_refresh and self.token and now < self.token_expiry:
            return {'success': True, 'token': self.token}

        try:
            url = f"{self.base_url}/api/v1/jwt/token/generate"
            payload = {
                'mid': self.mid,
                'email': self.email,
                'secretkey': self.secret_key
            }
            headers = {
                'accept': '*/*',
                'Content-Type': 'application/json'
            }

            print(f"[VisionsPayment] Generating token from {url} for mid: {self.mid}")
            response = requests.post(url, json=payload, headers=headers, timeout=25)

            try:
                data = response.json()
            except Exception:
                print(f"[VisionsPayment] Login response not JSON ({response.status_code}): {response.text[:200]}")
                return {'success': False, 'message': f"Token generation failed: status {response.status_code}"}

            print(f"[VisionsPayment] Token generation response status: {response.status_code}")

            # Check if token is present in data
            token = None
            if isinstance(data, dict):
                token = data.get('token') or data.get('jwt') or data.get('access_token')
                if not token and isinstance(data.get('data'), dict):
                    token = data['data'].get('token') or data['data'].get('jwt') or data['data'].get('access_token')
                elif not token and isinstance(data.get('data'), str):
                    token = data.get('data')

            if response.status_code in [200, 201] and token:
                self.token = str(token).strip()
                # Default cache expiry for 20 minutes (1200 seconds)
                expires_in = data.get('expiresInMinutes') or data.get('expires_in')
                if expires_in and isinstance(expires_in, (int, float)):
                    self.token_expiry = now + max(60, (float(expires_in) * 60) - 60)
                else:
                    self.token_expiry = now + 1200

                print("[VisionsPayment] Token acquired successfully.")
                return {'success': True, 'token': self.token}
            else:
                err_msg = data.get('message', 'Failed to generate token from VisionsPayment') if isinstance(data, dict) else str(data)
                print(f"[VisionsPayment] Token generation error: {err_msg}")
                return {'success': False, 'message': err_msg}

        except Exception as e:
            print(f"[VisionsPayment] Token generation exception: {e}")
            return {'success': False, 'message': str(e)}

    def get_headers(self, force_refresh=False):
        """
        Returns mandatory HTTP headers for VisionsPayment API:
        - Authorization: Bearer <token>
        - Content-Type: application/json
        - accept: */*
        """
        token_res = self.generate_token(force_refresh=force_refresh)
        if not token_res.get('success'):
            raise Exception(f"Failed to authenticate with VisionsPayment: {token_res.get('message')}")

        return {
            'Authorization': f"Bearer {self.token}",
            'Content-Type': 'application/json',
            'accept': '*/*'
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
            print(f"[VisionsPayment] Calculate charges error: {e}")
            return None, None, None
        finally:
            if conn:
                conn.close()

    def create_payin_order(self, merchant_id, order_data):
        """
        Create PayIn order via VisionsPayment API
        Endpoint: POST /api/v1/payin/create
        Prefix required: VP_...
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
                # Required prefix: VP_...
                # VisionsPayment requirement: RefID / Client_RefNo length must be between 15 and 35 chars
                # Format: VP_ + 14 digits timestamp + 6 digits random = 23 characters total
                timestamp_str = datetime.now().strftime('%Y%m%d%H%M%S')
                random_part = str(random.randint(100000, 999999))
                txn_id = f"VP_{timestamp_str}{random_part}"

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

                customer_full_name = f"{payee_fname} {payee_lname}".strip()
                payee_mobile = str(order_data.get('payee_mobile', '9876543210')).strip()
                payee_email = str(order_data.get('payee_email', 'customer@example.com')).strip()

                merchant_callback_url = order_data.get('callbackurl', order_data.get('callback_url', ''))

                # Insert initiated transaction
                cursor.execute("""
                    INSERT INTO payin_transactions (
                        txn_id, order_id, merchant_id, amount, charge_amount, net_amount,
                        status, pg_partner, payee_name, payee_email, payee_mobile,
                        payment_mode, callback_url, created_at, updated_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, 'INITIATED', 'VISIONSPAYMENT', %s, %s, %s, 'UPI', %s, NOW(), NOW())
                """, (
                    txn_id, order_id, merchant_id, amount, charge_amount, net_amount,
                    customer_full_name, payee_email, payee_mobile,
                    merchant_callback_url
                ))
                conn.commit()

                endpoint = f"{self.base_url}/api/v1/payin/create"

                # Format amount: int if whole number else 2 decimal places
                amount_formatted = str(int(amount)) if float(amount).is_integer() else str(round(amount, 2))

                payload = {
                    "RefID": txn_id,
                    "Amount": amount_formatted,
                    "Customer_Name": customer_full_name,
                    "Customer_Mobile": payee_mobile,
                    "Customer_Email": payee_email
                }

                print(f"[VisionsPayment] PayIn Request URL: {endpoint}")
                print(f"[VisionsPayment] PayIn Payload: {payload}")

                headers = self.get_headers()
                response = requests.post(endpoint, json=payload, headers=headers, timeout=30)

                # Auto-retry once on 401 Unauthorized
                if response.status_code == 401:
                    print("[VisionsPayment] 401 received, refreshing token and retrying...")
                    headers = self.get_headers(force_refresh=True)
                    response = requests.post(endpoint, json=payload, headers=headers, timeout=30)

                try:
                    data = response.json()
                except Exception:
                    print(f"[VisionsPayment] PayIn API Error (Not JSON): {response.status_code} - {response.text}")
                    cursor.execute("UPDATE payin_transactions SET status='FAILED' WHERE txn_id=%s", (txn_id,))
                    conn.commit()
                    return {'success': False, 'message': f"Gateway error ({response.status_code}): {response.text[:200]}"}

                print(f"[VisionsPayment] PayIn Response: {data}")

                # Success check: could be status_id 1, status == 1, success == True, or data present
                is_success = False
                if isinstance(data, dict):
                    if data.get('success') is True or data.get('status') in [1, '1', True, 'SUCCESS', 'success'] or data.get('status_id') in [1, '1']:
                        is_success = True
                    elif 'data' in data and data.get('data'):
                        is_success = True

                if is_success:
                    resp_data = data.get('data') if isinstance(data.get('data'), dict) else data
                    pg_txn_id = resp_data.get('txn_id') or resp_data.get('report_id') or resp_data.get('transaction_id') or data.get('txn_id', '')
                    intent_url = resp_data.get('intent_url') or resp_data.get('intentUrl') or resp_data.get('intent') or ''
                    upi_link = resp_data.get('upi_link') or resp_data.get('upiLink') or resp_data.get('upi_url') or ''
                    payment_link = resp_data.get('payment_link') or resp_data.get('paymentLink') or resp_data.get('payment_url') or ''
                    qr_code_url = resp_data.get('qr_code_url') or resp_data.get('qrCodeUrl') or ''
                    qr_string = resp_data.get('qr_string') or resp_data.get('qrString') or resp_data.get('qr') or ''

                    primary_url = upi_link or intent_url or payment_link or qr_code_url or qr_string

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
                        'pg_partner': 'VISIONSPAYMENT'
                    }
                else:
                    err_msg = data.get('message', 'Failed to create order on VisionsPayment') if isinstance(data, dict) else 'Failed to create order'
                    cursor.execute("UPDATE payin_transactions SET status='FAILED' WHERE txn_id=%s", (txn_id,))
                    conn.commit()
                    return {
                        'success': False,
                        'message': err_msg
                    }

        except Exception as e:
            print(f"[VisionsPayment] create_payin_order exception: {e}")
            import traceback
            traceback.print_exc()
            return {'success': False, 'message': str(e)}
        finally:
            if conn:
                conn.close()

    def initiate_payout(self, merchant_id, payout_data, admin_id=None):
        """
        Direct Payout via VisionsPayment API
        Endpoint: POST /api/v1/payout/create
        Prefix required: VP_TXN_...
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
            bene_mobile = str(payout_data.get('bene_mobile', '9876543210')).strip() or '9876543210'

            db_txn_id = str(payout_data.get('txn_id', '')).strip()
            # Ensure RefID / Client_RefNo length is strictly between 15 and 35 chars
            if not db_txn_id:
                db_txn_id = f"VP_TXN_{uuid.uuid4().hex[:12].upper()}"
            elif len(db_txn_id) < 15:
                pad_len = 15 - len(db_txn_id)
                db_txn_id = f"{db_txn_id}{uuid.uuid4().hex[:pad_len].upper()}"
            elif len(db_txn_id) > 35:
                db_txn_id = db_txn_id[:35]

            with conn.cursor() as cursor:
                cursor.execute("""
                    UPDATE payout_transactions
                    SET pg_partner = 'VISIONSPAYMENT', updated_at = NOW()
                    WHERE txn_id = %s
                """, (payout_data.get('txn_id', db_txn_id),))
                conn.commit()

            endpoint = f"{self.base_url}/api/v1/payout/create"

            payload = {
                "RefID": str(db_txn_id),
                "AccountNo": bank_account,
                "MobileNumber": bene_mobile,
                "PaymentMode": 1,
                "Amount": round(amount, 2),
                "HolderName": user_name,
                "IFSC": ifsc,
                "latlong": "0,0",
                "AccountType": "savings",
                "BankName": bank_name
            }

            print(f"[VisionsPayment] Payout Request URL: {endpoint}")
            print(f"[VisionsPayment] Payout Payload: {payload}")

            headers = self.get_headers()
            response = requests.post(endpoint, json=payload, headers=headers, timeout=30)

            if response.status_code == 401:
                print("[VisionsPayment] 401 received during payout, refreshing token and retrying...")
                headers = self.get_headers(force_refresh=True)
                response = requests.post(endpoint, json=payload, headers=headers, timeout=30)

            try:
                data = response.json()
            except Exception:
                print(f"[VisionsPayment] Payout API Error (Not JSON): {response.status_code} - {response.text}")
                return {'success': False, 'message': f"API Error ({response.status_code}): {response.text[:200]}"}

            print(f"[VisionsPayment] Payout Response: {data}")

            is_success = False
            if isinstance(data, dict):
                if data.get('success') is True or data.get('status') in [1, '1', True, 'SUCCESS', 'success'] or data.get('status_id') in [1, '1']:
                    is_success = True
                elif 'data' in data and data.get('data'):
                    is_success = True

            if is_success:
                resp_data = data.get('data') if isinstance(data.get('data'), dict) else {}
                pg_txn_id = resp_data.get('txn_id') or resp_data.get('report_id') or data.get('txn_id', '')
                status_val = resp_data.get('status') or data.get('status', 'QUEUED')
                order_id_val = resp_data.get('order_id') or data.get('order_id', db_txn_id)
                ref_id_val = resp_data.get('reference_id') or data.get('reference_id', db_txn_id)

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
                    'message': data.get('message', 'Payout failed at gateway') if isinstance(data, dict) else 'Payout failed'
                }

        except Exception as e:
            print(f"[VisionsPayment] initiate_payout exception: {e}")
            import traceback
            traceback.print_exc()
            return {'success': False, 'message': str(e)}
        finally:
            if conn:
                conn.close()

    def check_payout_status(self, txn_id):
        """
        Check payout status via GET /api/v1/check/status (Service_Id = 2)
        """
        return self._check_status(ref_id=txn_id, service_id=2)

    def check_payin_status(self, txn_id):
        """
        Check payin status via GET /api/v1/check/status (Service_Id = 1)
        """
        return self._check_status(ref_id=txn_id, service_id=1)

    def _check_status(self, ref_id, service_id):
        """
        Status check implementation for Payin (service_id=1) and Payout (service_id=2)
        """
        try:
            endpoint = f"{self.base_url}/api/v1/check/status"
            headers = self.get_headers()
            payload = {
                "RefId": str(ref_id),
                "Service_Id": str(service_id)
            }

            print(f"[VisionsPayment] Status Check Request: {endpoint} | Payload: {payload}")
            # The API doc specifies GET with JSON body
            response = requests.request('GET', endpoint, json=payload, headers=headers, timeout=25)

            if response.status_code == 401:
                headers = self.get_headers(force_refresh=True)
                response = requests.request('GET', endpoint, json=payload, headers=headers, timeout=25)

            try:
                data = response.json()
            except Exception:
                print(f"[VisionsPayment] Status check non-JSON ({response.status_code}): {response.text[:200]}")
                return {'success': False, 'message': f"HTTP {response.status_code}"}

            print(f"[VisionsPayment] Status Check Response: {data}")

            # Status codes from docs:
            # 1: Success, 2: Pending, 3: Failed
            resp_data = data.get('data') if isinstance(data.get('data'), dict) else data
            status_id = str(resp_data.get('status_id') or data.get('status_id') or resp_data.get('status') or '')
            
            if status_id in ['1', 'SUCCESS', 'success']:
                normalized_status = 'SUCCESS'
            elif status_id in ['3', 'FAILED', 'failed']:
                normalized_status = 'FAILED'
            else:
                normalized_status = 'INITIATED' if service_id == 1 else 'PROCESSING'

            utr = resp_data.get('utr') or data.get('utr') or ''
            pg_txn_id = resp_data.get('report_id') or resp_data.get('txn_id') or data.get('report_id') or ''

            return {
                'success': True,
                'status': normalized_status,
                'status_id': status_id,
                'utr': utr,
                'txn_id': pg_txn_id,
                'pg_txn_id': pg_txn_id,
                'raw': data
            }

        except Exception as e:
            print(f"[VisionsPayment] _check_status exception: {e}")
            return {'success': False, 'message': str(e)}


visionspayment_service = VisionsPaymentService()
