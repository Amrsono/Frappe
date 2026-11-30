import frappe
from frappe.utils import getdate, add_days

def check_subscriptions_status():
    """
    Runs daily via Scheduler to enforce plan expiration and alert clients.
    """
    today = getdate()
    
    # 1. Deactivate Expired Subscriptions
    expired_subs = frappe.get_all(
        "SaaS Subscription",
        filters={
            "end_date": ["<", today],
            "status": ["in", ["Active", "Trial"]]
        },
        fields=["name", "tenant", "plan"]
    )
    
    for sub in expired_subs:
        sub_name = sub.get("name") if isinstance(sub, dict) else sub.name
        sub_tenant = sub.get("tenant") if isinstance(sub, dict) else sub.tenant
        
        frappe.db.set_value("SaaS Subscription", sub_name, "status", "Expired")
        # Lock user accounts of this tenant/company
        lock_tenant_users(sub_tenant)
        # Notify tenant admin
        send_billing_notification(sub_tenant, "Your subscription has expired. Please renew to restore access.")
        
    # 2. Alert Approaching Expirations (3 Days Notice)
    warning_date = add_days(today, 3)
    approaching_subs = frappe.get_all(
        "SaaS Subscription",
        filters={
            "end_date": warning_date,
            "status": "Active"
        },
        fields=["tenant", "end_date"]
    )
    
    for sub in approaching_subs:
        sub_tenant = sub.get("tenant") if isinstance(sub, dict) else sub.tenant
        sub_end_date = sub.get("end_date") if isinstance(sub, dict) else sub.end_date
        send_billing_notification(sub_tenant, f"Your subscription expires on {sub_end_date}. Auto-renewal is processing.")

def lock_tenant_users(company_name):
    """Disable active login access for all standard users belonging to a locked tenant"""
    users = frappe.get_all("User Permission", filters={"allow": "Company", "for_value": company_name}, fields=["user"])
    for u in users:
        user_id = u.get("user") if isinstance(u, dict) else u.user
        # Check if they are not System Manager
        roles = frappe.get_roles(user_id)
        if "System Manager" not in roles:
            frappe.db.set_value("User", user_id, "enabled", 0)

def send_billing_notification(company_name, message):
    """Enqueue notification email to the primary contact of the tenant"""
    contact_email = frappe.db.get_value("Company", company_name, "email")
    if contact_email:
        frappe.sendmail(
            recipients=[contact_email],
            subject="SaaS Subscription Alert",
            message=message
        )


def process_whatsapp_campaigns():
    """
    Runs periodically via Scheduler to process scheduled WhatsApp broadcast campaigns.
    """
    now = frappe.utils.now_datetime()
    campaigns = frappe.get_all(
        "WhatsApp Campaign",
        filters={"status": "Scheduled", "scheduled_datetime": ["<=", now]},
        fields=["name", "company", "template"]
    )

    for cmp in campaigns:
        cmp_name = cmp.get("name") if isinstance(cmp, dict) else cmp.name
        company = cmp.get("company") if isinstance(cmp, dict) else cmp.company
        template_name = cmp.get("template") if isinstance(cmp, dict) else cmp.template

        doc = frappe.get_doc("WhatsApp Campaign", cmp_name)
        doc.status = "In Progress"
        doc.save(ignore_permissions=True)

        template_body = frappe.db.get_value("WhatsApp Template", template_name, "body_text") or "Hello!"
        from saas_core.whatsapp_integration.controller import send_whatsapp_message, can_send_whatsapp

        for recipient in doc.recipients:
            if recipient.status == "Pending":
                if can_send_whatsapp(company):
                    res = send_whatsapp_message(recipient.recipient_number, template_body, company=company)
                    if res and res.get("status") == "success":
                        recipient.status = "Sent"
                        recipient.message_id = res.get("message_id")
                    else:
                        recipient.status = "Failed"
                else:
                    recipient.status = "Failed"

        doc.status = "Completed"
        doc.save(ignore_permissions=True)
        frappe.db.commit()
