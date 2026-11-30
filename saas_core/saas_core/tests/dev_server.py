import http.server
import socketserver
import json
import urllib.parse
import sqlite3
import requests
import os
import uuid
from datetime import datetime, timedelta

try:
    import psycopg
except ImportError:
    psycopg = None

PORT = int(os.environ.get("PORT", 8000))
DATABASE_URL = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
DB_FILE = (
    "/tmp/saas_core_db.sqlite"
    if os.environ.get("VERCEL")
    else os.path.join(os.path.dirname(__file__), "saas_core_db.sqlite")
)
_DB_INITIALIZED = False


class HybridRow(dict):
    """Row supporting both column-name lookup (`row['col']`) and index lookup (`row[0]`)."""
    def __init__(self, columns, values):
        super().__init__(zip(columns, values))
        self._values = list(values)

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


def _convert_placeholders(sql):
    """Convert SQLite `?` placeholders to Postgres `%s` outside single-quoted literals."""
    out = []
    in_quote = False
    i = 0
    while i < len(sql):
        ch = sql[i]
        if ch == "'":
            if in_quote and i + 1 < len(sql) and sql[i + 1] == "'":
                out.append("''")
                i += 2
                continue
            in_quote = not in_quote
            out.append(ch)
        elif ch == "?" and not in_quote:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


class PgCursorWrapper:
    def __init__(self, cur):
        self._cur = cur

    def execute(self, sql, params=None):
        pg_sql = _convert_placeholders(sql)
        if params is None:
            self._cur.execute(pg_sql)
        else:
            self._cur.execute(pg_sql, params)
        return self

    def fetchone(self):
        row = self._cur.fetchone()
        if row is None:
            return None
        cols = [d.name for d in self._cur.description]
        return HybridRow(cols, row)

    def fetchall(self):
        rows = self._cur.fetchall()
        if not rows:
            return []
        cols = [d.name for d in self._cur.description]
        return [HybridRow(cols, r) for r in rows]


class PgConnWrapper:
    def __init__(self, conn):
        self._conn = conn

    def cursor(self):
        return PgCursorWrapper(self._conn.cursor())

    def commit(self):
        self._conn.commit()

    def close(self):
        self._conn.close()


def _is_postgres():
    return bool(DATABASE_URL and psycopg is not None)


def get_db():
    if DATABASE_URL:
        if psycopg is None:
            raise RuntimeError("DATABASE_URL is set but psycopg is not installed.")
        return PgConnWrapper(psycopg.connect(DATABASE_URL))
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    global _DB_INITIALIZED
    if _DB_INITIALIZED:
        return

    conn = get_db()
    cursor = conn.cursor()
    pk_auto = "SERIAL PRIMARY KEY" if _is_postgres() else "INTEGER PRIMARY KEY AUTOINCREMENT"

    statements = [
        """CREATE TABLE IF NOT EXISTS tabCompany (
            name TEXT PRIMARY KEY,
            company_name TEXT,
            email TEXT,
            custom_whatsapp_number TEXT,
            custom_whatsapp_api_url TEXT,
            custom_whatsapp_token TEXT,
            custom_whatsapp_from_id TEXT
        )""",
        """CREATE TABLE IF NOT EXISTS tabUser (
            name TEXT PRIMARY KEY,
            email TEXT,
            password TEXT,
            first_name TEXT,
            last_name TEXT,
            user_type TEXT DEFAULT 'Website User',
            enabled INTEGER DEFAULT 1
        )""",
        f"""CREATE TABLE IF NOT EXISTS tabUserPermission (
            name {pk_auto},
            "user" TEXT,
            allow TEXT,
            for_value TEXT
        )""",
        """CREATE TABLE IF NOT EXISTS tabSaaSPlan (
            name TEXT PRIMARY KEY,
            plan_name TEXT,
            billing_interval TEXT,
            price REAL,
            whatsapp_limit INTEGER,
            max_users INTEGER,
            is_active INTEGER DEFAULT 1
        )""",
        """CREATE TABLE IF NOT EXISTS tabSaaSSubscription (
            name TEXT PRIMARY KEY,
            tenant TEXT,
            plan TEXT,
            start_date TEXT,
            end_date TEXT,
            status TEXT,
            stripe_subscription_id TEXT
        )""",
        f"""CREATE TABLE IF NOT EXISTS tabWhatsAppMessage (
            name {pk_auto},
            company TEXT,
            direction TEXT,
            sender_number TEXT,
            receiver_number TEXT,
            message_text TEXT,
            status TEXT,
            timestamp TEXT,
            sentiment TEXT DEFAULT 'Neutral',
            lead_score INTEGER DEFAULT 50,
            is_escalated INTEGER DEFAULT 0,
            voice_transcript TEXT
        )""",
        """CREATE TABLE IF NOT EXISTS tabWhatsAppSetting (
            name TEXT PRIMARY KEY DEFAULT 'WhatsApp Setting',
            api_url TEXT DEFAULT 'https://graph.facebook.com/v18.0',
            auth_token TEXT,
            from_number_id TEXT,
            webhook_verify_token TEXT
        )""",
        """CREATE TABLE IF NOT EXISTS tabStripeSetting (
            name TEXT PRIMARY KEY DEFAULT 'Stripe Setting',
            publishable_key TEXT,
            secret_key TEXT,
            webhook_signing_secret TEXT,
            is_enabled INTEGER DEFAULT 1
        )""",
        """CREATE TABLE IF NOT EXISTS tabWhatsAppTemplate (
            name TEXT PRIMARY KEY,
            template_name TEXT,
            language_code TEXT DEFAULT 'en_US',
            category TEXT DEFAULT 'MARKETING',
            status TEXT DEFAULT 'APPROVED',
            company TEXT,
            body_text TEXT
        )""",
        """CREATE TABLE IF NOT EXISTS tabWhatsAppCampaign (
            name TEXT PRIMARY KEY,
            campaign_name TEXT,
            company TEXT,
            template TEXT,
            status TEXT DEFAULT 'Draft',
            scheduled_datetime TEXT,
            total_recipients INTEGER DEFAULT 0,
            sent_count INTEGER DEFAULT 0,
            failed_count INTEGER DEFAULT 0
        )""",
        f"""CREATE TABLE IF NOT EXISTS tabWhatsAppAutoResponder (
            name {pk_auto},
            rule_name TEXT,
            company TEXT,
            match_type TEXT,
            trigger_keyword TEXT,
            reply_text TEXT,
            is_active INTEGER DEFAULT 1
        )""",
        f"""CREATE TABLE IF NOT EXISTS tabTenantKnowledgeBase (
            name {pk_auto},
            document_title TEXT,
            company TEXT,
            content_text TEXT,
            is_active INTEGER DEFAULT 1
        )""",
        """CREATE TABLE IF NOT EXISTS tabSaasSession (
            sid TEXT PRIMARY KEY,
            user_email TEXT,
            role TEXT,
            company TEXT,
            created_at TEXT
        )"""
    ]

    for stmt in statements:
        cursor.execute(stmt)

    cursor.execute("SELECT COUNT(*) FROM tabUser WHERE name = 'admin'")
    if cursor.fetchone()[0] == 0:
        cursor.execute("INSERT INTO tabUser VALUES ('admin', 'admin@saas.com', 'Password@26', 'System', 'Admin', 'System Manager', 1)")

    cursor.execute("SELECT COUNT(*) FROM tabSaaSPlan")
    if cursor.fetchone()[0] == 0:
        cursor.execute("INSERT INTO tabSaaSPlan VALUES ('Trial Plan', 'Trial Plan', 'Monthly', 0, 100, 2, 1)")
        cursor.execute("INSERT INTO tabSaaSPlan VALUES ('Pro Plan', 'Pro Plan', 'Monthly', 2500, 5000, 10, 1)")
        cursor.execute("INSERT INTO tabSaaSPlan VALUES ('Enterprise Plan', 'Enterprise Plan', 'Monthly', 9900, 25000, 50, 1)")

    cursor.execute("SELECT COUNT(*) FROM tabCompany WHERE name = 'Acme Corp'")
    if cursor.fetchone()[0] == 0:
        cursor.execute("INSERT INTO tabCompany VALUES ('Acme Corp', 'Acme Corp', 'tenant1@acme.com', '15550199', NULL, NULL, NULL)")
        cursor.execute("INSERT INTO tabUser VALUES ('tenant1@acme.com', 'tenant1@acme.com', 'Password@26', 'Acme', 'Admin', 'Website User', 1)")
        cursor.execute("INSERT INTO tabUserPermission (\"user\", allow, for_value) VALUES ('tenant1@acme.com', 'Company', 'Acme Corp')")
        end_d = (datetime.now() + timedelta(days=30)).strftime("%Y-%m-%d")
        cursor.execute("INSERT INTO tabSaaSSubscription VALUES ('SUB-Acme Corp-2026-001', 'Acme Corp', 'Pro Plan', ?, ?, 'Active', NULL)", (datetime.now().strftime("%Y-%m-%d"), end_d))
        cursor.execute("INSERT INTO tabWhatsAppSetting (api_url) VALUES ('https://graph.facebook.com/v18.0')")

        cursor.execute("INSERT INTO tabTenantKnowledgeBase (document_title, company, content_text) VALUES ('Pricing FAQ', 'Acme Corp', 'Pro Plan is 2,500 EGP/mo for 5000 messages. Enterprise Plan is 9,900 EGP/mo for 25000 messages.')")
        cursor.execute("INSERT INTO tabTenantKnowledgeBase (document_title, company, content_text) VALUES ('Return Policy', 'Acme Corp', 'Return items within 30 days of delivery for a full refund.')")
        cursor.execute("INSERT INTO tabWhatsAppAutoResponder (rule_name, company, match_type, trigger_keyword, reply_text) VALUES ('Price Check', 'Acme Corp', 'Contains Keyword', 'price', 'Our Pro Plan starts at 2,500 EGP/month!')")

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cursor.execute("INSERT INTO tabWhatsAppMessage (company, direction, sender_number, receiver_number, message_text, status, timestamp, sentiment, lead_score) VALUES ('Acme Corp', 'Incoming', '+19876543210', '15550199', 'مرحبا! ما هي أسعار خطط الاشتراك لديكم؟', 'Received', ?, 'High Purchase Intent', 85)", (now_str,))
        cursor.execute("INSERT INTO tabWhatsAppMessage (company, direction, sender_number, receiver_number, message_text, status, timestamp, sentiment, lead_score) VALUES ('Acme Corp', 'Outgoing', '15550199', '+19876543210', 'تبدأ الخطة الاحترافية بسعر 2,500 جنيه مصري شهرياً!', 'Sent', ?, 'Neutral', 50)", (now_str,))

    cursor.execute("SELECT COUNT(*) FROM tabCompany WHERE name = 'Stark Logistics'")
    if cursor.fetchone()[0] == 0:
        cursor.execute("INSERT INTO tabCompany VALUES ('Stark Logistics', 'Stark Logistics', 'tony@stark.com', '15550200', NULL, NULL, NULL)")
        cursor.execute("INSERT INTO tabUser VALUES ('tony@stark.com', 'tony@stark.com', 'Password@26', 'Tony', 'Stark', 'Website User', 1)")
        cursor.execute("INSERT INTO tabUserPermission (\"user\", allow, for_value) VALUES ('tony@stark.com', 'Company', 'Stark Logistics')")
        end_d2 = (datetime.now() + timedelta(days=14)).strftime("%Y-%m-%d")
        cursor.execute("INSERT INTO tabSaaSSubscription VALUES ('SUB-Stark Logistics-2026-001', 'Stark Logistics', 'Trial Plan', ?, ?, 'Trial', NULL)", (datetime.now().strftime("%Y-%m-%d"), end_d2))
        now_str2 = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cursor.execute("INSERT INTO tabWhatsAppMessage (company, direction, sender_number, receiver_number, message_text, status, timestamp, sentiment, lead_score) VALUES ('Stark Logistics', 'Incoming', '+11122233344', '15550200', 'أين الشحنة الخاصة بي؟', 'Received', ?, 'Urgent', 90)", (now_str2,))

    conn.commit()
    conn.close()
    _DB_INITIALIZED = True

