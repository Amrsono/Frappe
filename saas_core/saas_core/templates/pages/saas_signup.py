import frappe

def get_context(context):
    context.no_cache = 1
    context.title = "Register Your Tenant Account"
    context.plans = frappe.get_all("SaaS Plan", filters={"is_active": 1}, fields=["name", "plan_name", "price", "billing_interval", "whatsapp_limit", "max_users"])
    return context
