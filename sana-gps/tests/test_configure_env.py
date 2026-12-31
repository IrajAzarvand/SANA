import base64

import pytest

from app.configure_env import build_environment, encode_environment


def _source():
    return {
        "DB_NAME": "sana_db",
        "DB_USER": "sana_user",
        "DB_PASSWORD": "db secret with spaces $:;!#",
        "DB_HOST": "127.0.0.1",
        "DB_PORT": "5432",
        "TRACCAR_API_URL": "http://127.0.0.1:8082/api",
        "TRACCAR_API_USERNAME": "admin@example.test",
        "TRACCAR_API_PASSWORD": "Traccar secret with spaces $:;!#",
    }


def _decode(content):
    result = {}
    for line in content.splitlines():
        key, value = line.split("=", 1)
        result[key.removesuffix("_B64")] = base64.b64decode(value, validate=True).decode("utf-8")
    return result


def test_build_environment_exports_only_gps_runtime_values():
    values = build_environment(_source())

    assert set(values) == {
        "SANA_GPS_DB_NAME",
        "SANA_GPS_DB_USER",
        "SANA_GPS_DB_PASSWORD",
        "SANA_GPS_DB_HOST",
        "SANA_GPS_DB_PORT",
        "SANA_GPS_TRACCAR_API_USERNAME",
        "SANA_GPS_TRACCAR_API_PASSWORD",
        "SANA_GPS_TRACCAR_API_URL",
        "SANA_GPS_VALHALLA_SHADOW_ENABLED",
        "SANA_GPS_VALHALLA_OPERATIONAL_ENABLED",
        "SANA_GPS_VALHALLA_API_URL",
    }
    assert values["SANA_GPS_DB_PASSWORD"] == "db secret with spaces $:;!#"
    assert values["SANA_GPS_TRACCAR_API_PASSWORD"] == "Traccar secret with spaces $:;!#"
    assert values["SANA_GPS_VALHALLA_SHADOW_ENABLED"] == "false"
    assert values["SANA_GPS_VALHALLA_OPERATIONAL_ENABLED"] == "false"
    assert values["SANA_GPS_VALHALLA_API_URL"] == "http://127.0.0.1:8003"


def test_encoded_environment_is_safe_for_systemd_and_round_trips_values():
    values = build_environment(_source())
    encoded = _decode(encode_environment(values))

    assert encoded == values
    assert "SECRET_KEY" not in encoded
    assert "TRACCAR_API_PASSWORD" not in encoded


def test_preserves_existing_optional_neshan_key_when_refreshing_credentials():
    key = base64.b64encode(b"existing-neshan-key").decode()
    values = build_environment(
        _source(),
        existing_content=f"NESHAN_MAP_MATCHING_API_KEY_B64={key}\n",
    )

    assert values["NESHAN_MAP_MATCHING_API_KEY"] == "existing-neshan-key"



def test_preserves_existing_shadow_settings_when_refreshing_credentials():
    neshan_key = base64.b64encode(b"existing-neshan-key").decode()
    enabled = base64.b64encode(b"true").decode()
    url = base64.b64encode(b"http://127.0.0.1:8003").decode()
    values = build_environment(
        _source(),
        existing_content=(
            f"NESHAN_MAP_MATCHING_API_KEY_B64={neshan_key}\n"
            f"SANA_GPS_VALHALLA_SHADOW_ENABLED_B64={enabled}\n"
            f"SANA_GPS_VALHALLA_API_URL_B64={url}\n"
        ),
    )
    assert values["SANA_GPS_VALHALLA_SHADOW_ENABLED"] == "true"
    assert values["SANA_GPS_VALHALLA_API_URL"] == "http://127.0.0.1:8003"


def test_preserves_existing_operational_valhalla_setting_when_refreshing_credentials():
    enabled = base64.b64encode(b"true").decode()
    values = build_environment(
        _source(),
        existing_content=f"SANA_GPS_VALHALLA_OPERATIONAL_ENABLED_B64={enabled}\n",
    )
    assert values["SANA_GPS_VALHALLA_OPERATIONAL_ENABLED"] == "true"