init_db()

LOGIN_HTML = """<!DOCTYPE html>
<html lang="ar" dir="rtl" id="html-doc">
<head>
    <meta charset="UTF-8">
    <title>تسجيل الدخول - منصة فريفي لإدارة الواتساب</title>
    <link id="bs-css" href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.rtl.min.css" rel="stylesheet">
    <link href="https://fonts.googleapis.com/css2?family=Cairo:wght@400;600;700;800&display=swap" rel="stylesheet">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
    <style>
        body { background-color: #0f172a; font-family: 'Cairo', system-ui, sans-serif; height: 100vh; display: flex; align-items: center; justify-content: center; position: relative; }
        .login-card { width: 100%; max-width: 440px; background: #ffffff; border-radius: 16px; box-shadow: 0 20px 40px rgba(0,0,0,0.3); }
        .lang-switch-btn { position: absolute; top: 20px; right: 20px; z-index: 10; }
    </style>
</head>
<body>
    <button class="btn btn-outline-light lang-switch-btn fw-bold" onclick="toggleLoginLang()"><i class="fa-solid fa-globe me-1"></i> <span id="lang-btn-text">English</span></button>

    <div class="login-card p-4 p-md-5">
        <div class="text-center mb-4">
            <div class="bg-primary bg-gradient text-white rounded-circle d-inline-flex align-items-center justify-content-center mb-2" style="width: 60px; height: 60px;">
                <i class="fa-solid fa-rocket fs-3"></i>
            </div>
            <h3 class="fw-bold text-dark" id="t-title">تسجيل الدخول للنظام</h3>
            <p class="text-muted small" id="t-sub">قم بتسجيل الدخول للوصول إلى مساحة العمل الخاصة بك</p>
        </div>

        <div id="login-alert" class="alert alert-danger d-none small"></div>

        <form id="login-form">
            <div class="mb-3">
                <label class="form-label fw-bold" id="t-user-lbl">اسم المستخدم / البريد الإلكتروني</label>
                <input type="text" id="username" class="form-control form-control-lg" placeholder="admin" value="admin" required>
            </div>
            <div class="mb-4">
                <label class="form-label fw-bold" id="t-pass-lbl">كلمة المرور</label>
                <input type="password" id="password" class="form-control form-control-lg" value="Password@26" required>
            </div>
            <button type="submit" class="btn btn-primary btn-lg w-100 fw-bold" id="t-btn-submit">تسجيل الدخول</button>
        </form>

        <div class="mt-4 pt-3 border-top text-center small text-muted">
            <div><span id="t-new-user">حساب جديد؟</span> <a href="/saas-signup" class="text-primary fw-bold" id="t-signup-link">إنشاء شركة واختيار الخطة</a></div>
            <div class="mt-2 text-start bg-light p-2 rounded small" dir="ltr">
                <strong>Default System Admin:</strong><br>
                User: <code>admin</code> | Password: <code>Password@26</code><br>
                <strong>Tenant 1:</strong> <code>tenant1@acme.com</code><br>
                <strong>Tenant 2:</strong> <code>tony@stark.com</code>
            </div>
        </div>
    </div>

    <script src="https://code.jquery.com/jquery-3.6.0.min.js"></script>
    <script>
        let isArabic = true;
        function toggleLoginLang() {
            isArabic = !isArabic;
            if(isArabic) {
                $('#html-doc').attr('dir', 'rtl').attr('lang', 'ar');
                $('#bs-css').attr('href', 'https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.rtl.min.css');
                $('#lang-btn-text').text('English');
                $('#t-title').text('تسجيل الدخول للنظام');
                $('#t-sub').text('قم بتسجيل الدخول للوصول إلى مساحة العمل الخاصة بك');
                $('#t-user-lbl').text('اسم المستخدم / البريد الإلكتروني');
                $('#t-pass-lbl').text('كلمة المرور');
                $('#t-btn-submit').text('تسجيل الدخول');
                $('#t-new-user').text('حساب جديد؟');
                $('#t-signup-link').text('إنشاء شركة واختيار الخطة');
            } else {
                $('#html-doc').attr('dir', 'ltr').attr('lang', 'en');
                $('#bs-css').attr('href', 'https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css');
                $('#lang-btn-text').text('العربية');
                $('#t-title').text('Frappe SaaS Login');
                $('#t-sub').text('Sign in to your isolated tenant workspace');
                $('#t-user-lbl').text('Username / Email');
                $('#t-pass-lbl').text('Password');
                $('#t-btn-submit').text('Sign In');
                $('#t-new-user').text('New Tenant?');
                $('#t-signup-link').text('Register Company & Plan');
            }
        }

        $('#login-form').on('submit', function(e) {
            e.preventDefault();
            $('#login-alert').addClass('d-none');
            $.ajax({
                url: '/api/dev/login',
                type: 'POST',
                contentType: 'application/json',
                data: JSON.stringify({ username: $('#username').val(), password: $('#password').val() }),
                success: function(r) {
                    if (r.status === 'success') {
                        window.location.href = r.redirect;
                    } else {
                        $('#login-alert').removeClass('d-none').text(r.error || (isArabic ? 'خطأ في بيانات الدخول' : 'Invalid credentials'));
                    }
                },
                error: function() {
                    $('#login-alert').removeClass('d-none').text(isArabic ? 'اسم المستخدم أو كلمة المرور غير صحيحة.' : 'Invalid username or password.');
                }
            });
        });
    </script>
</body>
</html>
"""

SIGNUP_HTML = """<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
    <meta charset="UTF-8">
    <title>تسجيل شركة جديدة - منصة فريفي لإدارة الواتساب</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.rtl.min.css" rel="stylesheet">
    <link href="https://fonts.googleapis.com/css2?family=Cairo:wght@400;600;700;800&display=swap" rel="stylesheet">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
    <style>
        body { background-color: #0f172a; font-family: 'Cairo', system-ui, sans-serif; min-height: 100vh; display: flex; align-items: center; justify-content: center; py: 50px; }
        .signup-card { width: 100%; max-width: 540px; background: #ffffff; border-radius: 16px; box-shadow: 0 20px 40px rgba(0,0,0,0.3); }
    </style>
</head>
<body>
    <div class="signup-card p-4 p-md-5 my-5">
        <div class="text-center mb-4">
            <h3 class="fw-bold text-dark">🚀 إنشاء حساب شركة جديدة</h3>
            <p class="text-muted small">احصل على تجربة مجانية لمدة 14 يوماً لمؤسستك</p>
        </div>

        <div id="signup-alert" class="alert d-none small"></div>

        <form id="signup-form">
            <div class="mb-3">
                <label class="form-label fw-bold">اسم الشركة / المؤسسة</label>
                <input type="text" id="company_name" class="form-control" placeholder="مثال: شركة النصر للتجارة" required>
            </div>
            <div class="mb-3">
                <label class="form-label fw-bold">الاسم بالكامل</label>
                <input type="text" id="full_name" class="form-control" placeholder="أحمد محمود" required>
            </div>
            <div class="mb-3">
                <label class="form-label fw-bold">البريد الإلكتروني للإدارة</label>
                <input type="email" id="email" class="form-control" placeholder="ahmed@company.com" required>
            </div>
            <div class="mb-3">
                <label class="form-label fw-bold">كلمة المرور</label>
                <input type="password" id="password" class="form-control" placeholder="••••••••" required>
            </div>
            <div class="mb-4">
                <label class="form-label fw-bold">اختر خطة الاشتراك المناسبة</label>
                <select id="plan_name" class="form-select">
                    <option value="Trial Plan" selected>الخطة التجريبية (0 جنيه/شهرياً - 100 رسالة، مستخدمين 2)</option>
                    <option value="Pro Plan">الخطة الاحترافية (2,500 جنيه/شهرياً - 5,000 رسالة، 10 مستخدمين)</option>
                    <option value="Enterprise Plan">خطة المؤسسات (9,900 جنيه/شهرياً - 25,000 رسالة، 50 مستخدم)</option>
                </select>
            </div>
            <button type="submit" class="btn btn-primary btn-lg w-100 fw-bold">إنشاء الحساب وبدء التشغيل</button>
        </form>

        <div class="mt-4 border-top pt-3 text-center small text-muted">
            لديك حساب بالفعل؟ <a href="/login" class="text-primary fw-bold">تسجيل الدخول من هنا</a>
        </div>
    </div>

    <script src="https://code.jquery.com/jquery-3.6.0.min.js"></script>
    <script>
        $('#signup-form').on('submit', function(e) {
            e.preventDefault();
            $('#signup-alert').addClass('d-none');
            let data = {
                company_name: $('#company_name').val(),
                full_name: $('#full_name').val(),
                email: $('#email').val(),
                password: $('#password').val(),
                plan_name: $('#plan_name').val()
            };
            $.ajax({
                url: '/api/method/saas_core.api.register_tenant',
                type: 'POST',
                contentType: 'application/json',
                data: JSON.stringify(data),
                success: function(r) {
                    if (r.status === 'success') {
                        $('#signup-alert').removeClass('d-none alert-danger').addClass('alert-success').text('تم تسجيل الشركة بنجاح! جاري التوجيه لتسجيل الدخول...');
                        setTimeout(function() { window.location.href = '/login'; }, 1500);
                    } else {
                        $('#signup-alert').removeClass('d-none alert-success').addClass('alert-danger').text(r.error || 'فشل التسجيل');
                    }
                }
            });
        });
    </script>
</body>
</html>
"""

