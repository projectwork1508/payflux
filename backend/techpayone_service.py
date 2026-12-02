"""
TechPayOne Payout Gateway Integration Service
TECHPAYONE IT SOLUTION PVT LTD Payout API v1.0
Handles bank account and UPI payouts with IMPS/NEFT/UPI.
Base URL: https://www.techpayone.in
"""

import os
import re
import json
import time
import requests
import threading
from datetime import datetime
from config import Config
from database import get_db_connection


class TechPayOneService:
    def __init__(self):
        self.reload_config()
        self.pg_partner_name = 'TECHPAYONE'
        self.txn_prefix = 'TPO_TXN_'

    def reload_config(self):
        """Reload configuration from Config and environment variables"""
        self.base_url = getattr(Config, 'TECHPAYONE_BASE_URL', os.getenv('TECHPAYONE_BASE_URL', 'https://www.techpayone.in')).rstrip('/')
        self.api_agent = getattr(Config, 'TECHPAYONE_API_AGENT', os.getenv('TECHPAYONE_API_AGENT', '')).strip()
        self.api_key = getattr(Config, 'TECHPAYONE_API_KEY', os.getenv('TECHPAYONE_API_KEY', '')).strip()

    def get_headers(self):
        """Build headers required by TechPayOne API"""
        self.reload_config()
        return {
            'APIAGENT': str(self.api_agent),
            'APIKEY': str(self.api_key),
            'Content-Type': 'application/json',
            'Accept': 'application/json'
        }

    def initiate_payout(self, merchant_id, payout_data, admin_id=None):
        """
        Initiate payout to beneficiary bank account / UPI via TechPayOne:
        POST /apiPayout/payout
        """
        self.reload_config()
        if not self.api_agent or not self.api_key:
            return {
                'success': False,
                'message': 'TechPayOne APIAGENT or APIKEY is not configured in .env'
            }

        db_txn_id = payout_data.get('txn_id')
        amount = float(payout_data.get('amount', 0))

        if amount < 100:
            return {
                'success': False,
                'message': 'Minimum payout amount for TechPayOne is ₹100'
            }

        mode = str(payout_data.get('payment_type', payout_data.get('mode', 'IMPS'))).upper()
        if mode not in ['IMPS', 'NEFT', 'UPI']:
            mode = 'IMPS'

        bene_name = str(payout_data.get('bene_name', '')).strip()[:100] or 'Beneficiary'
        account_no = str(payout_data.get('bene_account', '')).strip()
        bank_name = str(payout_data.get('bank_name', '')).strip() or 'Bank'
        ifsc = str(payout_data.get('bene_ifsc', '')).strip().upper()
        vpa = str(payout_data.get('vpa', '')).strip()

        # Sanitize mobile number
        mobile_raw = re.sub(r'\D', '', str(payout_data.get('bene_mobile', '')))
        mobile = mobile_raw[-10:] if len(mobile_raw) >= 10 else '9876543210'

        payload = {
            "mode": mode,
            "name": bene_name,
            "account": account_no,
            "bank": bank_name,
            "ifsc": ifsc,
            "mobile": mobile,
            "vpa": vpa,
            "amount": round(amount, 2),
            "latitude": "19.0760",
            "longitude": "72.8527",
            "apitxnid": db_txn_id
        }

        endpoint = f"{self.base_url}/apiPayout/payout"
        headers = self.get_headers()

        print(f"[TechPayOne] Initiating Payout to {endpoint}: {json.dumps(payload)}")

        conn = None
        try:
            conn = get_db_connection()
            if not conn:
                return {'success': False, 'message': 'Database connection failed'}

            response = requests.post(endpoint, headers=headers, json=payload, timeout=35)
            print(f"[TechPayOne] Response HTTP {response.status_code}: {response.text}")

            try:
                resp_json = response.json()
            except Exception:
                return {
                    'success': False,
                    'message': f"Non-JSON response from TechPayOne (HTTP {response.status_code}): {response.text[:200]}"
                }

            error_code = str(resp_json.get('ErrorCode', '1')).strip()
            status_code = str(resp_json.get('StatusCode', '0')).strip()
            error_message = resp_json.get('ErrorMessage', '') or ''
            res_obj = resp_json.get('Response') if isinstance(resp_json.get('Response'), dict) else {}

            statuscode = str(res_obj.get('statuscode', '')).upper().strip()
            message = res_obj.get('message', '') or error_message or 'Payout processed'
            pg_txn_id = str(res_obj.get('txnid', '')).strip()
            refno = str(res_obj.get('refno') or res_obj.get('utr') or '').strip()

            # Determine transaction status
            if error_code == "0" and status_code == "1":
                if statuscode == "TXN":
                    mapped_status = 'SUCCESS'
                elif statuscode == "TUP":
                    mapped_status = 'PROCESSING'
                elif statuscode in ["TXF", "ERR"]:
                    mapped_status = 'FAILED'
                else:
                    mapped_status = 'PROCESSING'
            else:
                mapped_status = 'FAILED'

            with conn.cursor() as cursor:
                cursor.execute("""
                    UPDATE payout_transactions
                    SET pg_partner = 'TECHPAYONE',
                        pg_txn_id = %s,
                        utr = %s,
                        status = %s,
                        error_message = %s,
                        completed_at = CASE WHEN %s = 'SUCCESS' THEN NOW() ELSE completed_at END,
                        updated_at = NOW()
                    WHERE txn_id = %s
                """, (pg_txn_id or db_txn_id, refno, mapped_status, message if mapped_status == 'FAILED' else None, mapped_status, db_txn_id))
                conn.commit()

            if mapped_status in ['SUCCESS', 'PROCESSING']:
                # Launch auto-status check for pending transactions
                if mapped_status == 'PROCESSING':
                    self.auto_check_status_after_delay(db_txn_id, delay=20)
                    self.auto_check_status_after_delay(db_txn_id, delay=60)

                return {
                    'success': True,
                    'status': mapped_status,
                    'txn_id': db_txn_id,
                    'pg_txn_id': pg_txn_id,
                    'reference_id': db_txn_id,
                    'utr': refno,
                    'message': message or 'Payout initiated successfully via TechPayOne'
                }
            else:
                return {
                    'success': False,
                    'status': 'FAILED',
                    'message': message or f"TechPayOne payout failed (Code: {error_code})",
                    'raw_response': resp_json
                }

        except requests.exceptions.Timeout:
            print(f"[TechPayOne] Timeout while calling {endpoint}")
            # Do not immediately mark failed on network timeout; set to PROCESSING and let cron/poller verify
            if conn:
                try:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            UPDATE payout_transactions
                            SET status = 'PROCESSING', error_message = 'Timeout waiting for TechPayOne response', updated_at = NOW()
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
            print(f"[TechPayOne] Payout initiation error: {e}")
            import traceback
            traceback.print_exc()
            return {'success': False, 'message': str(e)}

        finally:
            if conn:
                conn.close()

    def check_payout_status(self, txn_id, pg_txn_id=None):
        """
        Check Payout status via POST /apiPayout/payoutStatus
        """
        self.reload_config()
        if not self.api_agent or not self.api_key:
            return {'success': False, 'message': 'TechPayOne credentials missing'}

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
                      AND pg_partner = 'TECHPAYONE'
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

                endpoint = f"{self.base_url}/apiPayout/payoutStatus"
                headers = self.get_headers()
                payload = {"apitxnid": db_txn_id}

                print(f"[TechPayOne] Checking Payout Status: {endpoint} with apitxnid={db_txn_id}")
                response = requests.post(endpoint, headers=headers, json=payload, timeout=25)

                try:
                    resp_json = response.json()
                except Exception:
                    return {'success': False, 'message': f"Invalid JSON response (HTTP {response.status_code})"}

                print(f"[TechPayOne] Status Response: {resp_json}")

                error_code = str(resp_json.get('ErrorCode', '1')).strip()
                status_code = str(resp_json.get('StatusCode', '0')).strip()
                res_obj = resp_json.get('Response') if isinstance(resp_json.get('Response'), dict) else {}

                statuscode = str(res_obj.get('statuscode', '')).upper().strip()
                status_str = str(res_obj.get('status', '')).lower().strip()
                utr = str(res_obj.get('utr', '')).strip()
                tpo_txnid = str(res_obj.get('txnid', '')).strip() or txn.get('pg_txn_id') or db_txn_id
                message = res_obj.get('message', '')

                if error_code == "0" and status_code == "1":
                    if statuscode == "TXN" or status_str in ["success", "completed"]:
                        mapped_status = 'SUCCESS'
                    elif statuscode in ["TXF", "ERR"] or status_str in ["failed", "failure", "rejected"]:
                        mapped_status = 'FAILED'
                    else:
                        mapped_status = 'PROCESSING'
                else:
                    if statuscode in ["TXF", "ERR"] or status_str in ["failed", "failure"]:
                        mapped_status = 'FAILED'
                    else:
                        mapped_status = 'PROCESSING'

                # If status changed, update and process
                if mapped_status == 'SUCCESS' and txn['status'] != 'SUCCESS':
                    from techpayone_callback_routes import process_techpayone_payout_success
                    process_techpayone_payout_success(cursor, txn, utr, tpo_txnid, source="status_check")
                    conn.commit()

                elif mapped_status == 'FAILED' and txn['status'] != 'FAILED':
                    from techpayone_callback_routes import process_techpayone_payout_failed
                    process_techpayone_payout_failed(cursor, txn, tpo_txnid, message or "Payout failed", source="status_check")
                    conn.commit()

                elif mapped_status == 'SUCCESS' and utr and not txn.get('utr'):
                    cursor.execute("""
                        UPDATE payout_transactions
                        SET utr = %s, pg_txn_id = %s, updated_at = NOW()
                        WHERE txn_id = %s
                    """, (utr, tpo_txnid, db_txn_id))
                    conn.commit()

                return {
                    'success': True,
                    'status': mapped_status,
                    'utr': utr or txn.get('utr', ''),
                    'transaction_id': tpo_txnid,
                    'message': message or f"Status: {mapped_status}"
                }

        except Exception as e:
            print(f"[TechPayOne] check_payout_status error: {e}")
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
techpayone_service = TechPayOneService()
