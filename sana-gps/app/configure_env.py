from __future__ import annotations

import argparse
import base64
import grp
import os
import tempfile
from pathlib import Path
from urllib.parse import urlparse


_REQUIRED_SOURCE = {
    "SANA_GPS_DB_NAME": "DB_NAME",
    "SANA_GPS_DB_USER": "DB_USER",
    "SANA_GPS_DB_PASSWORD": "DB_PASSWORD",
    "SANA_GPS_DB_HOST": "DB_HOST",
    "SANA_GPS_DB_PORT": "DB_PORT",
    "SANA_GPS_TRACCAR_API_USERNAME": "TRACCAR_API_USERNAME",
    "SANA_GPS_TRACCAR_API_PASSWORD": "TRACCAR_API_PASSWORD",
}
_DEFAULTS = {
    "SANA_GPS_DB_HOST": "127.0.0.1",
    "SANA_GPS_DB_PORT": "5432",
    "SANA_GPS_TRACCAR_API_URL": "http://127.0.0.1:8082/api",
}


def _decode_existing_neshan_key(content: str | None) -> str | None:
    if not content:
        return None
    for line in content.splitlines():
        key, separator, value = line.partition("=")
        if separator and key == "NESHAN_MAP_MATCHING_API_KEY_B64":
            try:
                decoded = base64.b64decode(value, validate=True).decode("utf-8")
            except (ValueError, UnicodeDecodeError):
                return None
            return decoded or None
    return None



def _decode_existing_value(content: str | None, key_name: str) -> str | None:
    if not content:
        return None
    expected_key = f"{key_name}_B64"
    for line in content.splitlines():
        key, separator, value = line.partition("=")
        if separator and key == expected_key:
            try:
                decoded = base64.b64decode(value, validate=True).decode("utf-8")
            except (ValueError, UnicodeDecodeError):
                return None
            return decoded if decoded != "" else None
    return None

