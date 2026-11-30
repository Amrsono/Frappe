import sys
import os
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

# Use standalone test runner mock harness
from saas_core.tests.standalone_test_runner import MockDB, MockDoc, MockUtils, mock_frappe
import frappe

from saas_core.tasks import process_whatsapp_campaigns
from saas_core.api import get_analytics_summary, receive_whatsapp_webhook

class TestPhase3Enterprise(unittest.TestCase):
    def setUp(self):
        MockDB.rollback()

    def test_01_whatsapp_template_rendering(self):
        print("\n--- Running Phase 3 Test 01: WhatsApp HSM Template Rendering ---")
        tpl = MockDoc({
            "doctype": "WhatsApp Template",
            "template_name": "order_dispatch",
            "language_code": "en_US",
            "category": "UTILITY",
            "status": "APPROVED",
            "body_text": "Hello {{1}}, your order #{{2}} has been shipped via {{3}}!"
        }).insert()

        from saas_core.saas_core.doctype.whatsapp_template.whatsapp_template import WhatsAppTemplate
        rendered = WhatsAppTemplate.render(tpl, {"1": "Alice", "2": "9041", "3": "FedEx"})
        self.assertEqual(rendered, "Hello Alice, your order #9041 has been shipped via FedEx!")
        print("[SUCCESS] WhatsApp Template Rendering Test Passed.")

    def test_02_bulk_campaign_broadcast_engine(self):
        print("\n--- Running Phase 3 Test 02: Bulk Campaign Broadcast Engine ---")
        tenant = "Campaign Corp"
        MockDoc({
            "doctype": "Company",
            "name": tenant,
            "email": "info@campaigncorp.com"
        }).insert()

        MockDoc({
            "doctype": "SaaS Subscription",
            "tenant": tenant,
            "plan": "Pro Plan",
            "start_date": MockUtils.getdate(),
            "end_date": MockUtils.add_days(MockUtils.getdate(), 30),
            "status": "Active"
        }).insert()

        # Create Campaign with 2 Recipients
        r1 = MockDoc({"doctype": "Campaign Recipient", "recipient_number": "+1111111", "status": "Pending"})
        r2 = MockDoc({"doctype": "Campaign Recipient", "recipient_number": "+2222222", "status": "Pending"})

        cmp = MockDoc({
            "doctype": "WhatsApp Campaign",
            "campaign_name": "Summer Promo 2026",
            "company": tenant,
            "template": "order_dispatch",
            "scheduled_datetime": MockUtils.add_days(MockUtils.now_datetime(), -1),
            "status": "Scheduled",
            "recipients": [r1, r2]
        }).insert()

        # Execute Campaign Processor
        process_whatsapp_campaigns()

        cmp.reload()
        self.assertEqual(cmp.status, "Completed")
        print("[SUCCESS] Bulk Campaign Broadcast Engine Test Passed.")

    def test_03_auto_responder_keyword_engine(self):
        print("\n--- Running Phase 3 Test 03: Keyword & AI Auto-Responder Engine ---")
        from saas_core.utils.setup_demo import seed_plans
        seed_plans()

        tenant = "AutoBot Inc"
        MockDoc({
            "doctype": "Company",
            "name": tenant,
            "custom_whatsapp_number": "15550199"
        }).insert()

        MockDoc({
            "doctype": "SaaS Subscription",
            "tenant": tenant,
            "plan": "Pro Plan",
            "start_date": MockUtils.getdate(),
            "end_date": MockUtils.add_days(MockUtils.getdate(), 30),
            "status": "Active"
        }).insert()

        MockDoc({
            "doctype": "WhatsApp Auto Responder",
            "rule_name": "Price Check Rule",
            "company": tenant,
            "match_type": "Contains Keyword",
            "trigger_keyword": "price",
            "reply_text": "Our Pro Plan starts at $50/month!",
            "is_active": 1
        }).insert()

        # Simulate inbound message "What is your price?"
        payload = {
            "entry": [{
                "changes": [{
                    "value": {
                        "messages": [{"from": "+19876543210", "text": {"body": "What is your price?"}}],
                        "metadata": {"display_phone_number": "15550199"}
                    }
                }]
            }]
        }

        mock_frappe.request = type("Request", (), {"method": "POST", "get_json": lambda *a, **kw: payload})()
        res = receive_whatsapp_webhook()
        self.assertEqual(res["status"], "processed")
        print("[SUCCESS] Auto-Responder Keyword Engine Test Passed.")

    def test_04_analytics_summary_api(self):
        print("\n--- Running Phase 3 Test 04: Analytics Summary API ---")
        mock_frappe.session = type("Session", (), {"user": "test_user"})()
        _mock_user_defaults = {"Company": "AutoBot Inc"}

        data = get_analytics_summary()
        self.assertIn("total_outgoing", data)
        self.assertIn("status_breakdown", data)
        print("[SUCCESS] Analytics Summary API Test Passed.")

if __name__ == "__main__":
    unittest.main(verbosity=2)
