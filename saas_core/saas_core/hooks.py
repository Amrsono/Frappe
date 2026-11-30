app_name = "saas_core"
app_title = "SaaS Core"
app_publisher = "Frappe SaaS Team"
app_description = "Multi-Tenant SaaS Core Platform for Frappe Framework"
app_email = "dev@example.com"
app_license = "mit"

# Includes in <head>
# ------------------

# include js, css files in header of web template
# web_include_css = "/assets/saas_core/css/saas_core.css"
# web_include_js = "/assets/saas_core/js/saas_core.js"

# Scheduled Tasks
# ---------------
scheduler_events = {
    "daily": [
        "saas_core.tasks.check_subscriptions_status"
    ],
    "cron": {
        "*/5 * * * *": [
            "saas_core.tasks.process_whatsapp_campaigns"
        ]
    }
}

# Custom Field Fixtures for Tenant Setup
# -------------------------------------
fixtures = [
    {
        "dt": "Custom Field",
        "filters": [
            ["name", "in", ["Company-custom_whatsapp_number"]]
        ]
    }
]
