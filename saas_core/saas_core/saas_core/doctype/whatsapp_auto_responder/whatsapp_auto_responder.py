import frappe
from frappe.model.document import Document

class WhatsAppAutoResponder(Document):
    def matches(self, message_text):
        if not self.is_active or not message_text:
            return False

        msg = message_text.strip().lower()
        trigger = (self.trigger_keyword or "").strip().lower()

        if self.match_type == "Exact Keyword":
            return msg == trigger
        elif self.match_type == "Contains Keyword":
            return trigger and trigger in msg
        elif self.match_type == "AI Fallback":
            return True
        return False
