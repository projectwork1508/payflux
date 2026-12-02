"""
SeosPay Payment Gateway Integration Service
Handles Payouts (Direct / IMPS / NEFT / RTGS) through SeosPay
API Base URL: https://api.seospay.com
Prefix: SES_TXN_
"""

import os
import requests
import json
import logging
import threading
import time
from datetime import datetime, timedelta
from config import Config
from database import get_db_connection

logger = logging.getLogger(__name__)


class SeosPayService:
    def __init__(self):
        self.pg_partner_name = 'SEOSPAY'
        self.txn_prefix = 'SES_TXN_'

        self.base_url = getattr(Config, 'SEOSPAY_BASE_URL', 'https://api.seospay.com').strip().rstrip('/')
        self.email = getattr(Config, 'SEOSPAY_EMAIL', '9304875084').strip()
        self.password = getattr(Config, 'SEOSPAY_PASSWORD', 'siNhSp0QA3F8EA6').strip()
        self.auth_key = getattr(Config, 'SEOSPAY_AUTH_KEY', '95d6d8bdbbac').strip()
        self.auth_token = getattr(Config, 'SEOSPAY_AUTH_TOKEN', '0c18c0e7601febe65a820cb2bf1397678095d0b6').strip()
        self.auth_code = getattr(Config, 'SEOSPAY_AUTH_CODE', 'yib2lytrmSTwJpujtePw').strip()
        self.mpin = getattr(Config, 'SEOSPAY_MPIN', '611697').strip()
        self.van_id = getattr(Config, 'SEOSPAY_VAN_ID', '').strip()
        self.van_ifsc = getattr(Config, 'SEOSPAY_VAN_IFSC', '').strip()
        self.source_code = int(getattr(Config, 'SEOSPAY_SOURCE_CODE', 100))

        # Token caching
        self._cached_token = None
        self._token_expiry = None
        self._token_lock = threading.Lock()

        print("🔑 SeosPay Payout Service Initialized:")
        print(f"  Base URL: {self.base_url}")
        print(f"  Email/Username: {self.email}")
        print(f"  Auth Key: {self.auth_key[:6]}..." if self.auth_key else "  Auth Key: None")
        print(f"  VAN ID: {self.van_id or 'None'}")
        print(f"  VAN IFSC: {self.van_ifsc or 'None'}")
        print(f"  Source Code: {self.source_code}")

    # ==========================================
    # Token Generation
    # ==========================================
    def generate_token(self, force_refresh=False):
        """
        Generates or returns cached Bearer token for SEOSPAY APIs
        POST /api/new/generateToken
        """
        with self._token_lock:
            now = datetime.now()
            if not force_refresh and self._cached_token and self._token_expiry:
                if now < self._token_expiry:
                    return {'success': True, 'token': self._cached_token}

            url = f"{self.base_url}/api/new/generateToken"
            headers = {
                'AuthKey': self.auth_key,
                'AuthToken': self.auth_token,
                'Content-Type': 'application/json',
                'Accept': 'application/json'
            }
            payload = {
                "email": self.email,
                "password": self.password
            }

            try:
                print(f"[SeosPay] Requesting Bearer token from: {url}")
                response = requests.post(url, headers=headers, json=payload, timeout=20)
                try:
                    data = response.json()
                except Exception:
                    data = {'message': response.text}

                if not isinstance(data, dict):
                    data = {'message': str(data)}

                token = data.get('token')
                if response.status_code == 200 and data.get('status') is True and token:
                    self._cached_token = token
                    # Default token valid for 24 hours, refresh 10 minutes early
                    self._token_expiry = now + timedelta(hours=23, minutes=50)
                    print("[SeosPay] ✅ Bearer token generated successfully")
                    return {'success': True, 'token': token}
                else:
                    err_msg = data.get('message', 'Failed to generate token')
                    print(f"[SeosPay] ❌ Token generation failed: {err_msg}")
                    return {'success': False, 'message': err_msg}
            except Exception as e:
                logger.error(f"[SeosPay] Token Error: {str(e)}")
                return {'success': False, 'message': str(e)}

    # ==========================================
    # Initiate Payout (Cash Transfer)
    # ==========================================
    def initiate_payout(self, merchant_id, payout_data, admin_id=None):
        """
        Initiates payout via SeosPay:
        POST /api/new/v1/payout/docashtransfer
        """
        conn = None
        try:
            # 1. Generate Bearer token
            token_res = self.generate_token()
            if not token_res.get('success'):
                return token_res

            token = token_res['token']

            # 2. Extract and clean fields
            amount = float(payout_data.get('amount', 0))
            if amount <= 0:
                return {'success': False, 'message': 'Invalid payout amount'}

            bank_account = str(payout_data.get('bene_account') or payout_data.get('accountNumber') or payout_data.get('account_no') or '').strip()
            bank_account = "".join(c for c in bank_account if c.isdigit())

            ifsc = str(payout_data.get('bene_ifsc') or payout_data.get('bankIfsc') or payout_data.get('ifsc_code') or '').strip().upper()

            raw_name = str(payout_data.get('bene_name') or payout_data.get('name') or payout_data.get('account_holder_name') or 'Customer').strip()
            name = "".join(c for c in raw_name if c.isalnum() or c in [' ', '.', '-']).strip() or "Beneficiary"

            bene_bank = str(payout_data.get('bank_name') or payout_data.get('beneBankName') or 'Bank').strip()

            mobile = str(payout_data.get('bene_mobile') or payout_data.get('mobileNumber') or '9876543210').strip()
            if not (len(mobile) == 10 and mobile.isdigit()):
                mobile = '9876543210'

            txn_id = str(payout_data.get('txn_id') or payout_data.get('referenceNumber') or '').strip()
            reference_id = str(payout_data.get('reference_id') or txn_id).strip()
            transfer_mode = str(payout_data.get('mode') or payout_data.get('transferMode') or payout_data.get('payment_type') or 'IMPS').upper()

            # Virtual Account / VAN configuration
            virtual_account = payout_data.get('virtualAccount') or payout_data.get('van_id') or self.van_id

            # 3. Build payload
            url = f"{self.base_url}/api/new/v1/payout/docashtransfer"
            headers = {
                'Authorization': f"Bearer {token}",
                'AuthenticatedKeyId': self.auth_key,
                'AuthenticatedToken': self.auth_token,
                'AuthenticatedCode': self.auth_code,
                'Content-Type': 'application/json',
                'Accept': 'application/json'
            }

            payload = {
                "name": name[:100],
                "accountNumber": bank_account,
                "bankIfsc": ifsc,
                "mobileNumber": mobile,
                "beneBankName": bene_bank[:100],
                "referenceNumber": txn_id,
                "transferAmount": str(round(amount, 2)),
                "transferMode": transfer_mode,
                "sourceCode": self.source_code
            }

            if virtual_account:
                payload["virtualAccount"] = str(virtual_account)
            if self.van_ifsc:
                payload["virtualIfsc"] = str(self.van_ifsc)

            print(f"[SeosPay] Calling docashtransfer: {url}")
            print(f"[SeosPay] Payload: {json.dumps(payload)}")

            response = requests.post(url, headers=headers, json=payload, timeout=30)
            print(f"[SeosPay] Response Status: {response.status_code}")

            try:
                data = response.json()
            except Exception:
                data = {'message': response.text}

            print(f"[SeosPay] Payout Response: {data}")

            # 4. Handle response
            resp_data = data.get('data', {}) if isinstance(data.get('data'), dict) else {}
            api_status = str(resp_data.get('status') or data.get('status', '')).upper().strip()

            payout_ref = str(resp_data.get('payout_ref') or data.get('payout_ref') or resp_data.get('TxnId') or '').strip()
            bank_ref = str(resp_data.get('bank_ref') or resp_data.get('utr') or data.get('utr') or '').strip()

            if response.status_code in [200, 201] and (data.get('status') is True or api_status in ['SUCCESS', 'PENDING']):
                if api_status == 'SUCCESS':
                    mapped_status = 'SUCCESS'
                elif api_status == 'FAILED':
                    mapped_status = 'FAILED'
                else:
                    mapped_status = 'QUEUED'

                # Update database
                conn = get_db_connection()
                if conn:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            UPDATE payout_transactions
                            SET status = %s, pg_txn_id = %s, utr = %s, updated_at = NOW()
                            WHERE txn_id = %s
                        """, (mapped_status, payout_ref or txn_id, bank_ref, txn_id))
                        conn.commit()

                return {
                    'success': True,
                    'status': mapped_status,
                    'txn_id': txn_id,
                    'reference_id': reference_id,
                    'pg_txn_id': payout_ref,
                    'gateway_txn_id': payout_ref,
                    'utr': bank_ref,
                    'message': data.get('message', 'Payout initiated successfully via SeosPay')
                }
            else:
                err_msg = data.get('message') or resp_data.get('message') or 'SeosPay payout failed'
                # If token expired on gateway, invalidate cache so next attempt acquires fresh token
                if 'token' in str(err_msg).lower() or response.status_code == 401:
                    with self._token_lock:
                        self._cached_token = None

                return {
                    'success': False,
                    'message': err_msg,
                    'raw_response': data
                }

        except Exception as e:
            logger.error(f"[SeosPay] Payout Error: {str(e)}")
            import traceback
            traceback.print_exc()
            return {'success': False, 'message': str(e)}
        finally:
            if conn:
                conn.close()

    # ==========================================
    # Check Status API
    # ==========================================
    def check_payout_status(self, txn_id, pg_txn_id=None):
        """
        Check transaction status from SeosPay
        POST /api/new/checkstatus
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
                    WHERE (txn_id = %s OR reference_id = %s OR pg_txn_id = %s)
                      AND pg_partner = 'SEOSPAY'
                    ORDER BY created_at DESC LIMIT 1
                """, (txn_id, txn_id, pg_txn_id or txn_id))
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
                        'message': f"Transaction already in {txn['status']} state"
                    }

                ref_to_query = txn.get('pg_txn_id') or txn.get('reference_id') or txn['txn_id']

                url = f"{self.base_url}/api/new/checkstatus"
                headers = {
                    'Authorization': self.auth_code,
                    'Content-Type': 'application/json',
                    'Accept': 'application/json'
                }
                payload = {
                    "referenceNumber": ref_to_query
                }

                print(f"[SeosPay] Checking status: {url} with reference: {ref_to_query}")
                response = requests.post(url, headers=headers, json=payload, timeout=20)

                # Fallback to AuthToken if AuthCode fails
                if response.status_code != 200:
                    headers['Authorization'] = self.auth_token
                    response = requests.post(url, headers=headers, json=payload, timeout=20)

                try:
                    data = response.json()
                except Exception:
                    data = {'message': response.text}

                print(f"[SeosPay] Status check response: {data}")

                if response.status_code == 200:
                    resp_data = data.get('data', {}) if isinstance(data.get('data'), dict) else {}
                    raw_status = str(resp_data.get('status') or data.get('status', '')).upper()

                    utr = str(resp_data.get('bank_ref') or resp_data.get('utr') or txn.get('utr') or '').strip()
                    pg_id = str(resp_data.get('payout_ref') or resp_data.get('TxnId') or txn.get('pg_txn_id') or '').strip()

                    if raw_status in ['SUCCESS', 'COMPLETED']:
                        mapped_status = 'SUCCESS'
                    elif raw_status in ['FAILED', 'FAILURE', 'CANCELLED', 'REJECTED']:
                        mapped_status = 'FAILED'
                    else:
                        mapped_status = 'PENDING'

                    if mapped_status != txn['status']:
                        if mapped_status == 'SUCCESS':
                            cursor.execute("""
                                UPDATE payout_transactions
                                SET status = 'SUCCESS', utr = %s, pg_txn_id = %s, completed_at = NOW(), updated_at = NOW()
                                WHERE txn_id = %s
                            """, (utr, pg_id, txn['txn_id']))
                            conn.commit()

                        elif mapped_status == 'FAILED':
                            # Refund merchant wallet if previously debited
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
                                        wallet_svc.credit_merchant_wallet(
                                            merchant_id=txn['merchant_id'],
                                            amount=float(txn['amount']),
                                            description=f"Refund for failed payout {txn['txn_id']}",
                                            reference_id=txn['txn_id']
                                        )

                            cursor.execute("""
                                UPDATE payout_transactions
                                SET status = 'FAILED', error_message = %s, completed_at = NOW(), updated_at = NOW()
                                WHERE txn_id = %s
                            """, (data.get('message', 'Payout failed'), txn['txn_id']))
                            conn.commit()

                    return {
                        'success': True,
                        'status': mapped_status,
                        'utr': utr,
                        'pg_txn_id': pg_id,
                        'transaction_id': pg_id,
                        'message': data.get('message', 'Status fetched successfully')
                    }
                else:
                    return {
                        'success': False,
                        'message': data.get('message', 'Failed to check status from SeosPay')
                    }

        except Exception as e:
            logger.error(f"[SeosPay] Check status error: {e}")
            return {'success': False, 'message': str(e)}
        finally:
            if conn:
                conn.close()

    # ==========================================
    # Check Balance API
    # ==========================================
    def check_balance(self):
        """
        Check User Balance
        POST /api/new/user-check-balance or /api/user/checkbalance
        """
        token_res = self.generate_token()
        if not token_res.get('success'):
            return token_res

        token = token_res['token']
        headers = {
            'Authorization': f"Bearer {token}",
            'Content-Type': 'application/json',
            'Accept': 'application/json'
        }
        payload = {
            "email": self.email,
            "password": self.password
        }

        # Try /api/new/user-check-balance first, then /api/user/checkbalance
        for endpoint in ['/api/new/user-check-balance', '/api/user/checkbalance']:
            try:
                url = f"{self.base_url}{endpoint}"
                response = requests.post(url, headers=headers, json=payload, timeout=15)
                data = response.json()
                if response.status_code == 200 and 'balance' in data:
                    return {
                        'success': True,
                        'name': data.get('name', ''),
                        'balance': data.get('balance')
                    }
            except Exception:
                pass

        return {'success': False, 'message': 'Failed to fetch balance from SeosPay'}


seospay_service = SeosPayService()
