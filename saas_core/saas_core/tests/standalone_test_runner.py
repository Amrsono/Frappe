import sys
import os
import types
from datetime import datetime, timedelta

# Create a mock frappe module for local standalone testing
class MockDoc:
    def __init__(self, d):
        self.__dict__.update(d)
        if "name" not in self.__dict__:
            if "plan_name" in self.__dict__:
                self.name = self.plan_name
            elif "company_name" in self.__dict__:
                self.name = self.company_name
            elif "email" in self.__dict__ and self.doctype == "User":
                self.name = self.email
            else:
                self.name = f"MOCK-{len(_mock_db.get(self.doctype, [])) + 1}"

    def insert(self, ignore_permissions=False):
        _mock_db.setdefault(self.doctype, {})[self.name] = self
        return self

    def save(self, ignore_permissions=False):
        _mock_db.setdefault(self.doctype, {})[self.name] = self
        return self

    def reload(self):
        doc = _mock_db.get(self.doctype, {}).get(self.name)
        if doc:
            self.__dict__.update(doc.__dict__)
        return self

_mock_db = {}
_mock_user_defaults = {"Company": "Test Company"}
_mock_error_logs = []
_mock_emails = []

class MockDB:
    @staticmethod
    def get_value(doctype, filters, fieldname=None, as_dict=False):
        records = list(_mock_db.get(doctype, {}).values())
        matching = []
        for r in records:
            match = True
            if isinstance(filters, dict):
                for k, v in filters.items():
                    if getattr(r, k, None) != v:
                        match = False
                        break
            elif isinstance(filters, str):
                if r.name != filters:
                    match = False
            if match:
                matching.append(r)
        
        if not matching:
            return None
        
        target = matching[0]
        if isinstance(fieldname, list):
            if as_dict:
                return {f: getattr(target, f, None) for f in fieldname}
            return [getattr(target, f, None) for f in fieldname]
        elif isinstance(fieldname, str):
            return getattr(target, fieldname, None)
        return target.name

    @staticmethod
    def get_single_value(doctype, fieldname):
        return "mock_setting_val"

    @staticmethod
    def set_value(doctype, name, fieldname, value):
        doc = _mock_db.get(doctype, {}).get(name)
        if doc:
            setattr(doc, fieldname, value)

    @staticmethod
    def count(doctype, filters=None):
        records = list(_mock_db.get(doctype, {}).values())
        count = 0
        for r in records:
            match = True
            if filters:
                for k, v in filters.items():
                    val = getattr(r, k, None)
                    if isinstance(v, list) and len(v) == 2 and v[0] == ">=":
                        filter_val = v[1]
                        if hasattr(val, "date") and not hasattr(filter_val, "date"):
                            filter_val = datetime.strptime(str(filter_val), "%Y-%m-%d").date()
                        elif hasattr(val, "date") and hasattr(filter_val, "date"):
                            val_date = val.date() if hasattr(val, "hour") else val
                            filt_date = filter_val.date() if hasattr(filter_val, "hour") else filter_val
                            if val_date < filt_date:
                                match = False
                                break
                        elif val < filter_val:
                            match = False
                            break
                    elif val != v:
                        match = False
                        break
            if match:
                count += 1
        return count

    @staticmethod
    def exists(doctype, name_or_filters):
        if isinstance(name_or_filters, str):
            return name_or_filters in _mock_db.get(doctype, {})
        elif isinstance(name_or_filters, dict):
            return bool(MockDB.get_value(doctype, name_or_filters))
        return False

    @staticmethod
    def rollback():
        pass

    @staticmethod
    def commit():
        pass

class MockUtils:
    @staticmethod
    def getdate(string_date=None):
        if not string_date:
            return datetime.now().date()
        if isinstance(string_date, str):
            return datetime.strptime(string_date, "%Y-%m-%d").date()
        return string_date

    @staticmethod
    def add_days(date_obj, days):
        return date_obj + timedelta(days=days)

    @staticmethod
    def now_datetime():
        return datetime.now()

