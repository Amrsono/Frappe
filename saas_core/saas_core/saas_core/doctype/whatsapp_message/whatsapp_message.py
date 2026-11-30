import frappe
from frappe.model.document import Document

class WhatsAppMessage(Document):
    def before_insert(self):
        if not self.timestamp:
            self.timestamp = frappe.utils.now_datetime()
