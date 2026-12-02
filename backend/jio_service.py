"""
Jio Payment Solutions Limited (JPSL) Payin Service
UPI QR & Intent API Integration with HMAC-SHA256, S2S Webhook, and Status Verification
Prefix: JI_
"""

import os
import requests
import json
import logging
import hmac
import hashlib
import time
from datetime import datetime
from config import Config
from database import get_db_connection

logger = logging.getLogger(__name__)

class JioService:
    def __init__(self):
        self.pg_partner_name = 'JIO'
        self.txn_prefix = 'JI_'
        
        self.env = getattr(Config, 'JIOPAY_ENV', 'live').strip().lower()
        if getattr(Config, 'JIOPAY_BASE_URL', None) and Config.JIOPAY_BASE_URL.strip():
            self.base_url = Config.JIOPAY_BASE_URL.strip().rstrip('/')
        else:
            self.base_url = 'https://uat.jiopay.co.in' if self.env == 'test' else 'https://jiopay.co.in'
            
        if self.env == 'test':
            self.generate_qr_url = f"{self.base_url}/tsp/pg/api/generateQR"
            self.command_url = f"{self.base_url}/tsp/pg/api/command"
        else:
            self.generate_qr_url = f"{self.base_url}/pg/api/generateQR"
            self.command_url = f"{self.base_url}/pg/api/command"

        self.merchant_id = (getattr(Config, 'JIOPAY_MERCHANT_ID', None) or '').strip()
        self.aggregator_id = (getattr(Config, 'JIOPAY_AGGREGATOR_ID', None) or '').strip()
        self.secret_key = (getattr(Config, 'JIOPAY_SECRET_KEY', None) or '').strip()
        self.webhook_url = getattr(Config, 'JIOPAY_WEBHOOK_URL', 'https://webhook.rangplay.live/api/callback/jio/payin').strip()
        
        logger.info(f"[JioService] Initialized (Env: {self.env}, Base: {self.base_url}, QR Endpoint: {self.generate_qr_url}, Mid: {self.merchant_id})")

    def generate_secure_hash(self, payload_dict):
        """
        Generate HMAC-SHA256 signature for JioPay API calls according to specification:
        1. Exclude 'secureHash' key.
        2. Sort keys alphabetically.
        3. Concatenate values of all sorted keys without any delimiters.
        4. Compute HMAC-SHA256 with SECRET_KEY.
        5. Return lowercase hex string.
        """
        try:
            if not self.secret_key:
                logger.warning("[JioService] Warning: JIOPAY_SECRET_KEY is empty, secureHash might fail")
                return ""
                
            clean_dict = {
                k: v for k, v in payload_dict.items()
                if k != 'secureHash' and v is not None
            }
            
            sorted_keys = sorted(clean_dict.keys())
            message = "".join(str(clean_dict[k]) for k in sorted_keys)
            
            key_bytes = self.secret_key.encode('utf-8')
            msg_bytes = message.encode('utf-8')
            
            hmac_obj = hmac.new(key=key_bytes, msg=msg_bytes, digestmod=hashlib.sha256)
            secure_hash = hmac_obj.hexdigest().lower()
            return secure_hash
        except Exception as e:
            logger.error(f"[JioService] Error generating secure hash: {e}")
            return ""

    def verify_secure_hash(self, payload_dict, received_hash):
        """
        Verify incoming webhook/status secureHash.
        """
        if not self.secret_key:
            logger.warning("[JioService] Secret key not configured; skipping signature verification")
            return True
        if not received_hash:
            return False
        calculated = self.generate_secure_hash(payload_dict)
        return calculated.lower() == str(received_hash).strip().lower()

    def calculate_charges(self, amount, scheme_id=None):
        """Calculate commercial charges for merchant payin"""
        conn = get_db_connection()
        if not conn:
            return 0.00, amount, 'FIXED'
        try:
            with conn.cursor() as cursor:
                if scheme_id:
                    cursor.execute("""
                        SELECT payin_charge_type, payin_charge_value 
                        FROM commercial_charges 
                        WHERE scheme_id = %s AND (pg_partner = 'JIO' OR pg_partner IS NULL)
                        ORDER BY pg_partner DESC LIMIT 1
                    """, (scheme_id,))
                    row = cursor.fetchone()
                    if row:
                        ctype = row.get('payin_charge_type', 'PERCENTAGE')
                        cval = float(row.get('payin_charge_value', 0) or 0)
                        if ctype == 'PERCENTAGE':
                            charge = round((amount * cval) / 100.0, 2)
                        else:
                            charge = round(cval, 2)
                        net = round(amount - charge, 2)
                        return charge, net, ctype
            return 0.00, amount, 'FIXED'
        except Exception as e:
            logger.error(f"[JioService] calculate_charges error: {e}")
            return 0.00, amount, 'FIXED'
        finally:
            if conn:
                conn.close()

    def create_payin_order(self, merchant_id, order_data):
        """
        Create UPI QR payin collection via JioPay Seamless API
        Endpoint: POST {base_url}/api/v1/upi/generateQR
        """
        conn = get_db_connection()
        if not conn:
            return {'success': False, 'message': 'Database connection failed'}

        try:
            with conn.cursor() as cursor:
                # Fetch merchant info
                cursor.execute("""
                    SELECT merchant_id, scheme_id, full_name, email, mobile, is_active
                    FROM merchants WHERE merchant_id = %s
                """, (merchant_id,))
                merchant = cursor.fetchone()
                if not merchant:
                    return {'success': False, 'message': 'Merchant not found'}
                if not merchant.get('is_active', 1):
                    return {'success': False, 'message': 'Merchant account deactivated'}

                amount = float(order_data.get('amount', 0))
                if amount <= 0:
                    return {'success': False, 'message': 'Invalid transaction amount'}

                charge_amount, net_amount, charge_type = self.calculate_charges(
                    amount, merchant.get('scheme_id')
                )

                # Generate clean unique transaction ID (Jio has strict max 35-40 char limit)
                merchant_order_id = str(order_data.get('orderid') or order_data.get('order_id') or order_data.get('orderId') or '').strip()
                clean_oid = "".join(c for c in merchant_order_id if c.isalnum())[:8]
                timestamp_str = datetime.now().strftime('%y%m%d%H%M%S')
                random_suffix = os.urandom(2).hex()
                
                if clean_oid:
                    txn_id = f"{self.txn_prefix}{merchant_id}_{clean_oid}_{timestamp_str}{random_suffix}"[:35]
                else:
                    txn_id = f"{self.txn_prefix}{merchant_id}_{timestamp_str}{random_suffix}"[:35]

                fname = str(order_data.get('payee_fname', '')).strip()
                lname = str(order_data.get('payee_lname', '')).strip()
                full_name = f"{fname} {lname}".strip() or merchant.get('full_name') or 'Customer'
                email = str(order_data.get('payee_email', '')).strip() or merchant.get('email') or 'customer@example.com'
                phone = str(order_data.get('payee_mobile', '')).strip() or merchant.get('mobile') or '9876543210'
                product_info = str(order_data.get('productinfo', 'Payment')).strip()

                merchant_callback_url = order_data.get('callbackurl') or order_data.get('callback_url') or ''

                # Format amount: 2 decimal places string
                amt_str = f"{amount:.2f}"

                # Build Jio UPIQR payload
                jio_payload = {
                    "merchantID": self.merchant_id,
                    "merchantRefNo": txn_id,
                    "amount": amt_str,
                    "currency": "356",  # INR ISO 4217 code
                    "customerID": phone,
                    "mobileNo": phone,
                    "emailID": email,
                    "requestType": "UPIQR"
                }

                # Only attach aggregatorID if explicitly configured and different from merchantID
                if self.aggregator_id and self.aggregator_id != self.merchant_id:
                    jio_payload["aggregatorID"] = self.aggregator_id

                # Generate secureHash
                secure_hash = self.generate_secure_hash(jio_payload)
                jio_payload["secureHash"] = secure_hash

                logger.info(f"[JioService] Calling generateQR ({self.generate_qr_url}): {txn_id}, amount: {amt_str}")

                headers = {
                    'Content-Type': 'application/x-www-form-urlencoded',
                    'Accept': 'application/json'
                }
                
                resp = None
                try:
                    resp = requests.post(self.generate_qr_url, data=jio_payload, headers=headers, timeout=30)
                except Exception as req_err:
                    logger.warning(f"[JioService] GenerateQR call failed: {req_err}")
                    return {'success': False, 'message': f'Failed to connect to Jio gateway: {str(req_err)}'}

                logger.info(f"[JioService] Response status: {resp.status_code}, body: {resp.text[:300]}")

                upi_qr = ""
                pg_txn_id = ""

                if resp.status_code == 200:
                    try:
                        resp_data = resp.json()
                        resp_body = resp_data.get('respBody') or {}
                        resp_header = resp_data.get('respHeader') or {}
                        
                        upi_qr = resp_body.get('upiQR') or ''
                        pg_txn_id = resp_body.get('merchantRefNo') or resp_body.get('txnID') or ''
                        
                        if not upi_qr and resp_header.get('returnCode') != 200:
                            err_desc = resp_header.get('desc') or resp_header.get('upiRespDesc') or 'Gateway rejected request'
                            return {'success': False, 'message': f"Jio error: {err_desc}"}
                    except Exception as parse_err:
                        logger.error(f"[JioService] Error parsing Jio response: {parse_err}")
                        return {'success': False, 'message': f"Failed to parse Jio response: {resp.text[:200]}"}
                else:
                    return {'success': False, 'message': f"Jio gateway error ({resp.status_code}): {resp.text[:200]}"}

                if not upi_qr:
                    return {'success': False, 'message': 'JioPay did not return a valid UPI QR link'}

                # Insert initiated transaction into payin_transactions
                cursor.execute("""
                    INSERT INTO payin_transactions (
                        txn_id, merchant_id, order_id, amount, charge_amount,
                        charge_type, net_amount, payee_name, payee_email,
                        payee_mobile, product_info, status, pg_partner,
                        pg_txn_id, payment_url, callback_url, created_at, updated_at
                    ) VALUES (
                        %s, %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s, %s,
                        %s, %s, %s, NOW(), NOW()
                    )
                """, (
                    txn_id, merchant_id, merchant_order_id, amount, charge_amount,
                    charge_type, net_amount, full_name, email,
                    phone, product_info, 'INITIATED', self.pg_partner_name,
                    pg_txn_id, upi_qr, merchant_callback_url
                ))
                conn.commit()

                logger.info(f"[JioService] Transaction created successfully: {txn_id}")

                return {
                    'success': True,
                    'message': 'Order created successfully',
                    'txn_id': txn_id,
                    'order_id': merchant_order_id,
                    'pg_txn_id': pg_txn_id,
                    'amount': amount,
                    'charge_amount': charge_amount,
                    'net_amount': net_amount,
                    'qr_string': upi_qr,
                    'upi_link': upi_qr,
                    'intent_url': upi_qr,
                    'payment_link': upi_qr,
                    'pg_partner': self.pg_partner_name
                }
        except Exception as e:
            logger.error(f"[JioService] create_payin_order exception: {e}", exc_info=True)
            return {'success': False, 'message': f"Order creation failed: {str(e)}"}
        finally:
            if conn:
                conn.close()

    def check_payment_status(self, txn_id):
        """
        Check transaction status via Jio API (/command endpoint)
        """
        try:
            status_payload = {
                "merchantID": self.merchant_id,
                "merchantTxnNo": txn_id,
                "originalTxnNo": txn_id,
                "amount": "0",
                "transactionType": "STATUS"
            }
            if self.aggregator_id and self.aggregator_id != self.merchant_id:
                status_payload["aggregatorID"] = self.aggregator_id
            status_payload["secureHash"] = self.generate_secure_hash(status_payload)
            
            headers = {
                'Content-Type': 'application/x-www-form-urlencoded',
                'Accept': 'application/json'
            }
            
            resp = requests.post(self.command_url, data=status_payload, headers=headers, timeout=20)
            
            if resp.status_code == 200:
                data = resp.json()
                code = str(data.get('responseCode') or data.get('txnResponseCode') or '')
                txn_status = str(data.get('txnStatus') or '').upper()
                desc = str(data.get('respDescription') or data.get('txnRespDescription') or '')
                
                utr = data.get('paymentID') or data.get('txnAuthID') or ''
                pg_txn_id = data.get('txnID') or ''
                
                if code in ['0000', '000'] or txn_status == 'SUC' or 'successful' in desc.lower():
                    return {
                        'success': True,
                        'status': 'SUCCESS',
                        'utr': utr,
                        'pg_txn_id': pg_txn_id,
                        'message': desc or 'Payment Successful'
                    }
                elif code in ['0001', '9999'] or txn_status in ['FAL', 'FAIL', 'FAILED']:
                    return {
                        'success': True,
                        'status': 'FAILED',
                        'utr': utr,
                        'pg_txn_id': pg_txn_id,
                        'message': desc or 'Payment Failed'
                    }
                else:
                    return {
                        'success': True,
                        'status': 'INITIATED',
                        'utr': utr,
                        'pg_txn_id': pg_txn_id,
                        'message': desc or 'Payment Pending'
                    }
            return {'success': False, 'message': f"HTTP {resp.status_code}"}
        except Exception as e:
            logger.error(f"[JioService] check_payment_status error: {e}")
            return {'success': False, 'message': str(e)}

jio_service = JioService()
