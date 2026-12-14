"""Settings for the isolated browser E2E environment.

The browser suite intentionally performs many independent logins from one
runner IP. Keep the production and normal test throttle policy intact, while
raising only the login allowance for this disposable E2E server.
"""

from copy import deepcopy

from .test_settings import *  # noqa: F403,F401

REST_FRAMEWORK = deepcopy(REST_FRAMEWORK)  # noqa: F405
REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"] = dict(
    REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]
)
REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"]["auth_login"] = "100/min"