ADMIN_HTML = """<!DOCTYPE html>
<html lang="en" dir="ltr" id="admin-html">
<head>
    <meta charset="UTF-8">
    <title>System Admin Desk - Frappe SaaS Core</title>
    <link id="admin-bs-css" href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    <link href="https://fonts.googleapis.com/css2?family=Cairo:wght@400;600;700;800&family=Inter:wght@400;600;700&display=swap" rel="stylesheet">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
    <style>
        body { background-color: #f8fafc; font-family: 'Inter', 'Cairo', system-ui, sans-serif; }
        .admin-nav { background: #0f172a; }
    </style>
</head>
<body>
    <nav class="navbar navbar-dark admin-nav py-3">
        <div class="container">
            <a class="navbar-brand fw-bold" href="#"><i class="fa-solid fa-user-shield me-2 text-warning"></i><span id="t-admin-brand">System Admin Desk</span></a>
            <div class="d-flex align-items-center text-white">
                <button class="btn btn-sm btn-outline-warning me-2 fw-bold" onclick="toggleAdminLang()"><i class="fa-solid fa-globe me-1"></i> <span id="admin-lang-btn">العربية</span></button>
                <span class="badge bg-warning text-dark me-3"><i class="fa-solid fa-lock me-1"></i><span id="t-admin-badge">System Manager</span></span>
                <a id="admin-portal-link" href="/saas-dashboard" class="btn btn-sm btn-outline-light me-2"><span id="t-admin-portal">Client Workspace</span></a>
                <a href="/logout" class="btn btn-sm btn-danger"><span id="t-admin-logout">Logout</span></a>
            </div>
        </div>
    </nav>

    <div class="container my-5">
        <div class="row mb-4">
            <div class="col">
                <h3 class="fw-bold"><i class="fa-solid fa-gears me-2 text-primary"></i><span id="t-admin-title">Multi-Tenant Management & Global Settings</span></h3>
                <p class="text-muted" id="t-admin-sub">Restricted to System Manager (admin). Client accounts cannot access this desk.</p>
            </div>
        </div>

        <div class="row g-4 mb-4" id="admin-summary-cards">
            <!-- Summary cards -->
        </div>

        <div class="card p-4 shadow-sm border-0 mb-4">
            <h5 class="fw-bold mb-3"><i class="fa-solid fa-building me-2 text-primary"></i><span id="t-admin-tbl-title">Registered Tenants & Companies</span></h5>
            <div class="table-responsive">
                <table class="table table-hover align-middle">
                    <thead class="table-light">
                        <tr>
                            <th id="th-adm-comp">Company Name</th>
                            <th id="th-adm-email">Admin Email</th>
                            <th id="th-adm-plan">Current Plan</th>
                            <th id="th-adm-status">Subscription Status</th>
                            <th id="th-adm-end">Expiration Date</th>
                        </tr>
                    </thead>
                    <tbody id="tenants-table-body">
                        <!-- Populated dynamically -->
                    </tbody>
                </table>
            </div>
        </div>
    </div>

    <script src="https://code.jquery.com/jquery-3.6.0.min.js"></script>
    <script>
        const urlParams = new URLSearchParams(window.location.search);
        let adminLang = urlParams.get('lang') || localStorage.getItem('tenant_lang') || "en";

        const adminI18n = {
            en: {
                brand: "System Admin Desk",
                lang_btn: "العربية",
                badge: "System Manager",
                portal: "Client Workspace",
                logout: "Logout",
                title: "Multi-Tenant Management & Global Settings",
                sub: "Restricted to System Manager (admin). Client accounts cannot access this desk.",
                tbl_title: "Registered Tenants & Companies",
                th_comp: "Company Name",
                th_email: "Admin Email",
                th_plan: "Current Plan",
                th_status: "Subscription Status",
                th_end: "Expiration Date",
                card_tenants: "Total Registered Tenants",
                card_active: "Active Subscriptions",
                card_mrr: "Estimated Monthly Revenue (MRR)",
                tenants_unit: "Tenants",
                subs_unit: "Active",
                currency_unit: "EGP / mo"
            },
            ar: {
                brand: "لوحة التحكم والإدارة العامة",
                lang_btn: "English",
                badge: "مدير النظام (System Manager)",
                portal: "بوابة الشركات",
                logout: "تسجيل الخروج",
                title: "إدارة الشركات المشتركة والإعدادات العامة",
                sub: "مخصصة حصرياً لحساب مدير النظام الرئيسي (admin). لا يمكن للشركات العادية الوصول لهذه اللوحة.",
                tbl_title: "قائمة الشركات والعملاء المسجلين",
                th_comp: "اسم الشركة",
                th_email: "البريد الإلكتروني",
                th_plan: "الخطة الحالية",
                th_status: "حالة الاشتراك",
                th_end: "تاريخ الانتهاء",
                card_tenants: "إجمالي الشركات المسجلة",
                card_active: "الاشتراكات النشطة",
                card_mrr: "الإيراد الشهري المتوقع (MRR)",
                tenants_unit: "شركة",
                subs_unit: "اشتراك نشط",
                currency_unit: "جنيه/شهرياً"
            }
        };

        $(document).ready(function() {
            updateAdminLanguage();
            loadAdminData();
        });

        function toggleAdminLang() {
            adminLang = (adminLang === "en") ? "ar" : "en";
            localStorage.setItem('tenant_lang', adminLang);
            updateAdminLanguage();
            loadAdminData();
        }

        function updateAdminLanguage() {
            let t = adminI18n[adminLang];
            if(adminLang === "ar") {
                $('#admin-html').attr('dir', 'rtl').attr('lang', 'ar');
                $('#admin-bs-css').attr('href', 'https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.rtl.min.css');
            } else {
                $('#admin-html').attr('dir', 'ltr').attr('lang', 'en');
                $('#admin-bs-css').attr('href', 'https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css');
            }

            $('#t-admin-brand').text(t.brand);
            $('#admin-lang-btn').text(t.lang_btn);
            $('#t-admin-badge').text(t.badge);
            $('#t-admin-portal').text(t.portal);
            $('#admin-portal-link').attr('href', '/saas-dashboard?lang=' + adminLang);
            $('#t-admin-logout').text(t.logout);
            $('#t-admin-title').text(t.title);
            $('#t-admin-sub').text(t.sub);
            $('#t-admin-tbl-title').text(t.tbl_title);

            $('#th-adm-comp').text(t.th_comp);
            $('#th-adm-email').text(t.th_email);
            $('#th-adm-plan').text(t.th_plan);
            $('#th-adm-status').text(t.th_status);
            $('#th-adm-end').text(t.th_end);
        }

        function loadAdminData() {
            $.getJSON('/api/dev/admin_data', function(r) {
                if (r.error) {
                    alert(r.error);
                    window.location.href = '/login';
                    return;
                }
                let data = r.message;
                let t = adminI18n[adminLang];
                let cards = `
                    <div class="col-md-4">
                        <div class="card p-3 border-start border-4 border-primary">
                            <div class="text-muted small fw-bold">${t.card_tenants}</div>
                            <h2>${data.total_tenants} ${t.tenants_unit}</h2>
                        </div>
                    </div>
                    <div class="col-md-4">
                        <div class="card p-3 border-start border-4 border-success">
                            <div class="text-muted small fw-bold">${t.card_active}</div>
                            <h2>${data.active_subs} ${t.subs_unit}</h2>
                        </div>
                    </div>
                    <div class="col-md-4">
                        <div class="card p-3 border-start border-4 border-warning">
                            <div class="text-muted small fw-bold">${t.card_mrr}</div>
                            <h2>${data.mrr} ${t.currency_unit}</h2>
                        </div>
                    </div>
                `;
                $('#admin-summary-cards').html(cards);

                let rows = '';
                data.tenants.forEach(ten => {
                    let badgeClass = ten.status === 'Active' ? 'bg-success' : (ten.status === 'Expired' ? 'bg-danger' : 'bg-info');
                    rows += `<tr>
                        <td><strong>${ten.company_name}</strong></td>
                        <td><code>${ten.email}</code></td>
                        <td><span class="badge bg-primary">${ten.plan}</span></td>
                        <td><span class="badge ${badgeClass}">${ten.status}</span></td>
                        <td>${ten.end_date}</td>
                    </tr>`;
                });
                $('#tenants-table-body').html(rows);
            });
        }
    </script>
</body>
</html>
"""

