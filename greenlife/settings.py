import os
from pathlib import Path
BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = os.getenv('SECRET_KEY', 'dev-only-change-me')
DEBUG = os.getenv('DEBUG', '0') == '1'
EXECUTIVE_USERNAMES = {x.strip().lower() for x in os.getenv('EXECUTIVE_USERNAMES', 'drjavaherian').split(',') if x.strip()}
# Confirmed executive account for the finance pilot; retain env-provided usernames.
EXECUTIVE_USERNAMES.add('admin')
# Explicit account grants only, do not infer from title/role or superuser status.
PAYROLL_OWNER_USERNAMES={x.strip().lower() for x in os.getenv('PAYROLL_OWNER_USERNAMES','').split(',') if x.strip()}
# Private externally managed effective-dated clinical candidate policy; no source defaults.
PAYROLL_CLINICAL_RATE_POLICY_JSON=os.getenv('PAYROLL_CLINICAL_RATE_POLICY_JSON','')
PAYROLL_VIEW_USERNAMES={x.strip().lower() for x in os.getenv('PAYROLL_VIEW_USERNAMES','').split(',') if x.strip()}
PAYROLL_MANAGE_USERNAMES={x.strip().lower() for x in os.getenv('PAYROLL_MANAGE_USERNAMES','').split(',') if x.strip()}
# Separate, explicit bank-instruction and legacy finalization grants; no automatic role access.
PAYROLL_BANK_EXPORT_USERNAMES={x.strip().lower() for x in os.getenv('PAYROLL_BANK_EXPORT_USERNAMES','').split(',') if x.strip()}
PAYROLL_FINALIZE_USERNAMES={x.strip().lower() for x in os.getenv('PAYROLL_FINALIZE_USERNAMES','').split(',') if x.strip()}
SMS_SHORT_BASE_URL = os.getenv('SMS_SHORT_BASE_URL', '').rstrip('/')
LAN_MODE = os.getenv('LAN_MODE', '0') == '1'
# Only for the dedicated Afseriyeh wall display; never enable on public app.
CALL_CENTER_DISPLAY_NETWORKS = os.getenv('CALL_CENTER_DISPLAY_NETWORKS', '192.168.40.0/24,127.0.0.1/32')
# Off unless the owner enables specific branch IDs. Already enrolled visits
# keep their per-visit preparation snapshot if this setting is later changed.
CLINICAL_VISIT_PREP_BRANCH_IDS = frozenset(
    int(token) for raw in os.getenv('CLINICAL_VISIT_PREP_BRANCH_IDS', '').split(',')
    if (token := raw.strip()).isascii() and token.isdecimal() and len(token) <= 10
)
_WEAK_SECRET_KEYS = {
    '',
    'change-me',
    'dev-only-change-me',
    'replace-with-a-long-random-value',
    'replace-with-a-long-random-value-generated-on-the-server',
}
if not DEBUG and SECRET_KEY in _WEAK_SECRET_KEYS:
    raise RuntimeError('A strong SECRET_KEY is required when DEBUG=0')
ALLOWED_HOSTS = [x.strip() for x in os.getenv('ALLOWED_HOSTS','localhost,127.0.0.1').split(',') if x.strip()]
# Requests can reach Django through the public reverse proxy or directly from the
# production/LAN proxy during health checks. Keep these infrastructure hosts
# accepted even if an older server-owned .env is restored during rollback.
for _host in ('staff.greenlifeclinics.com','app.greenlifeclinics.com','.greenlifeclinics.com','localhost','127.0.0.1','192.168.40.96'):
    if _host not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(_host)
CSRF_TRUSTED_ORIGINS = [x.strip() for x in os.getenv('CSRF_TRUSTED_ORIGINS','').split(',') if x.strip()]
for _origin in ('https://staff.greenlifeclinics.com','https://app.greenlifeclinics.com','https://crm.greenlifeclinics.com'):
    if _origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(_origin)
CSRF_FAILURE_VIEW = 'core.security_views.csrf_failure'
INSTALLED_APPS = ['django.contrib.admin','django.contrib.auth','django.contrib.contenttypes','django.contrib.sessions','django.contrib.messages','django.contrib.staticfiles','core','core.phone_lock','inbound','public_network','intake','payments','recruitment','schools']
MIDDLEWARE = ['django.middleware.security.SecurityMiddleware','whitenoise.middleware.WhiteNoiseMiddleware','django.contrib.sessions.middleware.SessionMiddleware','django.middleware.common.CommonMiddleware','core.customer_csrf.CustomerCsrfMiddleware','django.middleware.csrf.CsrfViewMiddleware','django.contrib.auth.middleware.AuthenticationMiddleware','core.phone_lock.gate.Relock',
    'core.language_workspace.StaffLanguageMiddleware','core.country_workspace.CountryWorkspaceMiddleware','core.localized_response.StaticUiLocalizationMiddleware','core.call_center_views.CallCenterCallTrackingMiddleware','public_network.middleware.PublicNetworkMemberMiddleware','core.audit.AuditLogMiddleware','django.contrib.messages.middleware.MessageMiddleware','django.middleware.clickjacking.XFrameOptionsMiddleware']

# This escape hatch is restricted to DEBUG mode and can never disable CSRF in production.
if DEBUG and os.getenv('DISABLE_CSRF', '0') == '1':
    MIDDLEWARE = [m for m in MIDDLEWARE if m not in ('core.customer_csrf.CustomerCsrfMiddleware', 'django.middleware.csrf.CsrfViewMiddleware')]

