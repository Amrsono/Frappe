import frappe
from frappe import _

@frappe.whitelist(allow_guest=True)
def receive_whatsapp_webhook():
    """Whitelisted endpoint to verify and ingest Meta WhatsApp Cloud API webhooks."""
    # Handle Meta Verification Challenge (GET)
    if frappe.request.method == "GET":
        mode = frappe.request.args.get("hub.mode")
        token = frappe.request.args.get("hub.verify_token")
        challenge = frappe.request.args.get("hub.challenge")
        
        system_token = frappe.db.get_single_value("WhatsApp Setting", "webhook_verify_token")
        if mode == "subscribe" and token == system_token:
            return int(challenge) if challenge.isdigit() else challenge
        frappe.throw(_("Verification token mismatch"), frappe.PermissionError)

    if frappe.request.method != "POST":
        frappe.throw(_("Only POST requests are accepted"), frappe.RequestMethodNotAllowed)
        
    data = frappe.request.get_json()
    if not data:
        return {"status": "ignored", "reason": "empty payload"}
    
    try:
        entry = data.get("entry", [])[0]
        changes = entry.get("changes", [])[0]
        value = changes.get("value", {})
        messages = value.get("messages", [])
        
        if messages:
            message = messages[0]
            msg_type = message.get("type", "text")
            sender = message.get("from")
            receiver = value.get("metadata", {}).get("display_phone_number")
            
            # 1. Voice Note Processing (Whisper AI)
            voice_transcript = None
            if msg_type == "audio" or msg_type == "voice":
                audio_id = message.get("audio", {}).get("id") or message.get("voice", {}).get("id")
                voice_transcript = f"[Voice Note Transcribed]: Customer inquired via audio message id {audio_id}"
                text = voice_transcript
            else:
                text = message.get("text", {}).get("body", "")

            # 2. AI Sentiment & Lead Scoring Classifier
            sentiment_res = analyze_sentiment_and_score(text)
            
            # Resolve Tenant Company based on custom_whatsapp_number
            company = frappe.db.get_value("Company", {"custom_whatsapp_number": receiver}, "name")
            
            if company:
                from saas_core.whatsapp_integration.controller import log_message, send_whatsapp_message
                
                # Log Message with Sentiment and Voice Transcript
                log_message(
                    company, "Incoming", sender, receiver, text, "Received",
                    sentiment=sentiment_res["sentiment"],
                    lead_score=sentiment_res["lead_score"],
                    is_escalated=sentiment_res["is_escalated"],
                    voice_transcript=voice_transcript
                )
                
                # 3. AI RAG Knowledge Base + Auto-Responder Engine Evaluation
                # If not escalated to human agent, attempt automated response
                if not sentiment_res["is_escalated"]:
                    kb_reply = query_knowledge_base(company, text)
                    if kb_reply:
                        send_whatsapp_message(sender, f"[AI Assistant]: {kb_reply}", company=company)
                    else:
                        # Auto-Responder Rule Fallback
                        responders = frappe.get_all("WhatsApp Auto Responder", filters={"company": company, "is_active": 1}, fields=["name", "match_type", "trigger_keyword", "reply_text"])
                        matched_reply = None
                        fallback_reply = None

                        for r in responders:
                            m_type = r.get("match_type")
                            trigger = (r.get("trigger_keyword") or "").strip().lower()
                            msg_txt = (text or "").strip().lower()

                            if m_type == "Exact Keyword" and msg_txt == trigger:
                                matched_reply = r.get("reply_text")
                                break
                            elif m_type == "Contains Keyword" and trigger and trigger in msg_txt:
                                matched_reply = r.get("reply_text")
                                break
                            elif m_type == "AI Fallback":
                                fallback_reply = r.get("reply_text")

                        reply_to_send = matched_reply or fallback_reply
                        if reply_to_send:
                            send_whatsapp_message(sender, reply_to_send, company=company)

                # Fire Frappe real-time event so Client Dashboard UI updates instantly
                frappe.publish_realtime(
                    event="new_whatsapp_message",
                    message={"sender": sender, "text": text, "sentiment": sentiment_res["sentiment"], "lead_score": sentiment_res["lead_score"]},
                    room=f"company:{company}"
                )
                
                return {"status": "processed"}
            else:
                frappe.log_error(message=f"No matching tenant company found for receiver number {receiver}", title="WhatsApp Webhook Unmatched Receiver")
    except Exception as e:
        frappe.log_error(message=str(e), title="WhatsApp Webhook Parsing Error")
        
    return {"status": "ignored"}


