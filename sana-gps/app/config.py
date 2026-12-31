from __future__ import annotations

import base64
import binascii
import math
import os
from dataclasses import dataclass
from urllib.parse import urlsplit


_DEFAULT_LOG_LEVEL = "INFO"
_ALLOWED_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR"}
_DEFAULT_DB_HOST = "127.0.0.1"
_DEFAULT_DB_PORT = 5432
_DEFAULT_DB_POOL_MIN = 2
_DEFAULT_DB_POOL_MAX = 10
_DEFAULT_VALHALLA_API_URL = "http://127.0.0.1:8003"


class ConfigurationError(ValueError):
    """Raised when SANA GPS runtime configuration is invalid."""


def _env_value(name: str, default: str = "") -> str:
    direct = os.getenv(name)
    if direct is not None:
        return direct
    encoded = os.getenv(f"{name}_B64")
    if encoded is None:
        return default
    try:
        return base64.b64decode(encoded, validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError) as exc:
        raise ConfigurationError(f"{name}_B64 must contain valid base64-encoded UTF-8") from exc


@dataclass(frozen=True, slots=True)
class DatabaseConfig:
    host: str = _DEFAULT_DB_HOST
    port: int = _DEFAULT_DB_PORT
    name: str = ""
    user: str = ""
    password: str = ""
    pool_min_size: int = _DEFAULT_DB_POOL_MIN
    pool_max_size: int = _DEFAULT_DB_POOL_MAX

    @property
    def conninfo(self) -> str:
        from psycopg.conninfo import make_conninfo
        return make_conninfo(host=self.host, port=self.port, dbname=self.name, user=self.user, password=self.password)

    @classmethod
    def from_env(cls) -> "DatabaseConfig":
        host = _env_value("SANA_GPS_DB_HOST", _DEFAULT_DB_HOST).strip()
        if not host:
            raise ConfigurationError("SANA_GPS_DB_HOST must not be empty")
        port = _parse_int_env("SANA_GPS_DB_PORT", _DEFAULT_DB_PORT, minimum=1, maximum=65535)
        name = _env_value("SANA_GPS_DB_NAME").strip()
        user = _env_value("SANA_GPS_DB_USER", "sana_user").strip()
        # The GPS service may use its dedicated variable or inherit the shared
        # DB_PASSWORD from its protected EnvironmentFile. Never use a code default.
        password = _env_value("SANA_GPS_DB_PASSWORD", _env_value("DB_PASSWORD"))
        if not name:
            raise ConfigurationError("SANA_GPS_DB_NAME must not be empty")
        if not user:
            raise ConfigurationError("SANA_GPS_DB_USER must not be empty")
        if user != "sana_user":
            raise ConfigurationError("SANA_GPS_DB_USER must be 'sana_user'")
        if not password:
            raise ConfigurationError("SANA_GPS_DB_PASSWORD or DB_PASSWORD must be configured")
        pool_min_size = _parse_int_env("SANA_GPS_DB_POOL_MIN", _DEFAULT_DB_POOL_MIN, minimum=1)
        pool_max_size = _parse_int_env("SANA_GPS_DB_POOL_MAX", _DEFAULT_DB_POOL_MAX, minimum=1)
        if pool_min_size > pool_max_size:
            raise ConfigurationError("SANA_GPS_DB_POOL_MIN must not exceed SANA_GPS_DB_POOL_MAX")
        return cls(host=host, port=port, name=name, user=user, password=password,
                   pool_min_size=pool_min_size, pool_max_size=pool_max_size)


