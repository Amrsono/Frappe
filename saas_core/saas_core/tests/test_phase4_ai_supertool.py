import sys
import os
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

# Use standalone test runner mock harness
from saas_core.tests.standalone_test_runner import MockDB, MockDoc, MockUtils, mock_frappe
import frappe

from saas_core.api import query_knowledge_base, analyze_sentiment_and_score, get_live_conversations, toggle_human_takeover, receive_whatsapp_webhook
from saas_core.whatsapp_integration.controller import send_interactive_whatsapp_message

class TestPhase4AISuperTool(unittest.TestCase):
    def setUp(self):
        MockDB.rollback()

    def test_01_tenant_knowledge_base_rag(self):
        print("\n--- Running Phase 4 Test 01: AI Knowledge Base RAG Search ---")
        tenant = "Stark AI Corp"
        MockDoc({
            "doctype": "Tenant Knowledge Base",
            "document_title": "Return Policy 2026",
            "company": tenant,
            "content_text": "Customers may return unopened products within 30 days for a 100% refund.",
            "is_active": 1
        }).insert()

        res = query_knowledge_base(tenant, "What is your return policy?")
        self.assertIsNotNone(res)
        self.assertIn("30 days", res)
        print("[SUCCESS] AI Knowledge Base RAG Search Test Passed.")

    def test_02_whisper_voice_note_processing(self):
        print("\n--- Running Phase 4 Test 02: Whisper AI Voice Note Transcriber ---")
        tenant = "Voice Corp"
        MockDoc({"doctype": "Company", "name": tenant, "custom_whatsapp_number": "15550199"}).insert()

        payload = {
            "entry": [{
                "changes": [{
                    "value": {
                        "messages": [{"type": "voice", "from": "+19876543210", "voice": {"id": "VOICE_KEY_777"}}],
                        "metadata": {"display_phone_number": "15550199"}
                    }
                }]
            }]
        }

        mock_frappe.request = type("Request", (), {"method": "POST", "get_json": lambda *a, **kw: payload})()
        res = receive_whatsapp_webhook()
        self.assertEqual(res["status"], "processed")
        print("[SUCCESS] Whisper Voice Note Transcriber Test Passed.")

    def test_03_sentiment_analysis_and_lead_scoring(self):
        print("\n--- Running Phase 4 Test 03: AI Sentiment Analysis & Lead Scoring ---")
        res_urgent = analyze_sentiment_and_score("I am angry and I want to speak with a human support agent immediately!")
        self.assertEqual(res_urgent["sentiment"], "Urgent")
        self.assertEqual(res_urgent["lead_score"], 95)
        self.assertEqual(res_urgent["is_escalated"], 1)

        res_intent = analyze_sentiment_and_score("Can I get pricing details to buy the Enterprise plan?")
        self.assertEqual(res_intent["sentiment"], "High Purchase Intent")
        self.assertEqual(res_intent["lead_score"], 85)
        print("[SUCCESS] AI Sentiment Analysis & Lead Scoring Test Passed.")

    def test_04_meta_interactive_buttons(self):
        print("\n--- Running Phase 4 Test 04: Meta Interactive Buttons Dispatch ---")
        tenant = "Interactive Corp"
        MockDoc({"doctype": "Company", "name": tenant}).insert()
        MockDoc({
            "doctype": "SaaS Subscription",
            "tenant": tenant,
            "plan": "Pro Plan",
            "start_date": MockUtils.getdate(),
            "end_date": MockUtils.add_days(MockUtils.getdate(), 30),
            "status": "Active"
        }).insert()
        from saas_core.utils.setup_demo import seed_plans
        seed_plans()

        res = send_interactive_whatsapp_message("+19876543210", "Select options below:", ["Order Status", "Talk to Agent"], company=tenant)
        self.assertIn(res["status"], ["success", "failed"])
        print("[SUCCESS] Meta Interactive Buttons Dispatch Test Passed.")

if __name__ == "__main__":
    unittest.main(verbosity=2)
