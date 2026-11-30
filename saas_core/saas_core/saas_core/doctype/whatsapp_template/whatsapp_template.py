import frappe
from frappe.model.document import Document

class WhatsAppTemplate(Document):
    def render(self, params_dict=None):
        """Render template body by replacing placeholders {{1}}, {{2}} with params."""
        text = self.body_text or ""
        if params_dict:
            for k, v in params_dict.items():
                text = text.replace(f"{{{{{k}}}}}", str(v))
        return text