DASHBOARD_TEMPLATE = """<!DOCTYPE html>
<html lang="en" dir="ltr" id="html-doc">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Frappe SaaS Core - Tenant Dashboard</title>
    <link id="bs-css" href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    <link href="https://fonts.googleapis.com/css2?family=Cairo:wght@400;600;700;800&family=Inter:wght@400;600;700&display=swap" rel="stylesheet">
    <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
    <style>
        body { background-color: #f4f6f9; font-family: 'Inter', 'Cairo', system-ui, sans-serif; }
        .navbar-brand { font-weight: 700; color: #5e64ff !important; }
        .card { border-radius: 12px; border: 1px solid #eef2f6; box-shadow: 0 4px 12px rgba(0,0,0,0.03); }
        .metric-card { transition: transform 0.2s; }
        .metric-card:hover { transform: translateY(-3px); }
        .log-table th { background-color: #f8f9fa; font-size: 0.85rem; text-transform: uppercase; color: #6c757d; }
    </style>
</head>
<body>

    <!-- Header Navbar -->
    <nav class="navbar navbar-expand-lg navbar-dark bg-dark">
        <div class="container">
            <a class="navbar-brand" href="#"><i class="fa-solid fa-rocket me-2"></i><span id="t-brand">Frappe SaaS Core Portal</span></a>
            <div class="d-flex align-items-center text-white">
                <button class="btn btn-sm btn-outline-warning me-2 fw-bold" onclick="toggleLanguage()"><i class="fa-solid fa-globe me-1"></i> <span id="lang-toggle-text">العربية</span></button>
                <button class="btn btn-sm btn-outline-info me-2 fw-bold" onclick="openHelpModal()"><i class="fa-solid fa-circle-question me-1"></i> <span id="t-help">Help & Guide</span></button>
                <button class="btn btn-sm btn-outline-light me-2 fw-bold" onclick="openMetaSettingsModal()"><i class="fa-solid fa-key me-1"></i> <span id="t-meta-btn">Meta API Settings</span></button>
                <a id="t-inbox-link" href="/saas-inbox" class="btn btn-sm btn-outline-light me-2 fw-bold"><i class="fa-solid fa-headset me-1"></i> <span id="t-inbox">Live Support Inbox</span></a>
                <span class="me-3"><i class="fa-solid fa-building me-1"></i><strong id="tenant-name">-</strong></span>
                <button id="btn-admin-desk" class="btn btn-sm btn-warning fw-bold me-2 d-none" onclick="window.location.href='/saas-admin'"><i class="fa-solid fa-user-shield me-1"></i> <span id="t-admin-btn">Admin Desk</span></button>
                <button class="btn btn-sm btn-success fw-bold me-2" onclick="openCheckoutModal('Enterprise Plan')"><i class="fa-solid fa-bolt me-1"></i> <span id="t-upgrade">Upgrade Plan</span></button>
                <a href="/logout" class="btn btn-sm btn-outline-danger fw-bold"><i class="fa-solid fa-right-from-bracket me-1"></i> <span id="t-logout">Logout</span></a>
            </div>
        </div>
    </nav>

    <div class="container my-4">
        <!-- Status Alert Banner -->
        <div id="subscription-status-alert" class="alert alert-success d-flex align-items-center mb-4">
            <i class="fa-solid fa-circle-check me-2 fs-5"></i>
            <div id="t-sub-alert"><strong>Subscription Active</strong> - Your isolated tenant workspace is in good standing.</div>
        </div>

        <!-- Metric Cards -->
        <div class="row g-3 mb-4">
            <div class="col-md-3">
                <div class="card p-3 metric-card border-start border-4 border-primary">
                    <div class="text-muted small fw-bold" id="t-plan-label">CURRENT PLAN</div>
                    <div class="d-flex align-items-baseline mt-2">
                        <h2 id="plan-name" class="text-primary mb-0 me-2">-</h2>
                        <span class="badge bg-primary-subtle text-primary" id="t-monthly-badge">Monthly</span>
                    </div>
                </div>
            </div>
            <div class="col-md-3">
                <div class="card p-3 metric-card border-start border-4 border-success">
                    <div class="text-muted small fw-bold" id="t-usage-label">WHATSAPP USAGE</div>
                    <div class="d-flex align-items-baseline mt-2">
                        <h2 id="whatsapp-usage" class="text-success mb-0">-</h2>
                    </div>
                    <div class="progress mt-2" style="height: 6px;">
                        <div id="usage-bar" class="progress-bar bg-success" style="width: 0%;"></div>
                    </div>
                </div>
            </div>
            <div class="col-md-3">
                <div class="card p-3 metric-card border-start border-4 border-info">
                    <div class="text-muted small fw-bold" id="t-users-label">MAX USERS</div>
                    <div class="d-flex align-items-baseline mt-2">
                        <h2 id="max-users" class="text-info mb-0 me-1">-</h2>
                        <span class="text-muted small ms-1" id="t-allowed-sub">accounts allowed</span>
                    </div>
                </div>
            </div>
            <div class="col-md-3">
                <div class="card p-3 metric-card border-start border-4 border-danger">
                    <div class="text-muted small fw-bold" id="t-expiry-label">EXPIRATION DATE</div>
                    <div class="d-flex align-items-baseline mt-2">
                        <h2 id="expiry-date" class="text-danger mb-0">-</h2>
                    </div>
                </div>
            </div>
        </div>

        <!-- Phase 4 AI Cards Bar -->
        <div class="row g-3 mb-4">
            <div class="col-md-3">
                <div class="card p-3 bg-white">
                    <div class="d-flex justify-content-between align-items-center mb-2">
                        <span class="fw-bold text-dark"><i class="fa-solid fa-brain text-primary me-2"></i><span id="t-card1-title">AI Knowledge RAG</span></span>
                        <button class="btn btn-sm btn-outline-primary" onclick="openRagModal()"><i class="fa-solid fa-magnifying-glass me-1"></i> <span id="t-card1-btn">Query KB</span></button>
                    </div>
                    <div class="text-muted small" id="t-card1-sub">Upload company docs for instant vector search bot replies.</div>
                </div>
            </div>
            <div class="col-md-3">
                <div class="card p-3 bg-white">
                    <div class="d-flex justify-content-between align-items-center mb-2">
                        <span class="fw-bold text-dark"><i class="fa-solid fa-microphone text-danger me-2"></i><span id="t-card2-title">Voice Transcriber</span></span>
                        <button class="btn btn-sm btn-outline-danger" onclick="simulateVoiceNote()"><i class="fa-solid fa-waveform me-1"></i> <span id="t-card2-btn">Voice Test</span></button>
                    </div>
                    <div class="text-muted small" id="t-card2-sub">Whisper AI transcribes audio notes into searchable text.</div>
                </div>
            </div>
            <div class="col-md-3">
                <div class="card p-3 bg-white">
                    <div class="d-flex justify-content-between align-items-center mb-2">
                        <span class="fw-bold text-dark"><i class="fa-solid fa-heart-pulse text-warning me-2"></i><span id="t-card3-title">Sentiment & Score</span></span>
                        <span class="badge bg-warning text-dark" id="t-card3-badge">AI Active</span>
                    </div>
                    <div class="text-muted small" id="t-card3-sub">Classifies tone & scores lead purchase intent (1-100).</div>
                </div>
            </div>
            <div class="col-md-3">
                <div class="card p-3 bg-white">
                    <div class="d-flex justify-content-between align-items-center mb-2">
                        <span class="fw-bold text-dark"><i class="fa-solid fa-layer-group text-success me-2"></i><span id="t-card4-title">Interactive Buttons</span></span>
                        <button class="btn btn-sm btn-outline-success" onclick="openInteractiveModal()"><i class="fa-solid fa-plus me-1"></i> <span id="t-card4-btn">Buttons</span></button>
                    </div>
                    <div class="text-muted small" id="t-card4-sub">Send Meta Quick Reply buttons and List Menus.</div>
                </div>
            </div>
        </div>

        <!-- Interactive Actions Grid -->
        <div class="row g-4">
            <!-- WhatsApp Dispatch Simulator -->
            <div class="col-md-6">
                <div class="card h-100 p-4">
                    <h5 class="card-title mb-3"><i class="fa-brands fa-whatsapp text-success me-2"></i><span id="t-send-title">Send WhatsApp Message</span></h5>
                    <form id="whatsapp-form">
                        <div class="mb-3">
                            <label class="form-label" id="t-recip-label">Recipient Number</label>
                            <input type="text" id="recipient-num" class="form-control" value="+19876543210" required>
                        </div>
                        <div class="mb-3">
                            <label class="form-label" id="t-msg-label">Message Content</label>
                            <textarea id="message-text" class="form-control" rows="3" required>Hello! Your order #1042 has been dispatched.</textarea>
                        </div>
                        <button type="submit" class="btn btn-success"><i class="fa-solid fa-paper-plane me-1"></i> <span id="t-send-btn">Send via Meta API</span></button>
                    </form>
                    <div id="send-result" class="mt-3"></div>
                </div>
            </div>

            <!-- Admin Test Controls -->
            <div class="col-md-6">
                <div class="card h-100 p-4 bg-light">
                    <h5 class="card-title mb-3"><i class="fa-solid fa-sliders text-primary me-2"></i><span id="t-ctrl-title">Interactive Dev Controls</span></h5>
                    <p class="text-muted small" id="t-ctrl-sub">Simulate status transitions, subscription expiration, and inbound Meta webhooks live in this environment.</p>

                    <div class="d-grid gap-2">
                        <button class="btn btn-outline-danger" onclick="toggleStatus('Expired')">
                            <i class="fa-solid fa-lock me-1"></i> <span id="t-btn-expire">Simulate Expiration (Lock Account & Block Dispatch)</span>
                        </button>
                        <button class="btn btn-outline-success" onclick="toggleStatus('Active')">
                            <i class="fa-solid fa-unlock me-1"></i> <span id="t-btn-restore">Restore Active Subscription</span>
                        </button>
                        <button class="btn btn-outline-primary" onclick="simulateIncomingWebhook()">
                            <i class="fa-solid fa-inbox me-1"></i> <span id="t-btn-webhook">Simulate Incoming Webhook Message</span>
                        </button>
                    </div>
                </div>
            </div>
        </div>

        <!-- Activity Logs Table -->
        <div class="card mt-4 p-4">
            <h5 class="card-title mb-3"><i class="fa-solid fa-database me-2 text-primary"></i><span id="t-log-title">Recent Activity Logs (Real Database Persisted)</span></h5>
            <div class="table-responsive">
                <table class="table table-hover align-middle log-table">
                    <thead>
                        <tr>
                            <th id="th-dir">Direction</th>
                            <th id="th-sendrec">Sender / Receiver</th>
                            <th id="th-msg">Message Content</th>
                            <th id="th-sent">AI Sentiment Tone</th>
                            <th id="th-score">Lead Score</th>
                            <th id="th-esc">Escalation</th>
                            <th id="th-time">Timestamp</th>
                        </tr>
                    </thead>
                    <tbody id="logs-body">
                        <!-- Populated dynamically -->
                    </tbody>
                </table>
            </div>
        </div>
    </div>

    <!-- Modals -->
    <div class="modal fade" id="checkoutModal" tabindex="-1">
        <div class="modal-dialog">
            <div class="modal-content">
                <div class="modal-header bg-warning text-dark">
                    <h5 class="modal-title fw-bold"><i class="fa-solid fa-credit-card me-2"></i>Stripe Payment Checkout</h5>
                    <button type="button" class="btn-close" data-bs-dismiss="modal"></button>
                </div>
                <div class="modal-body">
                    <p>Select plan tier to upgrade or renew subscription for <strong id="modal-tenant-name">-</strong>:</p>
                    <div class="form-check mb-2">
                        <input class="form-check-input" type="radio" name="planChoice" id="planPro" value="Pro Plan" checked>
                        <label class="form-check-label fw-bold" for="planPro">Pro Plan (2,500 EGP/mo - 5,000 WhatsApp Msgs, 10 Users)</label>
                    </div>
                    <div class="form-check mb-3">
                        <input class="form-check-input" type="radio" name="planChoice" id="planEnterprise" value="Enterprise Plan">
                        <label class="form-check-label fw-bold" for="planEnterprise">Enterprise Plan (9,900 EGP/mo - 25,000 WhatsApp Msgs, 50 Users)</label>
                    </div>
                </div>
                <div class="modal-footer">
                    <button type="button" class="btn btn-secondary" data-bs-dismiss="modal">Cancel</button>
                    <button type="button" class="btn btn-success fw-bold" onclick="confirmStripeCheckout()"><i class="fa-solid fa-check me-1"></i> Complete Payment & Update DB</button>
                </div>
            </div>
        </div>
    </div>

    <!-- RAG Search Modal -->
    <div class="modal fade" id="ragModal" tabindex="-1">
        <div class="modal-dialog">
            <div class="modal-content">
                <div class="modal-header bg-primary text-white">
                    <h5 class="modal-title fw-bold"><i class="fa-solid fa-brain me-2"></i>AI Knowledge Base RAG Search</h5>
                    <button type="button" class="btn-close btn-close-white" data-bs-dismiss="modal"></button>
                </div>
                <div class="modal-body">
                    <p class="small text-muted mb-3">Type a question to query real knowledge documents stored for your tenant:</p>
                    <div class="input-group mb-3">
                        <input type="text" id="rag-query-input" class="form-control" value="What is the price of Pro plan?" placeholder="Query knowledge base...">
                        <button class="btn btn-primary" type="button" onclick="runRagQuery()"><i class="fa-solid fa-magnifying-glass me-1"></i> Search RAG DB</button>
                    </div>
                    <div id="rag-result" class="mt-3"></div>
                </div>
                <div class="modal-footer">
                    <button type="button" class="btn btn-secondary" data-bs-dismiss="modal">Close</button>
                </div>
            </div>
        </div>
    </div>

    <!-- Interactive Buttons Modal -->
    <div class="modal fade" id="interactiveModal" tabindex="-1">
        <div class="modal-dialog">
            <div class="modal-content">
                <div class="modal-header bg-success text-white">
                    <h5 class="modal-title fw-bold"><i class="fa-solid fa-layer-group me-2"></i>Send Meta Interactive Quick Reply Buttons</h5>
                    <button type="button" class="btn-close btn-close-white" data-bs-dismiss="modal"></button>
                </div>
                <div class="modal-body">
                    <div class="mb-3">
                        <label class="form-label fw-bold">Recipient Number</label>
                        <input type="text" id="btn-recipient" class="form-control" value="+19876543210">
                    </div>
                    <div class="mb-3">
                        <label class="form-label fw-bold">Body Text</label>
                        <textarea id="btn-body" class="form-control" rows="2">How can our support team assist you today?</textarea>
                    </div>
                    <div class="mb-3">
                        <label class="form-label fw-bold">Button Options (Comma Separated)</label>
                        <input type="text" id="btn-options" class="form-control" value="Order Status, Pricing Info, Talk to Agent">
                    </div>
                </div>
                <div class="modal-footer">
                    <button type="button" class="btn btn-secondary" data-bs-dismiss="modal">Cancel</button>
                    <button type="button" class="btn btn-success fw-bold" onclick="dispatchInteractiveButtons()"><i class="fa-solid fa-paper-plane me-1"></i> Send Quick Buttons</button>
                </div>
            </div>
        </div>
    </div>

    <!-- Meta API Settings Modal -->
    <div class="modal fade" id="metaSettingsModal" tabindex="-1">
        <div class="modal-dialog">
            <div class="modal-content">
                <div class="modal-header bg-primary text-white">
                    <h5 class="modal-title fw-bold"><i class="fa-solid fa-key me-2"></i>Configure Meta WhatsApp API Credentials</h5>
                    <button type="button" class="btn-close btn-close-white" data-bs-dismiss="modal"></button>
                </div>
                <div class="modal-body">
                    <p class="small text-muted mb-3">Connect your tenant's custom Meta WhatsApp Cloud API credentials for direct dispatches:</p>
                    <div id="meta-save-alert" class="alert d-none small"></div>
                    <form id="meta-settings-form">
                        <div class="mb-3">
                            <label class="form-label fw-bold">WhatsApp Phone Number</label>
                            <input type="text" id="meta-number" class="form-control" placeholder="+201000000000">
                        </div>
                        <div class="mb-3">
                            <label class="form-label fw-bold">Meta Access Token</label>
                            <input type="password" id="meta-token" class="form-control" placeholder="EAA...">
                        </div>
                        <div class="mb-3">
                            <label class="form-label fw-bold">Phone Number ID</label>
                            <input type="text" id="meta-from-id" class="form-control" placeholder="109283746501928">
                        </div>
                        <div class="mb-3">
                            <label class="form-label fw-bold">API Base URL</label>
                            <input type="text" id="meta-api-url" class="form-control" value="https://graph.facebook.com/v18.0">
                        </div>
                        <button type="submit" class="btn btn-primary w-100 fw-bold"><i class="fa-solid fa-floppy-disk me-1"></i> Save Meta Credentials</button>
                    </form>
                </div>
            </div>
        </div>
    </div>

    <!-- Help Modal -->
    <div class="modal fade" id="helpModal" tabindex="-1">
        <div class="modal-dialog modal-lg">
            <div class="modal-content">
                <div class="modal-header bg-dark text-white">
                    <h5 class="modal-title fw-bold"><i class="fa-solid fa-circle-info text-info me-2"></i>Platform Guide & Help Center</h5>
                    <button type="button" class="btn-close btn-close-white" data-bs-dismiss="modal"></button>
                </div>
                <div class="modal-body p-4">
                    <ul class="nav nav-pills mb-3 border-bottom pb-2" id="helpTabs">
                        <li class="nav-item"><button class="nav-link active fw-bold" data-bs-toggle="pill" data-bs-target="#help-overview">🚀 Overview</button></li>
                        <li class="nav-item"><button class="nav-link fw-bold" data-bs-toggle="pill" data-bs-target="#help-billing">💳 Plans & Quotas</button></li>
                        <li class="nav-item"><button class="nav-link fw-bold" data-bs-toggle="pill" data-bs-target="#help-ai">🤖 AI & Auto-Bot</button></li>
                        <li class="nav-item"><button class="nav-link fw-bold" data-bs-toggle="pill" data-bs-target="#help-inbox">💬 Live Inbox</button></li>
                    </ul>
                    <div class="tab-content p-2">
                        <div class="tab-pane fade show active" id="help-overview">
                            <h5>Welcome to Frappe SaaS Core Super-Tool</h5>
                            <p class="text-muted">Multi-tenant customer communication platform with complete data isolation.</p>
                        </div>
                        <div class="tab-pane fade" id="help-billing">
                            <h5>Subscriptions & Plans</h5>
                            <p class="text-muted">Upgrade or renew your subscription tier in Egyptian Pounds (EGP).</p>
                        </div>
                        <div class="tab-pane fade" id="help-ai">
                            <h5>AI Knowledge Base RAG</h5>
                            <p class="text-muted">Instant customer replies based on company FAQs and documents.</p>
                        </div>
                        <div class="tab-pane fade" id="help-inbox">
                            <h5>Multi-Agent Live Support Inbox</h5>
                            <p class="text-muted">Human support team takeover and lead priority scoring.</p>
                        </div>
                    </div>
                </div>
                <div class="modal-footer"><button class="btn btn-secondary" data-bs-dismiss="modal">Close</button></div>
            </div>
        </div>
    </div>

    <script src="https://code.jquery.com/jquery-3.6.0.min.js"></script>
    <script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/js/bootstrap.bundle.min.js"></script>
    <script>
        let checkoutModalObj, ragModalObj, interactiveModalObj, helpModalObj, metaModalObj;
        let currentTenantCompany = "";
        let currentLang = localStorage.getItem('tenant_lang') || "en";

        const i18n = {
            en: {
                brand: "Frappe SaaS Core Portal",
                toggle_btn: "العربية",
                meta_btn: "Meta API Settings",
                help: "Help & Guide",
                inbox: "Live Support Inbox",
                admin_btn: "Admin Desk",
                upgrade: "Upgrade Plan",
                logout: "Logout",
                sub_active: "<strong>Subscription Active</strong> - Your isolated tenant workspace is in good standing.",
                sub_expired: "<strong>Subscription EXPIRED</strong> - User accounts locked and dispatches blocked. Please renew.",
                plan_label: "CURRENT PLAN",
                monthly_badge: "Monthly",
                usage_label: "WHATSAPP USAGE",
                users_label: "MAX USERS",
                allowed_sub: "accounts allowed",
                expiry_label: "EXPIRATION DATE",
                card1_title: "AI Knowledge RAG",
                card1_btn: "Query KB",
                card1_sub: "Upload company docs for instant vector search bot replies.",
                card2_title: "Voice Transcriber",
                card2_btn: "Voice Test",
                card2_sub: "Whisper AI transcribes audio notes into searchable text.",
                card3_title: "Sentiment & Score",
                card3_badge: "AI Active",
                card3_sub: "Classifies tone & scores lead purchase intent (1-100).",
                card4_title: "Interactive Buttons",
                card4_btn: "Buttons",
                card4_sub: "Send Meta Quick Reply buttons and List Menus.",
                send_title: "Send WhatsApp Message",
                recip_label: "Recipient Number",
                msg_label: "Message Content",
                send_btn: "Send via Meta API",
                ctrl_title: "Interactive Dev Controls",
                ctrl_sub: "Simulate status transitions, subscription expiration, and inbound Meta webhooks live in this environment.",
                btn_expire: "Simulate Expiration (Lock Account & Block Dispatch)",
                btn_restore: "Restore Active Subscription",
                btn_webhook: "Simulate Incoming Webhook Message",
                log_title: "Recent Activity Logs (Real Database Persisted)",
                th_dir: "Direction",
                th_sendrec: "Sender / Receiver",
                th_msg: "Message Content",
                th_sent: "AI Sentiment Tone",
                th_score: "Lead Score",
                th_esc: "Escalation",
                th_time: "Timestamp",
                dir_outgoing: "Outgoing",
                dir_incoming: "Incoming",
                sent_urgent: "Urgent",
                sent_intent: "High Purchase Intent",
                sent_neutral: "Neutral",
                esc_yes: "Escalated",
                esc_no: "AI Bot"
            },
            ar: {
                brand: "منصة فريفي لإدارة الواتساب",
                toggle_btn: "English",
                meta_btn: "إعدادات Meta API",
                help: "المساعدة والدليل",
                inbox: "صندوق الدعم المباشر",
                admin_btn: "لوحة المدير",
                upgrade: "ترقية الخطة",
                logout: "تسجيل الخروج",
                sub_active: "<strong>الاشتراك نشط</strong> - مساحة العمل الخاصة بشركتك تعمل بشكل ممتاز.",
                sub_expired: "<strong>اشتراكك منتهي</strong> - الحسابات محظورة والإرسال متوقف. يرجى التجديد.",
                plan_label: "الخطة الحالية",
                monthly_badge: "شهرياً",
                usage_label: "استهلاك الواتساب",
                users_label: "الحد الأقصى للمستخدمين",
                allowed_sub: "حسابات مسموحة",
                expiry_label: "تاريخ الانتهاء",
                card1_title: "الذكاء الاصطناعي RAG",
                card1_btn: "بحث البيانات",
                card1_sub: "إجابة الاستفسارات تلقائياً عبر مستندات الشركة.",
                card2_title: "محول البصمات الصوتية",
                card2_btn: "اختبار صوتي",
                card2_sub: "محرك Whisper لتحويل الرسائل الصوتية لنصوص.",
                card3_title: "تحليل المشاعر والعملاء",
                card3_badge: "مُفعل",
                card3_sub: "تصنيف نبرة الموقف وتقييم العميل (1-100).",
                card4_title: "الأزرار التفاعلية",
                card4_btn: "أزرار جديدة",
                card4_sub: "إرسال أزرار خيارات سريعة وقوائم Meta تفاعلية.",
                send_title: "إرسال رسالة واتساب",
                recip_label: "رقم المستقبل",
                msg_label: "محتوى الرسالة",
                send_btn: "إرسال عبر Meta API",
                ctrl_title: "خيارات التجربة والاختبار",
                ctrl_sub: "تجربة انتهاء الاشتراك، حظر الحسابات، واستقبال الويب هوك مباشرة.",
                btn_expire: "محاكاة انتهاء الاشتراك (حظر الإرسال)",
                btn_restore: "إعادة تفعيل الاشتراك",
                btn_webhook: "محاكاة استقبال رسالة واردة",
                log_title: "سجل الرسائل والأحداث (قاعدة بيانات معزولة)",
                th_dir: "الاتجاه",
                th_sendrec: "المرسل / المستقبل",
                th_msg: "محتوى الرسالة",
                th_sent: "نبرة الموقف",
                th_score: "درجة اهتمام العميل",
                th_esc: "التصعيد",
                th_time: "التاريخ والوقت",
                dir_outgoing: "صادر",
                dir_incoming: "وارد",
                sent_urgent: "عاجل",
                sent_intent: "شراء مؤكد",
                sent_neutral: "محايد",
                esc_yes: "مصعّد للبشر",
                esc_no: "روبوت الرد"
            }
        };

        $(document).ready(function() {
            checkoutModalObj = new bootstrap.Modal(document.getElementById('checkoutModal'));
            ragModalObj = new bootstrap.Modal(document.getElementById('ragModal'));
            interactiveModalObj = new bootstrap.Modal(document.getElementById('interactiveModal'));
            helpModalObj = new bootstrap.Modal(document.getElementById('helpModal'));
            metaModalObj = new bootstrap.Modal(document.getElementById('metaSettingsModal'));
            updatePageLanguage();
            loadDashboardData();
        });

        function openMetaSettingsModal() {
            metaModalObj.show();
        }

        $('#meta-settings-form').on('submit', function(e) {
            e.preventDefault();
            $('#meta-save-alert').addClass('d-none');
            let data = {
                company: currentTenantCompany,
                custom_whatsapp_number: $('#meta-number').val(),
                custom_whatsapp_token: $('#meta-token').val(),
                custom_whatsapp_from_id: $('#meta-from-id').val(),
                custom_whatsapp_api_url: $('#meta-api-url').val()
            };
            $.ajax({
                url: '/api/dev/update_meta_settings',
                type: 'POST',
                contentType: 'application/json',
                data: JSON.stringify(data),
                success: function(r) {
                    if (r.status === 'success') {
                        $('#meta-save-alert').removeClass('d-none alert-danger').addClass('alert-success').text(currentLang === 'ar' ? 'تم حفظ إعدادات Meta API بنجاح!' : 'Meta API Credentials Saved Successfully!');
                        setTimeout(function() { metaModalObj.hide(); }, 1200);
                    } else {
                        $('#meta-save-alert').removeClass('d-none alert-success').addClass('alert-danger').text(r.error || 'Failed to save');
                    }
                }
            });
        });

        function toggleLanguage() {
            currentLang = (currentLang === "en") ? "ar" : "en";
            updatePageLanguage();
            loadDashboardData();
        }

        function updatePageLanguage() {
            localStorage.setItem('tenant_lang', currentLang);
            let t = i18n[currentLang];
            if(currentLang === "ar") {
                $('#html-doc').attr('dir', 'rtl').attr('lang', 'ar');
                $('#bs-css').attr('href', 'https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.rtl.min.css');
            } else {
                $('#html-doc').attr('dir', 'ltr').attr('lang', 'en');
                $('#bs-css').attr('href', 'https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css');
            }

            $('#t-brand').text(t.brand);
            $('#lang-toggle-text').text(t.toggle_btn);
            $('#t-meta-btn').text(t.meta_btn);
            $('#t-help').text(t.help);
            $('#t-inbox').text(t.inbox);
            $('#t-inbox-link').attr('href', '/saas-inbox?lang=' + currentLang);
            $('#t-admin-btn').text(t.admin_btn);
            $('#btn-admin-desk').attr('onclick', "window.location.href='/saas-admin?lang=" + currentLang + "'");
            $('#t-upgrade').text(t.upgrade);
            $('#t-logout').text(t.logout);

            $('#t-plan-label').text(t.plan_label);
            $('#t-monthly-badge').text(t.monthly_badge);
            $('#t-usage-label').text(t.usage_label);
            $('#t-users-label').text(t.users_label);
            $('#t-allowed-sub').text(t.allowed_sub);
            $('#t-expiry-label').text(t.expiry_label);

            $('#t-card1-title').text(t.card1_title);
            $('#t-card1-btn').text(t.card1_btn);
            $('#t-card1-sub').text(t.card1_sub);
            $('#t-card2-title').text(t.card2_title);
            $('#t-card2-btn').text(t.card2_btn);
            $('#t-card2-sub').text(t.card2_sub);
            $('#t-card3-title').text(t.card3_title);
            $('#t-card3-badge').text(t.card3_badge);
            $('#t-card3-sub').text(t.card3_sub);
            $('#t-card4-title').text(t.card4_title);
            $('#t-card4-btn').text(t.card4_btn);
            $('#t-card4-sub').text(t.card4_sub);

            $('#t-send-title').text(t.send_title);
            $('#t-recip-label').text(t.recip_label);
            $('#t-msg-label').text(t.msg_label);
            $('#t-send-btn').text(t.send_btn);

            $('#t-ctrl-title').text(t.ctrl_title);
            $('#t-ctrl-sub').text(t.ctrl_sub);
            $('#t-btn-expire').text(t.btn_expire);
            $('#t-btn-restore').text(t.btn_restore);
            $('#t-btn-webhook').text(t.btn_webhook);

            $('#t-log-title').text(t.log_title);
            $('#th-dir').text(t.th_dir);
            $('#th-sendrec').text(t.th_sendrec);
            $('#th-msg').text(t.th_msg);
            $('#th-sent').text(t.th_sent);
            $('#th-score').text(t.th_score);
            $('#th-esc').text(t.th_esc);
            $('#th-time').text(t.th_time);
        }

        function openHelpModal() { helpModalObj.show(); }

        function loadDashboardData() {
            $.getJSON('/api/method/saas_core.api.get_client_dashboard_data', function(r) {
                if (r.error) {
                    window.location.href = '/login';
                    return;
                }
                let data = r.message;
                let t = i18n[currentLang];
                currentTenantCompany = data.company;
                $('#tenant-name, #modal-tenant-name').text(data.company);
                $('#plan-name').text(data.plan_name);
                $('#whatsapp-usage').text(`${data.sent_count} / ${data.limit}`);
                $('#max-users').text(data.max_users);
                $('#expiry-date').text(data.end_date);

                if (data.is_admin) {
                    $('#btn-admin-desk').removeClass('d-none');
                }

                let pct = Math.min(100, Math.round((data.sent_count / data.limit) * 100));
                $('#usage-bar').css('width', pct + '%');

                let alert = $('#subscription-status-alert');
                alert.removeClass('alert-success alert-danger alert-warning');
                if(data.status === 'Active') {
                    alert.addClass('alert-success').html(`<i class="fa-solid fa-circle-check me-2 fs-5"></i><div>${t.sub_active}</div>`);
                } else if(data.status === 'Expired') {
                    alert.addClass('alert-danger').html(`<i class="fa-solid fa-circle-xmark me-2 fs-5"></i><div>${t.sub_expired}</div>`);
                } else {
                    alert.addClass('alert-warning').html(`<i class="fa-solid fa-triangle-exclamation me-2 fs-5"></i><div>Subscription Status: ${data.status}</div>`);
                }

                let rows = '';
                data.messages.forEach(m => {
                    let dirText = m.direction === 'Outgoing' ? t.dir_outgoing : t.dir_incoming;
                    let dirBadge = m.direction === 'Outgoing' 
                        ? `<span class="badge bg-primary"><i class="fa-solid fa-arrow-up-right-from-square me-1"></i>${dirText}</span>`
                        : `<span class="badge bg-info text-dark"><i class="fa-solid fa-arrow-down-left-and-up-right-to-opposite me-1"></i>${dirText}</span>`;
                    
                    let sentimentText = m.sentiment === 'Urgent' ? t.sent_urgent : (m.sentiment === 'High Purchase Intent' ? t.sent_intent : t.sent_neutral);
                    let sentBadgeClass = m.sentiment === 'Urgent' ? 'bg-danger' : (m.sentiment === 'High Purchase Intent' ? 'bg-success' : 'bg-secondary');
                    let escBadge = m.is_escalated ? `<span class="badge bg-danger ms-1"><i class="fa-solid fa-user-gear me-1"></i>${t.esc_yes}</span>` : `<span class="badge bg-light text-dark ms-1">${t.esc_no}</span>`;

                    rows += `<tr>
                        <td>${dirBadge}</td>
                        <td><code>${m.sender}</code> ➔ <code>${m.receiver}</code></td>
                        <td>${m.text}</td>
                        <td><span class="badge ${sentBadgeClass}">${sentimentText}</span></td>
                        <td><strong>${m.lead_score || 50}/100</strong></td>
                        <td>${escBadge}</td>
                        <td class="text-muted small">${m.timestamp}</td>
                    </tr>`;
                });
                $('#logs-body').html(rows);
            });
        }

        $('#whatsapp-form').on('submit', function(e) {
            e.preventDefault();
            let rec = $('#recipient-num').val();
            let txt = $('#message-text').val();

            $.ajax({
                url: '/api/method/saas_core.whatsapp_integration.controller.send_whatsapp_message',
                type: 'POST',
                contentType: 'application/json',
                data: JSON.stringify({ receiver_number: rec, message_text: txt }),
                success: function(r) {
                    if (r.message.status === 'success') {
                        $('#send-result').html(`<div class="alert alert-success"><i class="fa-solid fa-check me-1"></i> ${currentLang === 'ar' ? 'تم الإرسال بنجاح! معرّف الرسالة: ' : 'Dispatch Success! Message ID: '}<code>${r.message.message_id}</code></div>`);
                    } else {
                        $('#send-result').html(`<div class="alert alert-danger"><i class="fa-solid fa-triangle-exclamation me-1"></i> ${r.message.error}</div>`);
                    }
                    loadDashboardData();
                }
            });
        });

        function toggleStatus(status) {
            $.post('/api/dev/toggle_status', JSON.stringify({ status: status }), function() {
                loadDashboardData();
            });
        }

        function simulateIncomingWebhook(txt) {
            let msgText = txt || (currentLang === 'ar' ? "أحتاج مساعدة عاجلة من فريق الدعم! " : "I need urgent human support for my account! ") + new Date().toLocaleTimeString();
            $.ajax({
                url: '/api/method/saas_core.api.receive_whatsapp_webhook',
                type: 'POST',
                contentType: 'application/json',
                data: JSON.stringify({
                    entry: [{
                        changes: [{
                            value: {
                                messages: [{ from: "+19876543210", text: { body: msgText } }],
                                metadata: { display_phone_number: "15550199" }
                            }
                        }]
                    }]
                }),
                success: function() {
                    loadDashboardData();
                }
            });
        }

        function simulateVoiceNote() {
            $.ajax({
                url: '/api/method/saas_core.api.receive_whatsapp_webhook',
                type: 'POST',
                contentType: 'application/json',
                data: JSON.stringify({
                    entry: [{
                        changes: [{
                            value: {
                                messages: [{ type: "audio", from: "+19876543210", audio: { id: "AUDIO_99812" } }],
                                metadata: { display_phone_number: "15550199" }
                            }
                        }]
                    }]
                }),
                success: function() {
                    loadDashboardData();
                }
            });
        }

        function openCheckoutModal(targetPlan) { checkoutModalObj.show(); }

        function confirmStripeCheckout() {
            let selected = $('input[name="planChoice"]:checked').val();
            $.ajax({
                url: '/api/method/saas_core.api.receive_stripe_webhook',
                type: 'POST',
                contentType: 'application/json',
                data: JSON.stringify({
                    type: "checkout.session.completed",
                    data: { object: { client_reference_id: currentTenantCompany, metadata: { tenant: currentTenantCompany, plan: selected } } }
                }),
                success: function() {
                    checkoutModalObj.hide();
                    loadDashboardData();
                }
            });
        }

        function openRagModal() { ragModalObj.show(); }

        function runRagQuery() {
            let q = $('#rag-query-input').val();
            $.ajax({
                url: '/api/method/saas_core.api.query_knowledge_base',
                type: 'POST',
                contentType: 'application/json',
                data: JSON.stringify({ company: currentTenantCompany, query_text: q }),
                success: function(r) {
                    let ans = r.message || (currentLang === 'ar' ? "لم يتم العثور على نتائج في قاعدة المعرفة." : "No matching knowledge document found.");
                    $('#rag-result').html(`<div class="alert alert-primary"><i class="fa-solid fa-brain me-2"></i><strong>AI Result:</strong> "${ans}"</div>`);
                }
            });
        }

        function openInteractiveModal() { interactiveModalObj.show(); }

        function dispatchInteractiveButtons() {
            let rec = $('#btn-recipient').val();
            let txt = $('#btn-body').val();
            let btns = $('#btn-options').val().split(',');

            $.ajax({
                url: '/api/method/saas_core.whatsapp_integration.controller.send_interactive_whatsapp_message',
                type: 'POST',
                contentType: 'application/json',
                data: JSON.stringify({ receiver_number: rec, body_text: txt, buttons_list: btns }),
                success: function() {
                    interactiveModalObj.hide();
                    loadDashboardData();
                }
            });
        }
    </script>
</body>
</html>
"""

