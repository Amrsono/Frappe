# saas_core

A multi-tenant SaaS custom app built on top of the Frappe Framework.

## Features
- **Multi-Tenant Row-Level Segregation**: Custom workspace and record-level isolation via Frappe `User Permission` tied to `Company`.
- **SaaS Plans & Subscriptions**: Configurable pricing tiers, billing intervals, WhatsApp limits, and subscriber tracking.
- **Automated Expiration Scheduler**: Daily background job to transition past-due subscriptions to `Expired`, lock non-admin users, and send notification emails.
- **WhatsApp Integration**: Dispatch engine with monthly quota validation, Meta Cloud API wrapper, and guest webhook receiver with real-time UI updates.
- **Client Web Portal**: Dedicated dashboard at `/saas-dashboard` displaying real-time plan status and usage metrics.

## Installation
```bash
bench get-app https://github.com/your-org/saas_core.git
bench --site [site-name] install-app saas_core
bench --site [site-name] migrate
```
