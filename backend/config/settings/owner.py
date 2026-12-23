"""Settings for migrations and database setup: logs in as the table owner (fl_owner).

Never used to serve requests. manage.py picks this module for migrate/makemigrations/setup.
"""

import copy

from .base import *  # noqa: F403
from .base import DATABASES as _BASE_DATABASES
from .base import env

# A copy: never mutate base's dict, or the runtime login would silently become the owner.
DATABASES = copy.deepcopy(_BASE_DATABASES)
DATABASES["default"]["USER"] = "fl_owner"
DATABASES["default"]["PASSWORD"] = env("DB_PASSWORD", default="")
