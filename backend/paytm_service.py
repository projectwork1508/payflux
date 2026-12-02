"""
Paytm Payment Gateway Integration Service
Handles UPI Intent and Web Gateway payin transactions through Paytm
"""

import requests
import json
import hashlib
import base64
import random
import string
import os
import re
import threading
import time
from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime
from config import Config
from database import get_db_connection

# Multi-backend AES encryption support: PyCryptodome or cryptography hazmat
try:
    from Crypto.Cipher import AES as PyCryptoAES
    HAS_PYCRYPTO = True
except ImportError:
    HAS_PYCRYPTO = False

try:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from cryptography.hazmat.backends import default_backend
    from cryptography.hazmat.primitives import padding as crypto_padding
    HAS_CRYPTOGRAPHY = True
except ImportError:
    HAS_CRYPTOGRAPHY = False


class PaytmService:
    def __init__(self):
        self.reload_config()
        self.iv = "@@@@&&&&####$$$$"
        self.block_size = 16

    def reload_config(self):
        """Reload configuration dynamically from Config and environment variables"""
        self.base_url = getattr(Config, 'PAYTM_BASE_URL', os.getenv('PAYTM_BASE_URL', 'https://securestage.paytmpayments.com')).rstrip('/')
        self.mid = getattr(Config, 'PAYTM_MID', os.getenv('PAYTM_MID', 'eNdmJC26522123513778')).strip()
        self.merchant_key = getattr(Config, 'PAYTM_MERCHANT_KEY', os.getenv('PAYTM_MERCHANT_KEY', 'IxKiE60_RNCUmSEh')).strip()
        self.website_name = getattr(Config, 'PAYTM_WEBSITE_NAME', os.getenv('PAYTM_WEBSITE_NAME', 'WEBSTAGING')).strip()
        self.callback_base_url = getattr(Config, 'API_BASE_URL', os.getenv('API_BASE_URL', 'https://api.payflux.online')).rstrip('/')
        try:
            self.pcf_rate = float(os.getenv('PAYTM_PCF_RATE', getattr(Config, 'PAYTM_PCF_RATE', '0.00236')))
        except (TypeError, ValueError):
            self.pcf_rate = 0.00236

    @staticmethod
    def compute_pcf_adjusted_amount(target_amount, pcf_rate=0.00236):
        """
        Pre-compensate for Paytm's Customer Convenience Fee (0.2% + 18% GST = 0.236%)
        so the final UPI payable amount shown to the customer matches target_amount.
        """
        target = Decimal(str(round(float(target_amount), 2)))
        if not pcf_rate or pcf_rate <= 0:
            return float(target)
        factor = Decimal('1') + Decimal(str(pcf_rate))
        base = (target / factor).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        for offset in (Decimal('0.00'), Decimal('0.01'), Decimal('-0.01')):
            candidate = base + offset
            if candidate <= Decimal('0.00'):
                continue
            after_pcf = (candidate * factor).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            if after_pcf == target:
                return float(candidate)
        # If no exact paise matches target, pick the highest candidate whose post-PCF stays <= target
        for offset in (Decimal('0.01'), Decimal('0.00'), Decimal('-0.01'), Decimal('-0.02')):
            candidate = base + offset
            if candidate <= Decimal('0.00'):
                continue
            after_pcf = (candidate * factor).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            if after_pcf <= target:
                return float(candidate)
        return float(base)

    def get_candidate_urls(self):
        """
        Return ordered list of candidate Paytm API base URLs for fallback.
        For staging: securestage.paytmpayments.com, securegw-stage.paytm.in, securegw.paytm.in
        For production: securegw.paytm.in, secure.paytmpayments.com
        """
        candidates = [self.base_url]
        is_staging = ('stage' in self.base_url.lower()) or (self.website_name.upper() == 'WEBSTAGING')
        if is_staging:
            candidates.extend([
                'https://securestage.paytmpayments.com',
                'https://securegw-stage.paytm.in',
                'https://securegw.paytm.in'
            ])
        else:
            candidates.extend([
                'https://securegw.paytm.in',
                'https://secure.paytmpayments.com'
            ])
        
        # Deduplicate while preserving order
        seen = set()
        deduped = []
        for url in candidates:
            cleaned = url.rstrip('/')
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                deduped.append(cleaned)
        return deduped

    # ==========================================
    # Checksum Algorithm (Section I, K of Paytm Docs)
    # ==========================================
    def _pad(self, s):
        if isinstance(s, str):
            s = s.encode('utf-8')
        pad_len = self.block_size - (len(s) % self.block_size)
        return s + bytes([pad_len] * pad_len)

    def _unpad(self, b):
        if isinstance(b, str):
            b = b.encode('utf-8')
        pad_len = b[-1]
        if pad_len > self.block_size:
            return b
        return b[:-pad_len]

    def _aes_encrypt(self, plaintext_str, key_str):
        """Encrypt string using AES-128-CBC with PKCS7 padding"""
        key_bytes = key_str.encode('utf-8')[:16]
        iv_bytes = self.iv.encode('utf-8')[:16]

        if HAS_CRYPTOGRAPHY:
            padder = crypto_padding.PKCS7(128).padder()
            padded_data = padder.update(plaintext_str.encode('utf-8')) + padder.finalize()
            cipher = Cipher(algorithms.AES(key_bytes), modes.CBC(iv_bytes), backend=default_backend())
            encryptor = cipher.encryptor()
            return encryptor.update(padded_data) + encryptor.finalize()
        elif HAS_PYCRYPTO:
            data = self._pad(plaintext_str)
            cipher = PyCryptoAES.new(key_bytes, PyCryptoAES.MODE_CBC, iv_bytes)
            return cipher.encrypt(data)
        else:
            raise RuntimeError("Neither cryptography nor PyCryptodome library is available for AES encryption")

    def _aes_decrypt(self, encrypted_bytes, key_str):
        """Decrypt bytes using AES-128-CBC with PKCS7 padding"""
        key_bytes = key_str.encode('utf-8')[:16]
        iv_bytes = self.iv.encode('utf-8')[:16]

        if HAS_CRYPTOGRAPHY:
            cipher = Cipher(algorithms.AES(key_bytes), modes.CBC(iv_bytes), backend=default_backend())
            decryptor = cipher.decryptor()
            decrypted_padded = decryptor.update(encrypted_bytes) + decryptor.finalize()
            unpadder = crypto_padding.PKCS7(128).unpadder()
            decrypted = unpadder.update(decrypted_padded) + unpadder.finalize()
            return decrypted.decode('utf-8')
        elif HAS_PYCRYPTO:
            cipher = PyCryptoAES.new(key_bytes, PyCryptoAES.MODE_CBC, iv_bytes)
            decrypted = cipher.decrypt(encrypted_bytes)
            return self._unpad(decrypted).decode('utf-8')
        else:
            raise RuntimeError("Neither cryptography nor PyCryptodome library is available for AES decryption")

    def get_string_by_params(self, params):
        keys = sorted(params.keys())
        values = []
        for k in keys:
            val = params[k]
            if val is None or str(val).lower() == 'null':
                values.append('')
            else:
                values.append(str(val))
        return '|'.join(values)

    def random_salt(self, length=4):
        return ''.join(random.choice(string.ascii_letters + string.digits) for _ in range(length))

    def generate_signature(self, params, key):
        """
        Generate Paytm checksum signature for request params or string.
        Uses official PaytmChecksum library if installed, otherwise robust AES-CBC fallback.
        """
        try:
            try:
                import PaytmChecksum
                return PaytmChecksum.generateSignature(params, key)
            except (ImportError, Exception):
                pass

            if isinstance(params, dict):
                param_string = self.get_string_by_params(params)
            else:
                param_string = str(params)

            salt = self.random_salt(4)
            h = hashlib.sha256((param_string + "|" + salt).encode("utf-8")).hexdigest()
            h += salt

            encrypted = self._aes_encrypt(h, key)
            return base64.b64encode(encrypted).decode("utf-8")
        except Exception as e:
            print(f"[Paytm] Generate signature error: {e}")
            return None

    def verify_signature(self, params, key, checksum):
        """
        Verify incoming checksum signature from response or webhook.
        Uses official PaytmChecksum library if installed, otherwise robust AES-CBC fallback.
        """
        try:
            if not key or not checksum:
                return False
            p = dict(params) if isinstance(params, dict) else params
            if isinstance(p, dict):
                p.pop("CHECKSUMHASH", None)
                p.pop("checksumHash", None)
                p.pop("checksumhash", None)

            checksum_clean = str(checksum).strip()

            # Attempt verification with official PaytmChecksum SDK first
            try:
                import PaytmChecksum
                if PaytmChecksum.verifySignature(p, key, checksum_clean):
                    return True
            except (ImportError, Exception):
                pass

            if isinstance(p, dict):
                param_string = self.get_string_by_params(p)
            else:
                param_string = str(p)

            encrypted = base64.b64decode(checksum_clean)
            decrypted = self._aes_decrypt(encrypted, key)

            salt = decrypted[-4:]
            h = decrypted[:-4]
            expected = hashlib.sha256((param_string + "|" + salt).encode("utf-8")).hexdigest()
            if h != expected:
                print(f"[Paytm Checksum Mismatch] Expected: {expected} | Got: {h} | Salt: {salt}")
            return h == expected
        except Exception as e:
            print(f"[Paytm] Verify signature error: {e}")
            return False

    # ==========================================
    # Charge Calculation
    # ==========================================
    def calculate_charges(self, amount, scheme_id):
        """Calculate charges based on scheme"""
        conn = None
        try:
            conn = get_db_connection()
            if not conn:
                return None, None, None

            with conn.cursor() as cursor:
                cursor.execute("""
                    SELECT charge_value, charge_type
                    FROM commercial_charges
                    WHERE scheme_id = %s 
                    AND service_type = 'PAYIN'
                    AND %s BETWEEN min_amount AND max_amount
                    ORDER BY min_amount DESC
                    LIMIT 1
                """, (scheme_id, amount))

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
            print(f"[Paytm] Calculate charges error: {e}")
            return None, None, None
        finally:
            if conn:
                conn.close()

    # ==========================================
    # Create Payin Order (Initiate + Process / Web Checkout)
    # ==========================================
    def create_payin_order(self, merchant_id, order_data):
        """
        Create payin order via Paytm:
        1. POST /theia/api/v1/initiateTransaction -> get txnToken
        2. If UPI Intent channel is active -> return deepLink
        3. If Web Gateway is active -> return hosted checkout redirect & payment_params
        Prefix required: PTM_...
        """
        conn = None
        try:
            conn = get_db_connection()
            if not conn:
                return {'success': False, 'message': 'Database connection failed'}

            with conn.cursor() as cursor:
                # Get merchant details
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

                self.reload_config()

                amount = float(order_data.get('amount', 0))
                if amount <= 0.01:
                    return {'success': False, 'message': 'Invalid amount. Minimum amount is ₹1.00.'}

                target_amount = round(amount - 0.01, 2)
                paytm_amount = self.compute_pcf_adjusted_amount(target_amount, self.pcf_rate)
                if self.pcf_rate > 0 and paytm_amount != target_amount:
                    remarks_note = (
                        f"Main Amount: ₹{amount:.2f}, Target Amount: ₹{target_amount:.2f} (-₹0.01), "
                        f"Paytm Sent: ₹{paytm_amount:.2f} (PCF adj)"
                    )
                else:
                    remarks_note = f"Main Amount: ₹{amount:.2f}, Paytm Amount: ₹{paytm_amount:.2f} (-₹0.01)"

                charge_amount, net_amount, charge_type = self.calculate_charges(amount, merchant['scheme_id'])
                if charge_amount is None:
                    return {'success': False, 'message': 'Failed to calculate charges'}

                raw_order_id = str(order_data.get('orderid', '')).strip()
                if not raw_order_id:
                    return {'success': False, 'message': 'Order ID is required'}

                # Sanitize merchant order ID for Paytm (alphanumeric, -, _, max 50 chars)
                clean_order_id = "".join(c for c in raw_order_id if c.isalnum() or c in ['-', '_'])[:50]
                if not clean_order_id:
                    clean_order_id = f"ORD{int(time.time())}"

                # Generate transaction ID with PTM_ prefix
                timestamp_str = datetime.now().strftime('%Y%m%d%H%M%S')
                txn_id = f"PTM_{merchant_id}_{clean_order_id}_{timestamp_str}"

                firstname = order_data.get('payee_fname', 'User')
                lastname = order_data.get('payee_lname', 'Name')
                email = str(order_data.get('payee_email', 'user@example.com')).strip()
                phone = str(order_data.get('payee_mobile', '')).strip()

                # Clean callback URL without query parameters (Paytm validator rejects query params with 1001)
                webhook_url = f"{self.callback_base_url}/api/callback/paytm/payin"
                response_url = order_data.get('callbackurl') or order_data.get('callback_url') or webhook_url

                if not self.mid or not self.merchant_key:
                    return {'success': False, 'message': 'Paytm MID or Merchant Key is not configured'}

                # Candidate order IDs: clean merchant ID first, then unique timestamp variant if duplicate
                order_id_candidates = [clean_order_id]
                unique_variant = f"{clean_order_id[:35]}_{int(time.time())}"
                if unique_variant != clean_order_id:
                    order_id_candidates.append(unique_variant)

                candidates = self.get_candidate_urls()
                successful_url = None
                init_data = None
                chosen_order_id = clean_order_id
                last_err_msg = "Unknown error"
                last_result_code = None

                # Test website names (Live accounts use DEFAULT; Staging accounts use WEBSTAGING)
                website_candidates = [self.website_name]
                if self.website_name.upper() == 'WEBSTAGING' and 'DEFAULT' not in website_candidates:
                    website_candidates.append('DEFAULT')
                elif self.website_name.upper() == 'DEFAULT' and 'WEBSTAGING' not in website_candidates:
                    website_candidates.append('WEBSTAGING')

                for target_base in candidates:
                    for test_website in website_candidates:
                        for test_order_id in order_id_candidates:
                            init_body = {
                                "requestType": "Payment",
                                "mid": self.mid,
                                "websiteName": test_website,
                                "orderId": test_order_id,
                                "txnAmount": {
                                    "value": f"{paytm_amount:.2f}",
                                    "currency": "INR"
                                },
                                "userInfo": {
                                    "custId": f"CUST_{merchant_id}"
                                },
                                "callbackUrl": webhook_url
                            }

                            clean_phone = re.sub(r'\D', '', phone)
                            if len(clean_phone) == 10 and clean_phone[0] in '6789':
                                init_body["userInfo"]["mobile"] = clean_phone
                            if email and re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email) and 'example.com' not in email:
                                init_body["userInfo"]["email"] = email

                            init_body_str = json.dumps(init_body, separators=(',', ':'))
                            signature = self.generate_signature(init_body_str, self.merchant_key)

                            if not signature:
                                return {'success': False, 'message': 'Failed to generate Paytm signature'}

                            init_payload_str = json.dumps({
                                "head": {
                                    "signature": signature
                                },
                                "body": init_body
                            }, separators=(',', ':'))

                            init_url = f"{target_base}/theia/api/v1/initiateTransaction?mid={self.mid}&orderId={test_order_id}"
                            print(f"[Paytm] Calling Initiate Transaction: {init_url} (website: {test_website}, orderId: {test_order_id}, Main Amt: ₹{amount:.2f}, Sent Amt: ₹{paytm_amount:.2f})")

                            try:
                                init_res = requests.post(
                                    init_url,
                                    headers={
                                        'Content-Type': 'application/json',
                                        'Accept': 'application/json'
                                    },
                                    data=init_payload_str,
                                    timeout=25
                                )

                                if init_res.status_code == 200:
                                    parsed = init_res.json()
                                    res_info = parsed.get('body', {}).get('resultInfo', {})
                                    res_status = res_info.get('resultStatus')
                                    res_code = res_info.get('resultCode')
                                    res_msg = res_info.get('resultMsg', '')

                                    if res_status == 'S':
                                        init_data = parsed
                                        successful_url = target_base
                                        chosen_order_id = test_order_id
                                        self.base_url = target_base
                                        self.website_name = test_website
                                        print(f"[Paytm Success] Connected via {target_base} (website: {test_website}) for order {test_order_id}")
                                        break
                                    else:
                                        last_err_msg = res_msg
                                        last_result_code = res_code
                                        init_data = parsed
                                        print(f"[Paytm Warning] {target_base} with website={test_website}, orderId={test_order_id} returned {res_msg} (Code: {res_code})")
                                        # Only break inner loop if it's not a recoverable error
                                        if res_code not in ['00000900', '335', '501', '1001']:
                                            break
                                else:
                                    last_err_msg = f"HTTP {init_res.status_code}: {init_res.text}"
                                    print(f"[Paytm Warning] {target_base} returned HTTP {init_res.status_code}")
                            except Exception as e:
                                print(f"[Paytm] Network exception connecting to {target_base}: {e}")
                                last_err_msg = str(e)

                        if successful_url:
                            break
                    if successful_url:
                        break

                if not successful_url or not init_data:
                    error_summary = f"{last_err_msg} ({last_result_code})" if last_result_code else last_err_msg
                    print(f"[Paytm Error] All candidate endpoints failed: {error_summary}")
                    return {
                        'success': False,
                        'message': error_summary,
                        'result_code': last_result_code,
                        'raw_response': init_data
                    }

                txn_token = init_data.get('body', {}).get('txnToken')
                if not txn_token:
                    return {
                        'success': False,
                        'message': 'No txnToken received from Paytm',
                        'raw_response': init_data
                    }

                # Step 2: Try processTransaction for UPI Intent deep link if available
                curr_ts = str(int(time.time() * 1000))
                psp_app = order_data.get('pspApp')

                process_variants = [
                    {
                        "head": {
                            "version": "v1",
                            "requestTimestamp": curr_ts,
                            "channelId": "WAP",
                            "txnToken": txn_token
                        },
                        "body": {
                            "requestType": "NATIVE",
                            "mid": self.mid,
                            "orderId": chosen_order_id,
                            "paymentMode": "UPI_INTENT"
                        }
                    },
                    {
                        "head": {
                            "version": "v1",
                            "requestTimestamp": curr_ts,
                            "channelId": "APP",
                            "txnToken": txn_token
                        },
                        "body": {
                            "requestType": "NATIVE",
                            "mid": self.mid,
                            "orderId": chosen_order_id,
                            "paymentMode": "UPI_INTENT"
                        }
                    }
                ]

                if psp_app:
                    for v in process_variants:
                        v['body']['pspApp'] = psp_app

                deep_link = None
                trans_id = chosen_order_id

                for variant in process_variants:
                    process_url = f"{successful_url}/theia/api/v1/processTransaction?mid={self.mid}&orderId={chosen_order_id}"
                    mode = variant['body'].get('paymentMode')
                    chan = variant['head'].get('channelId')

                    try:
                        proc_res = requests.post(
                            process_url,
                            headers={
                                'Content-Type': 'application/json',
                                'Accept': 'application/json'
                            },
                            data=json.dumps(variant, separators=(',', ':')),
                            timeout=15
                        )

                        if proc_res.status_code == 200:
                            parsed_proc = proc_res.json()
                            proc_result_info = parsed_proc.get('body', {}).get('resultInfo', {})
                            proc_status = proc_result_info.get('resultStatus')

                            if proc_status == 'S':
                                deep_link_info = parsed_proc.get('body', {}).get('deepLinkInfo', {})
                                deep_link = deep_link_info.get('deepLink') or parsed_proc.get('body', {}).get('deepLink', '')
                                trans_id = deep_link_info.get('transId') or chosen_order_id
                                print(f"[Paytm Success] Obtained UPI Intent deepLink with channelId={chan}")
                                break
                    except Exception as e:
                        print(f"[Paytm Warning] Process variant ({mode}, {chan}) skipped: {e}")

                # Step 3: Hosted Web Gateway Checkout URL (Paytm Standard Web Gateway)
                # If UPI Intent is not enabled on the MID, the Web Gateway is used automatically.
                hosted_checkout_url = f"{self.callback_base_url}/api/callback/paytm/checkout/{txn_id}"
                action_url = f"{successful_url}/theia/api/v1/showPaymentPage?mid={self.mid}&orderId={chosen_order_id}"

                final_payment_url = deep_link if deep_link else hosted_checkout_url
                final_intent_url = deep_link if deep_link else hosted_checkout_url
                final_upi_link = deep_link if deep_link else hosted_checkout_url

                checkout_meta = json.dumps({
                    'txn_token': txn_token,
                    'order_id': chosen_order_id,
                    'gateway_url': successful_url
                })
                payment_remarks = f"{remarks_note} | meta:{checkout_meta}"

                # Insert transaction into database (treated internally as full original amount)
                cursor.execute("""
                    INSERT INTO payin_transactions (
                        txn_id, merchant_id, order_id, amount, charge_amount, 
                        charge_type, net_amount, payee_name, payee_email, 
                        payee_mobile, product_info, status, pg_partner,
                        pg_txn_id, callback_url, payment_url, remarks, created_at
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW()
                    )
                """, (
                    txn_id, merchant_id, raw_order_id, amount, charge_amount, 
                    charge_type, net_amount, f"{firstname} {lastname}".strip(), email, phone, 
                    order_data.get('productinfo', 'Payment'), 'INITIATED', 'PAYTM', 
                    trans_id, response_url, final_payment_url, payment_remarks
                ))

                conn.commit()
                print(f"[Paytm] ✓ Transaction created: {txn_id} (Main Amt: ₹{amount:.2f}, Paytm Amt: ₹{paytm_amount:.2f})")

                # Start background status check thread after initial delay
                self.auto_check_status_after_delay(chosen_order_id, trans_id)

                return {
                    'success': True,
                    'txn_id': txn_id,
                    'order_id': raw_order_id,
                    'paytm_order_id': chosen_order_id,
                    'amount': amount,
                    'paytm_amount': paytm_amount,
                    'charge_amount': charge_amount,
                    'net_amount': net_amount,
                    'remarks': remarks_note,
                    'intent_url': final_intent_url,
                    'upi_link': final_upi_link,
                    'qr_string': final_upi_link,
                    'payment_link': final_payment_url,
                    'payment_url': final_payment_url,
                    'txn_token': txn_token,
                    'trans_id': trans_id,
                    'payment_params': {
                        'action': action_url,
                        'mid': self.mid,
                        'orderId': chosen_order_id,
                        'txnToken': txn_token
                    },
                    'pg_partner': 'PAYTM'
                }

        except Exception as e:
            print(f"[Paytm] Create payin order error: {e}")
            import traceback
            traceback.print_exc()
            return {'success': False, 'message': f'Internal error: {str(e)}'}
        finally:
            if conn:
                conn.close()

    @staticmethod
    def extract_paytm_amount(payload):
        """Extract confirmed amount from Paytm callback or status response."""
        if not isinstance(payload, dict):
            return None
        raw_amt = (
            payload.get('TXNAMOUNT')
            or payload.get('TXN_AMOUNT')
            or payload.get('txnAmount')
            or payload.get('amount')
        )
        if isinstance(raw_amt, dict):
            raw_amt = raw_amt.get('value')
        if raw_amt is None or str(raw_amt).strip() == '':
            return None
        try:
            return float(raw_amt)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def build_confirmed_remarks(existing_remarks, main_amount, paytm_confirmed_amt=None, suffix=""):
        """Format human-readable remarks preserving the initial amount deduction note."""
        base = (existing_remarks or '').strip()
        if '| meta:' in base:
            base = base.split('| meta:', 1)[0].strip()
        elif base.startswith('{'):
            try:
                parsed = json.loads(base)
                base = parsed.get('note', '').strip()
            except Exception:
                base = ''

        if paytm_confirmed_amt is not None:
            note = f"Paytm confirmed: ₹{paytm_confirmed_amt:.2f}, Processed as: ₹{float(main_amount):.2f}{suffix}"
        else:
            note = f"Paytm confirmed, Processed as: ₹{float(main_amount):.2f}{suffix}"

        return f"{base} | {note}".strip(" |")

    # ==========================================
    # Check Payment Status (Step 4 of Paytm Docs)
    # ==========================================
    def check_payment_status(self, merchant_order_id, pg_txn_id=None, utr=None):
        """
        Check payment status server-to-server with Paytm
        POST /v3/order/status
        """
        conn = None
        try:
            if not self.mid or not self.merchant_key:
                return {'success': False, 'message': 'Paytm not configured'}

            status_body = {
                "mid": self.mid,
                "orderId": str(merchant_order_id)
            }
            status_body_str = json.dumps(status_body, separators=(',', ':'))
            signature = self.generate_signature(status_body_str, self.merchant_key)

            payload = {
                "body": status_body,
                "head": {
                    "signature": signature
                }
            }

            url = f"{self.base_url}/v3/order/status"
            print(f"[Paytm] Checking order status: {url}")
            response = requests.post(
                url,
                headers={'Content-Type': 'application/json'},
                data=json.dumps(payload, separators=(',', ':')),
                timeout=20
            )

            if response.status_code != 200:
                return {'success': False, 'message': f'Paytm Status API error: {response.text}'}

            data = response.json()
            body = data.get('body', {}) if isinstance(data, dict) and 'body' in data else data
            result_info = body.get('resultInfo', {})
            api_result_status = result_info.get('resultStatus', '')

            # If the API call returned PENDING or TXN_PENDING, treat as QUEUED/PENDING
            if api_result_status not in ['S', 'TXN_PENDING', 'PENDING', 'P', 'TXN_SUCCESS', 'SUCCESS'] and not body.get('STATUS'):
                err_msg = result_info.get('resultMsg', 'Order status check failed')
                print(f"[Paytm Error] /v3/order/status API error for {merchant_order_id}: {err_msg} | Full Response: {data}")
                return {
                    'success': False,
                    'message': err_msg,
                    'status': 'QUEUED'
                }

            raw_status = body.get('STATUS', '') or api_result_status
            paytm_txn_id = body.get('TXNID') or pg_txn_id or ''
            bank_txn_id = body.get('BANKTXNID') or utr or ''
            resp_msg = body.get('RESPMSG') or result_info.get('resultMsg', '')
            paytm_confirmed_amt = self.extract_paytm_amount(body)

            mapped_status = 'QUEUED'
            if raw_status in ['TXN_SUCCESS', 'SUCCESS', 'S']:
                mapped_status = 'SUCCESS'
            elif raw_status in ['TXN_FAILURE', 'FAILED', 'TXN_FAILURE_AUTO_REFUND']:
                mapped_status = 'FAILED'
            elif raw_status in ['PENDING', 'TXN_PENDING', 'P']:
                mapped_status = 'QUEUED'

            conn = get_db_connection()
            if not conn:
                return {'success': False, 'message': 'Database connection failed'}

            with conn.cursor() as cursor:
                cursor.execute("""
                    SELECT txn_id, merchant_id, order_id, status, amount, charge_amount,
                           net_amount, callback_url, bank_ref_no, pg_txn_id, remarks
                    FROM payin_transactions
                    WHERE (order_id = %s OR txn_id = %s OR pg_txn_id = %s)
                      AND pg_partner IN ('PAYTM', 'Paytm', 'PAYTM_MEGACART', 'Paytm_Megacart')
                    ORDER BY created_at DESC
                    LIMIT 1
                """, (merchant_order_id, merchant_order_id, merchant_order_id))

                txn = cursor.fetchone()
                if not txn:
                    return {'success': False, 'message': 'Transaction not found in local database'}

                # If already final, return existing
                if txn['status'] in ['SUCCESS', 'FAILED']:
                    # Update UTR if previously missing and now available
                    if bank_txn_id and not txn.get('bank_ref_no'):
                        cursor.execute("""
                            UPDATE payin_transactions
                            SET bank_ref_no = %s, pg_txn_id = %s, updated_at = NOW()
                            WHERE txn_id = %s
                        """, (bank_txn_id, paytm_txn_id, txn['txn_id']))
                        conn.commit()

                    return {
                        'success': True,
                        'status': txn['status'],
                        'utr': bank_txn_id or txn.get('bank_ref_no'),
                        'pg_txn_id': paytm_txn_id or txn.get('pg_txn_id'),
                        'message': 'Already in terminal state'
                    }

                updated_remarks = self.build_confirmed_remarks(
                    txn.get('remarks'),
                    txn['amount'],
                    paytm_confirmed_amt,
                    suffix=" (status-check)"
                )

                if mapped_status == 'SUCCESS':
                    cursor.execute("""
                        UPDATE payin_transactions
                        SET status = 'SUCCESS', bank_ref_no = %s, pg_txn_id = %s, payment_mode = 'UPI',
                            remarks = %s, completed_at = NOW(), updated_at = NOW()
                        WHERE txn_id = %s
                    """, (bank_txn_id, paytm_txn_id, updated_remarks, txn['txn_id']))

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
                            description=f"PayIn received (Paytm) - {merchant_order_id}",
                            reference_id=txn['txn_id']
                        )
                        wallet_svc.credit_admin_unsettled_wallet(
                            admin_id='admin',
                            amount=float(txn['charge_amount']),
                            description=f"PayIn charge (Paytm) - {merchant_order_id}",
                            reference_id=txn['txn_id']
                        )

                    conn.commit()

                elif mapped_status == 'FAILED':
                    cursor.execute("""
                        UPDATE payin_transactions
                        SET status = 'FAILED', pg_txn_id = %s, remarks = %s, completed_at = NOW(), updated_at = NOW()
                        WHERE txn_id = %s
                    """, (paytm_txn_id, updated_remarks, txn['txn_id']))
                    conn.commit()

                # Forward callback webhook to merchant using Paysudo forwarding format
                if mapped_status in ['SUCCESS', 'FAILED']:
                    self.send_merchant_webhook(txn, mapped_status, bank_txn_id, paytm_txn_id)

                return {
                    'success': True,
                    'status': mapped_status,
                    'utr': bank_txn_id,
                    'pg_txn_id': paytm_txn_id,
                    'message': resp_msg
                }

        except Exception as e:
            print(f"[Paytm] Check payment status error: {e}")
            import traceback
            traceback.print_exc()
            return {'success': False, 'message': f'Error checking status: {str(e)}'}
        finally:
            if conn:
                conn.close()

    def send_merchant_webhook(self, txn, mapped_status, utr, pg_txn_id=None):
        """
        Forward webhook to merchant callback_url using Nxtbanking / Paysudo callback forwarding format
        """
        merchant_id = txn.get('merchant_id')
        if not merchant_id:
            return

        merchant_callback_url = txn.get('callback_url')
        # Prevent self-referencing callback loops and check merchant registered callback
        if not merchant_callback_url or 'api.payflux.online/api/callback' in merchant_callback_url or 'payflux.online/api/callback' in merchant_callback_url:
            merchant_callback_url = None
            conn = get_db_connection()
            if conn:
                try:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            SELECT payin_callback_url
                            FROM merchant_callbacks
                            WHERE merchant_id = %s
                        """, (merchant_id,))
                        row = cursor.fetchone()
                        if row and row.get('payin_callback_url'):
                            merchant_callback_url = row['payin_callback_url']
                finally:
                    conn.close()

        if not merchant_callback_url or 'api.payflux.online/api/callback' in merchant_callback_url or 'payflux.online/api/callback' in merchant_callback_url:
            print(f"[Paytm] No external callback URL found for merchant {merchant_id}, skipping forwarding.")
            return

        saved_pg_txn_id = pg_txn_id or txn.get('pg_txn_id') or ''
        saved_utr = utr or txn.get('bank_ref_no') or ''

        # Real requested amount (original merchant requested amount)
        main_amount = float(txn.get('amount') or txn.get('txn_amount', 0))
        net_amount = float(txn.get('net_amount', 0))
        charge_amount = float(txn.get('charge_amount', 0))

        # Exact Nxtbanking / Paysudo callback format
        merchant_callback_data = {
            'txn_id': txn['txn_id'],
            'order_id': txn['order_id'],
            'status': mapped_status,
            'amount': f"{main_amount:.2f}",
            'net_amount': f"{net_amount:.2f}",
            'charge_amount': f"{charge_amount:.2f}",
            'utr': saved_utr,
            'pg_txn_id': saved_pg_txn_id,
            'payment_mode': 'UPI',
            'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        }

        try:
            from callback_forwarder import forward_payin_callback
            print(f"[Paytm] Forwarding payin callback in Nxtbanking format to: {merchant_callback_url}")
            forward_payin_callback(txn['txn_id'], merchant_id, merchant_callback_url, merchant_callback_data)
        except Exception as e:
            print(f"[Paytm] Failed to forward merchant callback for {txn['txn_id']}: {e}")

    def auto_check_status_after_delay(self, merchant_order_id, trans_id, delay=15):
        """Start background thread to auto-check status after delay"""
        def run_check():
            time.sleep(delay)
            self.check_payment_status(merchant_order_id, trans_id)

        thread = threading.Thread(target=run_check, daemon=True)
        thread.start()


paytm_service = PaytmService()
PaytmMegacartService = PaytmService
paytm_megacart_service = paytm_service