# Public production remains HTTPS-only. A dedicated LAN container can explicitly
# enable LAN_MODE=1; it uses separate cookie names and permits HTTP only inside
# the private call-center network. CSRF middleware stays enabled in both modes.
if LAN_MODE:
    CSRF_COOKIE_SECURE = False
    SESSION_COOKIE_SECURE = False
    CSRF_COOKIE_NAME = 'greenlife_lan_csrftoken'
    SESSION_COOKIE_NAME = 'greenlife_lan_sessionid'
else:
    CSRF_COOKIE_SECURE = not DEBUG or os.getenv('CSRF_COOKIE_SECURE', '0') == '1'
    SESSION_COOKIE_SECURE = not DEBUG or os.getenv('SESSION_COOKIE_SECURE', '0') == '1'

ROOT_URLCONF='greenlife.urls'
TEMPLATES=[{'BACKEND':'django.template.backends.django.DjangoTemplates','DIRS':[BASE_DIR/'templates'],'APP_DIRS':True,'OPTIONS':{'context_processors':['django.template.context_processors.request','django.contrib.auth.context_processors.auth','django.contrib.messages.context_processors.messages','core.context_processors.executive_access','core.context_processors.call_center_flower_user','core.context_processors.country_workspace','core.context_processors.staff_language','core.context_processors.recruitment_access','schools.permissions.school_access']}}]
WSGI_APPLICATION='greenlife.wsgi.application'
DATABASES={'default':{'ENGINE':'django.db.backends.postgresql','NAME':os.getenv('POSTGRES_DB','greenlife'),'USER':os.getenv('POSTGRES_USER','greenlife'),'PASSWORD':os.getenv('POSTGRES_PASSWORD','change-me'),'HOST':os.getenv('POSTGRES_HOST','db'),'PORT':os.getenv('POSTGRES_PORT','5432')}}
AUTH_PASSWORD_VALIDATORS=[]
LANGUAGE_CODE='fa-ir'; TIME_ZONE='Asia/Tehran'; USE_I18N=True; USE_TZ=True
STATIC_URL='/static/'; STATIC_ROOT=BASE_DIR/'staticfiles'; STATICFILES_STORAGE='whitenoise.storage.CompressedManifestStaticFilesStorage'
MEDIA_URL='/media/'; MEDIA_ROOT=BASE_DIR/'media'
DEFAULT_AUTO_FIELD='django.db.models.BigAutoField'
LOGIN_URL='/login/'; LOGIN_REDIRECT_URL='/'; LOGOUT_REDIRECT_URL='/login/'
SECURE_PROXY_SSL_HEADER=('HTTP_X_FORWARDED_PROTO','https')
PUBLIC_BASE_URL = os.getenv('PUBLIC_BASE_URL','https://staff.greenlifeclinics.com').rstrip('/')

# Activate only after the nginx private photo path has been applied and reloaded.
BODY_PROGRESS_UPLOAD_ENABLED = os.getenv('BODY_PROGRESS_UPLOAD_ENABLED', '0') == '1'
# App-only pilot; never retroactively create surveys.
DEVICE_SESSION_SURVEY_ENABLED = os.getenv('DEVICE_SESSION_SURVEY_ENABLED', '0') == '1'
# Private JSON list of explicitly reviewed operator job titles; unset fails closed.
DEVICE_SURVEY_OPERATOR_JOB_TITLES_JSON = os.getenv('DEVICE_SURVEY_OPERATOR_JOB_TITLES_JSON', '')

# Resume combined flower sales scoring once the centers attribute sales to their referring flower.
CALL_CENTER_COMBINED_SALES_TARGET_ENABLED = os.getenv('CALL_CENTER_COMBINED_SALES_TARGET_ENABLED', '0') == '1'
# Owner approved the verified-receipt pilot; preserve earlier months unchanged.
CALL_CENTER_VERIFIED_TARGET_PILOT_ENABLED = os.getenv('CALL_CENTER_VERIFIED_TARGET_PILOT_ENABLED', '1') == '1'
CALL_CENTER_TEAM_DEPOSIT_GAUGES_ENABLED = os.getenv('CALL_CENTER_TEAM_DEPOSIT_GAUGES_ENABLED', '0') == '1'

# Canonical member app; keep Django CSRF verification on every write.
GREENLIFE_ME_URL = os.environ.get("GREENLIFE_ME_URL", "https://greenlife-me-preview.vercel.app/start/")
CSRF_TRUSTED_ORIGINS.append("https://greenlife-me-preview.vercel.app")

# Both review addresses belong to the GreenLife ME Vercel project. These
# additional hosts apply only to HTTPS customer routes.
ME_REVIEW_HOSTS = (
    "greenlife-me-review-rejimir.vercel.app",
    "greenlife-me-preview-l9fc2y2pg-rejimir.vercel.app",
)

# Optional staff user ID to disambiguate the distribution pump's attendance.
ANIMATED_PUMP_OPERATOR_ID = os.getenv('ANIMATED_PUMP_OPERATOR_ID', '')
# Separate from SMS, disabled on all environments unless explicitly configured.
CLINIC_FOLLOWUP_REMINDERS_ENABLED = os.getenv('CLINIC_FOLLOWUP_REMINDERS_ENABLED', '0') == '1'

# Owner-approved accounting cutover: preserve CRM receipts as history from
# 1405/10/01 and omit them from current revenue totals. Set 0 to roll back.
CRM_INCOME_ARCHIVE_ENABLED = os.getenv('CRM_INCOME_ARCHIVE_ENABLED', '1') == '1'
