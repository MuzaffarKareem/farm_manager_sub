from .owner import *  # noqa: F403
from .owner import INSTALLED_APPS

DEBUG = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
# Tests log in as the owner (needs CREATEDB, FR-T21); isolation tests switch to a restricted
# login with the restricted_login fixture.
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]

# Throwaway farm table used to prove the tenancy machinery before real models exist.
INSTALLED_APPS = [*INSTALLED_APPS, "tests.probe_app"]
