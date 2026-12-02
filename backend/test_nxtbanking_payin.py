#!/usr/bin/env python3
"""
Nxtbanking Direct Payin (Dynamic QR) Test Script
Directly calls Nxtbanking Collection API and logs the exact Request and Response.
"""

import hmac
import hashlib
import time
import uuid
import json
import os
import sys
import requests
from dotenv import load_dotenv

# Load environment variables from .env
load_dotenv()

# ==============================================================================
# CONFIGURATION
# (Will read from .env if available, or replace with your test credentials)
# ==============================================================================
BASE_URL = os.getenv("NXTBANKING_BASE_URL", "https://nxtbanking.ai").rstrip("/")
CLIENT_ID = os.getenv("NXTBANKING_CLIENT_ID", "")
SECRET_KEY = os.getenv("NXTBANKING_SECRET_KEY", "")
CALLBACK_URL = "https://api.payflux.online/api/callback/nxtbanking"

# Fallback prompts if credentials are empty
if not CLIENT_ID:
    CLIENT_ID = input("Enter Nxtbanking Client ID (or press Enter if already in .env): ").strip()
if not SECRET_KEY:
    SECRET_KEY = input("Enter Nxtbanking Secret Key (or press Enter if already in .env): ").strip()

print("=" * 80)
print("  NXTBANKING DIRECT PAYIN (DYNAMIC QR) TEST")
print("=" * 80)
print(f"Base URL      : {BASE_URL}")
print(f"Client ID     : {CLIENT_ID}")
print(f"Secret Key    : {'*' * (len(SECRET_KEY) - 4) + SECRET_KEY[-4:] if len(SECRET_KEY) > 4 else '****'}")
print(f"Callback URL  : {CALLBACK_URL}")
print("=" * 80)


def generate_signature(method: str, path: str, timestamp: str, body_str: str, secret: str) -> str:
    """
    Generate HMAC-SHA256 signature.
    Canonical string formula: METHOD|PATH|TIMESTAMP|BODY
    """
    # Normalize body line endings to \n
    normalized_body = body_str.replace('\r\n', '\n').replace('\r', '\n')
    canonical = f"{method.upper()}|{path}|{timestamp}|{normalized_body}"
    
    print("\n--- [SIGNATURE DEBUG] ---")
    print(f"Canonical String:\n{canonical}")
    signature = hmac.new(secret.encode('utf-8'), canonical.encode('utf-8'), hashlib.sha256).hexdigest().lower()
    print(f"Generated Signature: {signature}")
    print("-------------------------\n")
    return signature


