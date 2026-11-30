import frappe
import requests

def can_send_whatsapp(company_name):
    """Validate if tenant has remaining credit on active plan"""
    active_sub = frappe.db.get_value(
        "SaaS Subscription", 
        {"tenant": company_name, "status": "Active"}, 
        ["plan", "name"], 
        as_dict=True
    )
    if not active_sub:
        return False
        
    sub_plan = active_sub.get("plan") if isinstance(active_sub, dict) else active_sub.plan
    sub_name = active_sub.get("name") if isinstance(active_sub, dict) else active_sub.name
    
    limit = frappe.db.get_value("SaaS Plan", sub_plan, "whatsapp_limit")
    if limit is None:
        limit = 0
    
    # Count messages sent within current billing cycle
    start_date = frappe.db.get_value("SaaS Subscription", sub_name, "start_date")
    sent_count = frappe.db.count(
        "WhatsApp Message",
        filters={
            "company": company_name,
            "direction": "Outgoing",
            "timestamp": [">=", start_date]
        }
    )
    return sent_count < limit

@frappe.whitelist()
def send_whatsapp_message(receiver_number, message_text, company=None):
    if not company:
        company = frappe.defaults.get_user_default("Company")
        
    if not company:
        frappe.throw("Tenant company is required to dispatch WhatsApp messages.")

    if not can_send_whatsapp(company):
        frappe.throw("Your plan's WhatsApp message limit has been reached for this billing period.")
        
    # Check if Company has custom credentials populated, else fallback to global WhatsApp Setting
    comp_doc = frappe.get_doc("Company", company) if frappe.db.exists("Company", company) else None
    api_url = getattr(comp_doc, "custom_whatsapp_api_url", None) if comp_doc else None
    token = getattr(comp_doc, "custom_whatsapp_token", None) if comp_doc else None
    from_number_id = getattr(comp_doc, "custom_whatsapp_from_id", None) if comp_doc else None

    if not api_url:
        api_url = frappe.db.get_single_value("WhatsApp Setting", "api_url")
    if not token:
        token = frappe.db.get_single_value("WhatsApp Setting", "auth_token")
    if not from_number_id:
        from_number_id = frappe.db.get_single_value("WhatsApp Setting", "from_number_id")
    
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json"
    }
    
    payload = {
        "messaging_product": "whatsapp",
        "to": receiver_number,
        "type": "text",
        "text": {"body": message_text}
    }
    
    try:
        response = requests.post(f"{api_url}/{from_number_id}/messages", json=payload, headers=headers, timeout=10)
        response.raise_for_status()
        
        # Log successful dispatch
        log_message(company, "Outgoing", from_number_id, receiver_number, message_text, "Sent")
        res_json = response.json()
        message_id = res_json.get("messages", [{}])[0].get("id") if res_json.get("messages") else None
        return {"status": "success", "message_id": message_id}
    except Exception as e:
        log_message(company, "Outgoing", from_number_id, receiver_number, message_text, "Failed")
        frappe.log_error(message=str(e), title="WhatsApp Dispatch Failed")
        return {"status": "failed", "error": str(e)}

def log_message(company, direction, sender, receiver, text, status, sentiment="Neutral", lead_score=50, is_escalated=0, voice_transcript=None):
    """Log incoming or outgoing WhatsApp messages into WhatsApp Message DocType"""
    log = frappe.new_doc("WhatsApp Message")
    log.company = company
    log.direction = direction
    log.sender_number = sender
    log.receiver_number = receiver
    log.message_text = text
    log.status = status
    log.timestamp = frappe.utils.now_datetime()
    log.sentiment = sentiment
    log.lead_score = lead_score
    log.is_escalated = is_escalated
    log.voice_transcript = voice_transcript
    log.insert(ignore_permissions=True)


@frappe.whitelist()
def send_interactive_whatsapp_message(receiver_number, body_text, buttons_list=None, company=None):
    """Dispatches Meta Cloud API Interactive Quick Reply buttons message."""
    if not company:
        company = frappe.defaults.get_user_default("Company")

    if not can_send_whatsapp(company):
        frappe.throw("Your plan's WhatsApp message limit has been reached for this billing period.")

    comp_doc = frappe.get_doc("Company", company) if frappe.db.exists("Company", company) else None
    api_url = getattr(comp_doc, "custom_whatsapp_api_url", None) or frappe.db.get_single_value("WhatsApp Setting", "api_url")
    token = getattr(comp_doc, "custom_whatsapp_token", None) or frappe.db.get_single_value("WhatsApp Setting", "auth_token")
    from_number_id = getattr(comp_doc, "custom_whatsapp_from_id", None) or frappe.db.get_single_value("WhatsApp Setting", "from_number_id")

    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    formatted_buttons = []

    if buttons_list:
        for idx, btn_text in enumerate(buttons_list[:3]):
            formatted_buttons.append({
                "type": "reply",
                "reply": {"id": f"btn_{idx}", "title": str(btn_text)[:20]}
            })

    payload = {
        "messaging_product": "whatsapp",
        "to": receiver_number,
        "type": "interactive",
        "interactive": {
            "type": "button",
            "body": {"text": body_text},
            "action": {"buttons": formatted_buttons}
        }
    }

    try:
        response = requests.post(f"{api_url}/{from_number_id}/messages", json=payload, headers=headers, timeout=10)
        response.raise_for_status()
        log_message(company, "Outgoing", from_number_id, receiver_number, f"{body_text} [BUTTONS: {', '.join(buttons_list or [])}]", "Sent")
        res_json = response.json()
        message_id = res_json.get("messages", [{}])[0].get("id") if res_json.get("messages") else None
        return {"status": "success", "message_id": message_id}
    except Exception as e:
        log_message(company, "Outgoing", from_number_id, receiver_number, body_text, "Failed")
        frappe.log_error(message=str(e), title="Interactive WhatsApp Dispatch Failed")
        return {"status": "failed", "error": str(e)}