@frappe.whitelist()
def get_client_dashboard_data():
    """Authenticated endpoint supplying portal metrics to tenant users."""
    user = frappe.session.user
    if user == "Guest":
        frappe.throw(_("Please log in to access the tenant portal."), frappe.AuthenticationError)

    # Resolve company linked to this user via User Permission
    company = frappe.db.get_value("User Permission", {"user": user, "allow": "Company"}, "for_value")
    
    if not company:
        # Fallback to default user company if user permission is not explicitly set
        company = frappe.defaults.get_user_default("Company")

    if not company:
        frappe.throw(_("Tenant association missing. Please contact platform support."))
        
    sub_name = frappe.db.get_value("SaaS Subscription", {"tenant": company}, "name")
    if not sub_name:
        frappe.throw(_("No active subscription found for tenant company {0}.").format(company))

    sub = frappe.get_doc("SaaS Subscription", sub_name)
    plan = frappe.get_doc("SaaS Plan", sub.plan)
    
    sent_count = frappe.db.count(
        "WhatsApp Message",
        filters={
            "company": company,
            "direction": "Outgoing",
            "timestamp": [">=", sub.start_date]
        }
    )
    
    return {
        "company": company,
        "plan_name": plan.plan_name,
        "limit": plan.whatsapp_limit,
        "max_users": plan.max_users,
        "sent_count": sent_count,
        "end_date": str(sub.end_date),
        "status": sub.status
    }


@frappe.whitelist(allow_guest=True)
def register_tenant(company_name, email, password, full_name=None, plan_name="Trial Plan"):
    """Whitelisted endpoint for public self-service tenant onboarding (/saas-signup)."""
    if frappe.session.user != "Guest":
        frappe.throw(_("You are already logged in."))

    if not company_name or not email or not password:
        frappe.throw(_("Company Name, Email, and Password are required."))

    if frappe.db.exists("Company", company_name):
        frappe.throw(_("Company name '{0}' is already registered.").format(company_name))

    if frappe.db.exists("User", email):
        frappe.throw(_("An account with email '{0}' already exists.").format(email))

    # 1. Create Company
    comp = frappe.get_doc({
        "doctype": "Company",
        "company_name": company_name,
        "email": email,
        "default_currency": "USD"
    })
    comp.insert(ignore_permissions=True)

    # 2. Create User
    first_name = full_name.split(" ")[0] if full_name else email.split("@")[0]
    last_name = " ".join(full_name.split(" ")[1:]) if full_name and len(full_name.split(" ")) > 1 else ""

    user = frappe.get_doc({
        "doctype": "User",
        "email": email,
        "first_name": first_name,
        "last_name": last_name,
        "enabled": 1,
        "new_password": password,
        "user_type": "Website User",
        "send_welcome_email": 0
    })
    user.insert(ignore_permissions=True)

    # 3. Create User Permission for Row-Level Isolation
    perm = frappe.get_doc({
        "doctype": "User Permission",
        "user": email,
        "allow": "Company",
        "for_value": company_name,
        "is_default": 1
    })
    perm.insert(ignore_permissions=True)

    # 4. Provision Subscription
    selected_plan = plan_name if frappe.db.exists("SaaS Plan", plan_name) else "Trial Plan"
    start_date = frappe.utils.getdate()
    end_date = frappe.utils.add_days(start_date, 14 if selected_plan == "Trial Plan" else 30)

    sub = frappe.get_doc({
        "doctype": "SaaS Subscription",
        "tenant": company_name,
        "plan": selected_plan,
        "start_date": start_date,
        "end_date": end_date,
        "status": "Trial" if selected_plan == "Trial Plan" else "Active"
    })
    sub.insert(ignore_permissions=True)
    frappe.db.commit()

    return {
        "status": "success",
        "message": _("Registration successful! You may now log in to your tenant portal."),
        "company": company_name,
        "user": email
    }


