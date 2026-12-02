"""
Vendor Management API Routes
Provides endpoints for Admin to manage vendor amount limits for Payin and Payout.
"""

from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt_identity
from database import get_db_connection
from vendor_limits_service import (
    get_all_vendors_status,
    save_vendor_limit,
    toggle_vendor_limit,
    check_vendor_limit
)

vendor_bp = Blueprint('vendor', __name__, url_prefix='/api/vendor')

def verify_admin(current_admin_id):
    """Verify admin identity from JWT token"""
    conn = get_db_connection()
    if not conn:
        return False
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT admin_id FROM admin_users WHERE admin_id = %s", (current_admin_id,))
            return cursor.fetchone() is not None
    finally:
        conn.close()

@vendor_bp.route('/list', methods=['GET'])
@jwt_required()
def get_vendor_list():
    """
    Get all vendors present in service routing routes with their daily limits,
    real-time today usage, remaining limits, and status.
    """
    try:
        current_admin = get_jwt_identity()
        if not verify_admin(current_admin):
            return jsonify({'success': False, 'message': 'Unauthorized'}), 403

        data = get_all_vendors_status()
        if not data.get('success'):
            return jsonify({'success': False, 'message': data.get('message', 'Failed to fetch vendor list')}), 500

        return jsonify(data), 200
    except Exception as e:
        print(f"[VendorRoutes] Error in get_vendor_list: {e}")
        return jsonify({'success': False, 'message': 'Internal server error'}), 500

@vendor_bp.route('/limit', methods=['POST'])
@jwt_required()
def set_vendor_amount_limit():
    """
    Set or update daily amount limit for a vendor API (Payin / Payout).
    Request body:
    - service_type: 'PAYIN' or 'PAYOUT'
    - pg_partner: Gateway name (e.g., 'XFNNN', 'PAYSUDO', 'VISIONSPAYMENT')
    - daily_limit: Number (e.g., 50000)
    - is_active: Boolean (optional, default True)
    """
    try:
        current_admin = get_jwt_identity()
        if not verify_admin(current_admin):
            return jsonify({'success': False, 'message': 'Unauthorized'}), 403

        data = request.get_json() or {}
        service_type = data.get('service_type')
        pg_partner = data.get('pg_partner')
        daily_limit = data.get('daily_limit')
        is_active = data.get('is_active', True)

        if not service_type or not pg_partner or daily_limit is None:
            return jsonify({
                'success': False,
                'message': 'service_type, pg_partner, and daily_limit are required'
            }), 400

        result = save_vendor_limit(service_type, pg_partner, daily_limit, is_active)
        status_code = 200 if result.get('success') else 400
        return jsonify(result), status_code
    except Exception as e:
        print(f"[VendorRoutes] Error in set_vendor_amount_limit: {e}")
        return jsonify({'success': False, 'message': 'Internal server error'}), 500

@vendor_bp.route('/toggle', methods=['POST'])
@jwt_required()
def toggle_limit():
    """
    Toggle vendor limit enforcement active/inactive.
    Request body:
    - service_type: 'PAYIN' or 'PAYOUT'
    - pg_partner: Gateway name
    - is_active: Boolean
    """
    try:
        current_admin = get_jwt_identity()
        if not verify_admin(current_admin):
            return jsonify({'success': False, 'message': 'Unauthorized'}), 403

        data = request.get_json() or {}
        service_type = data.get('service_type')
        pg_partner = data.get('pg_partner')
        is_active = data.get('is_active', True)

        if not service_type or not pg_partner:
            return jsonify({'success': False, 'message': 'service_type and pg_partner are required'}), 400

        result = toggle_vendor_limit(service_type, pg_partner, is_active)
        status_code = 200 if result.get('success') else 400
        return jsonify(result), status_code
    except Exception as e:
        print(f"[VendorRoutes] Error in toggle_limit: {e}")
        return jsonify({'success': False, 'message': 'Internal server error'}), 500

@vendor_bp.route('/check', methods=['POST'])
@jwt_required()
def check_limit_endpoint():
    """
    Preview / check if a transaction amount would be allowed for a vendor API.
    Request body:
    - service_type: 'PAYIN' or 'PAYOUT'
    - pg_partner: Gateway name
    - amount: Number
    """
    try:
        data = request.get_json() or {}
        service_type = data.get('service_type')
        pg_partner = data.get('pg_partner')
        amount = float(data.get('amount', 0))

        is_allowed, msg, used, limit = check_vendor_limit(service_type, pg_partner, amount)
        return jsonify({
            'success': True,
            'is_allowed': is_allowed,
            'message': msg if not is_allowed else 'Transaction within limit',
            'today_used': used,
            'daily_limit': limit,
            'requested_amount': amount
        }), 200
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500
