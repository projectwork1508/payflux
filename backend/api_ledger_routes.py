"""
API Ledger Routes - Simple version with Paytm, Paysudo, Visionspayment, and Xfnnn prefix filtering
"""

from flask import Blueprint, request, jsonify
from flask_jwt_extended import jwt_required, get_jwt_identity
from database import get_db_connection

api_ledger_bp = Blueprint('api_ledger', __name__, url_prefix='/api/api-ledger')

@api_ledger_bp.route('/apis', methods=['GET'])
@jwt_required()
def get_apis():
    """Get list of APIs from service routing"""
    try:
        service_type = request.args.get('service_type', 'PAYIN')
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'message': 'Database connection failed'}), 500
        
        cursor = conn.cursor()
        
        # Get unique PG partners for the service type
        cursor.execute("""
            SELECT DISTINCT pg_partner
            FROM service_routing
            WHERE service_type = %s
            ORDER BY pg_partner
        """, (service_type,))
        
        apis = cursor.fetchall()
        cursor.close()
        conn.close()
        
        # Filter and rename APIs based on service type
        # Order: SERVER DOWN, Xfnnn, Paysudo, Visionspayment, Paytm
        server_down_api = {'id': 'PayU', 'name': 'SERVER DOWN'}
        xfnnn_api = {'id': 'XFNNN', 'name': 'Xfnnn'}
        paysudo_api = {'id': 'PAYSUDO', 'name': 'Paysudo'}
        visionspayment_api = {'id': 'VISIONSPAYMENT', 'name': 'Visionspayment'}
        paytm_api = {'id': 'PAYTM', 'name': 'Paytm'}
        nxtbanking_api = {'id': 'NXTBANKING', 'name': 'Nxtbanking'}
        seospay_api = {'id': 'SEOSPAY', 'name': 'Seospay'}
        jio_api = {'id': 'JIO', 'name': 'JioPay'}
        udyogpay_api = {'id': 'UDYOGPAY', 'name': 'UdyogPay'}
        techpayone_api = {'id': 'TECHPAYONE', 'name': 'TechPayOne'}
        preepe_api = {'id': 'PREEPE', 'name': 'Preepe'}
        
        other_apis = []
        for api in apis:
            pg_partner = api['pg_partner']
            
            # Skip singpay and gateways already placed at top
            if pg_partner.upper() in ['SINGPAY', 'SGP', 'XFNNN', 'XFN', 'PAYSUDO', 'PS', 'VISIONSPAYMENT', 'VP', 'PAYTM', 'PTM', 'PAYTM_MEGACART', 'NXTBANKING', 'NX', 'SETU', 'STU', 'SU', 'SEOSPAY', 'SEOS', 'SES', 'JIO', 'JI', 'JIOPAY', 'UDYOGPAY', 'UDYOG', 'UD', 'TECHPAYONE', 'TECHPAY', 'TPO', 'PREEPE', 'PRE', 'PP'] or pg_partner.lower() == 'payu':
                continue
            other_apis.append({'id': pg_partner, 'name': pg_partner})
        
        api_list = [server_down_api, xfnnn_api, paysudo_api, visionspayment_api, paytm_api, nxtbanking_api, seospay_api, jio_api, udyogpay_api, techpayone_api, preepe_api] + other_apis
        
        return jsonify({'success': True, 'apis': api_list}), 200
            
    except Exception as e:
        print(f"Error: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'message': str(e)}), 500


@api_ledger_bp.route('/stats', methods=['GET'])
@jwt_required()
def get_api_stats():
    """Get transaction statistics for a specific API"""
    try:
        api_name = request.args.get('api_name')
        service_type = request.args.get('service_type', 'PAYIN')
        period = request.args.get('period', 'today')
        
        if not api_name:
            return jsonify({'success': False, 'message': 'API name required'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'message': 'Database connection failed'}), 500
        
        cursor = conn.cursor()
        
        # Determine date condition
        if period == 'today':
            date_condition = "DATE(created_at) = CURDATE()"
        elif period == 'yesterday':
            date_condition = "DATE(created_at) = DATE_SUB(CURDATE(), INTERVAL 1 DAY)"
        elif period == 'last_7_days':
            date_condition = "DATE(created_at) >= DATE_SUB(CURDATE(), INTERVAL 7 DAY)"
        elif period == 'last_30_days':
            date_condition = "DATE(created_at) >= DATE_SUB(CURDATE(), INTERVAL 30 DAY)"
        else:
            date_condition = "DATE(created_at) = CURDATE()"
        
        # Get statistics
        if service_type == 'PAYIN':
            table = 'payin_transactions'
            net_formula = 'amount - COALESCE(charge_amount, 0)'  # Merchant receives less
        else:
            table = 'payout_transactions'
            net_formula = 'amount + COALESCE(charge_amount, 0)'  # Wallet deduction is more
        
        # Map renamed API names back to database names
        db_api_name = api_name
        
        if api_name.upper() in ['XFNNN', 'XFN']:
            where_condition = f"(pg_partner IN ('XFNNN', 'Xfnnn', 'XFN') OR txn_id LIKE 'XFN_%') AND {date_condition}"
            needs_parameter = False
        elif api_name.upper() in ['PAYSUDO', 'PS']:
            if service_type == 'PAYIN':
                where_condition = f"(pg_partner IN ('PAYSUDO', 'Paysudo', 'PS') OR txn_id LIKE 'PS_%') AND {date_condition}"
            else:
                where_condition = f"(pg_partner IN ('PAYSUDO', 'Paysudo', 'PS') OR txn_id LIKE 'PS_TXN_%') AND {date_condition}"
            needs_parameter = False
        elif api_name.upper() in ['VISIONSPAYMENT', 'VP']:
            if service_type == 'PAYIN':
                where_condition = f"(pg_partner IN ('VISIONSPAYMENT', 'Visionspayment', 'VP') OR txn_id LIKE 'VP_%') AND {date_condition}"
            else:
                where_condition = f"(pg_partner IN ('VISIONSPAYMENT', 'Visionspayment', 'VP') OR txn_id LIKE 'VP_TXN_%') AND {date_condition}"
            needs_parameter = False
        elif api_name.upper() in ['PAYTM', 'PTM', 'PAYTM_MEGACART']:
            if service_type == 'PAYIN':
                where_condition = f"(pg_partner IN ('PAYTM', 'Paytm', 'PTM', 'PAYTM_MEGACART', 'Paytm_Megacart') OR txn_id LIKE 'PTM_%' OR txn_id LIKE 'PM_MEG_%') AND {date_condition}"
            else:
                where_condition = f"(pg_partner IN ('PAYTM', 'Paytm', 'PTM', 'PAYTM_MEGACART', 'Paytm_Megacart') OR txn_id LIKE 'PTM_%') AND {date_condition}"
            needs_parameter = False
        elif api_name.upper() in ['NXTBANKING', 'NX']:
            if service_type == 'PAYIN':
                where_condition = f"(pg_partner IN ('NXTBANKING', 'Nxtbanking', 'NX') OR txn_id LIKE 'NX_%') AND {date_condition}"
            else:
                where_condition = f"(pg_partner IN ('NXTBANKING', 'Nxtbanking', 'NX') OR txn_id LIKE 'NX_TXN_%') AND {date_condition}"
            needs_parameter = False
        elif api_name.upper() in ['SEOSPAY', 'SEOS', 'SES']:
            where_condition = f"(pg_partner IN ('SEOSPAY', 'Seospay', 'SEOS', 'SES') OR txn_id LIKE 'SES_TXN_%') AND {date_condition}"
            needs_parameter = False
        elif api_name.upper() in ['JIO', 'JI', 'JIOPAY']:
            where_condition = f"(pg_partner IN ('JIO', 'Jiopay', 'JIOPAY', 'JI') OR txn_id LIKE 'JI_%') AND {date_condition}"
            needs_parameter = False
        elif api_name.upper() in ['UDYOGPAY', 'UDYOG', 'UD']:
            where_condition = f"(pg_partner IN ('UDYOGPAY', 'UdyogPay', 'UDYOG', 'UD') OR txn_id LIKE 'UD_%') AND {date_condition}"
            needs_parameter = False
        elif api_name.upper() in ['TECHPAYONE', 'TECHPAY', 'TPO']:
            where_condition = f"(pg_partner IN ('TECHPAYONE', 'Techpayone', 'TPO') OR txn_id LIKE 'TPO_TXN_%') AND {date_condition}"
            needs_parameter = False
        elif api_name.upper() in ['PREEPE', 'PRE', 'PP']:
            where_condition = f"(pg_partner IN ('PREEPE', 'Preepe', 'PP') OR txn_id LIKE 'PP_TXN_%') AND {date_condition}"
            needs_parameter = False
        else:
            where_condition = f"pg_partner = %s AND {date_condition}"
            needs_parameter = True
        
        query = f"""
            SELECT 
                COUNT(*) as total_transactions,
                COUNT(CASE WHEN status = 'SUCCESS' THEN 1 END) as success_count,
                COALESCE(SUM(CASE WHEN status = 'SUCCESS' THEN amount ELSE 0 END), 0) as total_amount,
                COALESCE(SUM(CASE WHEN status = 'SUCCESS' THEN ({net_formula}) ELSE 0 END), 0) as total_net_amount
            FROM {table}
            WHERE {where_condition}
        """
        
        if needs_parameter:
            cursor.execute(query, (db_api_name,))
        else:
            cursor.execute(query)
        
        stats = cursor.fetchone()
        cursor.close()
        conn.close()
        
        return jsonify({
            'success': True,
            'stats': {
                'total_transactions': stats['total_transactions'],
                'success_count': stats['success_count'],
                'total_amount': float(stats['total_amount']),
                'total_net_amount': float(stats['total_net_amount'])
            }
        }), 200
            
    except Exception as e:
        print(f"Error: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'message': str(e)}), 500


@api_ledger_bp.route('/merchant-wise', methods=['GET'])
@jwt_required()
def get_merchant_wise_stats():
    """Get merchant-wise statistics for a specific API"""
    try:
        api_name = request.args.get('api_name')
        service_type = request.args.get('service_type', 'PAYIN')
        period = request.args.get('period', 'today')
        
        if not api_name:
            return jsonify({'success': False, 'message': 'API name required'}), 400
        
        conn = get_db_connection()
        if not conn:
            return jsonify({'success': False, 'message': 'Database connection failed'}), 500
        
        cursor = conn.cursor()
        
        # Determine date condition
        if period == 'today':
            date_condition = "DATE(t.created_at) = CURDATE()"
        elif period == 'yesterday':
            date_condition = "DATE(t.created_at) = DATE_SUB(CURDATE(), INTERVAL 1 DAY)"
        elif period == 'last_7_days':
            date_condition = "DATE(t.created_at) >= DATE_SUB(CURDATE(), INTERVAL 7 DAY)"
        elif period == 'last_30_days':
            date_condition = "DATE(t.created_at) >= DATE_SUB(CURDATE(), INTERVAL 30 DAY)"
        else:
            date_condition = "DATE(t.created_at) = CURDATE()"
        
        # Get merchant-wise statistics
        if service_type == 'PAYIN':
            table = 'payin_transactions'
            net_formula = 't.amount - COALESCE(t.charge_amount, 0)'
        else:
            table = 'payout_transactions'
            net_formula = 't.amount + COALESCE(t.charge_amount, 0)'
        
        # Map renamed API names back to database names
        db_api_name = api_name
        
        if api_name.upper() in ['XFNNN', 'XFN']:
            where_condition = f"(t.pg_partner IN ('XFNNN', 'Xfnnn', 'XFN') OR t.txn_id LIKE 'XFN_%') AND {date_condition}"
            needs_parameter = False
        elif api_name.upper() in ['PAYSUDO', 'PS']:
            if service_type == 'PAYIN':
                where_condition = f"(t.pg_partner IN ('PAYSUDO', 'Paysudo', 'PS') OR t.txn_id LIKE 'PS_%') AND {date_condition}"
            else:
                where_condition = f"(t.pg_partner IN ('PAYSUDO', 'Paysudo', 'PS') OR t.txn_id LIKE 'PS_TXN_%') AND {date_condition}"
            needs_parameter = False
        elif api_name.upper() in ['VISIONSPAYMENT', 'VP']:
            if service_type == 'PAYIN':
                where_condition = f"(t.pg_partner IN ('VISIONSPAYMENT', 'Visionspayment', 'VP') OR t.txn_id LIKE 'VP_%') AND {date_condition}"
            else:
                where_condition = f"(t.pg_partner IN ('VISIONSPAYMENT', 'Visionspayment', 'VP') OR t.txn_id LIKE 'VP_TXN_%') AND {date_condition}"
            needs_parameter = False
        elif api_name.upper() in ['PAYTM', 'PTM', 'PAYTM_MEGACART']:
            if service_type == 'PAYIN':
                where_condition = f"(t.pg_partner IN ('PAYTM', 'Paytm', 'PTM', 'PAYTM_MEGACART', 'Paytm_Megacart') OR t.txn_id LIKE 'PTM_%' OR t.txn_id LIKE 'PM_MEG_%') AND {date_condition}"
            else:
                where_condition = f"(t.pg_partner IN ('PAYTM', 'Paytm', 'PTM', 'PAYTM_MEGACART', 'Paytm_Megacart') OR t.txn_id LIKE 'PTM_%') AND {date_condition}"
            needs_parameter = False
        elif api_name.upper() in ['NXTBANKING', 'NX']:
            if service_type == 'PAYIN':
                where_condition = f"(t.pg_partner IN ('NXTBANKING', 'Nxtbanking', 'NX') OR t.txn_id LIKE 'NX_%') AND {date_condition}"
            else:
                where_condition = f"(t.pg_partner IN ('NXTBANKING', 'Nxtbanking', 'NX') OR t.txn_id LIKE 'NX_TXN_%') AND {date_condition}"
            needs_parameter = False
        elif api_name.upper() in ['SEOSPAY', 'SEOS', 'SES']:
            where_condition = f"(t.pg_partner IN ('SEOSPAY', 'Seospay', 'SEOS', 'SES') OR t.txn_id LIKE 'SES_TXN_%') AND {date_condition}"
            needs_parameter = False
        elif api_name.upper() in ['JIO', 'JI', 'JIOPAY']:
            where_condition = f"(t.pg_partner IN ('JIO', 'Jiopay', 'JIOPAY', 'JI') OR t.txn_id LIKE 'JI_%') AND {date_condition}"
            needs_parameter = False
        elif api_name.upper() in ['UDYOGPAY', 'UDYOG', 'UD']:
            where_condition = f"(t.pg_partner IN ('UDYOGPAY', 'UdyogPay', 'UDYOG', 'UD') OR t.txn_id LIKE 'UD_%') AND {date_condition}"
            needs_parameter = False
        elif api_name.upper() in ['TECHPAYONE', 'TECHPAY', 'TPO']:
            where_condition = f"(t.pg_partner IN ('TECHPAYONE', 'Techpayone', 'TPO') OR t.txn_id LIKE 'TPO_TXN_%') AND {date_condition}"
            needs_parameter = False
        elif api_name.upper() in ['PREEPE', 'PRE', 'PP']:
            where_condition = f"(t.pg_partner IN ('PREEPE', 'Preepe', 'PP') OR t.txn_id LIKE 'PP_TXN_%') AND {date_condition}"
            needs_parameter = False
        else:
            where_condition = f"t.pg_partner = %s AND {date_condition}"
            needs_parameter = True
        
        query = f"""
            SELECT 
                t.merchant_id,
                m.full_name as merchant_name,
                COUNT(*) as total_transactions,
                COUNT(CASE WHEN t.status = 'SUCCESS' THEN 1 END) as success_count,
                COALESCE(SUM(CASE WHEN t.status = 'SUCCESS' THEN t.amount ELSE 0 END), 0) as total_amount,
                COALESCE(SUM(CASE WHEN t.status = 'SUCCESS' THEN ({net_formula}) ELSE 0 END), 0) as total_net_amount
            FROM {table} t
            LEFT JOIN merchants m ON t.merchant_id = m.merchant_id
            WHERE {where_condition}
            GROUP BY t.merchant_id, m.full_name
            ORDER BY total_net_amount DESC
        """
        
        if needs_parameter:
            cursor.execute(query, (db_api_name,))
        else:
            cursor.execute(query)
        
        merchant_stats = cursor.fetchall()
        cursor.close()
        conn.close()
        
        # Format response
        result = []
        for stat in merchant_stats:
            result.append({
                'merchant_id': stat['merchant_id'],
                'merchant_name': stat['merchant_name'] or stat['merchant_id'],
                'total_transactions': stat['total_transactions'],
                'success_count': stat['success_count'],
                'total_amount': float(stat['total_amount']),
                'total_net_amount': float(stat['total_net_amount'])
            })
        
        return jsonify({'success': True, 'merchant_stats': result}), 200
            
    except Exception as e:
        print(f"Error: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'message': str(e)}), 500