@dataclass(frozen=True, slots=True)
class AppConfig:
    log_level: str = _DEFAULT_LOG_LEVEL
    database: DatabaseConfig | None = None
    neshan_map_matching_api_key: str | None = None
    traccar_api_url: str = "http://127.0.0.1:8082/api"
    traccar_api_username: str = ""
    traccar_api_password: str = ""
    traccar_sync_interval: float = 60.0
    valhalla_shadow_enabled: bool = False
    valhalla_operational_enabled: bool = False
    valhalla_api_url: str = _DEFAULT_VALHALLA_API_URL

    @classmethod
    def from_env(cls) -> "AppConfig":
        neshan_key = _env_value("NESHAN_MAP_MATCHING_API_KEY").strip() or None
        traccar_api_url = _env_value("SANA_GPS_TRACCAR_API_URL", "http://127.0.0.1:8082/api").strip().rstrip("/")
        traccar_username = _env_value("SANA_GPS_TRACCAR_API_USERNAME").strip()
        traccar_password = _env_value("SANA_GPS_TRACCAR_API_PASSWORD")
        if bool(traccar_username) != bool(traccar_password):
            raise ConfigurationError("SANA_GPS_TRACCAR_API_USERNAME and SANA_GPS_TRACCAR_API_PASSWORD must be set together")
        sync_interval = _parse_float_env("SANA_GPS_TRACCAR_SYNC_INTERVAL", 60.0, minimum=5.0)
        valhalla_shadow_enabled = _parse_bool_env("SANA_GPS_VALHALLA_SHADOW_ENABLED", False)
        valhalla_operational_enabled = _parse_bool_env("SANA_GPS_VALHALLA_OPERATIONAL_ENABLED", False)
        if valhalla_shadow_enabled and valhalla_operational_enabled:
            raise ConfigurationError("Valhalla cannot be enabled as both operational and shadow matcher")
        if valhalla_shadow_enabled and not neshan_key:
            raise ConfigurationError("Shadow matching requires the current operational matcher credentials to remain configured")
        valhalla_api_url = _env_value("SANA_GPS_VALHALLA_API_URL", _DEFAULT_VALHALLA_API_URL).strip().rstrip("/")
        parsed_valhalla_url = urlsplit(valhalla_api_url)
        if (
            parsed_valhalla_url.scheme != "http"
            or parsed_valhalla_url.hostname not in {"127.0.0.1", "localhost", "::1"}
            or parsed_valhalla_url.username is not None
            or parsed_valhalla_url.password is not None
            or parsed_valhalla_url.path not in {"", "/"}
            or parsed_valhalla_url.query
            or parsed_valhalla_url.fragment
        ):
            raise ConfigurationError("SANA_GPS_VALHALLA_API_URL must be a local HTTP URL without a path")
        try:
            if parsed_valhalla_url.port is not None and not 1 <= parsed_valhalla_url.port <= 65535:
                raise ConfigurationError("SANA_GPS_VALHALLA_API_URL has an invalid port")
        except ValueError as exc:
            raise ConfigurationError("SANA_GPS_VALHALLA_API_URL has an invalid port") from exc
        log_level = _env_value("SANA_GPS_LOG_LEVEL", _DEFAULT_LOG_LEVEL).strip().upper()
        if log_level not in _ALLOWED_LOG_LEVELS:
            allowed = ", ".join(sorted(_ALLOWED_LOG_LEVELS))
            raise ConfigurationError(f"SANA_GPS_LOG_LEVEL must be one of: {allowed}")
        return cls(log_level=log_level, database=DatabaseConfig.from_env(),
                   neshan_map_matching_api_key=neshan_key, traccar_api_url=traccar_api_url,
                   traccar_api_username=traccar_username, traccar_api_password=traccar_password,
                   traccar_sync_interval=sync_interval,
                   valhalla_shadow_enabled=valhalla_shadow_enabled,
                   valhalla_operational_enabled=valhalla_operational_enabled,
                   valhalla_api_url=valhalla_api_url)


def _parse_bool_env(name: str, default: bool) -> bool:
    raw_value = _env_value(name, "true" if default else "false").strip().lower()
    if raw_value in {"1", "true", "yes", "on"}:
        return True
    if raw_value in {"0", "false", "no", "off"}:
        return False
    raise ConfigurationError(f"{name} must be a boolean")


def _parse_float_env(name: str, default: float, *, minimum: float | None = None) -> float:
    raw_value = _env_value(name, str(default)).strip()
    try:
        value = float(raw_value)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be a number") from exc
    if not math.isfinite(value):
        raise ConfigurationError(f"{name} must be a finite number")
    if minimum is not None and value < minimum:
        raise ConfigurationError(f"{name} must be at least {minimum}")
    return value


def _parse_int_env(name: str, default: int, *, minimum: int | None = None, maximum: int | None = None) -> int:
    raw_value = _env_value(name, str(default)).strip()
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be an integer") from exc
    if minimum is not None and value < minimum:
        raise ConfigurationError(f"{name} must be at least {minimum}")
    if maximum is not None and value > maximum:
        raise ConfigurationError(f"{name} must be at most {maximum}")
    return value
