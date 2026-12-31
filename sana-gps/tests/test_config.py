import os
import unittest
from unittest.mock import patch

from app.config import AppConfig, ConfigurationError


class AppConfigTests(unittest.TestCase):
    def test_loads_database_and_traccar_configuration(self):
        env = {
            "SANA_GPS_DB_NAME": "sana_db",
            "SANA_GPS_DB_USER": "sana_user",
            "SANA_GPS_DB_PASSWORD": "secret",
            "SANA_GPS_TRACCAR_API_URL": "http://127.0.0.1:8082/api/",
            "SANA_GPS_TRACCAR_API_USERNAME": "api-user",
            "SANA_GPS_TRACCAR_API_PASSWORD": "api-password",
            "SANA_GPS_TRACCAR_SYNC_INTERVAL": "75",
            "NESHAN_MAP_MATCHING_API_KEY": "server-only-test-key",
        }
        with patch.dict(os.environ, env, clear=True):
            config = AppConfig.from_env()
        self.assertEqual(config.database.name, "sana_db")
        self.assertEqual(config.database.user, "sana_user")
        self.assertEqual(config.traccar_api_url, "http://127.0.0.1:8082/api")
        self.assertEqual(config.traccar_api_username, "api-user")
        self.assertEqual(config.traccar_sync_interval, 75.0)
        self.assertEqual(config.neshan_map_matching_api_key, "server-only-test-key")

    def test_requires_database_password_instead_of_using_a_code_default(self):
        with patch.dict(os.environ, {"SANA_GPS_DB_NAME": "sana_db"}, clear=True):
            with self.assertRaisesRegex(ConfigurationError, "must be configured"):
                AppConfig.from_env()

    def test_accepts_shared_database_password_environment_variable(self):
        env = {"SANA_GPS_DB_NAME": "sana_db", "DB_PASSWORD": "shared-secret"}
        with patch.dict(os.environ, env, clear=True):
            config = AppConfig.from_env()
        self.assertEqual(config.database.password, "shared-secret")

    def test_empty_neshan_key_disables_matching(self):
        env = {
            "SANA_GPS_DB_NAME": "sana_db",
            "SANA_GPS_DB_PASSWORD": "test-secret",
            "NESHAN_MAP_MATCHING_API_KEY": "   ",
        }
        with patch.dict(os.environ, env, clear=True):
            config = AppConfig.from_env()
        self.assertIsNone(config.neshan_map_matching_api_key)

    def test_rejects_unpaired_traccar_credentials(self):
        env = {
            "SANA_GPS_DB_NAME": "sana_db",
            "SANA_GPS_DB_PASSWORD": "test-secret",
            "SANA_GPS_TRACCAR_API_USERNAME": "api-user",
        }
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(ConfigurationError, "must be set together"):
                AppConfig.from_env()

    def test_rejects_invalid_database_port(self):
        env = {
            "SANA_GPS_DB_NAME": "sana_db",
            "SANA_GPS_DB_PORT": "abc",
        }
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(ConfigurationError, "SANA_GPS_DB_PORT must be an integer"):
                AppConfig.from_env()

    def test_rejects_non_finite_traccar_interval(self):
        env = {
            "SANA_GPS_DB_NAME": "sana_db",
            "SANA_GPS_DB_PASSWORD": "test-secret",
            "SANA_GPS_TRACCAR_SYNC_INTERVAL": "nan",
        }
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(ConfigurationError, "must be a finite number"):
                AppConfig.from_env()

    def test_rejects_invalid_pool_range(self):
        env = {
            "SANA_GPS_DB_NAME": "sana_db",
            "SANA_GPS_DB_PASSWORD": "test-secret",
            "SANA_GPS_DB_POOL_MIN": "8",
            "SANA_GPS_DB_POOL_MAX": "5",
        }
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(ConfigurationError, "must not exceed"):
                AppConfig.from_env()

    def test_rejects_non_application_database_role(self):
        env = {
            "SANA_GPS_DB_NAME": "sana_db",
            "SANA_GPS_DB_USER": "sana_migrator",
            "SANA_GPS_DB_PASSWORD": "secret",
        }
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(ConfigurationError, "must be 'sana_user'"):
                AppConfig.from_env()


    def test_loads_base64_encoded_production_environment_values(self):
        import base64

        def encoded(value):
            return base64.b64encode(value.encode()).decode()

        env = {
            "SANA_GPS_DB_NAME_B64": encoded("sana_db"),
            "SANA_GPS_DB_USER_B64": encoded("sana_user"),
            "SANA_GPS_DB_PASSWORD_B64": encoded("p@ssword with spaces $:;!#"),
            "SANA_GPS_DB_HOST_B64": encoded("127.0.0.1"),
            "SANA_GPS_DB_PORT_B64": encoded("55432"),
            "SANA_GPS_TRACCAR_API_USERNAME_B64": encoded("admin@example.test"),
            "SANA_GPS_TRACCAR_API_PASSWORD_B64": encoded("traccar-secret"),
            "NESHAN_MAP_MATCHING_API_KEY_B64": encoded("neshan-secret"),
        }
        with patch.dict(os.environ, env, clear=True):
            config = AppConfig.from_env()

        self.assertEqual(config.database.name, "sana_db")
        self.assertEqual(config.database.port, 55432)
        self.assertEqual(config.database.password, "p@ssword with spaces $:;!#")
        self.assertEqual(config.traccar_api_username, "admin@example.test")
        self.assertEqual(config.traccar_api_password, "traccar-secret")
        self.assertEqual(config.neshan_map_matching_api_key, "neshan-secret")

    def test_rejects_invalid_base64_production_secret(self):
        env = {
            "SANA_GPS_DB_NAME_B64": "%%%not-base64%%%",
            "SANA_GPS_DB_USER": "sana_user",
            "SANA_GPS_DB_PASSWORD": "test-secret",
        }
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(ConfigurationError, "valid base64"):
                AppConfig.from_env()


    def test_shadow_matching_is_disabled_by_default_and_uses_local_service(self):
        env = {
            "SANA_GPS_DB_NAME": "sana_test",
            "SANA_GPS_DB_PASSWORD": "test-password",
        }
        with patch.dict(os.environ, env, clear=True):
            config = AppConfig.from_env()
        self.assertFalse(config.valhalla_shadow_enabled)
        self.assertEqual(config.valhalla_api_url, "http://127.0.0.1:8003")

    def test_valhalla_operational_mode_does_not_require_neshan_credentials(self):
        env = {
            "SANA_GPS_DB_NAME": "sana_test",
            "SANA_GPS_DB_PASSWORD": "test-password",
            "SANA_GPS_VALHALLA_OPERATIONAL_ENABLED": "true",
        }
        with patch.dict(os.environ, env, clear=True):
            config = AppConfig.from_env()
        self.assertTrue(config.valhalla_operational_enabled)
        self.assertIsNone(config.neshan_map_matching_api_key)
        self.assertFalse(config.valhalla_shadow_enabled)

    def test_valhalla_cannot_be_operational_and_shadow_at_the_same_time(self):
        env = {
            "SANA_GPS_DB_NAME": "sana_test",
            "SANA_GPS_DB_PASSWORD": "test-password",
            "SANA_GPS_VALHALLA_OPERATIONAL_ENABLED": "true",
            "SANA_GPS_VALHALLA_SHADOW_ENABLED": "true",
            "NESHAN_MAP_MATCHING_API_KEY": "existing-test-key",
        }
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(ConfigurationError, "both operational and shadow"):
                AppConfig.from_env()

    def test_shadow_service_url_rejects_non_local_hosts(self):
        env = {
            "SANA_GPS_DB_NAME": "sana_test",
            "SANA_GPS_DB_PASSWORD": "test-password",
            "SANA_GPS_VALHALLA_API_URL": "http://example.com:8003",
        }
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(ConfigurationError, "must be a local HTTP URL"):
                AppConfig.from_env()

    def test_shadow_matching_can_be_enabled_explicitly(self):
        env = {
            "SANA_GPS_DB_NAME": "sana_test",
            "SANA_GPS_DB_PASSWORD": "test-password",
            "SANA_GPS_VALHALLA_SHADOW_ENABLED": "true",
            "NESHAN_MAP_MATCHING_API_KEY": "existing-test-key",
        }
        with patch.dict(os.environ, env, clear=True):
            config = AppConfig.from_env()
        self.assertTrue(config.valhalla_shadow_enabled)


    def test_shadow_matching_requires_operational_matcher_credentials(self):
        env = {
            "SANA_GPS_DB_NAME": "sana_test",
            "SANA_GPS_DB_PASSWORD": "test-password",
            "SANA_GPS_VALHALLA_SHADOW_ENABLED": "true",
        }
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(ConfigurationError, "operational matcher credentials"):
                AppConfig.from_env()

    def test_shadow_matching_flag_rejects_ambiguous_values(self):
        env = {
            "SANA_GPS_DB_NAME": "sana_test",
            "SANA_GPS_DB_PASSWORD": "test-password",
            "SANA_GPS_VALHALLA_SHADOW_ENABLED": "sometimes",
        }
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaisesRegex(ConfigurationError, "must be a boolean"):
                AppConfig.from_env()


if __name__ == "__main__":
    unittest.main()
