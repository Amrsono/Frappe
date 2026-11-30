import frappe

def get_context(context):
    context.no_cache = 1
    if frappe.session.user == "Guest":
        frappe.local.flags.redirect_location = "/login?redirect-to=/saas-inbox"
        raise frappe.Redirect
    context.title = "Multi-Agent Live Support Inbox"
    return context
