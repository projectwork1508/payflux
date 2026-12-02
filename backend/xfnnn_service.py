import hmac
import hashlib
import base64
import time
import requests
from config import Config
from database import get_db_connection
from simple_cache import cache_for_seconds


class XfnnnService:
    def __init__(self):
        self.base_url = Config.XFNNN_BASE_URL.rstrip('/') if hasattr(Config, 'XFNNN_BASE_URL') and Config.XFNNN_BASE_URL else 'https://openapi.xfnnn.com'
        self.merchant_id = str(Config.XFNNN_MERCHANT_ID).strip() if hasattr(Config, 'XFNNN_MERCHANT_ID') and Config.XFNNN_MERCHANT_ID else ''
        self.secret_key = str(Config.XFNNN_SECRET_KEY).strip() if hasattr(Config, 'XFNNN_SECRET_KEY') and Config.XFNNN_SECRET_KEY else ''
        self.amount_in_cents = getattr(Config, 'XFNNN_AMOUNT_IN_CENTS', True)

    def generate_signature(self, params):
        """
        XFNNN HMAC-SHA256 signature generation:
        1. Exclude 'sign', null, and empty string fields.
        2. Sort keys in ascending ASCII order (a-z).
        3. Concatenate key1=value1&key2=value2...
        4. Calculate HMAC-SHA256 with secret key.
        5. Encode result in Base64.
        """
        items = {}
        for k, v in params.items():
            if k == 'sign' or v is None or str(v).strip() == '':
                continue
            items[str(k)] = str(v)

        raw = "&".join(f"{k}={items[k]}" for k in sorted(items.keys()))
        signature_bytes = hmac.new(
            self.secret_key.encode('utf-8'),
            raw.encode('utf-8'),
            hashlib.sha256
        ).digest()
        return base64.b64encode(signature_bytes).decode('utf-8')

    def verify_signature(self, params):
        """
        Verify incoming callback or response signature
        """
        received_sign = params.get('sign')
        if not received_sign:
            return False
        calculated_sign = self.generate_signature(params)
        return hmac.compare_digest(str(calculated_sign).strip(), str(received_sign).strip())

    @cache_for_seconds(60)
    def calculate_charges(self, amount, scheme_id, service_type='PAYIN'):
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
            print(f"Calculate charges error: {e}")
            return None, None, None
        finally:
            if conn:
                conn.close()

    def create_payin_order(self, merchant_id, order_data):
        """
        Create Payin Order via XFNNN API
        Endpoint: {Gateway}/api/v1/openapi/payin/create
        """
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

                order_id = order_data.get('orderid')
                txn_id = f"XFN_{merchant_id}_{order_id}_{int(time.time())}"

                # Base callback url on api.payflux.online
                base_api_url = Config.API_BASE_URL.rstrip('/') if hasattr(Config, 'API_BASE_URL') and Config.API_BASE_URL else 'https://api.payflux.online'
                gateway_callback_url = f"{base_api_url}/api/callback/xfnnn/payin"

                merchant_callback_url = order_data.get('callbackurl', order_data.get('callback_url', ''))

                # Insert initiated transaction
                cursor.execute("""
                    INSERT INTO payin_transactions (
                        txn_id, order_id, merchant_id, amount, charge_amount, net_amount,
                        status, pg_partner, payee_name, payee_email, payee_mobile,
                        payment_mode, callback_url, created_at, updated_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, 'INITIATED', 'XFNNN', %s, %s, %s, 'UPI', %s, NOW(), NOW())
                """, (
                    txn_id, order_id, merchant_id, amount, charge_amount, net_amount,
                    order_data.get('payee_fname', ''), order_data.get('payee_email', ''), order_data.get('payee_mobile', ''),
                    merchant_callback_url
                ))
                conn.commit()

                endpoint = f"{self.base_url}/api/v1/openapi/payin/create"

                # Amount in cents (if configured) or integer rupees
                if self.amount_in_cents:
                    req_amount = int(round(amount * 100))
                else:
                    req_amount = int(round(amount))

                timestamp_ms = int(time.time() * 1000)

                payload = {
                    "merchantId": str(self.merchant_id),
                    "outOrderNo": txn_id,
                    "amount": req_amount,
                    "notifyUrl": gateway_callback_url,
                    "timestamp": timestamp_ms
                }

                if order_data.get('return_url'):
                    payload['returnUrl'] = order_data['return_url']

                payload['sign'] = self.generate_signature(payload)

                headers = {
                    'Content-Type': 'application/json; charset=UTF-8'
                }

                print(f"XFNNN Payin Request URL: {endpoint}")
                print(f"XFNNN Payin Request Payload: {payload}")

                response = requests.post(endpoint, json=payload, headers=headers, timeout=30)

                try:
                    data = response.json()
                except Exception:
                    print(f"XFNNN Payin API Error (Not JSON): {response.status_code} - {response.text}")
                    return {'success': False, 'message': f"API Error: {response.text[:200]}"}

                print(f"XFNNN Payin Response: {data}")

                code = data.get('code')
                # Code 200 represents success according to spec
                if (code == 200 or str(code) == '200') and 'data' in data:
                    resp_data = data['data']
                    pay_url = resp_data.get('payUrl', '')
                    upi_link = resp_data.get('upiLink', '')
                    upi_vpa = resp_data.get('upi', '')
                    pg_order_no = resp_data.get('outOrderNo', txn_id)
                    
                    # Use upiLink parameter in the response for payin
                    primary_url = upi_link if upi_link else pay_url

                    return {
                        'success': True,
                        'payment_url': primary_url,
                        'payment_link': primary_url,
                        'upi_link': upi_link,
                        'intent_url': upi_link or primary_url,
                        'qr_string': upi_link or primary_url,
                        'qr_code_url': upi_link or primary_url,
                        'vpa': upi_vpa,
                        'pay_url': pay_url,
                        'txn_id': txn_id,
                        'order_id': order_id,
                        'amount': amount,
                        'charge_amount': charge_amount,
                        'net_amount': net_amount,
                        'pg_txn_id': pg_order_no
                    }
                else:
                    err_msg = data.get('msg', 'Unknown error from XFNNN Payin API')
                    cursor.execute("UPDATE payin_transactions SET status='FAILED' WHERE txn_id=%s", (txn_id,))
                    conn.commit()
                    return {
                        'success': False,
                        'message': err_msg
                    }
        except Exception as e:
            print(f"XFNNN create_payin_order exception: {e}")
            import traceback
            traceback.print_exc()
            return {'success': False, 'message': str(e)}
        finally:
            if conn:
                conn.close()

    def query_payin_order(self, out_order_no):
        """
        Query Payin Order
        Endpoint: {Gateway}/api/v1/openapi/payin/query
        """
        try:
            endpoint = f"{self.base_url}/api/v1/openapi/payin/query"
            timestamp_ms = int(time.time() * 1000)

            payload = {
                "merchantId": str(self.merchant_id),
                "outOrderNo": str(out_order_no),
                "timestamp": timestamp_ms
            }
            payload['sign'] = self.generate_signature(payload)

            headers = {
                'Content-Type': 'application/json; charset=UTF-8'
            }

            response = requests.post(endpoint, json=payload, headers=headers, timeout=30)
            return response.json()
        except Exception as e:
            print(f"XFNNN query_payin_order error: {e}")
            return {'code': 400, 'msg': str(e)}

    def initiate_payout(self, merchant_id, payout_data, admin_id=None):
        """
        Initiate Payout Order via XFNNN API
        Endpoint: {Gateway}/api/v1/openapi/payout/create
        """
        conn = None
        try:
            conn = get_db_connection()
            if not conn:
                return {'success': False, 'message': 'Database connection failed'}

            amount = float(payout_data['amount'])
            bank_account = payout_data.get('bene_account', '')
            ifsc = payout_data.get('bene_ifsc', '')
            user_name = payout_data.get('bene_name', 'Customer')
            db_txn_id = payout_data.get('txn_id', '')

            base_api_url = Config.API_BASE_URL.rstrip('/') if hasattr(Config, 'API_BASE_URL') and Config.API_BASE_URL else 'https://api.payflux.online'
            callback_url = f"{base_api_url}/api/callback/xfnnn/payout"

            with conn.cursor() as cursor:
                cursor.execute("""
                    UPDATE payout_transactions
                    SET pg_partner = 'XFNNN', updated_at = NOW()
                    WHERE txn_id = %s
                """, (db_txn_id,))
                conn.commit()

            endpoint = f"{self.base_url}/api/v1/openapi/payout/create"

            # Amount in cents (if configured) or integer rupees
            if self.amount_in_cents:
                req_amount = int(round(amount * 100))
            else:
                req_amount = int(round(amount))

            timestamp_ms = int(time.time() * 1000)

            payload = {
                "merchantId": str(self.merchant_id),
                "outOrderNo": str(db_txn_id),
                "ifsc": str(ifsc).strip().upper(),
                "name": str(user_name).strip() or 'Customer',
                "account": str(bank_account).strip(),
                "amount": req_amount,
                "notifyUrl": callback_url,
                "timestamp": timestamp_ms
            }

            payload['sign'] = self.generate_signature(payload)

            headers = {
                'Content-Type': 'application/json; charset=UTF-8'
            }

            print(f"XFNNN Payout Request URL: {endpoint}")
            print(f"XFNNN Payout Request Payload: {payload}")

            response = requests.post(endpoint, json=payload, headers=headers, timeout=30)

            try:
                data = response.json()
            except Exception:
                print(f"XFNNN Payout API Error (Not JSON): {response.status_code} - {response.text}")
                return {'success': False, 'message': f"API Error: {response.text[:200]}"}

            print(f"XFNNN Payout Response: {data}")

            code = data.get('code')
            if (code == 200 or str(code) == '200') and 'data' in data:
                return {
                    'success': True,
                    'status': 'QUEUED',
                    'orderId': data['data'].get('outOrderNo', db_txn_id),
                    'message': 'Payout submitted successfully'
                }
            return {
                'success': False,
                'message': data.get('msg', 'Unknown error from XFNNN Payout API')
            }
        except Exception as e:
            print(f"XFNNN initiate_payout exception: {e}")
            import traceback
            traceback.print_exc()
            return {'success': False, 'message': str(e)}
        finally:
            if conn:
                conn.close()

    def query_payout_order(self, out_order_no):
        """
        Query Payout Order
        Endpoint: {Gateway}/api/v1/openapi/payout/query
        """
        try:
            endpoint = f"{self.base_url}/api/v1/openapi/payout/query"
            timestamp_ms = int(time.time() * 1000)

            payload = {
                "merchantId": str(self.merchant_id),
                "outOrderNo": str(out_order_no),
                "timestamp": timestamp_ms
            }
            payload['sign'] = self.generate_signature(payload)

            headers = {
                'Content-Type': 'application/json; charset=UTF-8'
            }

            response = requests.post(endpoint, json=payload, headers=headers, timeout=30)
            return response.json()
        except Exception as e:
            print(f"XFNNN query_payout_order error: {e}")
            return {'code': 400, 'msg': str(e)}


xfnnn_service = XfnnnService()
