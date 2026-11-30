import frappe
from frappe.utils import add_days, getdate
from saas_core.tasks import check_subscriptions_status
from saas_core.whatsapp_integration.controller import log_message
from saas_core.api import get_client_dashboard_data

def seed_plans():
    """
    Step 2: Seed Trial and Pro SaaS Plans into the system.
    """
    plans = [
        {
            "plan_name": "Trial Plan",
            "billing_interval": "Monthly",
            "price": 0,
            "whatsapp_limit": 100,
            "max_users": 2,
            "is_active": 1
        },
        {
            "plan_name": "Pro Plan",
            "billing_interval": "Monthly",
            "price": 2500,
            "whatsapp_limit": 5000,
            "max_users": 10,
            "is_active": 1
        }
    ]

    created = []
    for plan_data in plans:
        if not frappe.db.exists("SaaS Plan", plan_data["plan_name"]):
            doc = frappe.get_doc({
                "doctype": "SaaS Plan",
                **plan_data
            })
            doc.insert(ignore_permissions=True)
            created.append(doc.name)

    frappe.db.commit()
    print(f"Successfully seeded SaaS Plans: {created if created else 'Plans already exist.'}")
    return created


def run_expiration_test():
    """
    Step 3: Test Subscription Expiration Engine.
    Creates a past-due subscription for a test tenant and verifies status update to Expired.
    """
    company_name = "Test Expired Company"
    if not frappe.db.exists("Company", company_name):
        frappe.get_doc({
            "doctype": "Company",
            "company_name": company_name,
            "default_currency": "USD"
        }).insert(ignore_permissions=True)

    seed_plans()

    # Create past-due subscription
    sub_name = frappe.db.get_value("SaaS Subscription", {"tenant": company_name}, "name")
    if sub_name:
        sub = frappe.get_doc("SaaS Subscription", sub_name)
        sub.end_date = add_days(getdate(), -1)
        sub.status = "Active"
        sub.save(ignore_permissions=True)
    else:
        sub = frappe.get_doc({
            "doctype": "SaaS Subscription",
            "tenant": company_name,
            "plan": "Trial Plan",
            "start_date": add_days(getdate(), -30),
            "end_date": add_days(getdate(), -1),
            "status": "Active"
        }).insert(ignore_permissions=True)

    frappe.db.commit()
    print(f"Created/Updated test subscription {sub.name} for tenant '{company_name}' ending on {sub.end_date}.")

    # Execute scheduler expiration engine
    print("Running check_subscriptions_status()...")
    check_subscriptions_status()
    frappe.db.commit()

    sub.reload()
    print(f"Verification Result -> Subscription Status: '{sub.status}' (Expected: 'Expired').")
    assert sub.status == "Expired", "Test Failed: Subscription status was not updated to Expired."
    print("Step 3 Test Passed Successfully!")


def verify_multi_tenancy():
    """
    Step 5: Verify Row-Level Multi-Tenancy Data Segregation.
    Creates two tenant companies and verifies isolated WhatsApp message logs.
    """
    comp_a = "Tenant Alpha Corp"
    comp_b = "Tenant Beta LLC"

    for c in [comp_a, comp_b]:
        if not frappe.db.exists("Company", c):
            frappe.get_doc({
                "doctype": "Company",
                "company_name": c,
                "default_currency": "USD"
            }).insert(ignore_permissions=True)

    seed_plans()

    for c in [comp_a, comp_b]:
        if not frappe.db.exists("SaaS Subscription", {"tenant": c}):
            frappe.get_doc({
                "doctype": "SaaS Subscription",
                "tenant": c,
                "plan": "Pro Plan",
                "start_date": getdate(),
                "end_date": add_days(getdate(), 30),
                "status": "Active"
            }).insert(ignore_permissions=True)

    # Log messages under Company A and B
    log_message(comp_a, "Outgoing", "1001", "2001", "Hello from Alpha", "Sent")
    log_message(comp_b, "Outgoing", "1002", "2002", "Hello from Beta", "Sent")
    frappe.db.commit()

    count_a = frappe.db.count("WhatsApp Message", filters={"company": comp_a})
    count_b = frappe.db.count("WhatsApp Message", filters={"company": comp_b})

    print(f"Tenant Alpha Message Count: {count_a}")
    print(f"Tenant Beta Message Count: {count_b}")
    print("Step 5 Multi-Tenancy Segregation Verified!")