mock_frappe = types.ModuleType("frappe")
mock_frappe.db = MockDB()
mock_frappe.utils = MockUtils()
mock_frappe.get_doc = lambda d, name=None: MockDoc(d) if isinstance(d, dict) else _mock_db.get(d, {}).get(name)
mock_frappe.new_doc = lambda dt: MockDoc({"doctype": dt})
mock_frappe.get_all = lambda dt, filters=None, fields=None: [
    {f: getattr(r, f, None) for f in (fields or ["name"])}
    for r in _mock_db.get(dt, {}).values()
    if all(
        (getattr(r, k, None) <= v[1] if isinstance(v, list) and v[0] == "<="
         else getattr(r, k, None) >= v[1] if isinstance(v, list) and v[0] == ">="
         else getattr(r, k, None) < v[1] if isinstance(v, list) and v[0] == "<"
         else getattr(r, k, None) in v[1] if isinstance(v, list) and v[0] == "in"
         else getattr(r, k, None) == v)
        for k, v in (filters or {}).items()
    )
]
mock_frappe.get_roles = lambda user: ["Standard User"]
mock_frappe.throw = lambda msg, exc=Exception: (_ for _ in ()).throw(exc(msg))
mock_frappe.defaults = types.SimpleNamespace(get_user_default=lambda k: _mock_user_defaults.get(k))
mock_frappe.log_error = lambda message, title: _mock_error_logs.append((title, message))
mock_frappe.sendmail = lambda recipients, subject, message: _mock_emails.append((recipients, subject, message))
mock_frappe.publish_realtime = lambda *a, **kw: None
mock_frappe.whitelist = lambda allow_guest=False: lambda fn: fn
mock_frappe._ = lambda txt: txt

sys.modules["frappe"] = mock_frappe
sys.modules["frappe.utils"] = MockUtils()
sys.modules["frappe.model.document"] = types.SimpleNamespace(Document=MockDoc)

# Add saas_core package path to sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

# Import and execute tasks & tests
import unittest
from saas_core.tasks import check_subscriptions_status, lock_tenant_users
from saas_core.whatsapp_integration.controller import can_send_whatsapp, log_message
from saas_core.api import get_client_dashboard_data
from saas_core.utils.setup_demo import seed_plans, run_expiration_test, verify_multi_tenancy

class StandaloneSaaSTestCase(unittest.TestCase):
    def setUp(self):
        _mock_db.clear()
        _mock_error_logs.clear()
        _mock_emails.clear()

    def test_01_seed_plans(self):
        print("\n--- Running Test 01: Seed Plans ---")
        plans = seed_plans()
        self.assertEqual(len(plans), 2)
        self.assertTrue(MockDB.exists("SaaS Plan", "Trial Plan"))
        self.assertTrue(MockDB.exists("SaaS Plan", "Pro Plan"))
        print("[SUCCESS] Seed Plans Test Passed.")

    def test_02_whatsapp_quota_enforcement(self):
        print("\n--- Running Test 02: WhatsApp Quota Limits ---")
        seed_plans()
        company = "Acme Corp"
        MockDoc({"doctype": "Company", "name": company, "email": "admin@acme.com"}).insert()
        MockDoc({
            "doctype": "SaaS Subscription",
            "tenant": company,
            "plan": "Trial Plan",
            "start_date": MockUtils.getdate(),
            "end_date": MockUtils.add_days(MockUtils.getdate(), 30),
            "status": "Active"
        }).insert()

        # Trial plan has 100 whatsapp limit
        self.assertTrue(can_send_whatsapp(company))
        
        # Log 100 outgoing messages
        for i in range(100):
            log_message(company, "Outgoing", "100", "200", f"Test message {i}", "Sent")

        # Quota should now be reached
        self.assertFalse(can_send_whatsapp(company))
        print("[SUCCESS] WhatsApp Quota Enforcement Test Passed.")

    def test_03_expiration_scheduler(self):
        print("\n--- Running Test 03: Subscription Expiration Engine ---")
        run_expiration_test()
        print("[SUCCESS] Expiration Engine Test Passed.")

    def test_04_multi_tenancy_isolation(self):
        print("\n--- Running Test 04: Multi-Tenancy Data Segregation ---")
        verify_multi_tenancy()
        print("[SUCCESS] Multi-Tenancy Data Segregation Test Passed.")

if __name__ == "__main__":
    unittest.main(verbosity=2)
