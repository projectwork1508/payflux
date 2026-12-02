"""
Preepe Payout Gateway Integration Service
Preepe Banking Payout API v1.0
Handles bank account payouts via IMPS/NEFT/UPI.
Base URL: Configured via PREEPE_BASE_URL (e.g. https://api.preepe.com)
"""

import os
import re
import hmac
import json
import time
import hashlib
import requests
import threading
from datetime import datetime
from config import Config
from database import get_db_connection


class PreepeService:
    def __init__(self):
        self.reload_config()
        self.pg_partner_name = 'PREEPE'
        self.txn_prefix = 'PP_TXN_'
        self._bank_profiles_cache = []
        self._bank_profiles_cache_time = 0

    def reload_config(self):
        """Reload configuration from Config and environment variables"""
        self.base_url = getattr(Config, 'PREEPE_BASE_URL', os.getenv('PREEPE_BASE_URL', 'https://api.preepe.com')).rstrip('/')
        self.client_id = getattr(Config, 'PREEPE_CLIENT_ID', os.getenv('PREEPE_CLIENT_ID', '')).strip()
        self.client_secret = getattr(Config, 'PREEPE_CLIENT_SECRET', os.getenv('PREEPE_CLIENT_SECRET', '')).strip()
        self.default_bank_profile_id = getattr(Config, 'PREEPE_DEFAULT_BANK_PROFILE_ID', os.getenv('PREEPE_DEFAULT_BANK_PROFILE_ID', '')).strip()

    def generate_headers(self):
        """
        Generate authentication headers for Preepe API:
        X-CLIENT-ID: Client ID
        X-TIMESTAMP: Current Unix timestamp in seconds
        X-SIGNATURE: HMAC SHA256 of CLIENT_ID|TIMESTAMP using CLIENT_SECRET
        Content-Type: application/json
        """
        self.reload_config()
        timestamp = str(int(time.time()))
        signature_payload = f"{self.client_id}|{timestamp}"
        signature = hmac.new(
            self.client_secret.encode('utf-8'),
            signature_payload.encode('utf-8'),
            hashlib.sha256
        ).hexdigest()

        return {
            'X-CLIENT-ID': self.client_id,
            'X-TIMESTAMP': timestamp,
            'X-SIGNATURE': signature,
            'Content-Type': 'application/json',
            'Accept': 'application/json'
        }

    def get_bank_profiles(self, force_refresh=False):
        """
        Retrieve available bank profiles from Preepe:
        GET /Api/v1/Banking/Payout/getBankprofile
        Caches results for 30 minutes.
        """
        self.reload_config()
        now = time.time()
        if not force_refresh and self._bank_profiles_cache and (now - self._bank_profiles_cache_time < 1800):
            return self._bank_profiles_cache

        if not self.client_id or not self.client_secret:
            return []

        try:
            endpoint = f"{self.base_url}/Api/v1/Banking/Payout/getBankprofile"
            headers = self.generate_headers()
            resp = requests.get(endpoint, headers=headers, timeout=20)
            if resp.status_code == 200:
                data = resp.json()
                if data.get('status') and isinstance(data.get('data'), dict):
                    profiles = data['data'].get('bank_profile', [])
                    if profiles:
                        self._bank_profiles_cache = profiles
                        self._bank_profiles_cache_time = now
                        return profiles
        except Exception as e:
            print(f"[Preepe] Error fetching bank profiles: {e}")

        return self._bank_profiles_cache

    def resolve_bank_profile_id(self, bank_name, explicit_profile_id=None):
        """
        Resolve the bank_profile_id required for Initiate Payout:
        1. Check explicit profile id
        2. Check default configured in .env (PREEPE_DEFAULT_BANK_PROFILE_ID)
        3. Match bank_name against available profiles
        4. Fallback to first profile returned by API, or static fallback 'BP1001'
        """
        if explicit_profile_id:
            return str(explicit_profile_id).strip()

        if self.default_bank_profile_id:
            return str(self.default_bank_profile_id).strip()

        profiles = self.get_bank_profiles()
        if profiles:
            b_clean = re.sub(r'[^a-zA-Z0-9]', '', str(bank_name or '')).upper()
            for prof in profiles:
                p_name_clean = re.sub(r'[^a-zA-Z0-9]', '', str(prof.get('name', ''))).upper()
                if b_clean and (b_clean in p_name_clean or p_name_clean in b_clean):
                    return str(prof.get('bank_profile_id', ''))

            # If no direct match, return the first profile's ID
            if profiles[0].get('bank_profile_id'):
                return str(profiles[0]['bank_profile_id'])

        return 'BP1001'

    def initiate_payout(self, merchant_id, payout_data, admin_id=None):
        """
        Initiate payout to beneficiary bank account via Preepe:
        POST /Api/v1/Banking/Payout/initiate
        """
        self.reload_config()
        if not self.client_id or not self.client_secret:
            return {
                'success': False,
                'message': 'Preepe CLIENT_ID or CLIENT_SECRET is not configured in .env'
            }

        db_txn_id = payout_data.get('txn_id')
        amount = float(payout_data.get('amount', 0))

        if amount <= 0:
            return {
                'success': False,
                'message': 'Payout amount must be greater than 0'
            }

        bene_name = str(payout_data.get('bene_name', '')).strip()[:100] or 'Beneficiary'
        account_no = re.sub(r'\D', '', str(payout_data.get('bene_account', '')).strip())
        bank_name = str(payout_data.get('bank_name', '')).strip() or 'Bank'
        ifsc = str(payout_data.get('bene_ifsc', '')).strip().upper()

        # Sanitize mobile number (10 digits)
        mobile_raw = re.sub(r'\D', '', str(payout_data.get('bene_mobile', '')))
        mobile = mobile_raw[-10:] if len(mobile_raw) >= 10 else '9876543210'

        email = str(payout_data.get('bene_email') or payout_data.get('email', '')).strip()
        if not email or '@' not in email:
            email = f"user_{mobile}@payflux.online"

        address = str(payout_data.get('bene_address') or payout_data.get('address', '')).strip() or "India"
        remark = str(payout_data.get('purpose') or payout_data.get('remark', '')).strip() or "Payout transfer"

        bank_profile_id = self.resolve_bank_profile_id(bank_name, payout_data.get('bank_profile_id'))

        # Amount as string (e.g. "100" or "100.50")
        amount_str = str(int(amount)) if amount == int(amount) else f"{amount:.2f}"

        payload = {
            "user_transaction_id": db_txn_id,
            "amount": amount_str,
            "name": bene_name,
            "email": email,
            "mobile": mobile,
            "address": address,
            "bank_profile_id": str(bank_profile_id),
            "bank_name": bank_name,
            "account_number": account_no,
            "ifsc_code": ifsc,
            "latitude": "26.912434",
            "longitude": "75.787271",
            "remark": remark
        }

        endpoint = f"{self.base_url}/Api/v1/Banking/Payout/initiate"
        headers = self.generate_headers()

        print(f"[Preepe] Initiating Payout to {endpoint}: {json.dumps(payload)}")

        conn = None
        try:
            conn = get_db_connection()
            if not conn:
                return {'success': False, 'message': 'Database connection failed'}

            response = requests.post(endpoint, headers=headers, json=payload, timeout=35)
            print(f"[Preepe] Response HTTP {response.status_code}: {response.text}")

            try:
                resp_json = response.json()
            except Exception:
                return {
                    'success': False,
                    'message': f"Non-JSON response from Preepe (HTTP {response.status_code}): {response.text[:200]}"
                }

            is_status_true = bool(resp_json.get('status') is True or str(resp_json.get('status', '')).lower() == 'true')
            resp_message = resp_json.get('message', '') or ''
            data_obj = resp_json.get('data') if isinstance(resp_json.get('data'), dict) else {}

            # Response Fields: txn_status, transaction_id, rrn
            txn_status_raw = data_obj.get('txn_status')
            pg_txn_id = str(data_obj.get('transaction_id', '')).strip()
            rrn = str(data_obj.get('rrn', '')).strip()

            # Status interpretation according to Preepe documentation:
            # 0: Pending, 1: Success, 2: Failed
            if is_status_true:
                if str(txn_status_raw) == '1':
                    mapped_status = 'SUCCESS'
                elif str(txn_status_raw) == '2':
                    mapped_status = 'FAILED'
                elif str(txn_status_raw) == '0':
                    mapped_status = 'PROCESSING'
                else:
                    mapped_status = 'PROCESSING'
            else:
                mapped_status = 'FAILED'

            with conn.cursor() as cursor:
                cursor.execute("""
                    UPDATE payout_transactions
                    SET pg_partner = 'PREEPE',
                        pg_txn_id = %s,
                        utr = %s,
                        status = %s,
                        error_message = %s,
                        completed_at = CASE WHEN %s = 'SUCCESS' THEN NOW() ELSE completed_at END,
                        updated_at = NOW()
                    WHERE txn_id = %s
                """, (
                    pg_txn_id or db_txn_id,
                    rrn or None,
                    mapped_status,
                    resp_message if mapped_status == 'FAILED' else None,
                    mapped_status,
                    db_txn_id
                ))
                conn.commit()

            if mapped_status in ['SUCCESS', 'PROCESSING']:
                if mapped_status == 'PROCESSING':
                    # Auto poll status after 20s and 60s
                    self.auto_check_status_after_delay(db_txn_id, delay=20)
                    self.auto_check_status_after_delay(db_txn_id, delay=60)

                return {
                    'success': True,
                    'status': mapped_status,
                    'txn_id': db_txn_id,
                    'pg_txn_id': pg_txn_id,
                    'reference_id': db_txn_id,
                    'utr': rrn,
                    'message': resp_message or 'Payout initiated successfully via Preepe'
                }
            else:
                return {
                    'success': False,
                    'status': 'FAILED',
                    'message': resp_message or 'Preepe payout request failed',
                    'raw_response': resp_json
                }

        except requests.exceptions.Timeout:
            print(f"[Preepe] Timeout while calling {endpoint}")
            if conn:
                try:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            UPDATE payout_transactions
                            SET status = 'PROCESSING', error_message = 'Timeout waiting for Preepe response', updated_at = NOW()
                            WHERE txn_id = %s
                        """, (db_txn_id,))
                        conn.commit()
                except Exception:
                    pass
            self.auto_check_status_after_delay(db_txn_id, delay=15)
            return {
                'success': True,
                'status': 'PROCESSING',
                'txn_id': db_txn_id,
                'message': 'Payout request in progress with gateway'
            }

        except Exception as e:
            print(f"[Preepe] Payout initiation error: {e}")
            import traceback
            traceback.print_exc()
            return {'success': False, 'message': str(e)}

        finally:
            if conn:
                conn.close()

    def check_payout_status(self, txn_id, pg_txn_id=None):
        """
        Check Payout status via POST /Api/v1/Banking/Payout/checkStatus
        """
        self.reload_config()
        if not self.client_id or not self.client_secret:
            return {'success': False, 'message': 'Preepe credentials missing'}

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
                      AND pg_partner = 'PREEPE'
                    ORDER BY created_at DESC LIMIT 1
                """, (txn_id, txn_id, txn_id, txn_id))
                txn = cursor.fetchone()

                if not txn:
                    return {'success': False, 'message': 'Payout transaction not found'}

                db_txn_id = txn['txn_id']

                # Return terminal state if already final and UTR exists
                if txn['status'] == 'SUCCESS' and txn.get('utr'):
                    return {
                        'success': True,
                        'status': 'SUCCESS',
                        'utr': txn['utr'],
                        'transaction_id': txn.get('pg_txn_id') or db_txn_id,
                        'message': 'Transaction already completed successfully'
                    }

                endpoint = f"{self.base_url}/Api/v1/Banking/Payout/checkStatus"
                headers = self.generate_headers()
                payload = {"user_transaction_id": db_txn_id}

                print(f"[Preepe] Checking Payout Status: {endpoint} with user_transaction_id={db_txn_id}")
                response = requests.post(endpoint, headers=headers, json=payload, timeout=25)

                try:
                    resp_json = response.json()
                except Exception:
                    return {'success': False, 'message': f"Invalid JSON response (HTTP {response.status_code})"}

                print(f"[Preepe] Status Response: {resp_json}")

                is_status_true = bool(resp_json.get('status') is True or str(resp_json.get('status', '')).lower() == 'true')
                data_obj = resp_json.get('data') if isinstance(resp_json.get('data'), dict) else {}
                resp_message = resp_json.get('message', '')

                txn_status_raw = data_obj.get('txn_status')
                preepe_txnid = str(data_obj.get('transaction_id', '')).strip() or txn.get('pg_txn_id') or db_txn_id
                rrn = str(data_obj.get('rrn', '')).strip()

                if is_status_true:
                    if str(txn_status_raw) == '1':
                        mapped_status = 'SUCCESS'
                    elif str(txn_status_raw) == '2':
                        mapped_status = 'FAILED'
                    elif str(txn_status_raw) == '0':
                        mapped_status = 'PROCESSING'
                    else:
                        mapped_status = 'PROCESSING'
                else:
                    if str(txn_status_raw) == '2':
                        mapped_status = 'FAILED'
                    else:
                        mapped_status = 'PROCESSING'

                # If status changed, update and process
                if mapped_status == 'SUCCESS' and txn['status'] != 'SUCCESS':
                    from preepe_callback_routes import process_preepe_payout_success
                    process_preepe_payout_success(cursor, txn, rrn, preepe_txnid, source="status_check")
                    conn.commit()

                elif mapped_status == 'FAILED' and txn['status'] != 'FAILED':
                    from preepe_callback_routes import process_preepe_payout_failed
                    process_preepe_payout_failed(cursor, txn, preepe_txnid, resp_message or "Payout failed", source="status_check")
                    conn.commit()

                elif mapped_status == 'SUCCESS' and rrn and not txn.get('utr'):
                    cursor.execute("""
                        UPDATE payout_transactions
                        SET utr = %s, pg_txn_id = %s, updated_at = NOW()
                        WHERE txn_id = %s
                    """, (rrn, preepe_txnid, db_txn_id))
                    conn.commit()

                return {
                    'success': True,
                    'status': mapped_status,
                    'utr': rrn or txn.get('utr', ''),
                    'transaction_id': preepe_txnid,
                    'message': resp_message or f"Status: {mapped_status}"
                }

        except Exception as e:
            print(f"[Preepe] check_payout_status error: {e}")
            return {'success': False, 'message': str(e)}

        finally:
            if conn:
                conn.close()

    def auto_check_status_after_delay(self, txn_id, delay=20):
        """Background thread to poll status after delay"""
        def run_task():
            time.sleep(delay)
            self.check_payout_status(txn_id)

        t = threading.Thread(target=run_task, daemon=True)
        t.start()


# Singleton instance
preepe_service = PreepeService()
