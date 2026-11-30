import frappe
from frappe.model.document import Document

class SaaSPlan(Document):
    def validate(self):
        if self.price < 0:
            frappe.throw("Price cannot be negative.")
        if self.whatsapp_limit < 0:
            frappe.throw("WhatsApp Limit cannot be negative.")
        if self.max_users < 1:
            frappe.throw("Max Tenant Users must be at least 1.")