def test_create_dynamic_qr(amount: float = 500.0):
    """
    1. Create a Dynamic QR payin order
    Endpoint: POST /api/v1/collection/generate-dynamic-qr
    """
    path = "/api/v1/collection/generate-dynamic-qr"
    endpoint = f"{BASE_URL}{path}"
    
    # Generate unique test reference ID with NX_ prefix
    ref_id = f"NX_TEST_{int(time.time())}_{uuid.uuid4().hex[:6].upper()}"
    timestamp = str(int(time.time()))
    request_id = str(uuid.uuid4())
    
    payload = {
        "amount": round(amount, 2),
        "reference_id": ref_id,
        "description": "Test Payin Dynamic QR",
        "customer_name": "Payflux Tester",
        "customer_mobile": "9876543210",
        "customer_email": "test@payflux.online",
        "callback_url": CALLBACK_URL,
        "expiry_minutes": 15
    }
    
    # Compact JSON without whitespace for canonical body
    body_str = json.dumps(payload, separators=(',', ':'))
    signature = generate_signature("POST", path, timestamp, body_str, SECRET_KEY)
    
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-Client-ID": CLIENT_ID,
        "X-Signature": signature,
        "X-Timestamp": timestamp,
        "X-Request-ID": request_id
    }
    
    print("=" * 80)
    print(">>> OUTGOING REQUEST: GENERATE DYNAMIC QR")
    print("=" * 80)
    print(f"Endpoint : POST {endpoint}")
    print("Headers  :")
    print(json.dumps(headers, indent=2))
    print("\nRequest Body (JSON) :")
    print(json.dumps(payload, indent=2))
    print("=" * 80)
    
    try:
        start_time = time.time()
        response = requests.post(endpoint, headers=headers, data=body_str, timeout=30)
        elapsed = round(time.time() - start_time, 2)
        
        print("\n" + "=" * 80)
        print(f"<<< INCOMING RESPONSE (HTTP {response.status_code}) [{elapsed}s]")
        print("=" * 80)
        print("Response Headers:")
        for k, v in response.headers.items():
            if k.lower() in ['content-type', 'date', 'x-request-id', 'server']:
                print(f"  {k}: {v}")
                
        print("\nResponse Body:")
        try:
            res_json = response.json()
            print(json.dumps(res_json, indent=2))
        except Exception:
            print(response.text)
            return None, ref_id
            
        print("=" * 80)
        
        # Summary
        if response.status_code in [200, 201] and res_json.get('success', False):
            data = res_json.get('data', {})
            collection_id = data.get('collection_id') or data.get('id')
            qr_string = data.get('qr_string') or data.get('intent_url') or data.get('upi_intent')
            qr_code_svg = data.get('qr_code')
            
            print("\n[SUCCESS] Dynamic QR Created Successfully!")
            print(f" - Collection ID : {collection_id}")
            print(f" - Reference ID  : {ref_id}")
            print(f" - UPI Intent URL: {qr_string}")
            if qr_code_svg:
                print(f" - QR Code Data  : {qr_code_svg[:60]}... (Total length: {len(qr_code_svg)})")
            
            return collection_id, ref_id
        else:
            print("\n[ERROR] Request failed from Nxtbanking side.")
            return None, ref_id
            
    except requests.exceptions.RequestException as e:
        print(f"\n[NETWORK ERROR] Could not reach Nxtbanking: {e}")
        return None, ref_id


def test_check_payin_status(collection_id=None, reference_id=None):
    """
    2. Check Payin Status
    Endpoint: POST /api/v1/collection/status
    """
    path = "/api/v1/collection/status"
    endpoint = f"{BASE_URL}{path}"
    
    timestamp = str(int(time.time()))
    request_id = str(uuid.uuid4())
    
    payload = {}
    if collection_id:
        payload["collection_id"] = collection_id
    if reference_id:
        payload["reference_id"] = reference_id
        
    body_str = json.dumps(payload, separators=(',', ':'))
    signature = generate_signature("POST", path, timestamp, body_str, SECRET_KEY)
    
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-Client-ID": CLIENT_ID,
        "X-Signature": signature,
        "X-Timestamp": timestamp,
        "X-Request-ID": request_id
    }
    
    print("\n" + "=" * 80)
    print(">>> OUTGOING REQUEST: CHECK COLLECTION STATUS")
    print("=" * 80)
    print(f"Endpoint : POST {endpoint}")
    print("Headers  :")
    print(json.dumps(headers, indent=2))
    print("\nRequest Body (JSON) :")
    print(json.dumps(payload, indent=2))
    print("=" * 80)
    
    try:
        response = requests.post(endpoint, headers=headers, data=body_str, timeout=30)
        print("\n" + "=" * 80)
        print(f"<<< INCOMING STATUS RESPONSE (HTTP {response.status_code})")
        print("=" * 80)
        try:
            res_json = response.json()
            print(json.dumps(res_json, indent=2))
        except Exception:
            print(response.text)
    except Exception as e:
        print(f"[STATUS CHECK ERROR]: {e}")


if __name__ == "__main__":
    if not CLIENT_ID or not SECRET_KEY:
        print("\n[ABORTED] Client ID or Secret Key missing. Please provide them in .env or at the prompt.")
        sys.exit(1)
        
    # Execute QR generation
    collection_id, reference_id = test_create_dynamic_qr(amount=500.0)
    
    # Optionally test status check
    if reference_id:
        print("\nTesting status inquiry for this transaction...")
        test_check_payin_status(collection_id=collection_id, reference_id=reference_id)

