import frappe
from frappe.model.document import Document

class WhatsAppCampaign(Document):
    def validate(self):
        if self.recipients:
            self.total_recipients = len(self.recipients)
            self.sent_count = sum(1 for r in self.recipients if r.status == "Sent")
            self.failed_count = sum(1 for r in self.recipients if r.status == "Failed")
