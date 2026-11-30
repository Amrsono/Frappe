import frappe
from frappe.model.document import Document
from frappe.utils import getdate

class SaaSSubscription(Document):
    def validate(self):
        if self.start_date and self.end_date:
            if getdate(self.start_date) > getdate(self.end_date):
                frappe.throw("Start Date cannot be after End Date.")
                
        if self.plan:
            is_active = frappe.db.get_value("SaaS Plan", self.plan, "is_active")
            if not is_active:
                frappe.throw(f"Selected plan '{self.plan}' is not active.")
