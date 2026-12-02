"""
Test script for payment verification API (Plain JSON, no encryption)
"""
import requests
import json
import os
import sys

# Merchant credentials (get from dashboard)
AUTH_KEY = os.getenv('AUTH_KEY', 'your_authorization_key')
MODULE_SECRET = os.getenv('MODULE_SECRET', 'your_module_secret')
MERCHANT_TOKEN = os.getenv('MERCHANT_TOKEN', 'your_jwt_token')

# API endpoint (adjust domain as needed)
API_URL = os.getenv('VERIFY_API_URL', 'http://localhost:5000/api/payin/verify-payment')

def verify_payment(merchant_order_id=None, transaction_id=None):
    """
    Verify payment status with plain JSON.
    Supports either merchant_order_id or transaction_id (or order_id / txn_id)
    """
    try:
        request_data = {}
        if merchant_order_id:
            request_data['merchant_order_id'] = merchant_order_id
        if transaction_id:
            request_data['transaction_id'] = transaction_id
        
        print('Sending Request to:', API_URL)
        print('Request Payload (Plain JSON):', json.dumps(request_data, indent=2))
        
        headers = {
            'Content-Type': 'application/json'
        }
        if MERCHANT_TOKEN and MERCHANT_TOKEN != 'your_jwt_token':
            headers['Authorization'] = f'Bearer {MERCHANT_TOKEN}'
        if AUTH_KEY and AUTH_KEY != 'your_authorization_key':
            headers['X-Authorization-Key'] = AUTH_KEY
        if MODULE_SECRET and MODULE_SECRET != 'your_module_secret':
            headers['X-Module-Secret'] = MODULE_SECRET
            
        response = requests.post(
            API_URL,
            json=request_data,
            headers=headers,
            timeout=15
        )
        
        print(f'\nHTTP Status Code: {response.status_code}')
        result = response.json()
        print('Response JSON:', json.dumps(result, indent=2))
        
        if result.get('success') and result.get('data'):
            txn = result['data']
            print('\n' + '=' * 40)
            print('✓ PAYMENT DETAILS')
            print('=' * 40)
            print(f"Transaction ID   : {txn.get('transaction_id') or txn.get('txn_id')}")
            print(f"Merchant Order ID: {txn.get('merchant_order_id') or txn.get('order_id')}")
            print(f"Status           : {txn.get('status')}")
            print(f"Amount           : ₹{txn.get('amount')}")
            print(f"Net Amount       : ₹{txn.get('net_amount')}")
            print(f"Charge Amount    : ₹{txn.get('charge_amount')}")
            print(f"UTR / Bank Ref   : {txn.get('utr') or txn.get('bank_ref_no')}")
            print(f"Payment Mode     : {txn.get('payment_mode')}")
            print(f"Gateway Partner  : {txn.get('pg_partner')}")
            print(f"Created At       : {txn.get('created_at')}")
            print(f"Completed At     : {txn.get('completed_at')}")
            print('=' * 40)
        else:
            print(f"\n✗ Verification failed or status error: {result.get('message')}")
            
    except Exception as e:
        print(f'✗ Error: {str(e)}')
        import traceback
        traceback.print_exc()

if __name__ == '__main__':
    if len(sys.argv) < 2:
        print('Usage: python test_verify_payment.py <merchant_order_id>')
        print('   or: python test_verify_payment.py --txn <transaction_id>')
        sys.exit(1)
    
    if sys.argv[1] == '--txn':
        verify_payment(transaction_id=sys.argv[2])
    else:
        verify_payment(merchant_order_id=sys.argv[1])
