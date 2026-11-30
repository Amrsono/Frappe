import unittest
import frappe
from frappe.utils import add_days, getdate, now_datetime
from saas_core.tasks import check_subscriptions_status, lock_tenant_users
from saas_core.whatsapp_integration.controller import can_send_whatsapp, log_message

class TestSaaSSubscription(unittest.TestCase):
    def setUp(self):
        frappe.db.rollback()

    def test_saas_plan_creation(self):
        plan = frappe.get_doc({
            "doctype": "SaaS Plan",
            "plan_name": "Test Pro Plan",
            "billing_interval": "Monthly",
            "price": 49.99,
            "whatsapp_limit": 500,
            "max_users": 10,
            "is_active": 1
        })
        plan.insert(ignore_permissions=True)
        self.assertEqual(plan.plan_name, "Test Pro Plan")
        self.assertEqual(plan.whatsapp_limit, 500)

    def test_whatsapp_quota_limit(self):
        # Create test plan
        if not frappe.db.exists("SaaS Plan", "Quota Test Plan"):
            plan = frappe.get_doc({
                "doctype": "SaaS Plan",
                "plan_name": "Quota Test Plan",
                "billing_interval": "Monthly",
                "price": 10,
                "whatsapp_limit": 2,
                "max_users": 2,
                "is_active": 1
            }).insert(ignore_permissions=True)
        
        company_name = "_Test SaaS Company"
        if not frappe.db.exists("Company", company_name):
            frappe.get_doc({
                "doctype": "Company",
                "company_name": company_name,
                "default_currency": "USD"
            }).insert(ignore_permissions=True)

        # Create Subscription
        sub = frappe.get_doc({
            "doctype": "SaaS Subscription",
            "tenant": company_name,
            "plan": "Quota Test Plan",
            "start_date": getdate(),
            "end_date": add_days(getdate(), 30),
            "status": "Active"
        }).insert(ignore_permissions=True)

        # Check initial quota
        self.assertTrue(can_send_whatsapp(company_name))

        # Log 2 outgoing messages
        log_message(company_name, "Outgoing", "12345", "67890", "Msg 1", "Sent")
        log_message(company_name, "Outgoing", "12345", "67890", "Msg 2", "Sent")

        # Quota should now be exhausted
        self.assertFalse(can_send_whatsapp(company_name))

    def test_expiration_checker(self):
        company_name = "_Test Expired Tenant"
        if not frappe.db.exists("Company", company_name):
            frappe.get_doc({
                "doctype": "Company",
                "company_name": company_name,
                "default_currency": "USD"
            }).insert(ignore_permissions=True)

        if not frappe.db.exists("SaaS Plan", "Basic Expire Plan"):
            frappe.get_doc({
                "doctype": "SaaS Plan",
                "plan_name": "Basic Expire Plan",
                "billing_interval": "Monthly",
                "price": 5,
                "whatsapp_limit": 100,
                "max_users": 1,
                "is_active": 1
            }).insert(ignore_permissions=True)

        # Past due subscription
        sub = frappe.get_doc({
            "doctype": "SaaS Subscription",
            "tenant": company_name,
            "plan": "Basic Expire Plan",
            "start_date": add_days(getdate(), -35),
            "end_date": add_days(getdate(), -5),
            "status": "Active"
        }).insert(ignore_permissions=True)

        # Run scheduler check
        check_subscriptions_status()

        # Reload subscription and verify status is Expired
        sub.reload()
        self.assertEqual(sub.status, "Expired")