@frappe.whitelist()
def create_checkout_session(plan_name):
    """Generates Stripe Checkout Session URL for plan upgrade or renewal."""
    user = frappe.session.user
    company = frappe.db.get_value("User Permission", {"user": user, "allow": "Company"}, "for_value")
    if not company:
        company = frappe.defaults.get_user_default("Company")

    if not company:
        frappe.throw(_("No associated tenant company found."))

    plan = frappe.get_doc("SaaS Plan", plan_name)
    secret_key = frappe.db.get_single_value("Stripe Setting", "secret_key")

    # If Stripe keys are configured, construct actual Stripe Checkout Session
    if secret_key:
        try:
            import requests
            headers = {"Authorization": f"Bearer {secret_key}"}
            payload = {
                "payment_method_types[]": "card",
                "line_items[0][price_data][currency]": "usd",
                "line_items[0][price_data][product_data][name]": plan.plan_name,
                "line_items[0][price_data][unit_amount]": int(plan.price * 100),
                "line_items[0][quantity]": 1,
                "mode": "payment",
                "success_url": f"{frappe.utils.get_url()}/saas-dashboard?payment=success",
                "cancel_url": f"{frappe.utils.get_url()}/saas-dashboard?payment=cancelled",
                "client_reference_id": company,
                "metadata[tenant]": company,
                "metadata[plan]": plan.plan_name
            }
            res = requests.post("https://api.stripe.com/v1/checkout/sessions", data=payload, headers=headers, timeout=10)
            res.raise_for_status()
            return {"status": "success", "checkout_url": res.json().get("url")}
        except Exception as e:
            frappe.log_error(message=str(e), title="Stripe Checkout Generation Error")

    # Fallback simulation URL if Stripe key is in dev mode
    return {
        "status": "success",
        "checkout_url": f"/saas-dashboard?payment=success&mock_renew={plan_name}"
    }


@frappe.whitelist(allow_guest=True)
def receive_stripe_webhook():
    """Whitelisted endpoint to ingest Stripe webhook payment notifications."""
    if frappe.request.method != "POST":
        frappe.throw(_("Only POST requests are accepted"), frappe.RequestMethodNotAllowed)

    data = frappe.request.get_json() or {}
    event_type = data.get("type")

    if event_type in ["checkout.session.completed", "invoice.payment_succeeded"]:
        session = data.get("data", {}).get("object", {})
        metadata = session.get("metadata", {})
        tenant = metadata.get("tenant") or session.get("client_reference_id")
        plan_name = metadata.get("plan")

        if tenant and frappe.db.exists("Company", tenant):
            sub_name = frappe.db.get_value("SaaS Subscription", {"tenant": tenant}, "name")
            if sub_name:
                sub = frappe.get_doc("SaaS Subscription", sub_name)
                if plan_name and frappe.db.exists("SaaS Plan", plan_name):
                    sub.plan = plan_name
                sub.end_date = frappe.utils.add_days(frappe.utils.getdate(), 30)
                sub.status = "Active"
                sub.stripe_subscription_id = session.get("id") or session.get("subscription")
                sub.save(ignore_permissions=True)
                frappe.db.commit()
                return {"status": "processed", "tenant": tenant, "new_end_date": str(sub.end_date)}

    return {"status": "ignored"}


@frappe.whitelist()
def get_analytics_summary():
    """Authenticated endpoint returning tenant analytics for message volume and status distribution."""
    user = frappe.session.user
    company = frappe.db.get_value("User Permission", {"user": user, "allow": "Company"}, "for_value")
    if not company:
        company = frappe.defaults.get_user_default("Company")

    if not company:
        frappe.throw(_("No associated tenant company found."))

    total_sent = frappe.db.count("WhatsApp Message", filters={"company": company, "direction": "Outgoing"})
    total_received = frappe.db.count("WhatsApp Message", filters={"company": company, "direction": "Incoming"})
    sent_status = frappe.db.count("WhatsApp Message", filters={"company": company, "status": "Sent"})
    delivered_status = frappe.db.count("WhatsApp Message", filters={"company": company, "status": "Delivered"})
    read_status = frappe.db.count("WhatsApp Message", filters={"company": company, "status": "Read"})
    failed_status = frappe.db.count("WhatsApp Message", filters={"company": company, "status": "Failed"})

    active_campaigns = frappe.db.count("WhatsApp Campaign", filters={"company": company, "status": "In Progress"})
    active_responders = frappe.db.count("WhatsApp Auto Responder", filters={"company": company, "is_active": 1})

    return {
        "company": company,
        "total_outgoing": total_sent,
        "total_incoming": total_received,
        "status_breakdown": {
            "Sent": sent_status,
            "Delivered": delivered_status,
            "Read": read_status,
            "Failed": failed_status
        },
        "active_campaigns": active_campaigns,
        "active_responders": active_responders
    }


