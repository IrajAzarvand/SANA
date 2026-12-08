from django.apps import AppConfig


class AccountsConfig(AppConfig):
    name = 'accounts'

    def ready(self):
        # Register drf-spectacular extensions for the custom session-aware JWT auth.
        from . import openapi  # noqa: F401
