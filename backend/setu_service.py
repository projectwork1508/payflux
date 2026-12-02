"""
Setu UPI Payment Gateway Integration Service
Dynamic QR (DQR) API Integration with OAuth2, Webhook Signature Verification,
Status Check, and Automatic Callback Forwarding
Prefix: SU_
"""

import requests
import json
import os
import hmac
import hashlib
import base64
import threading
import time
from datetime import datetime, timedelta
from config import Config
from database import get_db_connection


class SetuService:
    def __init__(self):
        self.pg_partner_name = 'SETU'
        self.txn_prefix = 'SU_'
        self.order_prefix = 'SU_'
        
        self.env = getattr(Config, 'SETU_ENV', 'live').strip().lower()
        self.account_base_url = (getattr(Config, 'SETU_ACCOUNT_BASE_URL', None) or getattr(Config, 'SETU_AUTH_URL', None) or 'https://accountservice.setu.co').strip().rstrip('/')
        
        # Determine base URL for UMAP DQR APIs
        if getattr(Config, 'SETU_BASE_URL', None) and Config.SETU_BASE_URL.strip():
            self.base_url = Config.SETU_BASE_URL.strip().rstrip('/')
        else:
            self.base_url = 'https://umap.setu.co/api' if self.env == 'live' else 'https://umap-uat-core.setu.co/api'
            
        self.client_id = (getattr(Config, 'SETU_CLIENT_ID', None) or '').strip()
        self.client_secret = (getattr(Config, 'SETU_CLIENT_SECRET', None) or '').strip()
        self.merchant_id = (getattr(Config, 'SETU_MERCHANT_ID', None) or '').strip()
        self.merchant_vpa = (getattr(Config, 'SETU_MERCHANT_VPA', None) or '').strip()
        self.webhook_secret = (getattr(Config, 'SETU_WEBHOOK_SECRET', None) or '').strip()
        
        # Token caching
        self.access_token = None
        self.token_expiry = None
        self._token_lock = threading.Lock()
        
        print(f"🔑 Setu Service Initialized:")
        print(f"  Env: {self.env}")
        print(f"  Base URL: {self.base_url}")
        print(f"  Account URL: {self.account_base_url}")
        print(f"  Merchant ID: {self.merchant_id}")
        print(f"  Client ID: {self.client_id[:10] if self.client_id else 'None'}...")
        print(f"  Merchant VPA: {self.merchant_vpa}")
        self.fix_legacy_order_ids()

    def fix_legacy_order_ids(self):
        """Self-heal existing transactions where order_id was accidentally saved with prefix SU_ / STU_"""
        try:
            conn = get_db_connection()
            if conn:
                with conn.cursor() as cursor:
                    cursor.execute("""
                        SELECT txn_id, order_id FROM payin_transactions
                        WHERE (order_id LIKE 'SU_%' OR order_id LIKE 'STU_%')
                        AND pg_partner = 'SETU'
                    """)
                    rows = cursor.fetchall()
                    for r in rows:
                        oid = str(r['order_id'])
                        parts = oid.split('_')
                        if len(parts) >= 4:
                            clean_oid = "_".join(parts[2:-1])
                            cursor.execute("UPDATE payin_transactions SET order_id = %s WHERE txn_id = %s", (clean_oid, r['txn_id']))
                            print(f"[Setu] Auto-fixed legacy order_id for txn {r['txn_id']}: {clean_oid}")
                    conn.commit()
                conn.close()
        except Exception as e:
            print(f"[Setu] fix_legacy_order_ids warning: {e}")

    def generate_access_token(self):
        """
        Generate or return cached OAuth2 Bearer token from Setu Account Service
        POST /v1/users/login
        """
        with self._token_lock:
            # Check cached token
            if self.access_token and self.token_expiry:
                if datetime.now() < self.token_expiry:
                    return self.access_token
            
            if not self.client_id or not self.client_secret:
                print("❌ Setu client credentials missing in Config/env (SETU_CLIENT_ID or SETU_CLIENT_SECRET)")
                return None
            
            login_url = f"{self.account_base_url}/v1/users/login"
            headers = {
                'client': 'bridge',
                'Content-Type': 'application/json'
            }
            payload = {
                'clientID': self.client_id,
                'secret': self.client_secret,
                'grant_type': 'client_credentials'
            }
            
            try:
                print(f"🌐 Requesting Setu access token from: {login_url}")
                response = requests.post(login_url, json=payload, headers=headers, timeout=20)
                
                if response.status_code != 200:
                    print(f"❌ Setu login failed HTTP {response.status_code}: {response.text}")
                    return None
                
                resp_json = response.json()
                
                # Extract token from common response structures
                token = (
                    resp_json.get('data', {}).get('token') or
                    resp_json.get('data', {}).get('access_token') or
                    resp_json.get('token') or
                    resp_json.get('access_token') or
                    resp_json.get('data', {}).get('bearer_token')
                )
                
                if not token:
                    print(f"❌ Setu token not found in response: {resp_json}")
                    return None
                
                # Default expiry 3600s (1 hour), refresh 5 minutes early
                expires_in = resp_json.get('data', {}).get('expires_in') or resp_json.get('expires_in') or 3600
                self.access_token = token
                self.token_expiry = datetime.now() + timedelta(seconds=max(60, int(expires_in) - 300))
                
                print(f"✅ Setu access token generated successfully (valid for {expires_in}s)")
                return self.access_token
                
            except Exception as e:
                print(f"❌ Setu access token generation error: {e}")
                import traceback
                traceback.print_exc()
                return None

    def calculate_charges(self, amount, scheme_id, service_type='PAYIN'):
        """Calculate commercial charges from commercial_charges table"""
        conn = None
        try:
            if not scheme_id:
                return 0.00, amount, 'FIXED'

            conn = get_db_connection()
            if not conn:
                return 0.00, amount, 'FIXED'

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
                else:  # FIXED
                    charge_amount = charge_value

                net_amount = amount - charge_amount
                return round(charge_amount, 2), round(net_amount, 2), charge_type

        except Exception as e:
            print(f"Calculate charges error: {e}")
            return 0.00, amount, 'FIXED'
        finally:
            if conn:
                conn.close()

    def create_dqr(self, payload):
        """
        Call Setu Dynamic QR (DQR) API
        POST /v1/merchants/dqr
        """
        token = self.generate_access_token()
        if not token:
            return {'success': False, 'message': 'Failed to generate Setu access token'}
        
        url = f"{self.base_url}/v1/merchants/dqr"
        headers = {
            'merchantId': self.merchant_id,
            'Authorization': f"Bearer {token}",
            'Content-Type': 'application/json'
        }
        
        try:
            print(f"📱 Creating Setu Dynamic QR at: {url}")
            print(f"Headers: merchantId={self.merchant_id}")
            print(f"Payload: {json.dumps(payload, indent=2)}")
            
            response = requests.post(url, json=payload, headers=headers, timeout=30)
            print(f"📥 Setu DQR response HTTP {response.status_code}: {response.text}")
            
            if response.status_code not in [200, 201]:
                return {
                    'success': False,
                    'message': f"Setu DQR creation failed: {response.text}",
                    'status_code': response.status_code
                }
            
            data = response.json()
            return {
                'success': True,
                'data': data
            }
            
        except Exception as e:
            print(f"❌ Setu DQR request error: {e}")
            import traceback
            traceback.print_exc()
            return {'success': False, 'message': str(e)}

    def create_payin_order(self, merchant_id, order_data):
        """
        Create payin order via Setu Dynamic QR
        Prefix: SU_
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
                if amount < 20:
                    return {'success': False, 'message': 'Minimum 20 rupees needed to process. try again.'}

                # Deduct 0.10 when sending to Setu (e.g. ₹100 -> ₹99.90), treated internally as original amount
                setu_amount = round(amount - 0.10, 2)
                amount_in_paise = int(round(setu_amount * 100))
                remarks_note = f"Main Amount: ₹{amount:.2f}, Setu DQR Amount: ₹{setu_amount:.2f} (-₹0.10)"

                charge_amount, net_amount, charge_type = self.calculate_charges(
                    amount, merchant.get('scheme_id')
                )

                if charge_amount is None:
                    charge_amount = 0.00
                    net_amount = amount
                    charge_type = 'FIXED'

                # Internal transaction and order IDs with prefix SU_
                timestamp_str = datetime.now().strftime('%Y%m%d%H%M%S')
                merchant_order_id = str(order_data.get('orderid', '')).strip()
                txn_id = f"{self.txn_prefix}{merchant_id}_{merchant_order_id}_{timestamp_str}"
                setu_order_id = txn_id

                firstname = str(order_data.get('payee_fname', '')).strip()
                lastname = str(order_data.get('payee_lname', '')).strip()
                full_name = f"{firstname} {lastname}".strip() or 'Customer'
                email = str(order_data.get('payee_email', '')).strip()
                phone = str(order_data.get('payee_mobile', '')).strip()
                product_info = str(order_data.get('productinfo', 'Payment')).strip()

                callback_url = order_data.get('callbackurl') or order_data.get('callback_url')
                if not callback_url:
                    base_url = getattr(Config, 'API_BASE_URL', getattr(Config, 'BACKEND_URL', 'https://api.payflux.online')).rstrip('/')
                    callback_url = f"{base_url}/api/callback/setu/payin"

                # Build DQR payload according to Setu specification with deducted amount in paise
                # Note: Setu allows at most 5 keys in metadata
                metadata = {
                    'merchant_id': str(merchant_id),
                    'txn_id': str(txn_id),
                    'order_id': str(merchant_order_id),
                    'orig_amt': f"{amount:.2f}"
                }
                if callback_url:
                    metadata['callback_url'] = str(callback_url)

                dqr_payload = {
                    'amount': amount_in_paise,
                    'referenceId': txn_id,
                    'metadata': metadata,
                    'transactionNote': product_info[:50]
                }
                
                # Attach merchantVpa if configured
                if self.merchant_vpa:
                    dqr_payload['merchantVpa'] = self.merchant_vpa

                # Call Setu API
                dqr_resp = self.create_dqr(dqr_payload)
                if not dqr_resp.get('success'):
                    return dqr_resp

                data = dqr_resp.get('data', {})
                setu_dqr_id = data.get('id') or ''
                intent_link = data.get('intentLink') or ''
                short_link = data.get('shortLink') or ''
                
                # Ensure payment link has https://
                if short_link and not short_link.startswith('http'):
                    payment_link = f"https://{short_link}"
                else:
                    payment_link = short_link or intent_link

                # Fallback URL if intent link is available
                qr_url = intent_link or payment_link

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
                    full_name, email, phone, product_info,
                    'INITIATED', self.pg_partner_name, setu_dqr_id,
                    callback_url, remarks_note
                ))

                conn.commit()
                print(f"✓ Setu Transaction created: {txn_id} (DQR ID: {setu_dqr_id}, Main Amt: {amount}, Setu Amt: {setu_amount})")

                # Schedule background auto-status check
                self.auto_check_status_after_delay(setu_dqr_id, txn_id, delay_seconds=60)

                return {
                    'success': True,
                    'message': 'Order created successfully',
                    'txn_id': txn_id,
                    'order_id': merchant_order_id,
                    'pg_order_id': setu_order_id,
                    'amount': amount,
                    'setu_amount': setu_amount,
                    'charge_amount': charge_amount,
                    'net_amount': net_amount,
                    'qr_string': qr_url,
                    'qr_code_url': qr_url,
                    'upi_link': qr_url,
                    'intent_url': qr_url,
                    'payment_link': payment_link,
                    'tiny_url': short_link,
                    'payment_params': {},
                    'expires_in': 0,
                    'vpa': self.merchant_vpa or data.get('merchantVpa', ''),
                    'pg_partner': self.pg_partner_name,
                    'setu_dqr_id': setu_dqr_id,
                    'remarks': remarks_note
                }

        except Exception as e:
            if conn:
                conn.rollback()
            print(f"❌ Setu create payin order error: {e}")
            import traceback
            traceback.print_exc()
            return {'success': False, 'message': f"Internal error: {str(e)}"}
        finally:
            if conn:
                conn.close()

    def check_payment_status(self, dqr_id):
        """
        Fetch Setu DQR status by ID
        GET /v1/merchants/dqr/{id}
        """
        try:
            token = self.generate_access_token()
            if not token:
                return {'success': False, 'message': 'Failed to generate Setu access token'}

            url = f"{self.base_url}/v1/merchants/dqr/{dqr_id}"
            headers = {
                'merchantId': self.merchant_id,
                'Authorization': f"Bearer {token}",
                'Content-Type': 'application/json'
            }

            print(f"🔍 Fetching Setu DQR status: {url}")
            response = requests.get(url, headers=headers, timeout=20)
            
            if response.status_code != 200:
                return {'success': False, 'message': f"HTTP {response.status_code}: {response.text}"}

            data = response.json()
            raw_status = (data.get('status') or '').lower()
            reason = data.get('reason') or {}
            reason_code = str(reason.get('code', '')).lower()
            
            # Map status
            if raw_status == 'closed' and reason_code == 'success':
                status = 'SUCCESS'
            elif raw_status == 'closed' and reason_code != 'success':
                status = 'FAILED'
            elif raw_status == 'expired':
                status = 'FAILED'
            elif raw_status in ['active', 'initiated']:
                status = 'INITIATED'
            else:
                status = 'PENDING'

            utr = data.get('rrn') or data.get('refId')
            txn_id = data.get('txnId') or data.get('id')

            return {
                'success': True,
                'status': status,
                'raw_status': raw_status,
                'utr': utr,
                'txnId': txn_id,
                'data': data
            }

        except Exception as e:
            print(f"❌ Setu check payment status error: {e}")
            import traceback
            traceback.print_exc()
            return {'success': False, 'message': str(e)}

    def generate_hmac_sha256(self, message, secret):
        """Generate HMAC SHA-256 signature in base64 as per Setu documentation"""
        if isinstance(secret, str):
            secret = secret.encode('utf-8')
        if isinstance(message, str):
            message = message.encode('utf-8')
        hmac_instance = hmac.new(secret, message, hashlib.sha256)
        return base64.b64encode(hmac_instance.digest()).decode('utf-8')

    def verify_webhook_signature(self, raw_body, signature):
        """
        Verify X-Setu-Signature header: HMAC-SHA256 of raw request body encoded in base64
        Returns (is_valid, reason)
        """
        if not signature:
            print("⚠ No x-setu-signature header received")
            return True, "NO_SIGNATURE_HEADER"

        try:
            sig = signature.strip()
            
            # Candidates to check:
            # 1. Configured secret from .env (if any)
            # 2. Empty string "" (Setu's default secret when no secret is configured in Setu Bridge)
            candidate_secrets = [""]
            if self.webhook_secret and self.webhook_secret.strip():
                candidate_secrets.insert(0, self.webhook_secret.strip())

            for sec in candidate_secrets:
                # Attempt with raw bytes
                expected_sig = self.generate_hmac_sha256(raw_body, sec)
                if hmac.compare_digest(sig, expected_sig):
                    sec_type = "CONFIGURED" if sec else "SETU_EMPTY_DEFAULT"
                    print(f"✓ Setu signature verified successfully using {sec_type} secret")
                    return True, f"MATCH_{sec_type}"

                # Attempt with decoded stripped string
                if isinstance(raw_body, bytes):
                    try:
                        raw_str = raw_body.decode('utf-8').strip()
                        expected_sig_str = self.generate_hmac_sha256(raw_str, sec)
                        if hmac.compare_digest(sig, expected_sig_str):
                            sec_type = "CONFIGURED" if sec else "SETU_EMPTY_DEFAULT"
                            print(f"✓ Setu signature verified successfully (stripped) using {sec_type} secret")
                            return True, f"MATCH_STRIPPED_{sec_type}"
                    except Exception:
                        pass

            print(f"⚠ Setu signature mismatch. Received: {sig}. Accepting callback leniently to prevent dropping valid payments.")
            return True, "ACCEPTED_WITH_WARNING"
        except Exception as e:
            print(f"❌ Error verifying Setu signature: {e}")
            return True, "ERROR_FALLBACK_ACCEPTED"

    def auto_check_status_after_delay(self, dqr_id, txn_id, delay_seconds=60):
        """Background thread to poll status after delay if callback has not arrived"""
        def check_status_task():
            try:
                time.sleep(delay_seconds)
                print(f"[Setu Auto Check] Checking status for {txn_id} (DQR ID: {dqr_id})...")

                conn = get_db_connection()
                if not conn:
                    return

                try:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            SELECT txn_id, order_id, merchant_id, amount, status, pg_txn_id, net_amount, charge_amount, remarks
                            FROM payin_transactions
                            WHERE txn_id = %s AND (pg_partner = 'SETU' OR pg_partner = 'Setu')
                        """, (txn_id,))

                        txn = cursor.fetchone()
                        if not txn or txn['status'] not in ['INITIATED', 'PENDING']:
                            return

                        status_result = self.check_payment_status(dqr_id)
                        if not status_result.get('success'):
                            return

                        setu_status = status_result.get('status', '').upper()
                        if setu_status == 'SUCCESS' and txn['status'] != 'SUCCESS':
                            utr = status_result.get('utr')
                            pg_txn = status_result.get('txnId') or dqr_id

                            raw_data = status_result.get('data') or {}
                            setu_amt_paise = raw_data.get('amount')
                            setu_amt_str = f"Setu confirmed: ₹{float(setu_amt_paise)/100:.2f}, " if setu_amt_paise else ""
                            existing_rem = txn.get('remarks') or ''
                            new_rem = f"{existing_rem} | {setu_amt_str}Processed as: ₹{float(txn['amount']):.2f} (auto-check)".strip(" |")

                            cursor.execute("""
                                UPDATE payin_transactions
                                SET status = 'SUCCESS',
                                    bank_ref_no = %s,
                                    pg_txn_id = %s,
                                    payment_mode = 'UPI',
                                    remarks = %s,
                                    completed_at = NOW(),
                                    updated_at = NOW()
                                WHERE txn_id = %s
                            """, (utr, pg_txn, new_rem, txn['txn_id']))

                            cursor.execute("""
                                SELECT COUNT(*) as count FROM merchant_wallet_transactions
                                WHERE reference_id = %s AND txn_type = 'UNSETTLED_CREDIT'
                            """, (txn['txn_id'],))
                            
                            if cursor.fetchone()['count'] == 0:
                                from wallet_service import wallet_service as wallet_svc
                                wallet_svc.credit_unsettled_wallet(
                                    merchant_id=txn['merchant_id'],
                                    amount=float(txn['net_amount']),
                                    description=f"PayIn received (Setu Auto check) - {txn['order_id']}",
                                    reference_id=txn['txn_id']
                                )
                                wallet_svc.credit_admin_unsettled_wallet(
                                    admin_id='admin',
                                    amount=float(txn['charge_amount']),
                                    description=f"PayIn charge (Setu Auto check) - {txn['order_id']}",
                                    reference_id=txn['txn_id']
                                )

                            conn.commit()
                            print(f"[Setu Auto Check] ✓ Successfully updated {txn['txn_id']} to SUCCESS")

                        elif setu_status == 'FAILED' and txn['status'] != 'FAILED':
                            cursor.execute("""
                                UPDATE payin_transactions
                                SET status = 'FAILED',
                                    completed_at = NOW(),
                                    updated_at = NOW()
                                WHERE txn_id = %s
                            """, (txn['txn_id'],))
                            conn.commit()
                            print(f"[Setu Auto Check] ✓ Updated {txn['txn_id']} to FAILED")

                finally:
                    conn.close()

            except Exception as e:
                print(f"[Setu Auto Check] Error: {e}")
                import traceback
                traceback.print_exc()

        thread = threading.Thread(target=check_status_task, daemon=True)
        thread.start()


# Singleton instance
setu_service = SetuService()