def build_environment(
    source: dict[str, str],
    existing_content: str | None = None,
) -> dict[str, str]:
    """Map only the backend credentials needed by GPS into a dedicated env file."""
    values = {}
    secret_targets = {
        "SANA_GPS_DB_PASSWORD",
        "SANA_GPS_TRACCAR_API_PASSWORD",
    }
    for target, source_name in _REQUIRED_SOURCE.items():
        raw_value = source.get(source_name, "")
        values[target] = raw_value if target in secret_targets else raw_value.strip()
    for key, default in _DEFAULTS.items():
        values[key] = source.get(
            "TRACCAR_API_URL" if key == "SANA_GPS_TRACCAR_API_URL" else
            "DB_HOST" if key == "SANA_GPS_DB_HOST" else
            "DB_PORT",
            default,
        ).strip() or default

    missing = [
        key for key in (
            "SANA_GPS_DB_NAME",
            "SANA_GPS_DB_USER",
            "SANA_GPS_DB_PASSWORD",
            "SANA_GPS_TRACCAR_API_USERNAME",
            "SANA_GPS_TRACCAR_API_PASSWORD",
        )
        if not values[key].strip()
    ]
    if missing:
        raise ValueError("Missing required Production values: " + ", ".join(missing))
    if values["SANA_GPS_DB_USER"] != "sana_user":
        raise ValueError("Production GPS database user must be sana_user")
    if bool(values["SANA_GPS_TRACCAR_API_USERNAME"]) != bool(values["SANA_GPS_TRACCAR_API_PASSWORD"]):
        raise ValueError("Production Traccar API credentials must be configured together")

    parsed = urlparse(values["SANA_GPS_TRACCAR_API_URL"])
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
        or parsed.port != 8082
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path.rstrip("/") != "/api"
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Production Traccar API must use the local HTTP endpoint on port 8082")

    neshan_key = source.get("NESHAN_MAP_MATCHING_API_KEY", "").strip()
    if not neshan_key:
        neshan_key = _decode_existing_neshan_key(existing_content) or ""

    if neshan_key:
        values["NESHAN_MAP_MATCHING_API_KEY"] = neshan_key

    shadow_enabled = (
        source.get("SANA_GPS_VALHALLA_SHADOW_ENABLED", "").strip()
        or _decode_existing_value(existing_content, "SANA_GPS_VALHALLA_SHADOW_ENABLED")
        or "false"
    ).lower()
    if shadow_enabled not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
        raise ValueError("SANA_GPS_VALHALLA_SHADOW_ENABLED must be a boolean")
    values["SANA_GPS_VALHALLA_SHADOW_ENABLED"] = (
        "true" if shadow_enabled in {"1", "true", "yes", "on"} else "false"
    )

    operational_enabled = (
        source.get("SANA_GPS_VALHALLA_OPERATIONAL_ENABLED", "").strip()
        or _decode_existing_value(existing_content, "SANA_GPS_VALHALLA_OPERATIONAL_ENABLED")
        or "false"
    ).lower()
    if operational_enabled not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
        raise ValueError("SANA_GPS_VALHALLA_OPERATIONAL_ENABLED must be a boolean")
    values["SANA_GPS_VALHALLA_OPERATIONAL_ENABLED"] = (
        "true" if operational_enabled in {"1", "true", "yes", "on"} else "false"
    )

    if values["SANA_GPS_VALHALLA_SHADOW_ENABLED"] == "true" and not neshan_key:
        raise ValueError("Shadow mode requires the current operational matcher credentials to remain configured")
    if values["SANA_GPS_VALHALLA_SHADOW_ENABLED"] == "true" and values["SANA_GPS_VALHALLA_OPERATIONAL_ENABLED"] == "true":
        raise ValueError("Valhalla cannot be enabled in both operational and shadow modes")

    valhalla_url = (
        source.get("SANA_GPS_VALHALLA_API_URL", "").strip()
        or _decode_existing_value(existing_content, "SANA_GPS_VALHALLA_API_URL")
        or "http://127.0.0.1:8003"
    ).rstrip("/")
    parsed_valhalla = urlparse(valhalla_url)
    try:
        valid_port = parsed_valhalla.port is None or 1 <= parsed_valhalla.port <= 65535
    except ValueError:
        valid_port = False
    if (
        parsed_valhalla.scheme != "http"
        or parsed_valhalla.hostname not in {"127.0.0.1", "localhost", "::1"}
        or parsed_valhalla.username is not None
        or parsed_valhalla.password is not None
        or parsed_valhalla.path not in {"", "/"}
        or parsed_valhalla.query
        or parsed_valhalla.fragment
        or not valid_port
    ):
        raise ValueError("Production Valhalla matcher must use a local HTTP endpoint without a path")
    values["SANA_GPS_VALHALLA_API_URL"] = valhalla_url

    return values


def encode_environment(values: dict[str, str]) -> str:
    """Encode values as base64 so systemd EnvironmentFile parsing is unambiguous."""
    lines = []
    for key, value in sorted(values.items()):
        encoded = base64.b64encode(value.encode("utf-8")).decode("ascii")
        lines.append(f"{key}_B64={encoded}")
    return "\n".join(lines) + "\n"


def write_environment_file(
    output: str | Path,
    source: dict[str, str],
    *,
    existing_content: str | None = None,
    group_name: str = "sana",
) -> None:
    if os.geteuid() != 0:
        raise PermissionError("Production GPS environment must be provisioned as root")

    path = Path(output)
    values = build_environment(source, existing_content)
    content = encode_environment(values)
    gid = grp.getgrnam(group_name).gr_gid
    fd, temporary_name = tempfile.mkstemp(prefix=".sana-gps.env.", dir=path.parent)
    try:
        os.fchmod(fd, 0o640)
        os.fchown(fd, 0, gid)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, path)
        os.chown(path, 0, gid)
        os.chmod(path, 0o640)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description="Provision the restricted SANA GPS environment file.")
    parser.add_argument("--output", required=True, help="Destination path for the protected environment file")
    args = parser.parse_args()

    output = Path(args.output)
    existing_content = output.read_text(encoding="utf-8") if output.is_file() else None
    try:
        write_environment_file(output, dict(os.environ), existing_content=existing_content)
    except Exception as exc:
        print(f"Could not provision Production GPS environment: {exc}")
        return 1

    print("Production GPS environment created with restricted variables and permissions.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