def test_preserves_legacy_plain_valhalla_and_neshan_settings():
    values = build_environment(
        _source(),
        existing_content=(
            "SANA_GPS_VALHALLA_OPERATIONAL_ENABLED=true\n"
            "SANA_GPS_VALHALLA_SHADOW_ENABLED=false\n"
            "SANA_GPS_VALHALLA_API_URL=http://127.0.0.1:8003\n"
            "NESHAN_MAP_MATCHING_API_KEY=legacy-neshan-key\n"
        ),
    )
    assert values["SANA_GPS_VALHALLA_OPERATIONAL_ENABLED"] == "true"
    assert values["SANA_GPS_VALHALLA_SHADOW_ENABLED"] == "false"
    assert values["SANA_GPS_VALHALLA_API_URL"] == "http://127.0.0.1:8003"
    assert values["NESHAN_MAP_MATCHING_API_KEY"] == "legacy-neshan-key"


def test_explicit_deploy_valhalla_settings_override_previous_environment():
    source = _source()
    source["SANA_GPS_VALHALLA_OPERATIONAL_ENABLED"] = "true"
    source["SANA_GPS_VALHALLA_SHADOW_ENABLED"] = "false"
    source["SANA_GPS_VALHALLA_API_URL"] = "http://127.0.0.1:8003"
    disabled = base64.b64encode(b"false").decode()
    values = build_environment(
        source,
        existing_content=f"SANA_GPS_VALHALLA_OPERATIONAL_ENABLED_B64={disabled}\n",
    )
    assert values["SANA_GPS_VALHALLA_OPERATIONAL_ENABLED"] == "true"
    assert values["SANA_GPS_VALHALLA_SHADOW_ENABLED"] == "false"
    assert values["SANA_GPS_VALHALLA_API_URL"] == "http://127.0.0.1:8003"


def test_rejects_simultaneous_operational_and_shadow_modes():
    source = _source()
    source["SANA_GPS_VALHALLA_OPERATIONAL_ENABLED"] = "true"
    source["SANA_GPS_VALHALLA_SHADOW_ENABLED"] = "true"
    source["NESHAN_MAP_MATCHING_API_KEY"] = "existing-neshan-key"
    with pytest.raises(ValueError, match="both operational and shadow"):
        build_environment(source)



def test_shadow_mode_requires_existing_operational_matcher_key():
    source = _source()
    source["SANA_GPS_VALHALLA_SHADOW_ENABLED"] = "true"
    with pytest.raises(ValueError, match="operational matcher credentials"):
        build_environment(source)

def test_rejects_non_local_shadow_endpoint():
    source = _source()
    source["SANA_GPS_VALHALLA_API_URL"] = "http://192.0.2.10:8003"
    with pytest.raises(ValueError, match="local HTTP endpoint"):
        build_environment(source)


def test_rejects_invalid_shadow_enabled_flag():
    source = _source()
    source["SANA_GPS_VALHALLA_SHADOW_ENABLED"] = "sometimes"
    with pytest.raises(ValueError, match="must be a boolean"):
        build_environment(source)

def test_rejects_non_loopback_traccar_endpoint():
    source = _source()
    source["TRACCAR_API_URL"] = "http://192.0.2.10:8082/api"

    with pytest.raises(ValueError, match="local HTTP endpoint"):
        build_environment(source)


def test_rejects_missing_traccar_credentials():
    source = _source()
    source["TRACCAR_API_PASSWORD"] = ""

    with pytest.raises(ValueError, match="Missing required Production values"):
        build_environment(source)


def test_rejects_database_user_other_than_application_role():
    source = _source()
    source["DB_USER"] = "postgres"

    with pytest.raises(ValueError, match="must be sana_user"):
        build_environment(source)
