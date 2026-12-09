"""
UdyogPay Payin API Service (API version 2)
Integrates UPI Intent / Dynamic QR payments from UdyogPay.
Supports Multi-Account Configurations:
- udyogpay: Account 1 (Default)
- udyogpay2: Account 2 (Route / Merchant ID mapping)
- udyogpay3: Account 3 (Route / Merchant ID mapping)
- udyogpay4: Account 4 (Route / Merchant ID mapping)
- udyogpay5: Account 5 (Route / Merchant ID mapping)

Handles token auth per account, order creation (-0.01 deduction for accounts 1-3, full amount for accounts 4-5),
status checks, notice signature verification, and automated background reconciliation.
"""

import os
import re
import json
import time
import base64
import hmac
import hashlib
import tempfile
import threading
import requests
from datetime import datetime, timezone
from dotenv import load_dotenv
from config import Config
from database import get_db_connection

try:
    import fcntl
    HAS_FCNTL = True
except ImportError:
    HAS_FCNTL = False


class UdyogPayService:
    def __init__(self):
        self.txn_prefix = 'UD_'
        self._tokens = {}  # {account_key: {'token': str, 'expires_at': float, 'client_id': str}}
        self._last_auth_error = {}
        self._lock = threading.Lock()
        self._token_cache_file = os.path.join(tempfile.gettempdir(), 'udyogpay_tokens_cache.json')
        self.reload_config()

    @staticmethod
    def _env_val(key, default=''):
        val = os.getenv(key)
        if val is not None and str(val).strip() != '':
            return str(val).strip()
        cfg_val = getattr(Config, key, default)
        return str(cfg_val if cfg_val is not None else default).strip()

    def reload_config(self):
        """Reload configuration for all UdyogPay accounts from .env / Config"""
        env_path = os.path.join(os.path.dirname(__file__), '.env')
        if os.path.exists(env_path):
            load_dotenv(env_path, override=True)

        self.accounts = {
            'udyogpay': {
                'key': 'udyogpay',
                'name': 'UdyogPay (Account 1 - Default)',
                'pg_partner': 'UDYOGPAY',
                'base_url': self._env_val('UDYOGPAY_BASE_URL', 'https://payments.udyogpay.in').rstrip('/'),
                'merchant_id': self._env_val('UDYOGPAY_MERCHANT_ID', ''),
                'client_id': self._env_val('UDYOGPAY_CLIENT_ID', ''),
                'client_secret': self._env_val('UDYOGPAY_CLIENT_SECRET', ''),
                'notice_signing_secret': self._env_val('UDYOGPAY_NOTICE_SIGNING_SECRET', ''),
                'merchant_ids': [],
                'callback_endpoint': '/api/callback/udyogpay/payin'
            },
            'udyogpay2': {
                'key': 'udyogpay2',
                'name': 'UdyogPay 2 (Account 2)',
                'pg_partner': 'UDYOGPAY',
                'base_url': self._env_val('UDYOGPAY2_BASE_URL', 'https://payments.udyogpay.in').rstrip('/'),
                'merchant_id': self._env_val('UDYOGPAY2_MERCHANT_ID', ''),
                'client_id': self._env_val('UDYOGPAY2_CLIENT_ID', ''),
                'client_secret': self._env_val('UDYOGPAY2_CLIENT_SECRET', ''),
                'notice_signing_secret': self._env_val('UDYOGPAY2_NOTICE_SIGNING_SECRET', ''),
                'merchant_ids': [
                    m.strip() for m in (self._env_val('UDYOGPAY2_MERCHANT_IDS', '') or self._env_val('UDYOGPAY2_MERCHANT_ID_PAYFLUX', '')).split(',')
                    if m.strip()
                ],
                'callback_endpoint': '/api/callback/udyogpay2/payin'
            },
            'udyogpay3': {
                'key': 'udyogpay3',
                'name': 'UdyogPay 3 (Account 3)',
                'pg_partner': 'UDYOGPAY',
                'base_url': self._env_val('UDYOGPAY3_BASE_URL', 'https://payments.udyogpay.in').rstrip('/'),
                'merchant_id': self._env_val('UDYOGPAY3_MERCHANT_ID', ''),
                'client_id': self._env_val('UDYOGPAY3_CLIENT_ID', ''),
                'client_secret': self._env_val('UDYOGPAY3_CLIENT_SECRET', ''),
                'notice_signing_secret': self._env_val('UDYOGPAY3_NOTICE_SIGNING_SECRET', ''),
                'merchant_ids': [
                    m.strip() for m in (self._env_val('UDYOGPAY3_MERCHANT_IDS', '') or self._env_val('UDYOGPAY3_MERCHANT_ID_PAYFLUX', '')).split(',')
                    if m.strip()
                ],
                'callback_endpoint': '/api/callback/udyogpay3/payin'
            },
            'udyogpay4': {
                'key': 'udyogpay4',
                'name': 'UdyogPay 4 (Account 4)',
                'pg_partner': 'UDYOGPAY',
                'base_url': self._env_val('UDYOGPAY4_BASE_URL', 'https://payments.udyogpay.in').rstrip('/'),
                'merchant_id': self._env_val('UDYOGPAY4_MERCHANT_ID', ''),
                'client_id': self._env_val('UDYOGPAY4_CLIENT_ID', ''),
                'client_secret': self._env_val('UDYOGPAY4_CLIENT_SECRET', ''),
                'notice_signing_secret': self._env_val('UDYOGPAY4_NOTICE_SIGNING_SECRET', ''),
                'merchant_ids': [
                    m.strip() for m in (self._env_val('UDYOGPAY4_MERCHANT_IDS', '') or self._env_val('UDYOGPAY4_MERCHANT_ID_PAYFLUX', '')).split(',')
                    if m.strip()
                ],
                'callback_endpoint': '/api/callback/udyogpay4/payin'
            },
            'udyogpay5': {
                'key': 'udyogpay5',
                'name': 'UdyogPay 5 (Account 5)',
                'pg_partner': 'UDYOGPAY',
                'base_url': self._env_val('UDYOGPAY5_BASE_URL', 'https://payments.udyogpay.in').rstrip('/'),
                'merchant_id': self._env_val('UDYOGPAY5_MERCHANT_ID', ''),
                'client_id': self._env_val('UDYOGPAY5_CLIENT_ID', ''),
                'client_secret': self._env_val('UDYOGPAY5_CLIENT_SECRET', ''),
                'notice_signing_secret': self._env_val('UDYOGPAY5_NOTICE_SIGNING_SECRET', ''),
                'merchant_ids': [
                    m.strip() for m in (self._env_val('UDYOGPAY5_MERCHANT_IDS', '') or self._env_val('UDYOGPAY5_MERCHANT_ID_PAYFLUX', '')).split(',')
                    if m.strip()
                ],
                'callback_endpoint': '/api/callback/udyogpay5/payin'
            }
        }

        # Backwards-compatible properties pointing to default account
        def_acc = self.accounts['udyogpay']
        self.base_url = def_acc['base_url']
        self.merchant_id = def_acc['merchant_id']
        self.client_id = def_acc['client_id']
        self.client_secret = def_acc['client_secret']
        self.notice_signing_secret = def_acc['notice_signing_secret']
        self.pg_partner_name = 'UDYOGPAY'

    def resolve_account(self, merchant_id=None, pg_partner=None, account_override=None):
        """
        Determine which UdyogPay account to use:
        1. Explicit account_override ('udyogpay', 'udyogpay2', 'udyogpay3', 'udyogpay4', 'udyogpay5')
        2. Match pg_partner ('UDYOGPAY2', 'UDYOGPAY3', 'UDYOGPAY4', 'UDYOGPAY5')
        3. Match merchant_id against UDYOGPAY2_MERCHANT_IDS, UDYOGPAY3_MERCHANT_IDS, UDYOGPAY4_MERCHANT_IDS, or UDYOGPAY5_MERCHANT_IDS
        4. Fallback to default 'udyogpay'
        """
        self.reload_config()

        if account_override and account_override.lower() in self.accounts:
            return self.accounts[account_override.lower()]

        pg_upper = str(pg_partner or '').upper().strip()
        if pg_upper in ['UDYOGPAY2', 'UDYOG2', 'UD2']:
            return self.accounts['udyogpay2']
        if pg_upper in ['UDYOGPAY3', 'UDYOG3', 'UD3']:
            return self.accounts['udyogpay3']
        if pg_upper in ['UDYOGPAY4', 'UDYOG4', 'UD4']:
            return self.accounts['udyogpay4']
        if pg_upper in ['UDYOGPAY5', 'UDYOG5', 'UD5']:
            return self.accounts['udyogpay5']

        m_str = str(merchant_id or '').strip()
        if m_str:
            if m_str in self.accounts['udyogpay2']['merchant_ids']:
                return self.accounts['udyogpay2']
            if m_str in self.accounts['udyogpay3']['merchant_ids']:
                return self.accounts['udyogpay3']
            if m_str in self.accounts['udyogpay4']['merchant_ids']:
                return self.accounts['udyogpay4']
            if m_str in self.accounts['udyogpay5']['merchant_ids']:
                return self.accounts['udyogpay5']

        return self.accounts['udyogpay']

    def _read_shared_token(self, key, client_id):
        """Read valid token shared across Gunicorn workers from temp cache file."""
        try:
            if not os.path.exists(self._token_cache_file):
                return None
            with open(self._token_cache_file, 'r', encoding='utf-8') as f:
                data = json.load(f)
            entry = data.get(key)
            if (
                isinstance(entry, dict)
                and entry.get('client_id') == client_id
                and entry.get('token')
                and (entry.get('expires_at', 0) - time.time()) > 60
            ):
                return entry
        except Exception:
            pass
        return None

    def _write_shared_token(self, key, entry):
        """Persist valid token to shared cache file so multiple workers reuse it."""
        try:
            data = {}
            if os.path.exists(self._token_cache_file):
                try:
                    with open(self._token_cache_file, 'r', encoding='utf-8') as f:
                        data = json.load(f) or {}
                except Exception:
                    data = {}
            data[key] = entry
            tmp_file = f"{self._token_cache_file}.{os.getpid()}.tmp"
            with open(tmp_file, 'w', encoding='utf-8') as f:
                json.dump(data, f)
            os.replace(tmp_file, self._token_cache_file)
        except Exception:
            pass

    def get_access_token(self, account_key='udyogpay', force_refresh=False):
        """
        Get cached access token (shared across workers) or request a new one for specific UdyogPay account
        POST /api/v2/auth/token
        """
        self.reload_config()
        acc = self.accounts.get(account_key, self.accounts['udyogpay'])
        key = acc['key']
        client_id = acc['client_id']
        client_secret = acc['client_secret']
        base_url = acc['base_url']

        if not client_id or not client_secret:
            err_msg = f"Client ID or Client Secret not configured in .env for {key}"
            self._last_auth_error[key] = err_msg
            print(f"❌ UdyogPay ({key}) Error: {err_msg}")
            return None

        now = time.time()
        cached = self._tokens.get(key)
        if not force_refresh and cached and cached.get('client_id') == client_id and (cached['expires_at'] - now) > 60:
            return cached['token']

        if not force_refresh:
            shared = self._read_shared_token(key, client_id)
            if shared:
                self._tokens[key] = shared
                return shared['token']

        with self._lock:
            cached = self._tokens.get(key)
            if not force_refresh and cached and cached.get('client_id') == client_id and (cached['expires_at'] - time.time()) > 60:
                return cached['token']

            if not force_refresh:
                shared = self._read_shared_token(key, client_id)
                if shared:
                    self._tokens[key] = shared
                    return shared['token']

            url = f"{base_url}/api/v2/auth/token"
            headers = {'Content-Type': 'application/json'}
            body = {
                'clientId': client_id,
                'clientSecret': client_secret
            }

            try:
                print(f"🔑 Requesting new UdyogPay ({key}) token from: {url} (clientId={client_id[:12]}...)")
                response = requests.post(url, json=body, headers=headers, timeout=20)

                if response.status_code != 200:
                    detail = response.text
                    try:
                        err_json = response.json()
                        code = err_json.get('code', '')
                        msg = err_json.get('error') or err_json.get('message') or response.text
                        detail = f"{code}: {msg}".strip(": ")
                    except Exception:
                        pass
                    if response.status_code == 429 and response.headers.get('Retry-After'):
                        detail = f"{detail} (Retry-After: {response.headers.get('Retry-After')}s)"
                    err_msg = f"HTTP {response.status_code} ({detail})"
                    self._last_auth_error[key] = err_msg
                    print(f"❌ Failed to get UdyogPay ({key}) token: {err_msg}")
                    return None

                data = response.json()
                token = data.get('accessToken')
                if not token:
                    err_msg = f"Missing accessToken in response: {response.text[:200]}"
                    self._last_auth_error[key] = err_msg
                    print(f"❌ Failed to get UdyogPay ({key}) token: {err_msg}")
                    return None

                expires_in = int(data.get('expiresIn', 900))
                entry = {
                    'token': token,
                    'expires_at': time.time() + expires_in,
                    'client_id': client_id
                }
                self._tokens[key] = entry
                self._write_shared_token(key, entry)
                self._last_auth_error.pop(key, None)
                print(f"✓ UdyogPay ({key}) token generated successfully (expires in {expires_in}s)")
                return token

            except Exception as e:
                err_msg = f"Connection error: {str(e)}"
                self._last_auth_error[key] = err_msg
                print(f"❌ UdyogPay ({key}) token request error: {e}")
                return None

    def calculate_charges(self, amount, scheme_id, service_type='payin'):
        """Calculate charges and net amount for the transaction based on merchant scheme"""
        conn = get_db_connection()
        if not conn:
            return 0.00, amount, 'FIXED'

        try:
            with conn.cursor() as cursor:
                cursor.execute("""
                    SELECT charge_type, charge_value
                    FROM scheme_details
                    WHERE scheme_id = %s
                    AND service_type = %s
                    AND is_active = 1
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
                else:  # FIXED
                    charge_amount = charge_value

                net_amount = amount - charge_amount
                return round(charge_amount, 2), round(net_amount, 2), charge_type

        except Exception as e:
            print(f"UdyogPay calculate charges error: {e}")
            return 0.00, amount, 'FIXED'
        finally:
            if conn:
                conn.close()

    def create_payin_order(self, merchant_id, order_data, account_override=None):
        """
        Create a new UPI Payin order with UdyogPay.
        POST /api/v2/payments/create

        - Forwards amount minus ₹0.01 to UdyogPay for accounts 1-3 (e.g. ₹100 -> ₹99.99, 9999 paise).
        - Forwards full exact amount for accounts 4 and 5 (no 0.01 deduction).
        - Saves original amount (₹100) in database payin_transactions.
        - Calculates charges and net amounts on original amount.
        - Dynamically selects account credentials (udyogpay, udyogpay2, udyogpay3, udyogpay4, udyogpay5) based on merchant_id / routing.
        - Sets respective callback URL (e.g. /api/callback/udyogpay4/payin).
        """
        conn = None
        try:
            profile = self.resolve_account(merchant_id, order_data.get('pg_partner'), account_override)
            account_key = profile['key']
            pg_partner_name = profile['pg_partner']

            print(f"[UdyogPay] Creating payin order for merchant {merchant_id} using account: {profile['name']} ({account_key})")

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
                    return {'success': False, 'message': 'Invalid amount. Minimum amount is ₹1.00.'}

                # Accounts 4 and 5: forward full exact amount without 0.01 deduction
                # Accounts 1, 2, and 3: deduct 0.01 rupees when forwarding to UdyogPay
                if account_key in ['udyogpay4', 'udyogpay5']:
                    udyog_amount = round(amount, 2)
                    amount_paise = int(round(udyog_amount * 100))
                    remarks_note = f"[{profile['name']}] Main Amount: ₹{amount:.2f}, UdyogPay Amount: ₹{udyog_amount:.2f}"
                else:
                    if amount <= 0.01:
                        return {'success': False, 'message': 'Invalid amount. Minimum amount is ₹1.00.'}
                    udyog_amount = round(amount - 0.01, 2)
                    amount_paise = int(round(udyog_amount * 100))
                    remarks_note = f"[{profile['name']}] Main Amount: ₹{amount:.2f}, UdyogPay Amount: ₹{udyog_amount:.2f} (-₹0.01)"

                # Calculate merchant charges on the main requested amount
                charge_amount, net_amount, charge_type = self.calculate_charges(
                    amount, merchant.get('scheme_id')
                )
                if charge_amount is None:
                    charge_amount = 0.00
                    net_amount = amount
                    charge_type = 'FIXED'

                # Format merchant order id and txn_id with UD_ prefix (max 64 chars)
                timestamp_str = datetime.now().strftime('%Y%m%d%H%M%S')
                merchant_order_id = str(order_data.get('orderid', '')).strip()
                clean_order_id = re.sub(r'[^a-zA-Z0-9_-]', '', merchant_order_id)[:24]
                clean_merchant_id = re.sub(r'[^a-zA-Z0-9_-]', '', str(merchant_id))[:12]
                txn_id = f"{self.txn_prefix}{clean_merchant_id}_{clean_order_id}_{timestamp_str}"[:64]

                firstname = str(order_data.get('payee_fname', '')).strip()
                lastname = str(order_data.get('payee_lname', '')).strip()
                full_name = f"{firstname} {lastname}".strip() or 'Customer'
                email = str(order_data.get('payee_email', '')).strip() or 'customer@payflux.online'
                phone_raw = re.sub(r'\D', '', str(order_data.get('payee_mobile', '')))
                phone_10 = phone_raw[-10:] if len(phone_raw) >= 10 else '9999999999'
                product_info = str(order_data.get('productinfo', 'Payment')).strip()

                callback_url = order_data.get('callbackurl') or order_data.get('callback_url')
                if not callback_url:
                    base_url = getattr(Config, 'API_BASE_URL', getattr(Config, 'BACKEND_URL', 'https://api.payflux.online')).rstrip('/')
                    callback_url = f"{base_url}{profile['callback_endpoint']}"

                if not profile['merchant_id']:
                    return {'success': False, 'message': f'UdyogPay ({account_key}) Merchant ID is not configured in .env'}

                # Obtain access token for this specific account
                token = self.get_access_token(account_key=account_key)
                if not token:
                    reason = self._last_auth_error.get(account_key) or 'Check credentials or IP rate limit'
                    return {'success': False, 'message': f'Failed to authenticate with UdyogPay ({account_key}): {reason}'}

                # Build UdyogPay create payload
                metadata = {
                    'merchant_id': str(merchant_id)[:40],
                    'txn_id': str(txn_id)[:40],
                    'order_id': str(merchant_order_id)[:40],
                    'orig_amt': f"{amount:.2f}",
                    'account_key': account_key
                }
                if callback_url:
                    metadata['callback_url'] = str(callback_url)[:200]

                payload = {
                    'merchantId': profile['merchant_id'],
                    'merchantOrderId': txn_id,
                    'amountPaise': amount_paise,
                    'currency': 'INR',
                    'expiryMinutes': 15,
                    'customer': {
                        'id': f"CUST-{clean_merchant_id}"[:64],
                        'name': full_name[:100],
                        'email': email[:100],
                        'phone': phone_10
                    },
                    'metadata': metadata
                }

                headers = {
                    'Authorization': f"Bearer {token}",
                    'Client-Id': profile['client_id'],
                    'Client-Secret': profile['client_secret'],
                    'Content-Type': 'application/json'
                }

                url = f"{profile['base_url']}/api/v2/payments/create"
                print(f"📱 Creating UdyogPay order at {url} (Txn: {txn_id}, AmountPaise: {amount_paise}, Account: {account_key})")

                response = requests.post(url, json=payload, headers=headers, timeout=25)

                # If token expired, refresh once and retry
                if response.status_code == 401:
                    print(f"⚠ UdyogPay ({account_key}) returned 401, refreshing token and retrying once...")
                    token = self.get_access_token(account_key=account_key, force_refresh=True)
                    headers['Authorization'] = f"Bearer {token}"
                    response = requests.post(url, json=payload, headers=headers, timeout=25)

                print(f"📥 UdyogPay ({account_key}) create response HTTP {response.status_code}: {response.text}")

                if response.status_code != 200:
                    err_msg = 'Payment creation failed with UdyogPay'
                    try:
                        err_json = response.json()
                        err_msg = err_json.get('error') or err_json.get('code') or response.text
                    except Exception:
                        err_msg = response.text
                    return {'success': False, 'message': f"UdyogPay error: {err_msg}"}

                resp_data = response.json()
                udyogpay_txn_id = resp_data.get('udyogpayTxnId') or ''
                payment_intent = resp_data.get('paymentIntent') or ''

                # Insert into payin_transactions with original amount and remarks note
                cursor.execute("""
                    INSERT INTO payin_transactions (
                        txn_id, merchant_id, order_id, amount, charge_amount, 
                        charge_type, net_amount, payee_name, payee_email, 
                        payee_mobile, product_info, status, pg_partner,
                        pg_txn_id, callback_url, remarks, created_at
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW()
                    )
                """, (
                    txn_id, merchant_id, merchant_order_id, amount,
                    charge_amount, charge_type, net_amount,
                    full_name, email, phone_10, product_info,
                    'INITIATED', pg_partner_name, udyogpay_txn_id,
                    callback_url, remarks_note
                ))

                conn.commit()
                print(f"✓ UdyogPay Transaction created: {txn_id} (Account: {account_key}, UdyogPay ID: {udyogpay_txn_id}, Main Amt: {amount}, Sent: {udyog_amount})")

                # Launch background status check threads (e.g. at 20s, 60s)
                self.auto_check_status_after_delay(txn_id, udyogpay_txn_id, delay_seconds=20)
                self.auto_check_status_after_delay(txn_id, udyogpay_txn_id, delay_seconds=60)

                return {
                    'success': True,
                    'message': 'Order created successfully',
                    'txn_id': txn_id,
                    'order_id': merchant_order_id,
                    'pg_order_id': udyogpay_txn_id,
                    'amount': amount,
                    'charge_amount': charge_amount,
                    'net_amount': net_amount,
                    'qr_string': payment_intent,
                    'qr_code_url': payment_intent,
                    'upi_link': payment_intent,
                    'intent_url': payment_intent,
                    'payment_link': payment_intent,
                    'tiny_url': '',
                    'payment_params': {},
                    'expires_in': 900,
                    'vpa': '',
                    'pg_partner': pg_partner_name,
                    'account_key': account_key,
                    'remarks': remarks_note
                }

        except Exception as e:
            if conn:
                conn.rollback()
            print(f"❌ UdyogPay create payin order error: {e}")
            import traceback
            traceback.print_exc()
            return {'success': False, 'message': f"Internal error: {str(e)}"}
        finally:
            if conn:
                conn.close()

    def check_payment_status(self, merchant_order_id, account_key=None, merchant_id=None, pg_partner=None):
        """
        Fetch payment status from UdyogPay Status API:
        GET /api/v2/payments/merchant/{merchantId}/order/{merchantOrderId}
        Automatically identifies the correct account credentials based on transaction details.
        """
        self.reload_config()

        # If account_key not explicitly provided, look up from payin_transactions
        if not account_key:
            conn = get_db_connection()
            if conn:
                try:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            SELECT merchant_id, pg_partner, callback_url, remarks
                            FROM payin_transactions
                            WHERE txn_id = %s OR order_id = %s OR pg_txn_id = %s
                            ORDER BY created_at DESC LIMIT 1
                        """, (merchant_order_id, merchant_order_id, merchant_order_id))
                        txn_record = cursor.fetchone()
                        if txn_record:
                            merchant_id = merchant_id or txn_record.get('merchant_id')
                            pg_partner = pg_partner or txn_record.get('pg_partner')
                            cb = txn_record.get('callback_url') or ''
                            rem = txn_record.get('remarks') or ''
                            if 'udyogpay5' in cb or 'udyogpay5' in rem.lower():
                                account_key = 'udyogpay5'
                            elif 'udyogpay4' in cb or 'udyogpay4' in rem.lower():
                                account_key = 'udyogpay4'
                            elif 'udyogpay3' in cb or 'udyogpay3' in rem.lower():
                                account_key = 'udyogpay3'
                            elif 'udyogpay2' in cb or 'udyogpay2' in rem.lower():
                                account_key = 'udyogpay2'
                except Exception as e:
                    print(f"[UdyogPay Status Lookup] DB query error: {e}")
                finally:
                    conn.close()

        profile = self.resolve_account(merchant_id=merchant_id, pg_partner=pg_partner, account_override=account_key)
        resolved_key = profile['key']

        token = self.get_access_token(account_key=resolved_key)
        if not token:
            reason = self._last_auth_error.get(resolved_key) or 'Check credentials'
            return {'success': False, 'message': f'Failed to authenticate with UdyogPay ({resolved_key}): {reason}'}

        url = f"{profile['base_url']}/api/v2/payments/merchant/{profile['merchant_id']}/order/{merchant_order_id}"
        headers = {'Authorization': f"Bearer {token}"}

        try:
            response = requests.get(url, headers=headers, timeout=20)

            # Retry once on 401
            if response.status_code == 401:
                token = self.get_access_token(account_key=resolved_key, force_refresh=True)
                headers['Authorization'] = f"Bearer {token}"
                response = requests.get(url, headers=headers, timeout=20)

            if response.status_code != 200:
                return {
                    'success': False,
                    'status_code': response.status_code,
                    'message': f"UdyogPay ({resolved_key}) status check failed HTTP {response.status_code}: {response.text}"
                }

            data = response.json()
            raw_status = (data.get('status') or '').upper().strip()
            utr = data.get('utr') or ''
            udyogpay_txn_id = data.get('udyogpayTxnId') or ''

            mapped_status = 'PENDING'
            if raw_status == 'SUCCESS':
                mapped_status = 'SUCCESS'
            elif raw_status in ['FAILED', 'DROPPED']:
                mapped_status = 'FAILED'

            return {
                'success': True,
                'status': mapped_status,
                'raw_status': raw_status,
                'utr': utr,
                'udyogpay_txn_id': udyogpay_txn_id,
                'account_key': resolved_key,
                'data': data
            }

        except Exception as e:
            print(f"❌ UdyogPay ({resolved_key}) check payment status error: {e}")
            return {'success': False, 'message': str(e)}

    def verify_notice_signature(self, headers, raw_body, account_key='udyogpay'):
        """
        Verify incoming notice signature according to UdyogPay documentation:
        Base64(HMAC-SHA256(signing secret, timestamp + "." + raw body))
        Uses the specific account's signing secret.
        """
        self.reload_config()
        profile = self.accounts.get(account_key, self.accounts['udyogpay'])
        secret = profile['notice_signing_secret']

        if not secret:
            print(f"⚠ UdyogPay ({profile['key']}) notice signing secret is not configured; accepting notice with warning")
            return True, "ACCEPTED_NO_SECRET_CONFIGURED"

        ts = headers.get("x-udyogpay-timestamp") or headers.get("X-Udyogpay-Timestamp") or ""
        sent = headers.get("x-udyogpay-signature") or headers.get("X-Udyogpay-Signature") or ""

        if not str(ts).isdigit():
            print(f"❌ UdyogPay ({profile['key']}) signature verification failed: invalid timestamp header {ts}")
            return False, "INVALID_TIMESTAMP"

        # Check timestamp within 5 minutes (300 seconds)
        if abs(time.time() - int(ts)) > 300:
            print(f"❌ UdyogPay ({profile['key']}) signature verification failed: timestamp expired ({ts})")
            return False, "TIMESTAMP_EXPIRED"

        if not isinstance(raw_body, bytes):
            raw_body = str(raw_body).encode('utf-8')

        signed = ts.encode('utf-8') + b"." + raw_body
        mac = hmac.new(secret.encode('utf-8'), signed, hashlib.sha256).digest()
        calculated_sig = base64.b64encode(mac).decode('utf-8')

        if hmac.compare_digest(calculated_sig, sent):
            return True, "VALID_SIGNATURE"
        else:
            print(f"❌ UdyogPay ({profile['key']}) signature mismatch: calculated={calculated_sig}, sent={sent}")
            return False, "SIGNATURE_MISMATCH"

    def auto_check_status_after_delay(self, txn_id, udyogpay_txn_id=None, delay_seconds=20):
        """Background thread to poll status after a delay"""
        def check_status_task():
            try:
                time.sleep(delay_seconds)
                conn = get_db_connection()
                if not conn:
                    return

                try:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            SELECT txn_id, order_id, merchant_id, amount, status, pg_txn_id, 
                                   net_amount, charge_amount, remarks, callback_url, pg_partner
                            FROM payin_transactions
                            WHERE txn_id = %s
                        """, (txn_id,))

                        txn = cursor.fetchone()
                        if not txn or txn['status'] not in ['INITIATED', 'PENDING']:
                            return

                        status_res = self.check_payment_status(txn['txn_id'])
                        if not status_res.get('success'):
                            return

                        status = status_res.get('status')
                        utr = status_res.get('utr') or ''
                        pg_id = status_res.get('udyogpay_txn_id') or udyogpay_txn_id or txn.get('pg_txn_id') or ''

                        if status == 'SUCCESS' and utr and txn['status'] != 'SUCCESS':
                            from udyogpay_callback_routes import process_udyogpay_transaction_success
                            process_udyogpay_transaction_success(cursor, txn, utr, pg_id, source="auto_check")
                            conn.commit()
                        elif status == 'FAILED' and txn['status'] != 'FAILED':
                            cursor.execute("""
                                UPDATE payin_transactions
                                SET status = 'FAILED', pg_txn_id = %s, completed_at = NOW(), updated_at = NOW()
                                WHERE txn_id = %s
                            """, (pg_id, txn['txn_id']))
                            conn.commit()

                finally:
                    conn.close()

            except Exception as e:
                print(f"[UdyogPay AutoCheck] Error: {e}")

        t = threading.Thread(target=check_status_task, daemon=True)
        t.start()


# Singleton instance
udyogpay_service = UdyogPayService()