class SaasDevHandler(http.server.BaseHTTPRequestHandler):
    def get_cookies(self):
        cookie_hdr = self.headers.get("Cookie", "")
        cookies = {}
        for item in cookie_hdr.split(";"):
            if "=" in item:
                k, v = item.strip().split("=", 1)
                cookies[k] = v
        return cookies

    def get_session(self):
        cookies = self.get_cookies()
        sid = cookies.get("sid")
        if not sid:
            return None
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute("SELECT user_email, role, company FROM tabSaasSession WHERE sid = ?", (sid,))
        row = cursor.fetchone()
        conn.close()
        if row:
            return {"user": row["user_email"], "role": row["role"], "company": row["company"]}
        return None

    def redirect(self, location):
        self.send_response(302)
        self.send_header("Location", location)
        self.end_headers()

    def do_HEAD(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in ["/health", "/system_stats", "/ping"]:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status": "ok"}')
            return

        sess = self.get_session()

        if parsed.path == "/login":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(LOGIN_HTML.encode("utf-8"))
            return

        elif parsed.path == "/saas-signup":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(SIGNUP_HTML.encode("utf-8"))
            return

        elif parsed.path == "/logout":
            cookies = self.get_cookies()
            sid = cookies.get("sid")
            if sid:
                conn = get_db()
                cursor = conn.cursor()
                cursor.execute("DELETE FROM tabSaasSession WHERE sid = ?", (sid,))
                conn.commit()
                conn.close()
            self.send_response(302)
            self.send_header("Set-Cookie", "sid=deleted; path=/; expires=Thu, 01 Jan 1970 00:00:00 GMT")
            self.send_header("Location", "/login")
            self.end_headers()
            return

        if not sess:
            self.redirect("/login")
            return

        if parsed.path in ["/", "/saas-dashboard"]:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(DASHBOARD_TEMPLATE.encode("utf-8"))

        elif parsed.path == "/saas-admin":
            if sess["role"] != "System Manager":
                self.send_response(403)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write("<h2 dir='rtl'>403 - هذه اللوحة مخصصة حصرياً لمدير النظام (admin)</h2><p dir='rtl'><a href='/saas-dashboard'>العودة إلى لوحة الشركة</a></p>".encode("utf-8"))
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(ADMIN_HTML.encode("utf-8"))

        elif parsed.path == "/saas-inbox":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            with open(os.path.join(os.path.dirname(__file__), "..", "templates", "pages", "saas_inbox.html"), "r", encoding="utf-8") as f:
                content = f.read()
            content = content.replace('{% extends "templates/web.html" %}', '').replace('{% block content %}', '').replace('{% endblock %}', '')
            html_inbox = f"""<!DOCTYPE html><html lang="en" dir="ltr" id="inbox-html"><head><meta charset="UTF-8"><title>Live Support Inbox</title>
            <link id="inbox-bs-css" href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
            <link href="https://fonts.googleapis.com/css2?family=Cairo:wght@400;600;700;800&family=Inter:wght@400;600;700&display=swap" rel="stylesheet">
            <link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css">
            <style>body{{ font-family: 'Inter', 'Cairo', system-ui, sans-serif; }}</style>
            <script src="https://code.jquery.com/jquery-3.6.0.min.js"></script>
            <script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/js/bootstrap.bundle.min.js"></script>
            <script>var frappe = {{ ready: function(fn){{ $(document).ready(fn); }}, call: function(opts){{ $.ajax({{ url: '/api/method/' + opts.method, type: 'POST', contentType: 'application/json', data: JSON.stringify(opts.args || {{}}), success: function(r){{ if(opts.callback) opts.callback(r); }} }}); }} }};</script>
            </head><body>
            <nav class="navbar navbar-dark bg-dark mb-3">
                <div class="container d-flex justify-content-between align-items-center">
                    <div>
                        <a class="navbar-brand me-3" href="/saas-dashboard" id="inbox-back-btn"><i class="fa-solid fa-arrow-left me-1"></i> Return to Dashboard</a>
                        <span class="text-white fw-bold"><i class="fa-solid fa-headset me-2"></i><span id="inbox-title">Live Support Inbox</span></span>
                    </div>
                    <button class="btn btn-sm btn-outline-warning fw-bold" onclick="toggleInboxLang()"><i class="fa-solid fa-globe me-1"></i> <span id="inbox-lang-btn">العربية</span></button>
                </div>
            </nav>
            {content}
            </body></html>"""
            self.wfile.write(html_inbox.encode("utf-8"))

        elif parsed.path == "/api/method/saas_core.api.get_client_dashboard_data":
            try:
                company = sess["company"]
                conn = get_db()
                c = conn.cursor()
                
                if not company and sess["role"] == "System Manager":
                    c.execute("SELECT name FROM tabCompany LIMIT 1")
                    row = c.fetchone()
                    company = row["name"] if row else "Acme Corp"

                c.execute("SELECT tenant, plan, start_date, end_date, status FROM tabSaaSSubscription WHERE tenant = ?", (company,))
                sub = c.fetchone()
                if not sub:
                    sub = {"tenant": company, "plan": "Pro Plan", "end_date": "2026-12-31", "status": "Active"}
                
                c.execute("SELECT whatsapp_limit, max_users FROM tabSaaSPlan WHERE plan_name = ?", (sub["plan"],))
                plan = c.fetchone() or {"whatsapp_limit": 5000, "max_users": 10}
                
                c.execute("SELECT COUNT(*) FROM tabWhatsAppMessage WHERE company = ? AND direction = 'Outgoing'", (company,))
                sent_count = c.fetchone()[0]

                c.execute("SELECT direction, sender_number AS sender, receiver_number AS receiver, message_text AS text, status, timestamp, sentiment, lead_score, is_escalated FROM tabWhatsAppMessage WHERE company = ? ORDER BY name DESC LIMIT 20", (company,))
                messages = [dict(r) for r in c.fetchall()]
                conn.close()

                resp_data = json.dumps({
                    "message": {
                        "company": company,
                        "plan_name": sub["plan"],
                        "limit": plan["whatsapp_limit"],
                        "max_users": plan["max_users"],
                        "sent_count": sent_count,
                        "end_date": sub["end_date"],
                        "status": sub["status"],
                        "is_admin": (sess["role"] == "System Manager"),
                        "messages": messages
                    }
                }).encode("utf-8")

                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp_data)))
                self.end_headers()
                self.wfile.write(resp_data)
            except Exception as e:
                err_data = json.dumps({"error": str(e)}).encode("utf-8")
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err_data)))
                self.end_headers()
                self.wfile.write(err_data)

        elif parsed.path == "/api/dev/admin_data":
            if sess["role"] != "System Manager":
                self.send_response(403)
                self.end_headers()
                self.wfile.write(json.dumps({"error": "Forbidden"}).encode("utf-8"))
                return

            conn = get_db()
            c = conn.cursor()
            c.execute("SELECT COUNT(*) FROM tabCompany")
            total_tenants = c.fetchone()[0]

            c.execute("SELECT COUNT(*) FROM tabSaaSSubscription WHERE status = 'Active'")
            active_subs = c.fetchone()[0]

            c.execute("SELECT c.name AS company_name, c.email, s.plan, s.status, s.end_date FROM tabCompany c LEFT JOIN tabSaaSSubscription s ON c.name = s.tenant")
            tenants = [dict(r) for r in c.fetchall()]
            conn.close()

            mrr = active_subs * 2500
            resp_data = json.dumps({
                "message": {
                    "total_tenants": total_tenants,
                    "active_subs": active_subs,
                    "mrr": mrr,
                    "tenants": tenants
                }
            }).encode("utf-8")

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp_data)))
            self.end_headers()
            self.wfile.write(resp_data)

        else:
            self.send_error(404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
        conn = get_db()
        cursor = conn.cursor()

        if parsed.path == "/api/dev/login":
            username = body.get("username", "").strip()
            password = body.get("password", "").strip()

            cursor.execute("SELECT name, email, password, user_type FROM tabUser WHERE (name = ? OR email = ?) AND password = ? AND enabled = 1", (username, username, password))
            user_row = cursor.fetchone()

            if user_row:
                user_email = user_row["email"]
                role = user_row["user_type"]

                cursor.execute("SELECT for_value FROM tabUserPermission WHERE \"user\" = ? AND allow = 'Company'", (user_email,))
                perm_row = cursor.fetchone()
                company = perm_row["for_value"] if perm_row else ("Acme Corp" if role == "System Manager" else "")

                sid = str(uuid.uuid4())
                cursor.execute(
                    "INSERT INTO tabSaasSession (sid, user_email, role, company, created_at) VALUES (?, ?, ?, ?, ?)",
                    (sid, user_email, role, company, datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                )
                conn.commit()

                redirect_url = "/saas-dashboard"
                resp_data = json.dumps({"status": "success", "redirect": redirect_url}).encode("utf-8")

                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Set-Cookie", f"sid={sid}; path=/; HttpOnly")
                self.send_header("Content-Length", str(len(resp_data)))
                self.end_headers()
                self.wfile.write(resp_data)
                conn.close()
                return
            else:
                resp_data = json.dumps({"status": "failed", "error": "اسم المستخدم أو كلمة المرور غير صحيحة"}).encode("utf-8")
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp_data)))
                self.end_headers()
                self.wfile.write(resp_data)

            conn.close()
            return

        elif parsed.path == "/api/method/saas_core.api.register_tenant":
            company_name = body.get("company_name", "").strip()
            full_name = body.get("full_name", "").strip()
            email = body.get("email", "").strip()
            password = body.get("password", "").strip()
            plan_name = body.get("plan_name", "Trial Plan")

            if not company_name or not email or not password:
                resp_data = json.dumps({"status": "failed", "error": "اسم الشركة والبريد الإلكتروني وكلمة المرور مطلوبة"}).encode("utf-8")
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp_data)))
                self.end_headers()
                self.wfile.write(resp_data)
                conn.close()
                return

            cursor.execute("SELECT COUNT(*) FROM tabCompany WHERE name = ?", (company_name,))
            if cursor.fetchone()[0] > 0:
                resp_data = json.dumps({"status": "failed", "error": f"الشركة '{company_name}' مسجلة بالفعل."}).encode("utf-8")
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp_data)))
                self.end_headers()
                self.wfile.write(resp_data)
                conn.close()
                return

            first_name = full_name.split(" ")[0] if full_name else email.split("@")[0]
            last_name = " ".join(full_name.split(" ")[1:]) if full_name and len(full_name.split(" ")) > 1 else ""

            cursor.execute("INSERT INTO tabCompany VALUES (?, ?, ?, '15550999', NULL, NULL, NULL)", (company_name, company_name, email))
            cursor.execute("INSERT INTO tabUser VALUES (?, ?, ?, ?, ?, 'Website User', 1)", (email, email, password, first_name, last_name))
            cursor.execute("INSERT INTO tabUserPermission (\"user\", allow, for_value) VALUES (?, 'Company', ?)", (email, company_name))

            end_d = (datetime.now() + timedelta(days=14 if plan_name == "Trial Plan" else 30)).strftime("%Y-%m-%d")
            sub_status = "Trial" if plan_name == "Trial Plan" else "Active"
            cursor.execute("INSERT INTO tabSaaSSubscription VALUES (?, ?, ?, ?, ?, ?, NULL)", (f"SUB-{company_name}-001", company_name, plan_name, datetime.now().strftime("%Y-%m-%d"), end_d, sub_status))
            
            conn.commit()
            conn.close()

            resp_data = json.dumps({"status": "success", "message": "تم تسجيل الشركة بنجاح!"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp_data)))
            self.end_headers()
            self.wfile.write(resp_data)
            return

        sess = self.get_session()
        company = sess["company"] if sess else "Acme Corp"

        if parsed.path in ["/api/method/saas_core.whatsapp_integration.controller.send_whatsapp_message", "/api/method/saas_core.whatsapp_integration.controller.send_interactive_whatsapp_message"]:
            cursor.execute("SELECT status FROM tabSaaSSubscription WHERE tenant = ?", (company,))
            sub_row = cursor.fetchone()
            
            if sub_row and sub_row["status"] == "Expired":
                resp = {"message": {"status": "failed", "error": "اشتراكك منتهي. تم حظر إرسال الرسائل."}}
            else:
                receiver = body.get("receiver_number", "+1000000000")
                txt = body.get("message_text") or body.get("body_text", "")
                if body.get("buttons_list"):
                    txt += f" [BUTTONS: {', '.join(body.get('buttons_list'))}]"
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                cursor.execute("INSERT INTO tabWhatsAppMessage (company, direction, sender_number, receiver_number, message_text, status, timestamp, sentiment, lead_score) VALUES (?, 'Outgoing', '15550199', ?, ?, 'Sent', ?, 'Neutral', 50)", (company, receiver, txt, now_str))
                conn.commit()

                resp = {"message": {"status": "success", "message_id": f"WAMID-{datetime.now().timestamp()}"}}

            conn.close()
            resp_data = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp_data)))
            self.end_headers()
            self.wfile.write(resp_data)

        elif parsed.path == "/api/method/saas_core.api.receive_whatsapp_webhook":
            entry = body.get("entry", [{}])[0]
            changes = entry.get("changes", [{}])[0]
            value = changes.get("value", {})
            messages = value.get("messages", [{}])
            if messages:
                m = messages[0]
                is_audio = m.get("type") in ["audio", "voice"]
                txt = f"[بصمة صوتية محوّلة]: استفسار بصوتي {datetime.now().strftime('%H:%M:%S')}" if is_audio else m.get("text", {}).get("body", "")
                
                sentiment = "Urgent" if any(w in txt.lower() for w in ["عاجل", "مساعدة", "غاضب", "موظف", "بشري"]) else ("High Purchase Intent" if any(w in txt.lower() for w in ["شراء", "سعر", "أسعار", "خطة"]) else "Neutral")
                score = 95 if sentiment == "Urgent" else (85 if sentiment == "High Purchase Intent" else 50)
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                cursor.execute("INSERT INTO tabWhatsAppMessage (company, direction, sender_number, receiver_number, message_text, status, timestamp, sentiment, lead_score, is_escalated) VALUES (?, 'Incoming', ?, '15550199', ?, 'Received', ?, ?, ?, ?)", (company, m.get("from", "+19876543210"), txt, now_str, sentiment, score, 1 if sentiment == "Urgent" else 0))
                
                cursor.execute("SELECT trigger_keyword, reply_text FROM tabWhatsAppAutoResponder WHERE company = ? AND is_active = 1", (company,))
                rows = cursor.fetchall()
                txt_lower = txt.lower()
                matched_row = next((r for r in rows if (r["trigger_keyword"] or "").lower() in txt_lower), None)
                if matched_row:
                    cursor.execute("INSERT INTO tabWhatsAppMessage (company, direction, sender_number, receiver_number, message_text, status, timestamp, sentiment, lead_score) VALUES (?, 'Outgoing', '15550199', ?, ?, 'Sent', ?, 'Neutral', 50)", (company, m.get("from", "+19876543210"), f"[روبوت الرد]: {matched_row['reply_text']}", now_str))

                conn.commit()

            conn.close()
            resp_data = json.dumps({"status": "processed"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp_data)))
            self.end_headers()
            self.wfile.write(resp_data)

        elif parsed.path == "/api/method/saas_core.api.query_knowledge_base":
            q = (body.get("query_text") or "").lower()
            cursor.execute("SELECT document_title, content_text FROM tabTenantKnowledgeBase WHERE company = ? AND is_active = 1", (company,))
            rows = cursor.fetchall()
            match_ans = None
            for r in rows:
                if any(w in r["content_text"].lower() for w in q.split() if len(w) > 2):
                    match_ans = f"استناداً إلى مستند المعرفة '{r['document_title']}': {r['content_text']}"
                    break
            conn.close()

            resp_data = json.dumps({"message": match_ans}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp_data)))
            self.end_headers()
            self.wfile.write(resp_data)

        elif parsed.path == "/api/method/saas_core.api.get_live_conversations":
            cursor.execute("SELECT sender_number, receiver_number, message_text, direction, status, timestamp, sentiment, lead_score, is_escalated FROM tabWhatsAppMessage WHERE company = ? ORDER BY name DESC", (company,))
            messages = [dict(r) for r in cursor.fetchall()]
            conn.close()

            conversations = {}
            for m in messages:
                contact = m["sender_number"] if m["direction"] == "Incoming" else m["receiver_number"]
                if contact not in conversations:
                    conversations[contact] = {
                        "contact": contact,
                        "last_message": m["message_text"],
                        "timestamp": m["timestamp"],
                        "sentiment": m["sentiment"],
                        "lead_score": m["lead_score"],
                        "is_escalated": m["is_escalated"],
                        "message_history": []
                    }
                conversations[contact]["message_history"].append(m)

            resp_data = json.dumps({"message": {"company": company, "conversations": list(conversations.values())}}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp_data)))
            self.end_headers()
            self.wfile.write(resp_data)
            return

        elif parsed.path == "/api/method/saas_core.api.toggle_human_takeover":
            contact = body.get("sender_number")
            esc = body.get("is_escalated", 0)
            cursor.execute("UPDATE tabWhatsAppMessage SET is_escalated = ? WHERE company = ? AND (sender_number = ? OR receiver_number = ?)", (esc, company, contact, contact))
            conn.commit()
            conn.close()

            resp_data = json.dumps({"message": {"status": "success", "contact": contact, "is_escalated": esc}}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp_data)))
            self.end_headers()
            self.wfile.write(resp_data)
            return

        elif parsed.path == "/api/dev/update_meta_settings":
            comp = body.get("company") or company
            num = body.get("custom_whatsapp_number")
            token = body.get("custom_whatsapp_token")
            from_id = body.get("custom_whatsapp_from_id")
            api_url = body.get("custom_whatsapp_api_url") or "https://graph.facebook.com/v18.0"

            cursor.execute("""
                UPDATE tabCompany 
                SET custom_whatsapp_number = ?, custom_whatsapp_token = ?, custom_whatsapp_from_id = ?, custom_whatsapp_api_url = ? 
                WHERE name = ?
            """, (num, token, from_id, api_url, comp))
            conn.commit()
            conn.close()

            resp_data = json.dumps({"status": "success", "message": "Meta API Credentials updated!"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp_data)))
            self.end_headers()
            self.wfile.write(resp_data)
            return

        elif parsed.path == "/api/dev/toggle_status":
            st = body.get("status", "Active")
            cursor.execute("UPDATE tabSaaSSubscription SET status = ? WHERE tenant = ?", (st, company))
            conn.commit()
            conn.close()

            resp_data = json.dumps({"status": "ok"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp_data)))
            self.end_headers()
            self.wfile.write(resp_data)
        else:
            conn.close()
            self.send_error(404)

if __name__ == "__main__":
    with socketserver.TCPServer(("", PORT), SaasDevHandler) as httpd:
        print(f"[INFO] Arabic & English Multi-Tenant Server running on http://localhost:{PORT}/login")
        httpd.serve_forever()
