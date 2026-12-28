from pathlib import Path

import environ
import psycopg

from apps.farms.hosts import DynamicAllowedHosts

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env")

SECRET_KEY = env("DJANGO_SECRET_KEY", default="insecure-dev-key-change-me")
DEBUG = env.bool("DJANGO_DEBUG", default=False)

# Farm addresses are subdomains of these suffixes; the platform console has its own host(s).
# Fixed entries plus every farm address in the database (own domains work without a restart).
ALLOWED_HOSTS = DynamicAllowedHosts(
    env.list("DJANGO_ALLOWED_HOSTS", default=[".localhost", "testserver"])
)
# Number of reverse proxies we run in front of the app (0 = none). See apps/core/clientaddr.py.
TRUSTED_PROXY_COUNT = env.int("TRUSTED_PROXY_COUNT", default=0)
# Sign-in lock (FR-U-10): this many refusals inside the window lock that farm username, and that
# address, for as long as the count stays at the limit. Numbers are settings, not code.
SIGNIN_MAX_FAILURES = env.int("SIGNIN_MAX_FAILURES", default=5)
SIGNIN_WINDOW_MINUTES = env.int("SIGNIN_WINDOW_MINUTES", default=15)

# Throttling (apps/core/throttles.py): a signed-in person, and any one address, per period.
THROTTLE_USER_RATE = env("THROTTLE_USER_RATE", default="600/min")
THROTTLE_ADDRESS_RATE = env("THROTTLE_ADDRESS_RATE", default="1200/min")
if env("CACHE_URL", default=""):
    CACHES = {"default": env.cache("CACHE_URL")}

# Terms and privacy texts the operator supplies as plain files (apps/core/legal.py).
LEGAL_DIR = env("LEGAL_DIR", default=str(BASE_DIR / "legal"))

PLATFORM_HOSTS = env.list("PLATFORM_HOSTS", default=["platform.localhost"])
# Farms live at <label>.<suffix> (SRS 19.4). The suffix is the operator's wildcard domain.
FARM_DOMAIN_SUFFIX = env("FARM_DOMAIN_SUFFIX", default="localhost")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "apps.core",
    "apps.farms",
    "apps.accounts",
    "apps.audit",
    "apps.masters",
    "apps.cash",
    "apps.ledger",
    "apps.approvals",
    "apps.sales",
    "apps.payments",
    "apps.partners",
    "apps.expenses",
    "apps.purchases",
    "apps.returns",
    "apps.reports",
    "apps.operator",
    "apps.subscriptions",
    "apps.onboarding",
    "apps.console",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "apps.console.middleware.ServerErrorLogMiddleware",
    # Opens the one transaction per farm request and sets app.farm_id as its FIRST statement.
    "apps.farms.middleware.FarmMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.farms.middleware.FarmSessionMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

# The URLconf is chosen per request by FarmMiddleware (farm address vs platform address).
ROOT_URLCONF = "config.urls_farm"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env("DB_NAME", default="farm_ledger"),
        # Runtime login is the RESTRICTED fl_app: owns nothing, so RLS applies (FR-T5).
        # Migrations/setup use config.settings.owner.
        "USER": "fl_app",
        "PASSWORD": env("FL_APP_PASSWORD", default=""),
        "HOST": env("DB_HOST", default="localhost"),
        "PORT": env("DB_PORT", default="5432"),
        "OPTIONS": {
            # SRS rule 21: READ COMMITTED, set explicitly and tested.
            "isolation_level": psycopg.IsolationLevel.READ_COMMITTED,
        },
    }
}

# Roles and the restricted application login (see apps/core/db_roles.py).
DB_OWNER_ROLE = "fl_owner"
DB_APP_ROLE = "fl_app"

AUTH_USER_MODEL = "accounts.Person"
AUTHENTICATION_BACKENDS = ["apps.accounts.backends.MembershipBackend"]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_THROTTLE_CLASSES": [
        "apps.core.throttles.SignedInThrottle",
        "apps.core.throttles.AddressThrottle",
    ],
}

LANGUAGE_CODE = "en"
# Fallback only; each farm request activates the farm's own time zone (FR-T16).
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True

STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Host-only cookies: no SESSION_COOKIE_DOMAIN (FR-T11).
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