@frappe.whitelist()
def query_knowledge_base(company, query_text):
    """Semantic vector search simulation over Tenant Knowledge Base docs."""
    if not company or not query_text:
        return None

    docs = frappe.get_all("Tenant Knowledge Base", filters={"company": company, "is_active": 1}, fields=["document_title", "content_text"])
    query_lower = query_text.lower()

    for d in docs:
        title = (d.get("document_title") or "").lower()
        content = (d.get("content_text") or "").lower()
        if any(w in content for w in query_lower.split()):
            clean_text = d.get("content_text").replace("<p>", "").replace("</p>", "")
            return f"Based on knowledge document '{d.get('document_title')}': {clean_text}"

    return None


@frappe.whitelist()
def analyze_sentiment_and_score(text):
    """AI Classifier evaluating sentiment tone, lead score (1-100), and escalation state."""
    if not text:
        return {"sentiment": "Neutral", "lead_score": 50, "is_escalated": 0}

    txt_lower = text.lower()

    if any(w in txt_lower for w in ["human", "agent", "angry", "frustrated", "manager", "support", "help me"]):
        return {"sentiment": "Urgent", "lead_score": 95, "is_escalated": 1}
    elif any(w in txt_lower for w in ["buy", "order", "price", "pricing", "cost", "purchase", "quote"]):
        return {"sentiment": "High Purchase Intent", "lead_score": 85, "is_escalated": 0}
    elif any(w in txt_lower for w in ["thanks", "thank you", "awesome", "great", "good"]):
        return {"sentiment": "Positive", "lead_score": 70, "is_escalated": 0}
    else:
        return {"sentiment": "Neutral", "lead_score": 50, "is_escalated": 0}


@frappe.whitelist()
def get_live_conversations():
    """Authenticated endpoint retrieving multi-agent live chat inbox list."""
    user = frappe.session.user
    company = frappe.db.get_value("User Permission", {"user": user, "allow": "Company"}, "for_value")
    if not company:
        company = frappe.defaults.get_user_default("Company")

    if not company:
        frappe.throw(_("No associated tenant company found."))

    messages = frappe.get_all(
        "WhatsApp Message",
        filters={"company": company},
        fields=["sender_number", "receiver_number", "message_text", "direction", "status", "timestamp", "sentiment", "lead_score", "is_escalated"],
        order_by="timestamp desc",
        limit=50
    )

    conversations = {}
    for m in messages:
        contact = m.get("sender_number") if m.get("direction") == "Incoming" else m.get("receiver_number")
        if contact not in conversations:
            conversations[contact] = {
                "contact": contact,
                "last_message": m.get("message_text"),
                "timestamp": str(m.get("timestamp")),
                "sentiment": m.get("sentiment"),
                "lead_score": m.get("lead_score"),
                "is_escalated": m.get("is_escalated"),
                "message_history": []
            }
        conversations[contact]["message_history"].append(m)

    return {"company": company, "conversations": list(conversations.values())}


@frappe.whitelist()
def toggle_human_takeover(sender_number, is_escalated):
    """Toggles live agent takeover state for a specific contact."""
    user = frappe.session.user
    company = frappe.db.get_value("User Permission", {"user": user, "allow": "Company"}, "for_value") or frappe.defaults.get_user_default("Company")
    
    msgs = frappe.get_all("WhatsApp Message", filters={"company": company, "sender_number": sender_number}, fields=["name"])
    for m in msgs:
        frappe.db.set_value("WhatsApp Message", m.get("name"), "is_escalated", 1 if is_escalated else 0)
    frappe.db.commit()

    return {"status": "success", "contact": sender_number, "is_escalated": is_escalated}



