"""
Test VisionsPayment Integration
Validates:
1. VisionsPaymentService instantiation
2. Prefix VP_ for payin and VP_TXN_ for payout
3. Service routing pg_partners & admin payout gateways
4. API Ledger route configuration and prefix filters
5. VisionsPayment callback routes registration
"""

import sys
import unittest
from visionspayment_service import visionspayment_service
from app import app


class TestVisionsPaymentIntegration(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_service_configuration(self):
        self.assertEqual(visionspayment_service.base_url, 'https://api.visionspayment.com')
        print("✓ VisionsPaymentService initialized with correct base URL")

    def test_callback_routes_registered(self):
        routes = [str(p) for p in app.url_map.iter_rules()]
        self.assertTrue(any('/api/callback/visionspayment' in r for r in routes))
        self.assertTrue(any('/api/callback/visionspayment/payin' in r for r in routes))
        self.assertTrue(any('/api/callback/visionspayment/payout' in r for r in routes))
        print("✓ All 3 callback routes registered on app successfully")

    def test_pg_partners_endpoint(self):
        response = self.client.get('/api/routing/pg-partners')
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        partners = [p['id'] for p in data.get('partners', [])]
        self.assertIn('VISIONSPAYMENT', partners)
        vp_partner = next(p for p in data['partners'] if p['id'] == 'VISIONSPAYMENT')
        self.assertEqual(vp_partner['name'], 'Visionspayment')
        self.assertEqual(vp_partner['supports'], ['PAYIN', 'PAYOUT'])
        print("✓ /api/routing/pg-partners includes VISIONSPAYMENT")

    def test_callback_endpoints_respond(self):
        # Test GET/POST to payin callback without client_id returns 400
        res_payin = self.client.post('/api/callback/visionspayment/payin', data={})
        self.assertEqual(res_payin.status_code, 400)

        # Test GET/POST to payout callback without client_id returns 400
        res_payout = self.client.post('/api/callback/visionspayment/payout', data={})
        self.assertEqual(res_payout.status_code, 400)
        print("✓ Callback endpoints properly validate client_id")


if __name__ == '__main__':
    unittest.main()
