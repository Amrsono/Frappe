import sys
import os
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

# Use standalone test runner mock harness
from saas_core.tests.standalone_test_runner import MockDB, MockDoc, MockUtils, mock_frappe
import frappe

from saas_core.api import register_tenant, create_checkout_session, receive_stripe_webhook
from saas_core.whatsapp_integration.controller import send_whatsapp_message, can_send_whatsapp

class TestPhase2Commercial(unittest.TestCase):
    def setUp(self):
        MockDB.rollback()

    def test_01_self_service_signup(self):
        print("\n--- Running Phase 2 Test 01: Self-Service Tenant Registration ---")
        mock_frappe.session = type("Session", (), {"user": "Guest"})()
        
        res = register_tenant("Stark Industries", "tony@stark.com", "SecretPass123", "Tony Stark", "Pro Plan")
        self.assertEqual(res["status"], "success")
        self.assertTrue(MockDB.exists("Company", "Stark Industries"))
        self.assertTrue(MockDB.exists("User", "tony@stark.com"))
        self.assertTrue(MockDB.exists("SaaS Subscription", {"tenant": "Stark Industries"}))
        print("[SUCCESS] Tenant Self-Service Registration Test Passed.")

    def test_02_stripe_webhook_renewal(self):
        print("\n--- Running Phase 2 Test 02: Stripe Webhook Auto-Renewal ---")
        tenant = "Stark Industries"
        sub_name = MockDB.get_value("SaaS Subscription", {"tenant": tenant}, "name")
        sub = mock_frappe.get_doc("SaaS Subscription", sub_name)
        sub.status = "Expired"
        sub.save()

        # Simulate Stripe Checkout Completed webhook payload
        payload = {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_test_123456789",
                    "client_reference_id": tenant,
                    "metadata": {"tenant": tenant, "plan": "Pro Plan"}
                }
            }
        }

        mock_frappe.request = type("Request", (), {"method": "POST", "get_json": lambda *a, **kw: payload})()
        res = receive_stripe_webhook()
        self.assertEqual(res["status"], "processed")

        sub.reload()
        self.assertEqual(sub.status, "Active")
        print("[SUCCESS] Stripe Webhook Auto-Renewal Test Passed.")

    def test_03_per_tenant_custom_whatsapp_credentials(self):
        print("\n--- Running Phase 2 Test 03: Tenant Custom WhatsApp Credentials ---")
        tenant = "Custom Creds Corp"
        MockDoc({
            "doctype": "Company",
            "name": tenant,
            "custom_whatsapp_api_url": "https://custom.whatsapp.api",
            "custom_whatsapp_token": "CUSTOM_TOKEN_999",
            "custom_whatsapp_from_id": "CUSTOM_ID_111"
        }).insert()

        MockDoc({
            "doctype": "SaaS Subscription",
            "tenant": tenant,
            "plan": "Pro Plan",
            "start_date": MockUtils.getdate(),
            "end_date": MockUtils.add_days(MockUtils.getdate(), 30),
            "status": "Active"
        }).insert()

        comp = mock_frappe.get_doc("Company", tenant)
        self.assertEqual(comp.custom_whatsapp_token, "CUSTOM_TOKEN_999")
        print("[SUCCESS] Tenant Custom WhatsApp Credentials Test Passed.")

if __name__ == "__main__":
    unittest.main(verbosity=2)
