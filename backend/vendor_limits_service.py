"""
Vendor Limits Service
Manages daily amount limits and real-time usage tracking for Payin and Payout APIs/Vendors.
Enforces limits:
- Payin: blocks order creation when limit is completed and returns "API limit completed, Try again."
- Payout: blocks client direct payout when limit is completed and returns "API limit completed, Try again."
- Admin personal payout is bypassable and continues working normally.
"""

from database import get_db_connection
from datetime import datetime
import pytz

IST = pytz.timezone('Asia/Kolkata')

def ensure_vendor_limits_table(conn=None):
    """Ensure the vendor_limits table exists in database"""
    should_close = False
    if conn is None:
        conn = get_db_connection()
        should_close = True
    
    if not conn:
        print("[VendorLimits] Warning: Could not connect to database to ensure table")
        return False
        
    try:
        with conn.cursor() as cursor:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS vendor_limits (
                    id INT AUTO_INCREMENT PRIMARY KEY,
                    service_type ENUM('PAYIN', 'PAYOUT') NOT NULL,
                    pg_partner VARCHAR(50) NOT NULL,
                    daily_limit DECIMAL(15, 2) NOT NULL DEFAULT 0.00,
                    is_active TINYINT(1) NOT NULL DEFAULT 1,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                    UNIQUE KEY unique_service_partner (service_type, pg_partner)
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_general_ci;
            """)
            conn.commit()
            return True
    except Exception as e:
        print(f"[VendorLimits] Error creating vendor_limits table: {e}")
        return False
    finally:
        if should_close and conn:
            conn.close()

# Base partners configured in service routing
DEFAULT_PG_PARTNERS = [
    {
        'id': 'PayU',
        'name': 'PayU (SERVER DOWN)',
        'supports': ['PAYIN', 'PAYOUT'],
        'status': 'inactive'
    },
    {
        'id': 'XFNNN',
        'name': 'Xfnnn',
        'supports': ['PAYIN', 'PAYOUT'],
        'status': 'active'
    },
    {
        'id': 'PAYSUDO',
        'name': 'Paysudo',
        'supports': ['PAYIN', 'PAYOUT'],
        'status': 'active'
    },
    {
        'id': 'VISIONSPAYMENT',
        'name': 'Visionspayment',
        'supports': ['PAYIN', 'PAYOUT'],
        'status': 'active'
    },
    {
        'id': 'PAYTM',
        'name': 'Paytm',
        'supports': ['PAYIN'],
        'status': 'active'
    },
    {
        'id': 'NXTBANKING',
        'name': 'Nxtbanking',
        'supports': ['PAYIN', 'PAYOUT'],
        'status': 'active'
    },
    {
        'id': 'SEOSPAY',
        'name': 'Seospay',
        'supports': ['PAYOUT'],
        'status': 'active'
    },
    {
        'id': 'JIO',
        'name': 'JioPay',
        'supports': ['PAYIN'],
        'status': 'active'
    },
    {
        'id': 'UDYOGPAY',
        'name': 'UdyogPay',
        'supports': ['PAYIN'],
        'status': 'active'
    },
    {
        'id': 'TECHPAYONE',
        'name': 'TechPayOne',
        'supports': ['PAYOUT'],
        'status': 'active'
    },
    {
        'id': 'PREEPE',
        'name': 'Preepe',
        'supports': ['PAYOUT'],
        'status': 'active'
    }
]

def get_today_used_volume(cursor, service_type, pg_partner):
    """
    Get today's total successful volume and count for a gateway in IST timezone.
    Only successful transactions are counted.
    """
    service_type = service_type.upper()
    partner_str = str(pg_partner).strip()
    
    if service_type == 'PAYIN':
        cursor.execute("""
            SELECT 
                COALESCE(SUM(amount), 0) as total_volume,
                COUNT(*) as success_count
            FROM payin_transactions
            WHERE UPPER(pg_partner) = UPPER(%s)
            AND status = 'SUCCESS'
            AND DATE(created_at) = CURDATE()
        """, (partner_str,))
        row = cursor.fetchone()
        return float(row['total_volume'] if row else 0.0), int(row['success_count'] if row else 0)
        
    elif service_type == 'PAYOUT':
        cursor.execute("""
            SELECT 
                COALESCE(SUM(amount), 0) as total_volume,
                COUNT(*) as success_count
            FROM payout_transactions
            WHERE (UPPER(pg_partner) = UPPER(%s) OR UPPER(pg_partner) LIKE CONCAT(UPPER(%s), '%%'))
            AND status = 'SUCCESS'
            AND DATE(created_at) = CURDATE()
        """, (partner_str, partner_str))
        row = cursor.fetchone()
        return float(row['total_volume'] if row else 0.0), int(row['success_count'] if row else 0)
        
    return 0.0, 0

def check_vendor_limit(service_type, pg_partner, amount):
    """
    Check if a vendor API has reached its daily limit.
    
    Returns:
        (is_allowed: bool, message: str or None, today_used: float, daily_limit: float)
    """
    if not pg_partner or not service_type:
        return True, None, 0.0, 0.0
        
    service_type = service_type.upper()
    partner_clean = str(pg_partner).strip()
    
    conn = get_db_connection()
    if not conn:
        print(f"[VendorLimits] DB connection failed during limit check for {pg_partner}")
        return True, None, 0.0, 0.0
        
    try:
        with conn.cursor() as cursor:
            ensure_vendor_limits_table(conn)
            
            # Query active limit for this service_type and pg_partner
            cursor.execute("""
                SELECT daily_limit, is_active
                FROM vendor_limits
                WHERE service_type = %s AND UPPER(pg_partner) = UPPER(%s)
                LIMIT 1
            """, (service_type, partner_clean))
            
            limit_row = cursor.fetchone()
            
            if not limit_row:
                # No limit configured -> unlimited
                return True, None, 0.0, 0.0
                
            daily_limit = float(limit_row.get('daily_limit') or 0.0)
            is_active = bool(limit_row.get('is_active', 1))
            
            # If limit is 0 or disabled, no limit is enforced
            if daily_limit <= 0 or not is_active:
                return True, None, 0.0, daily_limit
                
            # Get today's successful usage
            today_used, _ = get_today_used_volume(cursor, service_type, partner_clean)
            req_amount = float(amount or 0.0)
            
            # If already reached or exceeding daily limit with this transaction
            if today_used >= daily_limit or (today_used + req_amount) > daily_limit:
                print(f"[VendorLimits] ❌ LIMIT EXCEEDED for {service_type} {partner_clean}: "
                      f"used=₹{today_used:.2f}, req=₹{req_amount:.2f}, limit=₹{daily_limit:.2f}")
                return False, "API limit completed, Try again.", today_used, daily_limit
                
            return True, None, today_used, daily_limit
            
    except Exception as e:
        print(f"[VendorLimits] Exception during check_vendor_limit: {e}")
        return True, None, 0.0, 0.0
    finally:
        conn.close()

def get_all_vendors_status():
    """
    Get full list of all vendors present in service routing routes and pg-partners,
    along with their configured limits, current today's usage, and status.
    """
    conn = get_db_connection()
    if not conn:
        return {'success': False, 'message': 'Database connection failed'}
        
    try:
        with conn.cursor() as cursor:
            ensure_vendor_limits_table(conn)
            
            # Collect all partners from DEFAULT_PG_PARTNERS
            partner_map = {}
            for p in DEFAULT_PG_PARTNERS:
                p_id = p['id'].upper()
                partner_map[p_id] = {
                    'id': p['id'],
                    'name': p['name'],
                    'supports': list(p.get('supports', ['PAYIN', 'PAYOUT']))
                }
                
            # Query distinct pg_partner from service_routing table
            cursor.execute("""
                SELECT DISTINCT pg_partner, service_type, is_active
                FROM service_routing
            """)
            routing_rows = cursor.fetchall()
            
            # Also query any vendor already defined in vendor_limits
            cursor.execute("""
                SELECT service_type, pg_partner, daily_limit, is_active
                FROM vendor_limits
            """)
            limits_rows = cursor.fetchall()
            limits_map = {(r['service_type'].upper(), r['pg_partner'].upper()): r for r in limits_rows}
            
            # Add any extra partners found in service_routing
            for r in routing_rows:
                partner_val = r.get('pg_partner')
                if not partner_val:
                    continue
                p_id = str(partner_val).strip().upper()
                svc = r.get('service_type', 'PAYIN').upper()
                if p_id not in partner_map:
                    partner_map[p_id] = {
                        'id': partner_val,
                        'name': partner_val.capitalize(),
                        'supports': [svc]
                    }
                else:
                    if svc not in partner_map[p_id]['supports']:
                        partner_map[p_id]['supports'].append(svc)
            
            # Also add any partner in vendor_limits
            for r in limits_rows:
                partner_val = r.get('pg_partner')
                if not partner_val:
                    continue
                p_id = str(partner_val).strip().upper()
                svc = r.get('service_type', 'PAYIN').upper()
                if p_id not in partner_map:
                    partner_map[p_id] = {
                        'id': partner_val,
                        'name': partner_val.capitalize(),
                        'supports': [svc]
                    }
                else:
                    if svc not in partner_map[p_id]['supports']:
                        partner_map[p_id]['supports'].append(svc)
            
            # Build payin and payout list
            payin_vendors = []
            payout_vendors = []
            
            for p_id, p_info in partner_map.items():
                orig_id = p_info['id']
                name = p_info['name']
                supports = p_info['supports']
                
                # Check PAYIN
                if 'PAYIN' in supports:
                    lim_info = limits_map.get(('PAYIN', p_id), {})
                    daily_limit = float(lim_info.get('daily_limit') or 0.0)
                    is_active = bool(lim_info.get('is_active', 1))
                    
                    today_used, success_count = get_today_used_volume(cursor, 'PAYIN', orig_id)
                    remaining = max(0.0, daily_limit - today_used) if daily_limit > 0 else None
                    pct = min(100.0, round((today_used / daily_limit) * 100, 1)) if daily_limit > 0 else 0.0
                    is_reached = bool(daily_limit > 0 and is_active and today_used >= daily_limit)
                    
                    payin_vendors.append({
                        'pg_partner': orig_id,
                        'name': name,
                        'service_type': 'PAYIN',
                        'daily_limit': daily_limit,
                        'is_active': is_active,
                        'today_used': today_used,
                        'success_count': success_count,
                        'remaining_limit': remaining,
                        'usage_percentage': pct,
                        'is_limit_reached': is_reached
                    })
                    
                # Check PAYOUT
                if 'PAYOUT' in supports:
                    lim_info = limits_map.get(('PAYOUT', p_id), {})
                    daily_limit = float(lim_info.get('daily_limit') or 0.0)
                    is_active = bool(lim_info.get('is_active', 1))
                    
                    today_used, success_count = get_today_used_volume(cursor, 'PAYOUT', orig_id)
                    remaining = max(0.0, daily_limit - today_used) if daily_limit > 0 else None
                    pct = min(100.0, round((today_used / daily_limit) * 100, 1)) if daily_limit > 0 else 0.0
                    is_reached = bool(daily_limit > 0 and is_active and today_used >= daily_limit)
                    
                    payout_vendors.append({
                        'pg_partner': orig_id,
                        'name': name,
                        'service_type': 'PAYOUT',
                        'daily_limit': daily_limit,
                        'is_active': is_active,
                        'today_used': today_used,
                        'success_count': success_count,
                        'remaining_limit': remaining,
                        'usage_percentage': pct,
                        'is_limit_reached': is_reached
                    })
            
            # Sort vendors by name
            payin_vendors.sort(key=lambda x: x['name'])
            payout_vendors.sort(key=lambda x: x['name'])
            
            return {
                'success': True,
                'payin_vendors': payin_vendors,
                'payout_vendors': payout_vendors,
                'summary': {
                    'total_payin_vendors': len(payin_vendors),
                    'total_payout_vendors': len(payout_vendors),
                    'payin_limits_active': sum(1 for v in payin_vendors if v['daily_limit'] > 0 and v['is_active']),
                    'payout_limits_active': sum(1 for v in payout_vendors if v['daily_limit'] > 0 and v['is_active']),
                    'payin_limits_reached': sum(1 for v in payin_vendors if v['is_limit_reached']),
                    'payout_limits_reached': sum(1 for v in payout_vendors if v['is_limit_reached']),
                    'today_total_payin_used': sum(v['today_used'] for v in payin_vendors),
                    'today_total_payout_used': sum(v['today_used'] for v in payout_vendors)
                }
            }
    except Exception as e:
        print(f"[VendorLimits] Error in get_all_vendors_status: {e}")
        return {'success': False, 'message': str(e)}
    finally:
        conn.close()

def save_vendor_limit(service_type, pg_partner, daily_limit, is_active=1):
    """Save or update vendor daily amount limit"""
    service_type = str(service_type).upper()
    if service_type not in ['PAYIN', 'PAYOUT']:
        return {'success': False, 'message': 'Invalid service_type. Must be PAYIN or PAYOUT'}
        
    partner_clean = str(pg_partner).strip()
    if not partner_clean:
        return {'success': False, 'message': 'pg_partner is required'}
        
    try:
        daily_limit = float(daily_limit)
        if daily_limit < 0:
            return {'success': False, 'message': 'Limit cannot be negative'}
    except ValueError:
        return {'success': False, 'message': 'Invalid limit format'}
        
    is_active_int = 1 if is_active else 0
    
    conn = get_db_connection()
    if not conn:
        return {'success': False, 'message': 'Database connection failed'}
        
    try:
        with conn.cursor() as cursor:
            ensure_vendor_limits_table(conn)
            
            cursor.execute("""
                INSERT INTO vendor_limits (service_type, pg_partner, daily_limit, is_active)
                VALUES (%s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    daily_limit = VALUES(daily_limit),
                    is_active = VALUES(is_active),
                    updated_at = CURRENT_TIMESTAMP
            """, (service_type, partner_clean, daily_limit, is_active_int))
            
            conn.commit()
            
            return {
                'success': True,
                'message': f"Limit for {service_type} {partner_clean} set to ₹{daily_limit:,.2f}"
            }
    except Exception as e:
        print(f"[VendorLimits] Error in save_vendor_limit: {e}")
        return {'success': False, 'message': str(e)}
    finally:
        conn.close()

def toggle_vendor_limit(service_type, pg_partner, is_active):
    """Toggle vendor limit enforcement active/inactive"""
    service_type = str(service_type).upper()
    if service_type not in ['PAYIN', 'PAYOUT']:
        return {'success': False, 'message': 'Invalid service_type'}
        
    partner_clean = str(pg_partner).strip()
    is_active_int = 1 if is_active else 0
    
    conn = get_db_connection()
    if not conn:
        return {'success': False, 'message': 'Database connection failed'}
        
    try:
        with conn.cursor() as cursor:
            ensure_vendor_limits_table(conn)
            
            cursor.execute("""
                UPDATE vendor_limits
                SET is_active = %s, updated_at = CURRENT_TIMESTAMP
                WHERE service_type = %s AND UPPER(pg_partner) = UPPER(%s)
            """, (is_active_int, service_type, partner_clean))
            
            if cursor.rowcount == 0:
                # Insert row with 0 limit if not existing
                cursor.execute("""
                    INSERT INTO vendor_limits (service_type, pg_partner, daily_limit, is_active)
                    VALUES (%s, %s, 0.00, %s)
                """, (service_type, partner_clean, is_active_int))
                
            conn.commit()
            status_text = 'activated' if is_active_int else 'deactivated'
            return {
                'success': True,
                'message': f"Limit for {service_type} {partner_clean} {status_text}"
            }
    except Exception as e:
        print(f"[VendorLimits] Error in toggle_vendor_limit: {e}")
        return {'success': False, 'message': str(e)}
    finally:
        conn.close()
