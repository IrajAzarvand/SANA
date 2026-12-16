#!/usr/bin/env bash
#
# SANA installer / upgrader
# Bootstrap phases: diagnostics, safe APT preparation, dependency planning, and isolated runtime installation.
#
# This script is intentionally separate from deploy_sana.sh and
# reset_sana_db.sh. Bootstrap commands do not change application releases,
# services, firewall rules, or databases. The explicit Python runtime install
# may install missing build prerequisites and publish an isolated runtime.
#
set -Eeuo pipefail
IFS=$'\n\t'

readonly SCRIPT_NAME="sana_installer.sh"
readonly SCRIPT_VERSION="0.20.0"
readonly DEFAULT_DB_NAME="sana_db"
readonly DEFAULT_DB_ROLE="sana_user"
readonly APP_ROOT="/opt/sana"
readonly TRACCAR_ROOT="/opt/traccar"
readonly CONFIG_ROOT="/etc/sana"
readonly CONFIG_FILE="$CONFIG_ROOT/installer.conf"
readonly SECRETS_FILE="$CONFIG_ROOT/secrets.env"
readonly STATE_ROOT="/var/lib/sana-installer"
readonly STATE_FILE="$STATE_ROOT/state.json"
readonly LOG_ROOT="/var/log/sana-installer"
readonly LOCK_FILE="/run/lock/sana-installer.lock"

log() {
    printf '[%s] %s\n' "$SCRIPT_NAME" "$*"
}

warn() {
    printf '[%s] WARNING: %s\n' "$SCRIPT_NAME" "$*" >&2
}

die() {
    printf '[%s] ERROR: %s\n' "$SCRIPT_NAME" "$*" >&2
    exit 1
}

initialize_run_context() {
    [[ "$EUID" -eq 0 ]] || die "This operation requires root. Run with sudo."

    install -d -o root -g root -m 0755 "$LOG_ROOT" /run/lock
    chmod 0750 "$LOG_ROOT"

    exec 9>"$LOCK_FILE"
    flock -n 9 || die "Another SANA installer operation is already running. No changes were made."

    local timestamp log_file
    timestamp="$(date -u '+%Y%m%dT%H%M%SZ')"
    log_file="$LOG_ROOT/installer-$timestamp-$$.log"
    touch "$log_file"
    chmod 0600 "$log_file"
    exec > >(tee -a "$log_file") 2>&1
    log "Run log: $log_file"
}

run_metadata_manager() {
    local action="$1"
    python3 - "$action" "$CONFIG_ROOT" "$CONFIG_FILE" "$SECRETS_FILE" "$STATE_ROOT" "$STATE_FILE" "$SCRIPT_VERSION" <<'PY'
import datetime
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from pathlib import Path

action, config_root_s, config_s, secrets_s, state_root_s, state_s, installer_version = sys.argv[1:]
config_root, config_path, secrets_path = map(Path, (config_root_s, config_s, secrets_s))
state_root, state_path = map(Path, (state_root_s, state_s))
CONFIG_SCHEMA = 1
SECRETS_SCHEMA = 1
STATE_SCHEMA = 2
MANIFEST_SCHEMA = 2
MANIFEST_REVISION = 2
FILES = (config_path, secrets_path, state_path)

def fail(message):
    raise SystemExit("Metadata validation failed: " + message)

def ensure_directory(path):
    if path.is_symlink():
        fail(f"{path} is a symlink; refusing to follow it")
    if not path.exists():
        if action == "initialize":
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            os.chown(path, 0, 0)
        else:
            return
    if not path.is_dir():
        fail(f"{path} is not a real directory")
    info = path.stat()
    if info.st_uid != 0:
        fail(f"{path} is not owned by root")
    if stat.S_IMODE(info.st_mode) & 0o022:
        fail(f"{path} is writable by group or others; refusing to change directory permissions")

def secure_file(path, repair):
    if path.is_symlink() or not path.is_file():
        fail(f"{path} is not a regular non-symlink file")
    info = path.stat()
    if info.st_uid != 0:
        fail(f"{path} is not owned by root; refusing to take ownership")
    if info.st_nlink != 1:
        fail(f"{path} has multiple hard links; refusing to modify it")
    if stat.S_IMODE(info.st_mode) & 0o077:
        if repair:
            os.chmod(path, 0o600)
        else:
            fail(f"{path} permissions are too broad; expected 0600")

def decode_value(raw, path, line_no):
    if raw == "":
        return ""
    if raw.startswith('"'):
        try:
            value = json.loads(raw)
        except Exception as exc:
            fail(f"{path}:{line_no} has an invalid quoted value ({exc})")
        if not isinstance(value, str):
            fail(f"{path}:{line_no} values must be strings")
        return value
    if raw.startswith("'"):
        if len(raw) < 2 or not raw.endswith("'"):
            fail(f"{path}:{line_no} has an unterminated single-quoted value")
        return raw[1:-1]
    return raw

def parse_kv(path, secrets=False):
    values = {}
    schema = None
    if path.stat().st_size > (1024 * 1024):
        fail(f"{path} exceeds the 1 MiB safety limit")
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            match = re.fullmatch(r"# SANA_SECRETS_SCHEMA_VERSION=([0-9]+)", stripped)
            if match:
                if schema is not None:
                    fail(f"{path} contains duplicate secrets schema headers")
                schema = int(match.group(1))
            continue
        if "=" not in line:
            fail(f"{path}:{line_no} is not a valid KEY=value entry")
        key, raw = line.split("=", 1)
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,127}", key):
            fail(f"{path}:{line_no} contains an invalid key name")
        if key in values:
            fail(f"{path}:{line_no} duplicates key {key}")
        value = decode_value(raw, path, line_no)
        if len(value) > (8192 if secrets else 4096) or "\x00" in value or "\n" in value or "\r" in value:
            fail(f"{path}:{line_no} contains an invalid or oversized value")
        values[key] = value
    return values, schema

def validate_config(values):
    for key in ("CONFIG_SCHEMA_VERSION", "MANIFEST_SCHEMA_VERSION", "MANIFEST_METADATA_REVISION"):
        if key in values and not re.fullmatch(r"[0-9]+", values[key]):
            fail(f"{key} must be an integer")
    config_version = int(values.get("CONFIG_SCHEMA_VERSION", "0"))
    if "CONFIG_SCHEMA_VERSION" in values and config_version < 1:
        fail("invalid installer.conf schema version")
    if config_version > CONFIG_SCHEMA:
        fail(f"unsupported installer.conf schema {config_version}")
    manifest_version = int(values.get("MANIFEST_SCHEMA_VERSION", str(MANIFEST_SCHEMA)))
    if manifest_version > MANIFEST_SCHEMA:
        fail(f"installer.conf requires unsupported Manifest schema {manifest_version}")
    if manifest_version < 1:
        fail("invalid Manifest schema version in installer.conf")
    revision = int(values.get("MANIFEST_METADATA_REVISION", str(MANIFEST_REVISION)))
    if revision > MANIFEST_REVISION:
        fail(f"installer.conf requires unsupported Manifest metadata revision {revision}")
    if revision < 1:
        fail("invalid Manifest metadata revision in installer.conf")
    for key in ("SANA_DB_NAME", "SANA_DB_USER"):
        if key in values and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", values[key]):
            fail(f"{key} contains unsupported PostgreSQL identifier characters")
    if "SANA_INSTALL_ROOT" in values:
        value = values["SANA_INSTALL_ROOT"]
        if not value.startswith("/") or ".." in Path(value).parts:
            fail("SANA_INSTALL_ROOT must be an absolute normalized path")
        if value != "/opt/sana":
            fail("this installer release only supports SANA_INSTALL_ROOT=/opt/sana; the existing custom path was preserved and no installation changes were made")
    if values.get("SANA_DOMAIN"):
        domain = values["SANA_DOMAIN"]
        if len(domain) > 253 or not re.fullmatch(r"(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)(?:\.(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?))*", domain):
            fail("SANA_DOMAIN is not a valid hostname")
    for key in ("POSTGRES_PORT", "BACKEND_PORT", "TRACCAR_PORT", "SSH_PORT", "NGINX_HTTP_PORT", "NGINX_HTTPS_PORT"):
        if key in values:
            if not re.fullmatch(r"[0-9]{1,5}", values[key]) or not 1 <= int(values[key]) <= 65535:
                fail(f"{key} must be a TCP/UDP port between 1 and 65535")
    values["CONFIG_SCHEMA_VERSION"] = str(CONFIG_SCHEMA)
    values["MANIFEST_SCHEMA_VERSION"] = str(MANIFEST_SCHEMA)
    values["MANIFEST_METADATA_REVISION"] = str(MANIFEST_REVISION)
    return values

def validate_secrets(values, schema):
    if schema is not None and schema > SECRETS_SCHEMA:
        fail(f"unsupported secrets.env schema {schema}")
    if schema is not None and schema < 1:
        fail("invalid secrets.env schema version")
    return values, schema != SECRETS_SCHEMA

def validate_state(state):
    if not isinstance(state, dict):
        fail("state.json root must be an object")
    version = state.get("schema_version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        fail("state.json has an invalid schema_version")
    if version > STATE_SCHEMA:
        fail(f"unsupported state.json schema {version}")
    required = {
        "installer_version": str,
        "installation_status": str,
        "operation": str,
        "components": dict,
        "completed_stages": list,
    }
    for key, expected in required.items():
        if not isinstance(state.get(key), expected):
            fail(f"state.json field {key} has an invalid type")
    if state["installation_status"] not in {"in_progress", "complete", "failed", "maintenance"}:
        fail("state.json installation_status is unsupported")
    if state["operation"] not in {"install", "upgrade", "repair", "adopt"}:
        fail("state.json operation is unsupported")
    if state.get("sana_version") is not None and not isinstance(state.get("sana_version"), str):
        fail("state.json sana_version must be a string or null")
    if any(not isinstance(item, str) or not item for item in state["completed_stages"]):
        fail("state.json completed_stages must contain non-empty strings")
    if len(set(state["completed_stages"])) != len(state["completed_stages"]):
        fail("state.json completed_stages contains duplicates")
    current = state.get("current_stage")
    if current is not None and not isinstance(current, str):
        fail("state.json current_stage must be a string or null")
    last = state.get("last_successful_operation")
    if last is not None and not isinstance(last, str):
        fail("state.json last_successful_operation must be a string or null")
    if version == 1:
        state["schema_version"] = STATE_SCHEMA
        state["manifest_schema_version"] = MANIFEST_SCHEMA
        state["manifest_metadata_revision"] = MANIFEST_REVISION
    else:
        for key in ("manifest_schema_version", "manifest_metadata_revision"):
            value = state.get(key)
            if not isinstance(value, int) or isinstance(value, bool):
                fail(f"state.json field {key} is missing or invalid")
        if not 1 <= state["manifest_schema_version"] <= MANIFEST_SCHEMA:
            fail("state.json has an unsupported Manifest schema version")
        if not 1 <= state["manifest_metadata_revision"] <= MANIFEST_REVISION:
            fail("state.json has an unsupported Manifest metadata revision")
    return state, version != STATE_SCHEMA

def kv_text(values, header=None):
    lines = []
    if header:
        lines.append(header)
    for key, value in values.items():
        lines.append(f"{key}={json.dumps(value, ensure_ascii=False)}")
    return "\n".join(lines) + "\n"

def atomic_write(path, content):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix="." + path.name + ".tmp.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temp_name, 0o600)
        os.chown(temp_name, 0, 0)
        os.replace(temp_name, path)
        dir_fd = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)

def backup_files(paths):
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backups = {}
    for path in paths:
        backup = path.with_name(path.name + ".pre-schema-migration-" + stamp)
        suffix = 0
        while backup.exists():
            suffix += 1
            backup = path.with_name(path.name + f".pre-schema-migration-{stamp}-{suffix}")
        shutil.copy2(path, backup)
        os.chmod(backup, 0o600)
        os.chown(backup, 0, 0)
        backups[path] = backup
    return backups

def main():
    if action not in {"initialize", "reconcile", "status", "load"}:
        fail("unknown metadata operation")
    if action == "initialize":
        ensure_directory(config_root)
        ensure_directory(state_root)
    else:
        ensure_directory(config_root)
        ensure_directory(state_root)

    present = [path.exists() or path.is_symlink() for path in FILES]
    if action == "initialize" and not any(present):
        config = {
            "SANA_DOMAIN": "",
            "SANA_INSTALL_ROOT": "/opt/sana",
            "SANA_DB_NAME": "sana_db",
            "SANA_DB_USER": "sana_user",
            "CONFIG_SCHEMA_VERSION": str(CONFIG_SCHEMA),
            "MANIFEST_SCHEMA_VERSION": str(MANIFEST_SCHEMA),
            "MANIFEST_METADATA_REVISION": str(MANIFEST_REVISION),
        }
        state = {
            "schema_version": STATE_SCHEMA,
            "manifest_schema_version": MANIFEST_SCHEMA,
            "manifest_metadata_revision": MANIFEST_REVISION,
            "installer_version": installer_version,
            "installation_status": "in_progress",
            "operation": "install",
            "sana_version": None,
            "components": {},
            "completed_stages": [],
            "current_stage": "accepted",
            "last_successful_operation": None,
        }
        try:
            atomic_write(config_path, kv_text(config, "# SANA installer configuration; do not source this file as shell."))
            atomic_write(secrets_path, kv_text({}, f"# SANA_SECRETS_SCHEMA_VERSION={SECRETS_SCHEMA}"))
            atomic_write(state_path, json.dumps(state, indent=2) + "\n")
        except Exception:
            for path in FILES:
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
            raise
        print("Created versioned installer.conf, protected secrets.env, and state.json.")
        return
    if not any(present):
        if action != "load":
            print("Installer metadata is not initialized; no files were created.")
        return
    if not all(present):
        missing = [str(path) for path, exists in zip(FILES, present) if not exists]
        fail("metadata set is incomplete; missing " + ", ".join(missing) + ". Refusing to recreate files automatically.")

    repair_permissions = action == "reconcile"
    for path in FILES:
        secure_file(path, repair_permissions)

    config, _ = parse_kv(config_path)
    config_before = dict(config)
    config = validate_config(config)

    secrets, secrets_version = parse_kv(secrets_path, secrets=True)
    secrets, secrets_changed = validate_secrets(secrets, secrets_version)

    def reject_duplicate_json_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key: {key}")
            result[key] = value
        return result

    try:
        if state_path.stat().st_size > 4 * 1024 * 1024:
            fail("state.json exceeds the 4 MiB safety limit")
        state = json.loads(
            state_path.read_text(encoding="utf-8"),
            object_pairs_hook=reject_duplicate_json_keys,
        )
    except Exception as exc:
        fail(f"state.json is not valid JSON ({exc})")
    state_schema_report = state.get("schema_version")
    state_before = dict(state)
    state, state_changed = validate_state(state)
    state["manifest_schema_version"] = MANIFEST_SCHEMA
    state["manifest_metadata_revision"] = MANIFEST_REVISION
    state_changed = state_changed or state != state_before

    config_changed = config != config_before
    config_schema_report = config_before.get("CONFIG_SCHEMA_VERSION", "legacy")
    if action == "load":
        for key in ("SANA_INSTALL_ROOT", "SANA_DB_NAME", "SANA_DB_USER"):
            if key in config:
                print(f"{key}\t{config[key]}")
        return
    if action == "status":
        migration_needed = config_changed or secrets_changed or state_changed
        print("Metadata            valid")
        print(f"Config schema       {config_schema_report}")
        print(f"Secrets schema      {secrets_version or 'legacy'}")
        print(f"State schema        {state_schema_report}")
        print(f"Manifest schema     {config.get('MANIFEST_SCHEMA_VERSION')}")
        print(f"State status        {state.get('installation_status')}")
        print(f"Current stage       {state.get('current_stage')}")
        print(f"Migration required  {'yes' if migration_needed else 'no'}")
        return

    if config_changed or secrets_changed or state_changed:
        backups = backup_files(FILES)
        staged = {}
        try:
            if config_changed:
                staged[config_path] = kv_text(config, "# SANA installer configuration; do not source this file as shell.")
            if secrets_changed:
                staged[secrets_path] = kv_text(secrets, f"# SANA_SECRETS_SCHEMA_VERSION={SECRETS_SCHEMA}")
            if state_changed:
                staged[state_path] = json.dumps(state, indent=2) + "\n"
            for path, content in staged.items():
                atomic_write(path, content)
        except Exception:
            for path, backup in backups.items():
                shutil.copy2(backup, path)
                os.chmod(path, 0o600)
                os.chown(path, 0, 0)
            raise
        print("Migrated metadata with protected backups:")
        for path in backups.values():
            print(f"  {path}")
    else:
        print("Existing metadata validated; no migration was needed.")
    print("Configuration values and secret values were not displayed.")

try:
    main()
except SystemExit:
    raise
except Exception as exc:
    fail(str(exc))
PY
}

initialize_installation_metadata() {
    # This is called only after an administrator accepts installation/adoption.
    run_metadata_manager initialize
}

load_installer_configuration() {
    # Config is data, never shell code. Load only non-secret fields that this
    # bootstrap stage actually consumes; all other validated settings remain
    # preserved for their dedicated installation stages.
    [[ "$EUID" -eq 0 && -f "$CONFIG_FILE" ]] || return 0

    local output key value
    output="$(run_metadata_manager load)"
    while IFS=$'\t' read -r key value; do
        case "$key" in
            SANA_INSTALL_ROOT)
                [[ "$value" == "/opt/sana" ]] || die "Unsupported SANA installation root in installer.conf."
                ;;
            SANA_DB_NAME)
                SANA_DB_NAME="$value"
                ;;
            SANA_DB_USER)
                SANA_DB_USER="$value"
                ;;
        esac
    done <<< "$output"
}

show_installer_status() {
    printf 'Configuration      %s\n' "$([[ -f "$CONFIG_FILE" ]] && printf 'present' || printf 'not initialized')"
    printf 'Secrets             %s\n' "$([[ -f "$SECRETS_FILE" ]] && printf 'present' || printf 'not initialized')"
    printf 'State               %s\n' "$([[ -f "$STATE_FILE" ]] && printf 'present' || printf 'not initialized')"
    if [[ -e "$CONFIG_FILE" || -e "$SECRETS_FILE" || -e "$STATE_FILE" ]]; then
        [[ "$EUID" -eq 0 ]] || die "Run --status with sudo to inspect protected installer metadata."
        run_metadata_manager status
    else
        log "Installer metadata is not initialized."
    fi
}

usage() {
    cat <<EOF
$SCRIPT_NAME v$SCRIPT_VERSION

Usage:
  $SCRIPT_NAME                 Run all completed installer phases automatically.
  $SCRIPT_NAME --check
  $SCRIPT_NAME --status
  $SCRIPT_NAME --check-dependencies
  $SCRIPT_NAME --plan-dependencies
  $SCRIPT_NAME --plan-python-runtime
  $SCRIPT_NAME --install-python-runtime
  $SCRIPT_NAME --prepare-release-venv
  $SCRIPT_NAME --plan-system-update
  $SCRIPT_NAME --refresh-package-index
  $SCRIPT_NAME --ensure-package-index
  $SCRIPT_NAME --plan-system-prerequisites
  $SCRIPT_NAME --prepare-system
  $SCRIPT_NAME --help
  $SCRIPT_NAME --version

Options:
  --check     Run read-only host, resources, network, package and SANA diagnostics.
  --status    Show installer configuration and saved installation state.
  --plan-system-update
              Simulate APT package upgrades without changing the system.
  --refresh-package-index
              Force-refresh APT package indexes without installing/upgrading packages.
  --ensure-package-index
              Refresh APT indexes automatically only when missing or older than 24 hours.
  --plan-system-prerequisites
              Simulate installation of base tools and Python source-build prerequisites.
  --prepare-system
              Install only missing base tools and Python source-build prerequisites safely.
  --check-dependencies
              Read-only audit of project manifests and required build/runtime commands.
  --plan-dependencies
              Simulate missing baseline dependencies; automatically refresh stale APT indexes first.
  --plan-python-runtime
              Plan an isolated project Python runtime; refresh stale APT indexes if needed.
  --install-python-runtime
              Build, install, and verify the pinned isolated Python runtime; requires root.
  --prepare-release-venv
              Prepare a release-local backend venv using SANA_INSTALLER_RELEASE_DIR.
  --help      Show this help.
  --version   Show the script version.

Dependency planning and --plan-system-prerequisites may refresh stale APT indexes but do not install packages.
--prepare-system installs only the approved missing prerequisites; it never upgrades or removes packages.
--check and --plan-system-update remain read-only.
EOF
}


apt_candidate() {
    local package="$1"
    apt-cache policy "$package" 2>/dev/null | awk '/Candidate:/ {candidate=$2} END {if (candidate != "") print candidate}'
}

add_package_if_missing() {
    local package="$1"
    local candidate
    if [[ "$(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true)" == "installed" ]]; then
        printf 'PRESENT             %s\n' "$package"
        return 0
    fi
    candidate="$(apt_candidate "$package")"
    [[ -n "$candidate" && "$candidate" != "(none)" ]] ||
        die "No APT candidate is available for required package '$package'."
    packages+=("$package")
    printf 'PLANNED             %s (candidate %s)\n' "$package" "$candidate"
}

command_exists() {
    command -v "$1" >/dev/null 2>&1
}

section() {
    printf '\n========== %s ==========\n' "$1"
}

show_command_version() {
    local command_name="$1"
    shift

    if command_exists "$command_name"; then
        printf '%-16s %s\n' "$command_name" "$("$@" 2>&1 | head -n 1 || true)"
    else
        printf '%-16s %s\n' "$command_name" "not installed"
    fi
}

show_unit_state() {
    local unit="$1"
    local state="not available"

    if command_exists systemctl; then
        state="$(systemctl is-active "$unit" 2>/dev/null || true)"
        [[ -n "$state" ]] || state="unknown"
    fi

    printf '%-34s %s\n' "$unit" "$state"
}

run_postgres_diagnostics() {
    local db_name="$1"
    local db_role="$2"
    local sql
    local psql_output

    if ! command_exists psql; then
        warn "psql is unavailable; PostgreSQL database details were not checked."
        return 0
    fi

    # These values are interpolated into SQL identifiers/literals below.
    # Restrict them to conventional PostgreSQL role/database names.
    if [[ ! "$db_name" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]]; then
        warn "SANA_DB_NAME contains unsupported characters; skipping database inspection."
        return 0
    fi
    if [[ ! "$db_role" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]]; then
        warn "SANA_DB_USER contains unsupported characters; skipping role inspection."
        return 0
    fi

    sql="SELECT datname || E'\\t' || pg_get_userbyid(datdba) || E'\\t' || pg_size_pretty(pg_database_size(datname)) FROM pg_database WHERE datname = '$db_name';"

    if [[ "$EUID" -eq 0 ]]; then
        if ! command_exists runuser; then
            warn "runuser is unavailable; cannot safely query PostgreSQL as its service account."
            return 0
        fi
        if ! psql_output="$(runuser -u postgres -- psql -X -A -t -v ON_ERROR_STOP=1 -d postgres -c "$sql" 2>&1)"; then
            warn "Could not query PostgreSQL database metadata: $psql_output"
            return 0
        fi
    elif command_exists sudo; then
        if ! psql_output="$(sudo -u postgres psql -X -A -t -v ON_ERROR_STOP=1 -d postgres -c "$sql" 2>&1)"; then
            warn "Could not query PostgreSQL database metadata: $psql_output"
            return 0
        fi
    else
        warn "Neither root access nor sudo is available; PostgreSQL database details were not checked."
        return 0
    fi

    if [[ -n "$psql_output" ]]; then
        local found_name found_owner found_size
        IFS=$'\t' read -r found_name found_owner found_size <<< "$psql_output"
        printf 'Database           %s\n' "$found_name"
        printf 'Database owner     %s\n' "$found_owner"
        printf 'Database size      %s\n' "$found_size"
    else
        printf 'Database           %s (not found)\n' "$db_name"
    fi

    if [[ -n "$psql_output" ]]; then
        local role_sql role_output
        role_sql="SELECT rolname || E'\\t' || rolcanlogin::text || E'\\t' || has_database_privilege(rolname, '$db_name', 'CONNECT')::text FROM pg_roles WHERE rolname = '$db_role';"
        if [[ "$EUID" -eq 0 ]]; then
            role_output="$(runuser -u postgres -- psql -X -A -t -v ON_ERROR_STOP=1 -d postgres -c "$role_sql" 2>/dev/null || true)"
        else
            role_output="$(sudo -u postgres psql -X -A -t -v ON_ERROR_STOP=1 -d postgres -c "$role_sql" 2>/dev/null || true)"
        fi

        if [[ -n "$role_output" ]]; then
            local role_name can_login can_connect
            IFS=$'\t' read -r role_name can_login can_connect <<< "$role_output"
            printf 'Database role      %s\n' "$role_name"
            printf 'Role can login     %s\n' "$can_login"
            printf 'Role can connect   %s\n' "$can_connect"
        else
            printf 'Database role      %s (not found)\n' "$db_role"
        fi
    fi
}


show_host_capacity() {
    section "HOST CAPACITY"
    printf 'Hostname           %s\n' "$(hostnamectl --static 2>/dev/null || hostname)"
    printf 'Uptime             %s\n' "$(uptime -p 2>/dev/null || uptime)"
    if command_exists nproc; then
        printf 'CPU cores          %s\n' "$(nproc)"
    fi
    if command_exists free; then
        free -h | awk 'NR == 1 || NR == 2'
    else
        warn "free is unavailable; memory capacity was not checked."
    fi
    if command_exists df; then
        df -hT / /opt /var 2>/dev/null | awk '!seen[$1 FS $7]++'
    fi
}

show_network_state() {
    section "NETWORK"
    if command_exists ip; then
        printf '%s\n' "Network addresses:"
        ip -brief address show 2>/dev/null || true
        printf '%s\n' "Default route:"
        ip route show default 2>/dev/null || true
    else
        warn "ip command is unavailable; network interfaces were not inspected."
    fi

    if command_exists getent; then
        if getent ahosts github.com >/dev/null 2>&1; then
            printf 'DNS github.com     available\n'
        else
            printf 'DNS github.com     unavailable\n'
        fi
    fi

    if command_exists curl; then
        if curl --connect-timeout 5 --max-time 8 -fsSI https://github.com >/dev/null 2>&1; then
            printf 'HTTPS github.com   reachable\n'
        else
            printf 'HTTPS github.com   unavailable\n'
        fi
    else
        printf 'HTTPS github.com   not checked (curl not installed)\n'
    fi
}

show_package_manager_state() {
    section "PACKAGE MANAGER"
    if command_exists apt-get; then
        printf 'Package manager    apt/dpkg\n'
        if [[ -d /var/lib/apt/lists ]]; then
            local newest_list
            newest_list="$(find /var/lib/apt/lists -maxdepth 1 -type f ! -name lock -printf '%T@\n' 2>/dev/null | sort -nr | head -n 1 || true)"
            if [[ -n "$newest_list" ]]; then
                printf 'APT list timestamp %s\n' "$(date -d "@${newest_list%.*}" '+%Y-%m-%d %H:%M:%S %Z' 2>/dev/null || printf 'unknown')"
            else
                printf 'APT package lists empty\n'
            fi
        fi

        if command_exists fuser; then
            local lock_busy=0
            for lock_file in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock; do
                if fuser "$lock_file" >/dev/null 2>&1; then
                    printf 'Package lock busy  %s\n' "$lock_file"
                    lock_busy=1
                fi
            done
            if [[ "$lock_busy" -eq 0 ]]; then
                printf 'Package locks      no active holder detected\n'
            fi
        else
            printf 'Package locks      not checked (fuser unavailable)\n'
        fi

        if [[ -d /var/lib/apt/lists ]] && find /var/lib/apt/lists -maxdepth 1 -type f -print -quit 2>/dev/null | grep -q .; then
            local simulated_upgrades
            simulated_upgrades="$(apt-get -s upgrade 2>/dev/null | awk '/^Inst / {count++} END {print count+0}')"
            printf 'Upgradable packages (cached metadata) %s\n' "$simulated_upgrades"
        else
            printf 'Upgradable packages not checked (APT lists are empty)\n'
        fi
    elif command_exists dnf; then
        printf 'Package manager    dnf\n'
        printf 'Package updates    not queried in read-only check\n'
    elif command_exists yum; then
        printf 'Package manager    yum\n'
        printf 'Package updates    not queried in read-only check\n'
    else
        printf 'Package manager    unsupported / not detected\n'
    fi

    if command_exists sudo; then
        if sudo -n true >/dev/null 2>&1; then
            printf 'Privilege access   passwordless sudo available\n'
        else
            printf 'Privilege access   sudo available (may require password)\n'
        fi
    else
        printf 'Privilege access   sudo not installed\n'
    fi
}

show_security_state() {
    section "FIREWALL"
    if command_exists ufw; then
        local ufw_state
        ufw_state="$(ufw status 2>/dev/null | head -n 1 || true)"
        if [[ -z "$ufw_state" ]] && command_exists sudo; then
            ufw_state="$(sudo -n ufw status 2>/dev/null | head -n 1 || true)"
        fi
        printf 'UFW                %s\n' "${ufw_state:-status unavailable without elevated privileges}"
    elif command_exists firewall-cmd; then
        printf 'firewalld          detected\n'
    else
        printf 'Firewall           UFW/firewalld not detected\n'
    fi
}

run_system_update_plan() {
    section "SYSTEM UPDATE PLAN"

    if ! command_exists apt-get; then
        die "This update planner currently supports APT-based systems only. No changes were made."
    fi

    if ! command_exists fuser; then
        die "fuser is required to check package-manager locks safely. Install it separately, then retry."
    fi

    local lock_file
    for lock_file in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock; do
        if fuser "$lock_file" >/dev/null 2>&1; then
            die "Package manager lock is busy ($lock_file). Wait for the active package operation to finish."
        fi
    done

    if [[ ! -d /var/lib/apt/lists ]] || ! find /var/lib/apt/lists -maxdepth 1 -type f -print -quit 2>/dev/null | grep -q .; then
        die "APT package lists are empty. Run the approved package-index refresh before planning updates."
    fi

    local simulation_output
    if ! simulation_output="$(apt-get -s upgrade 2>&1)"; then
        die "APT upgrade simulation failed. No changes were made. Details: $simulation_output"
    fi

    printf 'Operation          apt-get upgrade (simulation only)\n'
    printf 'Package index      existing cached metadata; not refreshed\n'
    printf 'Package changes    none (simulation)\n'

    local summary
    summary="$(printf '%s\n' "$simulation_output" | awk '/^[0-9]+ upgraded, / {print; found=1} END {if (!found) print "APT summary unavailable"}')"
    printf 'Simulation summary %s\n' "$summary"

    local package_names
    package_names="$(printf '%s\n' "$simulation_output" | awk '/^Inst / {print "  " $2}')"
    if [[ -n "$package_names" ]]; then
        printf 'Planned packages:\n%s\n' "$package_names"
    else
        printf 'Planned packages  none reported by APT\n'
    fi

    if printf '%s\n' "$simulation_output" | grep -q 'kept back'; then
        printf '\nPackages kept back by apt-get upgrade:\n'
        printf '%s\n' "$simulation_output" | sed -n '/kept back/,$p' | head -n 12
    fi

    log "Read-only update plan completed. No package indexes, packages, services, or configuration were changed."
    log "This plan uses cached APT metadata and does not authorize or execute updates."
}

run_package_index_refresh() {
    section "APT PACKAGE-INDEX REFRESH"

    if ! command_exists apt-get; then
        die "This operation supports APT-based systems only. No changes were made."
    fi

    if ! command_exists fuser; then
        die "fuser is required to check package-manager locks safely. No changes were made."
    fi

    if [[ "$EUID" -ne 0 ]] && ! command_exists sudo; then
        die "Root privileges or sudo are required. No changes were made."
    fi

    local lock_file
    for lock_file in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock; do
        if fuser "$lock_file" >/dev/null 2>&1; then
            die "Package manager lock is busy ($lock_file). Wait for the active package operation to finish."
        fi
    done

    printf 'Operation          apt-get update\n'
    printf 'Purpose            Refresh local APT package indexes only\n'
    printf 'Package changes    none (no install/upgrade/remove/configure)\n'
    printf 'Service/database   no service restart or database modification\n'
    printf '\n'

    # Recheck locks immediately before invoking APT to reduce race conditions.
    for lock_file in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock; do
        if fuser "$lock_file" >/dev/null 2>&1; then
            die "Package manager lock became busy ($lock_file). Refresh was not started."
        fi
    done

    log "Starting automatic APT package-index refresh. No package installation or upgrade will be run."
    if [[ "$EUID" -eq 0 ]]; then
        apt-get update
    else
        sudo apt-get update
    fi

    log "APT package-index refresh command completed successfully."
    log "No package upgrades, installations, removals, service restarts, or database changes were requested."
}


ensure_package_index_fresh() {
    section "APT PACKAGE-INDEX FRESHNESS"

    if ! command_exists apt-get; then
        die "Automatic APT index checks currently support APT-based systems only."
    fi

    local newest_list now age index_file file_timestamp
    newest_list=0
    if [[ -d /var/lib/apt/lists ]]; then
        while IFS= read -r -d '' index_file; do
            file_timestamp="$(stat -c '%Y' "$index_file" 2>/dev/null || true)"
            [[ "$file_timestamp" =~ ^[0-9]+$ ]] || continue
            if (( file_timestamp > newest_list )); then
                newest_list="$file_timestamp"
            fi
        done < <(find /var/lib/apt/lists -maxdepth 1 -type f -print0 2>/dev/null)
    fi

    now="$(date +%s)"
    if (( newest_list > 0 )); then
        age=$(( now - newest_list ))
        if (( age < 0 )); then
            age=0
        fi
        printf 'Newest index age  %s seconds\n' "$age"
        if (( age < 86400 )); then
            log "APT package indexes are fresh (less than 24 hours old); refresh skipped."
            return 0
        fi
    else
        printf 'APT package lists  missing or empty\n'
    fi

    log "APT package indexes are missing or at least 24 hours old; refreshing automatically."
    run_package_index_refresh
}



fetch_release_manifest() {
    local destination="$1"
    local release_json release_metadata manifest_url

    if [[ -n "${SANA_INSTALLER_MANIFEST_URL:-}" ]]; then
        manifest_url="$SANA_INSTALLER_MANIFEST_URL"
        [[ "$manifest_url" == https://raw.githubusercontent.com/IrajAzarvand/SANA/*/release/manifest.json ]] ||
            die "Test manifest override must point to the SANA release/manifest.json on raw.githubusercontent.com."
        printf 'Manifest source     explicit test override\n'
    else
        if ! release_json="$(curl --connect-timeout 8 --max-time 20 -fsS \
            -H 'Accept: application/vnd.github+json' \
            -H 'X-GitHub-Api-Version: 2022-11-28' \
            https://api.github.com/repos/IrajAzarvand/SANA/releases/latest)"; then
            die "Could not retrieve the latest stable SANA GitHub Release. No changes were made."
        fi
        if ! release_metadata="$(printf '%s' "$release_json" | python3 -c '
import json, re, sys
from urllib.parse import urlparse
try:
    release = json.load(sys.stdin)
    if release.get("draft") or release.get("prerelease"):
        raise ValueError("latest endpoint returned a draft or prerelease")
    tag = release.get("tag_name", "")
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise ValueError("release tag is not a stable semantic version")
    assets = {item.get("name"): item for item in release.get("assets", [])}
    manifest = assets.get("manifest.json")
    if not manifest:
        raise ValueError("Release asset manifest.json is missing")
    url = manifest.get("browser_download_url", "")
    parsed = urlparse(url)
    expected = f"/IrajAzarvand/SANA/releases/download/{tag}/manifest.json"
    if parsed.scheme != "https" or parsed.hostname != "github.com" or parsed.path != expected:
        raise ValueError("manifest URL is not the expected official SANA Release asset")
    print(tag)
    print(url)
except Exception as exc:
    print(f"Invalid GitHub Release metadata: {exc}", file=sys.stderr)
    sys.exit(1)
')"; then
            die "GitHub Release metadata is invalid or incomplete. No changes were made."
        fi
        local release_fields=()
        mapfile -t release_fields <<< "$release_metadata"
        (( ${#release_fields[@]} == 2 )) || die "Unexpected GitHub Release metadata format."
        printf 'Stable release tag  %s\n' "${release_fields[0]}"
        manifest_url="${release_fields[1]}"
        printf 'Manifest source     GitHub Release asset\n'
    fi

    curl --connect-timeout 8 --max-time 45 --fail --location --silent --show-error \
        --proto '=https' --tlsv1.2 --output "$destination" "$manifest_url" ||
        die "Could not download the selected SANA Release manifest. No changes were made."
}

validate_release_manifest() {
    local manifest_file="$1"
    python3 - "$manifest_file" <<'PY'
import json, os, re, sys
from urllib.parse import urlparse

def require(condition, message):
    if not condition:
        raise ValueError(message)

def valid_https_url(value, host, path=None):
    parsed = urlparse(value)
    return (parsed.scheme == "https" and parsed.hostname == host
            and (path is None or parsed.path == path))

try:
    with open(sys.argv[1], encoding="utf-8") as stream:
        data = json.load(stream)

    require(data.get("schema_version") == 2, "unsupported schema_version; expected 2")
    require(data.get("metadata_revision") == 2, "unsupported metadata_revision")
    product = data["product"]
    tag, version = product["release_tag"], product["version"]
    require(re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag) and tag == "v" + version,
            "product version and release tag do not match")
    require(product.get("name") == "SANA", "unexpected product name")
    require(product.get("release_channel") == "stable", "only stable product Releases are accepted")

    platform = data["platform"]
    require(platform["os"]["family"] == "ubuntu", "unsupported operating-system family")
    minimum_os_version = platform["os"]["minimum_version"]
    require(isinstance(minimum_os_version, str)
            and re.fullmatch(r"[0-9]+\.[0-9]+", minimum_os_version),
            "invalid minimum Ubuntu version format")
    require(tuple(map(int, minimum_os_version.split("."))) >= (24, 4),
            "manifest minimum Ubuntu version must be 24.04 or newer")
    require("x86_64" in platform["architecture"], "x86_64 platform support is missing")

    components = data["components"]
    for name in ("backend", "panel", "gps_worker", "map", "traccar",
                 "postgresql", "postgis", "nginx"):
        require(isinstance(components.get(name), dict), f"missing component: {name}")
    require(components["backend"]["framework"] == "Django"
            and components["backend"]["framework_version"], "invalid backend framework metadata")
    require(components["panel"]["framework"] == "React"
            and components["panel"]["build_tool"] == "Vite", "invalid panel metadata")
    require(re.fullmatch(r"[0-9]+", str(components["panel"]["node_series"])),
            "invalid Node.js series")
    require(components["gps_worker"]["python_series"] == data["runtime"]["python"]["series"],
            "GPS worker and shared Python series do not match")

    traccar = components["traccar"]
    traccar_asset = traccar["linux_x86_64"]
    require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", traccar["version"]),
            "invalid Traccar version")
    require(valid_https_url(traccar_asset["url"], "github.com")
            and traccar_asset["url"].endswith("/" + traccar_asset["asset"]),
            "invalid Traccar release asset URL")
    require(re.fullmatch(r"[0-9a-f]{64}", traccar_asset["sha256"]),
            "invalid Traccar SHA-256")

    runtime = data["runtime"]
    python = runtime["python"]
    series, py_version = python["series"], python["version"]
    source = python["source"]
    url, digest = source["url"], source["sha256"]
    require(re.fullmatch(r"3\.\d+", series), "invalid Python series")
    require(re.fullmatch(re.escape(series) + r"\.\d+", py_version),
            "Python version does not match declared series")
    require(valid_https_url(url, "www.python.org",
            f"/ftp/python/{py_version}/Python-{py_version}.tar.xz"),
            "Python source is not the expected official Python.org archive")
    require(re.fullmatch(r"[0-9a-f]{64}", digest), "invalid Python SHA-256")
    require(runtime["node"]["series"] == components["panel"]["node_series"],
            "Node.js runtime and panel series do not match")
    require(isinstance(runtime["java"]["major"], int) and runtime["java"]["major"] >= 17,
            "invalid Java major version")
    database = runtime["database"]
    require(database["postgresql_major"] == components["postgresql"]["major"],
            "PostgreSQL major version mismatch")
    require(database["postgis_series"] == components["postgis"]["version_series"],
            "PostGIS version mismatch")
    require(components["postgis"]["compatible_postgresql_major"] == database["postgresql_major"],
            "PostGIS/PostgreSQL compatibility mismatch")

    dependencies = data["dependencies"]
    expected_dependencies = {
        "backend": ["python", "postgresql"],
        "panel_build": ["node"],
        "gps_worker": ["python", "postgresql"],
        "traccar": ["java"],
        "postgis": ["postgresql"],
        "nginx": ["backend", "panel", "traccar"],
    }
    require(dependencies == expected_dependencies, "dependency graph is missing, unexpected, or inconsistent")
    for name, expected in {
        "backend": ["python", "postgresql"],
        "panel": ["node"],
        "gps_worker": ["python", "postgresql"],
        "traccar": ["java"],
        "postgis": ["postgresql"],
    }.items():
        require(components[name].get("depends_on") == expected,
                f"component dependency declaration mismatch: {name}")

    services = data["services"]
    for name in ("postgresql", "sana_backend", "traccar", "nginx", "ssh"):
        require(isinstance(services.get(name), dict), f"missing service definition: {name}")
    for name in ("postgresql", "sana_backend", "traccar"):
        service = services[name]
        port = service["default_port"]
        require(isinstance(port, int) and 1 <= port <= 65535, f"invalid default port: {name}")
        require(service["protocol"] == "tcp" and service["public_exposure"] is False,
                f"internal service must not be public: {name}")
        require(service["preserve_existing_port"] is True,
                f"existing service port must be preserved: {name}")
    require(services["sana_backend"]["bind_address"] == "127.0.0.1",
            "backend must bind to loopback by default")
    require(services["traccar"]["bind_address"] == "127.0.0.1",
            "Traccar management endpoint must bind to loopback by default")
    require(services["nginx"]["public_ports"] == [80, 443]
            and services["nginx"]["public_exposure"] is True,
            "invalid public reverse-proxy ports")
    require(services["ssh"]["never_assume_default_port"] is True
            and services["ssh"]["port_policy"] == "detect-active-listener-and-preserve",
            "SSH port must be detected and preserved")

    firewall = data["firewall"]
    for key in ("preserve_existing_rules", "never_flush_existing_rules",
                "protect_active_ssh_access", "backup_before_changes",
                "verify_management_access_after_changes", "rollback_on_failed_verification"):
        require(firewall.get(key) is True, f"unsafe or missing firewall policy: {key}")
    require(set(firewall["deny_public_access_to"]) >=
            {"postgresql", "sana_backend", "traccar"},
            "internal services are not all protected from public exposure")
    require(firewall["policy"] == "least-privilege", "unsupported firewall policy")

    installation = data["installation"]
    package_policy = installation["package_manager"]
    require(package_policy["install_missing_only"] is True
            and package_policy["allow_unrelated_upgrades"] is False
            and package_policy["allow_package_removals"] is False,
            "unsafe package-manager policy")
    existing = installation["existing_components"]
    require(all(existing.get(key) is True for key in
            ("detect_before_install", "reuse_if_compatible_and_healthy",
             "preserve_user_configuration", "preserve_application_and_database_data",
             "do_not_overwrite_unknown_files")),
            "unsafe existing-component policy")
    recovery = installation["recovery"]
    require(all(recovery.get(key) is True for key in
            ("inspect_actual_host_before_recovery", "verify_recorded_state_against_actual_host",
             "prefer_resume_or_repair_over_reinstall", "backup_before_irreversible_or_high_impact_changes",
             "require_explicit_approval_for_data_loss", "keep_failed_release_and_logs")),
            "unsafe recovery policy")
    require(installation["release_retention"]["keep_active_and_previous_releases"] == 3,
            "unexpected release retention policy")

    artifact = data["release_artifact"]
    name, artifact_digest = artifact["name"], artifact["sha256"]
    require(re.fullmatch(r"sana-" + re.escape(tag) + r"\.tar\.gz", name),
            "invalid SANA source package filename")
    test_override = bool(os.environ.get("SANA_INSTALLER_MANIFEST_URL"))
    if artifact_digest is None and test_override and product.get("source_commit") == "resolved-from-release-tag":
        pass
    else:
        require(re.fullmatch(r"[0-9a-f]{64}", artifact_digest or ""),
                "invalid or missing SANA source package SHA-256")
    require(artifact.get("format") == "tar.gz", "unsupported SANA source package format")
    require(artifact.get("includes") == ["sana-backend", "sana-gps", "sana-map", "sana-panel"],
            "unexpected SANA source package component list")
    source_commit = product.get("source_commit", "")
    require((test_override and source_commit == "resolved-from-release-tag")
            or re.fullmatch(r"[0-9a-f]{40}", source_commit),
            "invalid source commit in Release manifest")

    print(tag)
    print(version)
    print(series)
    print(py_version)
    print(url)
    print(digest)
    print(name)
    print(artifact_digest)
except Exception as exc:
    print(f"Invalid SANA Release manifest: {exc}", file=sys.stderr)
    sys.exit(1)
PY
}

check_dependencies() {
    local manifest_tmp metadata
    section "SANA RELEASE DEPENDENCY MANIFEST"
    manifest_tmp="$(mktemp)"
    fetch_release_manifest "$manifest_tmp"
    metadata="$(validate_release_manifest "$manifest_tmp")"
    rm -f -- "$manifest_tmp"

    local fields=()
    mapfile -t fields <<< "$metadata"
    (( ${#fields[@]} == 8 )) || die "Release manifest returned an unexpected metadata field count."
    printf 'Product release     %s (%s)\n' "${fields[0]}" "${fields[1]}"
    printf 'Python runtime      %s (series %s)\n' "${fields[3]}" "${fields[2]}"
    printf 'Python source       %s\n' "${fields[4]}"
    printf 'Python SHA-256      %s\n' "${fields[5]}"
    printf 'SANA source package %s\n' "${fields[6]}"
    if [[ "${fields[7]}" == "None" ]]; then
        printf 'Package SHA-256     NOT PROVIDED (test override only)\n'
    else
        printf 'Package SHA-256     %s\n' "${fields[7]}"
    fi

    section "BOOTSTRAP TOOLS"
    local missing=0 tool
    for tool in curl python3 sha256sum tar; do
        if command_exists "$tool"; then
            printf 'AVAILABLE           %s\n' "$tool"
        else
            printf 'MISSING             %s\n' "$tool"
            missing=1
        fi
    done
    (( missing == 0 )) || die "One or more bootstrap tools are missing. No changes were made."

    section "RELEASE COMPONENTS"
    printf '%s\n' "SANA source is distributed as a dedicated Release archive; the installer does not clone or download the full repository."
    if [[ "${fields[7]}" == "None" ]]; then
        warn "The test manifest intentionally has no SANA archive checksum; package integrity is NOT verified and this manifest cannot authorize a package download or installation."
        printf '%s\n' "Pinned Python source checksum is present and validated."
    else
        printf '%s\n' "SANA archive checksum is declared and format-validated; the archive itself has not yet been downloaded or hashed."
        printf '%s\n' "Pinned Python source checksum is present and format-validated."
    fi
    log "Read-only SANA Release manifest audit completed."
    log "No application package, repository clone, service, configuration, or database was changed."
}

plan_dependencies() {
    ensure_package_index_fresh

    local repo_root python_version
    local backend_lock frontend_manifest frontend_lock gps_requirements
    local node_major node_minor
    local packages=()
    repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
    backend_lock="$repo_root/sana-backend/requirements-production.lock"
    frontend_manifest="$repo_root/sana-panel/package.json"
    frontend_lock="$repo_root/sana-panel/package-lock.json"
    gps_requirements="$repo_root/sana-gps/requirements.txt"

    section "PROJECT DEPENDENCY MANIFESTS"
    for manifest in "$backend_lock" "$frontend_manifest" "$frontend_lock" "$gps_requirements"; do
        if [[ -s "$manifest" ]]; then
            printf 'PRESENT             %s\n' "${manifest#"$repo_root"/}"
        else
            printf 'MISSING/EMPTY       %s\n' "${manifest#"$repo_root"/}"
        fi
    done

    section "BUILD / SOURCE TOOLS"
    for tool in git node npm curl; do
        if command_exists "$tool"; then
            printf 'AVAILABLE           %s\n' "$tool"
        else
            printf 'MISSING             %s\n' "$tool"
        fi
    done

    section "BACKEND DEPLOYMENT TOOLCHAIN"
    printf '%s\n' "Project Python runtime is planned separately with --plan-python-runtime (isolated under /opt/sana)."

    local node_needed=0 installed_node node_candidate candidate_node_version
    if command_exists node; then
        installed_node="$(node --version 2>/dev/null | sed 's/^v//' || true)"
        if [[ "$installed_node" =~ ^([0-9]+)\.([0-9]+)\. ]]; then
            local node_major="${BASH_REMATCH[1]}" node_minor="${BASH_REMATCH[2]}"
            if (( (node_major == 20 && node_minor >= 19) || (node_major == 22 && node_minor >= 12) || node_major > 22 )); then
                printf 'PRESENT             nodejs (%s; Vite-compatible)\n' "$installed_node"
            else
                node_needed=1
                warn "Installed Node.js $installed_node does not satisfy Vite's engine requirement."
            fi
        else
            die "Installed Node.js version could not be evaluated safely."
        fi
    else
        node_needed=1
    fi
    if (( node_needed == 1 )); then
        node_candidate="$(apt_candidate nodejs)"
        [[ -n "$node_candidate" && "$node_candidate" != "(none)" ]] ||
            die "No APT candidate for Node.js. A compatible source must be configured deliberately; no repository will be added automatically."
        candidate_node_version="${node_candidate#*:}"
        if [[ ! "$candidate_node_version" =~ ^([0-9]+\.[0-9]+\.[0-9]+) ]]; then
            die "Cannot evaluate APT Node.js candidate version '$node_candidate'."
        fi
        candidate_node_version="${BASH_REMATCH[1]}"
        if ! { dpkg --compare-versions "$candidate_node_version" ge 22.12.0 ||
               { dpkg --compare-versions "$candidate_node_version" ge 20.19.0 &&
                 dpkg --compare-versions "$candidate_node_version" lt 21.0.0; }; }; then
            die "APT Node.js candidate ($node_candidate) is outside Vite's supported range (^20.19.0 or >=22.12.0). No repository will be added automatically."
        fi
        packages+=(nodejs)
        printf 'PLANNED             nodejs (candidate %s; Vite-compatible)\n' "$node_candidate"
    fi

    local installed_npm npm_candidate
    if command_exists npm; then
        installed_npm="$(npm --version 2>/dev/null || true)"
        if [[ "$installed_npm" =~ ^([0-9]+)\. ]] && (( BASH_REMATCH[1] >= 9 )); then
            printf 'PRESENT             npm (%s; package-lock v3 compatible)\n' "$installed_npm"
        else
            npm_candidate="$(apt_candidate npm)"
            [[ -n "$npm_candidate" && "$npm_candidate" != "(none)" ]] || die "No APT candidate for npm."
            local candidate_npm_version="${npm_candidate#*:}"
            [[ "$candidate_npm_version" =~ ^([0-9]+)\.[0-9]+ ]] || die "Cannot evaluate APT npm candidate version '$npm_candidate'."
            local candidate_npm_major="${BASH_REMATCH[1]}"
            (( candidate_npm_major >= 9 )) || die "APT npm candidate ($npm_candidate) is below the package-lock v3 baseline (>=9)."
            packages+=(npm)
            printf 'PLANNED             npm (candidate %s)\n' "$npm_candidate"
        fi
    else
        npm_candidate="$(apt_candidate npm)"
        [[ -n "$npm_candidate" && "$npm_candidate" != "(none)" ]] || die "No APT candidate for npm."
        local candidate_npm_version="${npm_candidate#*:}"
        [[ "$candidate_npm_version" =~ ^([0-9]+)\.[0-9]+ ]] || die "Cannot evaluate APT npm candidate version '$npm_candidate'."
        local candidate_npm_major="${BASH_REMATCH[1]}"
        (( candidate_npm_major >= 9 )) || die "APT npm candidate ($npm_candidate) is below the package-lock v3 baseline (>=9)."
        packages+=(npm)
        printf 'PLANNED             npm (candidate %s)\n' "$npm_candidate"
    fi

    add_package_if_missing nginx
    add_package_if_missing postgresql
    add_package_if_missing postgresql-client

    section "DEFERRED RELEASE-SPECIFIC COMPONENTS"
    printf '%s\n' "Java/Traccar: deferred until the selected SANA release declares Traccar and Java compatibility."
    printf '%s\n' "PostGIS extension: deferred until PostgreSQL major-version compatibility is resolved."
    printf '%s\n' "Firewall, network configuration, and service activation are excluded from this plan."

    section "APT INSTALL SIMULATION"
    if (( ${#packages[@]} == 0 )); then
        printf 'Missing packages    none\n'
        log "Baseline APT dependencies are already installed."
    else
        printf 'Requested packages:\n'
        printf '  %s\n' "${packages[@]}"
        local simulation_output
        if ! simulation_output="$(apt-get -s --no-install-recommends --no-upgrade --no-remove install "${packages[@]}" 2>&1)"; then
            printf '%s\n' "$simulation_output" | sed -E 's#https?://[^ ]+# [repository URL redacted]#g'
            die "APT dependency simulation failed. No changes were made."
        fi
        if printf '%s\n' "$simulation_output" | grep -q '^Remv '; then
            printf '%s\n' "$simulation_output" | awk '/^Remv / {print "  " $0}'
            die "APT simulation proposes removing installed packages. Automatic dependency installation is blocked."
        fi
        if printf '%s\n' "$simulation_output" | grep -Eq '^Inst [^ ]+ \['; then
            printf '%s\n' "$simulation_output" | awk '/^Inst [^ ]+ \[/ {print "  " $0}'
            die "APT simulation proposes upgrading already-installed packages. The planner will not perform system upgrades."
        fi
        printf '%s\n' "$simulation_output" | awk '
            /^Inst / {print "INSTALL " $2}
            /^Conf / {print "CONFIG  " $2}
            /^[0-9]+ upgraded, / {print "SUMMARY " $0}
        '
    fi

    section "PLAN SAFETY SUMMARY"
    log "Dependency plan completed; no packages were installed, upgraded, removed, or configured."
    log "Compatible installed packages are preserved; only missing baseline packages were considered."
    log "No package source, firewall, network, service, application configuration, or database was changed."
    log "This option simulates package installation only; stale APT indexes may have been refreshed automatically."
}


plan_python_runtime() {
    section "ISOLATED PROJECT PYTHON RUNTIME PLAN"

    local os_id=""
    if [[ -r /etc/os-release ]]; then
        # shellcheck disable=SC1091
        . /etc/os-release
        os_id="${ID:-}"
    fi
    case "$os_id" in
        ubuntu|debian) ;;
        *) die "Python runtime planning supports Ubuntu/Debian APT hosts only (detected: ${os_id:-unknown}). No changes were made." ;;
    esac

    local release_manifest metadata python_series python_version source_url source_sha256
    release_manifest="$(mktemp)"
    fetch_release_manifest "$release_manifest"
    metadata="$(validate_release_manifest "$release_manifest")"
    rm -f -- "$release_manifest"
    local metadata_fields=()
    mapfile -t metadata_fields <<< "$metadata"
    (( ${#metadata_fields[@]} == 8 )) || die "Release manifest returned an unexpected metadata field count."
    python_series="${metadata_fields[2]}"
    python_version="${metadata_fields[3]}"
    source_url="${metadata_fields[4]}"
    source_sha256="${metadata_fields[5]}"

    printf 'Required Python    %s (from release manifest)\n' "$python_version"
    printf 'Runtime prefix     %s/runtimes/python-%s\n' "$APP_ROOT" "$python_series"

    printf 'Source URL         %s\n' "$source_url"
    printf 'SHA-256            %s\n' "$source_sha256"

    for tool in python3 apt-get apt-cache dpkg-query dpkg fuser stat; do
        command_exists "$tool" || die "Required planning tool '$tool' is unavailable. No changes were made."
    done

    local lock_file
    for lock_file in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock; do
        fuser "$lock_file" >/dev/null 2>&1 && die "Package manager lock is busy ($lock_file). No changes were made."
    done

    ensure_package_index_fresh

    local interpreter="python${python_series}"
    local full_interpreter="$APP_ROOT/runtimes/python-$python_series/bin/$interpreter"
    if [[ -x "$full_interpreter" ]]; then
        local runtime_version
        runtime_version="$("$full_interpreter" -c 'import sys; print(".".join(map(str, sys.version_info[:3])))' 2>/dev/null || true)"
        [[ "$runtime_version" == "$python_version" ]] ||
            die "An interpreter exists at the planned runtime path but does not match pinned release version $python_version."
        printf 'Runtime status     PRESENT (%s)\n' "$runtime_version"
        printf 'Build prerequisites Existing runtime means no source build is needed for this host.\n'
        log "Python runtime plan completed. No packages were installed or upgraded; stale APT indexes may have been refreshed."
        return 0
    fi

    if command_exists "$interpreter"; then
        local system_version
        system_version="$("$interpreter" -c 'import sys; print(".".join(map(str, sys.version_info[:3])))' 2>/dev/null || true)"
        if [[ "$system_version" == "$python_series".* ]]; then
            printf 'System interpreter PRESENT (%s), but it will not be used as the SANA runtime.\n' "$system_version"
        else
            printf 'System interpreter MISMATCH (%s); it will not be modified.\n' "${system_version:-unavailable}"
        fi
    else
        printf 'System interpreter NOT FOUND; no system Python package will be installed.\n'
    fi

    section "SOURCE-BUILD PREREQUISITES"
    printf '%s\n' "The project interpreter will be built into an isolated /opt/sana runtime prefix."
    printf '%s\n' "The Ubuntu system Python and its default interpreter links will remain untouched."
    printf '%s\n' "This command does not change PATH; legacy deploy_sana.sh continues to use system python3.12."
    printf '%s\n' "The pinned Python patch release, official source URL, and SHA-256 were loaded and validated from release/manifest.json."

    local build_packages=(
        build-essential
        pkg-config
        libssl-dev
        zlib1g-dev
        libbz2-dev
        libreadline-dev
        libsqlite3-dev
        libffi-dev
        liblzma-dev
        libncurses-dev
        xz-utils
    )
    local missing_packages=() package candidate
    for package in "${build_packages[@]}"; do
        if [[ "$(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true)" == "installed" ]]; then
            printf 'PRESENT             %s\n' "$package"
        else
            candidate="$(apt_candidate "$package")"
            [[ -n "$candidate" && "$candidate" != "(none)" ]] ||
                die "No APT candidate is available for build prerequisite '$package'."
            missing_packages+=("$package")
            printf 'PLANNED             %s (candidate %s)\n' "$package" "$candidate"
        fi
    done

    section "APT BUILD-DEPENDENCY SIMULATION"
    if (( ${#missing_packages[@]} == 0 )); then
        printf 'Missing packages    none\n'
        log "All listed Python source-build prerequisites are already installed."
    else
        printf 'Requested packages:\n'
        printf '  %s\n' "${missing_packages[@]}"
        local simulation_output
        if ! simulation_output="$(apt-get -s --no-install-recommends --no-upgrade --no-remove install "${missing_packages[@]}" 2>&1)"; then
            printf '%s\n' "$simulation_output" | sed -E 's#https?://[^ ]+# [repository URL redacted]#g'
            die "APT build-dependency simulation failed. No changes were made."
        fi
        if printf '%s\n' "$simulation_output" | grep -q '^Remv '; then
            printf '%s\n' "$simulation_output" | awk '/^Remv / {print "  " $0}'
            die "APT simulation proposes removing installed packages. Python runtime preparation is blocked."
        fi
        if printf '%s\n' "$simulation_output" | grep -Eq '^Inst [^ ]+ \['; then
            printf '%s\n' "$simulation_output" | awk '/^Inst [^ ]+ \[/ {print "  " $0}'
            die "APT simulation proposes upgrading already-installed packages. The planner will not perform system upgrades."
        fi
        printf '%s\n' "$simulation_output" | awk '
            /^Inst / {print "INSTALL " $2}
            /^Conf / {print "CONFIG  " $2}
            /^[0-9]+ upgraded, / {print "SUMMARY " $0}
        '
    fi

    section "PLAN SAFETY SUMMARY"
    log "Runtime plan completed; no packages were installed, upgraded, removed, or configured."
    log "No system Python, interpreter symlink, application file, service, or database was changed."
    log "This plan may refresh stale APT indexes, but it does not install or upgrade packages. The separate --install-python-runtime command performs the explicit source build and installation."
}



install_python_runtime() {
    section "INSTALL ISOLATED PYTHON RUNTIME"
    [[ "$EUID" -eq 0 ]] || die "Run this explicit installation command with sudo/root. No changes were made."
    for tool in python3 apt-get apt-cache dpkg-query dpkg fuser stat curl sha256sum tar make flock getconf install mv mktemp chmod grep sort tail awk sed find date; do
        command_exists "$tool" || die "Required installation tool '$tool' is unavailable. No changes were made."
    done

    local os_id=""
    if [[ -r /etc/os-release ]]; then
        # shellcheck disable=SC1091
        . /etc/os-release
        os_id="${ID:-}"
    fi
    case "$os_id" in
        ubuntu|debian) ;;
        *) die "Python runtime installation supports Ubuntu/Debian APT hosts only (detected: ${os_id:-unknown})." ;;
    esac

    local release_manifest metadata
    release_manifest="$(mktemp)"
    fetch_release_manifest "$release_manifest"
    metadata="$(validate_release_manifest "$release_manifest")"
    rm -f -- "$release_manifest"
    local metadata_fields=()
    mapfile -t metadata_fields <<< "$metadata"
    (( ${#metadata_fields[@]} == 8 )) || die "Release manifest returned an unexpected metadata field count."
    local python_series="${metadata_fields[2]}"
    local python_version="${metadata_fields[3]}"
    local source_url="${metadata_fields[4]}"
    local source_sha256="${metadata_fields[5]}"
    local runtime_prefix="/opt/sana/runtimes/python-$python_series"

    local interpreter="python${python_series}"

    printf 'Pinned Python       %s\n' "$python_version"
    printf 'Runtime destination %s\n' "$runtime_prefix"

    if [[ -e "$runtime_prefix" || -L "$runtime_prefix" ]]; then
        [[ -x "$runtime_prefix/bin/$interpreter" && ! -L "$runtime_prefix" ]] ||
            die "Runtime destination exists but is not a valid isolated Python installation; refusing to overwrite it."
        local existing_version
        existing_version="$("$runtime_prefix/bin/$interpreter" -c 'import sys; print(".".join(map(str, sys.version_info[:3])))' 2>/dev/null || true)"
        [[ "$existing_version" == "$python_version" ]] ||
            die "Existing isolated runtime version $existing_version does not match pinned $python_version; refusing to overwrite it."
        "$runtime_prefix/bin/$interpreter" -c 'import bz2, ctypes, ensurepip, lzma, readline, sqlite3, ssl, venv' ||
            die "Existing isolated runtime failed its standard-library verification."
        "$runtime_prefix/bin/$interpreter" -m pip --version >/dev/null ||
            die "Existing isolated runtime has no working pip installation."
        log "Pinned Python $python_version already exists and passed verification; source build skipped."
        return 0
    fi

    local sana_root="/opt/sana"
    local runtime_parent="$sana_root/runtimes"
    local work_parent="$sana_root/.staging"
    [[ ! -L "$sana_root" && ! -L "$runtime_parent" && ! -L "$work_parent" ]] ||
        die "A SANA installation/staging path is a symbolic link. Refusing to write through it."

    local lock_file
    for lock_file in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock; do
        fuser "$lock_file" >/dev/null 2>&1 && die "Package manager lock is busy ($lock_file). Wait and retry."
    done

    ensure_package_index_fresh

    local build_packages=(
        build-essential pkg-config libssl-dev zlib1g-dev libbz2-dev
        libreadline-dev libsqlite3-dev libffi-dev liblzma-dev
        libncurses-dev xz-utils
    )
    local missing_packages=() package simulation_output
    for package in "${build_packages[@]}"; do
        if [[ "$(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true)" != "installed" ]]; then
            local candidate
            candidate="$(apt_candidate "$package")"
            [[ -n "$candidate" && "$candidate" != "(none)" ]] ||
                die "No APT candidate for required build package '$package'."
            missing_packages+=("$package")
        fi
    done

    if (( ${#missing_packages[@]} > 0 )); then
        section "SAFE BUILD-DEPENDENCY INSTALLATION PLAN"
        printf 'Missing packages:\n'
        printf '  %s\n' "${missing_packages[@]}"
        if ! simulation_output="$(apt-get -s --no-install-recommends --no-upgrade --no-remove install "${missing_packages[@]}" 2>&1)"; then
            printf '%s\n' "$simulation_output" | sed -E 's#https?://[^ ]+# [repository URL redacted]#g'
            die "APT dependency simulation failed. No build dependencies were installed."
        fi
        if printf '%s\n' "$simulation_output" | grep -q '^Remv '; then
            printf '%s\n' "$simulation_output" | awk '/^Remv / {print "  " $0}'
            die "APT proposes removing installed packages. Installation is blocked."
        fi
        if printf '%s\n' "$simulation_output" | grep -Eq '^Inst [^ ]+ \['; then
            printf '%s\n' "$simulation_output" | awk '/^Inst [^ ]+ \[/ {print "  " $0}'
            die "APT proposes upgrading existing packages. Installation is blocked."
        fi
        printf '%s\n' "$simulation_output" | awk '/^Inst / {print "INSTALL " $2} /^[0-9]+ upgraded, / {print "SUMMARY " $0}'
        for lock_file in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock; do
            fuser "$lock_file" >/dev/null 2>&1 && die "Package manager lock became busy ($lock_file)."
        done
        log "Installing only missing Python build prerequisites; no upgrades/removals are permitted."
        DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --no-upgrade --no-remove "${missing_packages[@]}"
    else
        log "All required Python build prerequisites are already installed."
    fi

    install -d -o root -g root -m 0755 "$runtime_parent" "$work_parent"

    local work_dir
    work_dir="$(mktemp -d "$work_parent/python-${python_version}.XXXXXXXX")"
    chmod 0700 "$work_dir"
    local archive="$work_dir/Python-${python_version}.tar.xz"
    local source_dir="$work_dir/Python-${python_version}"
    local stage_root="$work_dir/destdir"
    local staged_prefix="$stage_root$runtime_prefix"

    section "PYTHON SOURCE DOWNLOAD"
    log "Downloading the official Python source archive."
    if ( : >/dev/tty ) 2>/dev/null; then
        if ! curl --fail --location --progress-bar --show-error --proto '=https' --tlsv1.2 \
            --retry 3 --retry-delay 2 --output "$archive" --stderr /dev/tty "$source_url"; then
            die "Python source download failed. Review curl's terminal message; partial archive retained at $work_dir."
        fi
    else
        log "No interactive terminal is attached; download progress cannot be drawn, so curl will report errors normally."
        if ! curl --fail --location --silent --show-error --proto '=https' --tlsv1.2 \
            --retry 3 --retry-delay 2 --output "$archive" "$source_url"; then
            die "Python source download failed. Partial archive retained at $work_dir."
        fi
    fi
    local actual_sha256
    actual_sha256="$(sha256sum "$archive" | awk '{print $1}')"
    [[ "$actual_sha256" == "$source_sha256" ]] ||
        die "Python source SHA-256 mismatch. Archive retained at $work_dir; nothing was extracted."

    log "SHA-256 verified. Extracting source archive."
    section "PYTHON SOURCE EXTRACTION"
    tar -xJf "$archive" -C "$work_dir"
    [[ -d "$source_dir" ]] || die "Expected extracted Python source directory is missing. Build workspace retained: $work_dir"

    cd "$source_dir"
    section "PYTHON SOURCE CONFIGURATION"
    log "Configuring Python $python_version for isolated prefix $runtime_prefix."
    ./configure --prefix="$runtime_prefix" --with-ensurepip=install
    local jobs
    jobs="$(getconf _NPROCESSORS_ONLN 2>/dev/null || printf '1')"
    [[ "$jobs" =~ ^[0-9]+$ ]] || jobs=1
    (( jobs > 2 )) && jobs=2
    (( jobs < 1 )) && jobs=1
    section "PYTHON SOURCE COMPILATION"
    log "Compiling Python using $jobs build job(s). Compiler commands are streamed as they run."
    make -j"$jobs"

    section "PYTHON STAGED INSTALLATION"
    log "Installing into an isolated staging directory; final runtime path is not written yet."
    make DESTDIR="$stage_root" altinstall
    local staged_interpreter="$staged_prefix/bin/$interpreter"
    [[ -x "$staged_interpreter" && -d "$staged_prefix/lib/$interpreter" ]] ||
        die "Staged interpreter or standard library is missing. Build workspace retained: $work_dir"

    [[ ! -e "$runtime_prefix" && ! -L "$runtime_prefix" ]] ||
        die "Runtime destination appeared during build. Staged files retained at $work_dir; no overwrite attempted."
    log "Publishing staged runtime to its permanent location."
    mv -T "$staged_prefix" "$runtime_prefix"

    local installed_interpreter="$runtime_prefix/bin/$interpreter"
    if ! "$installed_interpreter" - "$python_series" "$python_version" <<'PY'
import bz2, ctypes, ensurepip, lzma, readline, sqlite3, ssl, sys, venv
expected_series = tuple(map(int, sys.argv[1].split(".")))
expected_version = sys.argv[2]
if sys.version_info[:2] != expected_series or ".".join(map(str, sys.version_info[:3])) != expected_version:
    raise SystemExit(f"Unexpected Python version: {sys.version}; expected {expected_version}")
print("Python:", sys.version.split()[0])
print("Executable:", sys.executable)
print("OpenSSL:", ssl.OPENSSL_VERSION)
print("SQLite:", sqlite3.sqlite_version)
print("Core modules: OK")
PY
    then
        die "Permanent runtime was published but verification failed. It remains for diagnosis and will not be used automatically."
    fi
    "$installed_interpreter" -m pip --version >/dev/null ||
        die "Python runtime passed module checks but pip verification failed. Runtime retained for diagnosis."

    rm -rf -- "$work_dir"
    log "Python $python_version is installed and verified at $runtime_prefix."
    log "Temporary source/build/staging files were removed after successful verification."
    log "No system Python, interpreter symlink, application release, service, firewall, or database was changed."
}


prepare_release_python_environment() {
    section "RELEASE-LOCAL PYTHON VIRTUAL ENVIRONMENT"
    [[ "$EUID" -eq 0 ]] || die "Run release Python environment preparation with sudo/root."
    command_exists realpath || die "realpath is required to validate the release directory."
    local requested_release="${SANA_INSTALLER_RELEASE_DIR:-}"
    [[ -n "$requested_release" ]] || die "Set SANA_INSTALLER_RELEASE_DIR to an existing /opt/sana/releases/<release> directory."
    [[ -d "$requested_release" && ! -L "$requested_release" ]] || die "Release directory is missing or is a symbolic link."
    local release_dir
    release_dir="$(realpath -e -- "$requested_release")"
    [[ "$release_dir" == "$APP_ROOT"/releases/* ]] || die "Release directory must be directly under $APP_ROOT/releases."
    local release_name="${release_dir#"$APP_ROOT/releases/"}"
    [[ -n "$release_name" && "$release_name" != */* && "$release_name" != "." && "$release_name" != ".." ]] || die "Release directory must have one safe path component."
    local backend_dir="$release_dir/backend"
    [[ -d "$backend_dir" && ! -L "$backend_dir" ]] || die "Release backend directory is missing or is a symbolic link."
    local requirements="$backend_dir/requirements-production.lock"
    [[ -s "$requirements" && ! -L "$requirements" ]] || die "Release backend requirements-production.lock is missing, empty, or a symbolic link."

    local manifest_tmp metadata
    manifest_tmp="$(mktemp)"
    fetch_release_manifest "$manifest_tmp"
    metadata="$(validate_release_manifest "$manifest_tmp")"
    rm -f -- "$manifest_tmp"
    local fields=()
    mapfile -t fields <<< "$metadata"
    (( ${#fields[@]} == 8 )) || die "Release manifest returned an unexpected metadata field count."
    local series="${fields[2]}" version="${fields[3]}"
    local interpreter="$APP_ROOT/runtimes/python-$series/bin/python$series"
    [[ -x "$interpreter" ]] || die "Pinned isolated Python runtime is missing. Run --install-python-runtime first."
    local actual_version
    actual_version="$("$interpreter" -c 'import sys; print(".".join(map(str, sys.version_info[:3])))' 2>/dev/null || true)"
    [[ "$actual_version" == "$version" ]] || die "Installed Python runtime $actual_version does not match Release-pinned $version."

    local venv_dir="$backend_dir/.venv"
    [[ ! -L "$venv_dir" ]] || die "Release virtual environment path is a symbolic link; refusing to follow it."
    if [[ -e "$venv_dir" ]]; then
        [[ -x "$venv_dir/bin/python" ]] || die "An incomplete .venv already exists; it will not be overwritten automatically."
        local venv_version
        venv_version="$("$venv_dir/bin/python" -c 'import sys; print(".".join(map(str, sys.version_info[:3])))' 2>/dev/null || true)"
        [[ "$venv_version" == "$version" ]] || die "Existing release venv uses Python $venv_version, expected $version; refusing to overwrite it."
        log "Existing release venv found; verifying it against the release lock without modifying it."
        local dependency_plan
        dependency_plan="$("$venv_dir/bin/python" -m pip install --disable-pip-version-check --dry-run --no-deps -r "$requirements" 2>&1)" ||
            die "Could not verify existing release venv against its lockfile."
        if grep -q '^Would install ' <<< "$dependency_plan"; then
            printf '%s\n' "$dependency_plan"
            die "Existing release venv does not match its lockfile; it will not be modified automatically."
        fi
        "$venv_dir/bin/python" -m pip check
        log "Existing release venv passed Python, lockfile, and dependency verification without modification."
        return 0
    fi

    local staging_venv
    staging_venv="$(mktemp -d "$backend_dir/.venv.staging.XXXXXX")"
    chmod 0700 "$staging_venv"
    log "Creating isolated venv for SANA release $release_name using Python $version."
    if ! "$interpreter" -m venv "$staging_venv"; then
        rm -rf -- "$staging_venv"
        die "Could not create release-local Python virtual environment."
    fi
    if ! "$staging_venv/bin/python" -m pip install --disable-pip-version-check --no-cache-dir -r "$requirements"; then
        rm -rf -- "$staging_venv"
        die "Locked backend dependency installation failed; incomplete staging venv was removed."
    fi
    if ! "$staging_venv/bin/python" -m pip check; then
        rm -rf -- "$staging_venv"
        die "Release venv dependency consistency check failed; staging venv was removed."
    fi
    "$staging_venv/bin/python" - "$version" <<'PY'
import sys
expected = sys.argv[1]
actual = ".".join(map(str, sys.version_info[:3]))
if actual != expected:
    raise SystemExit(f"venv Python {actual} does not match pinned {expected}")
print(f"Release venv Python: {actual}")
print(f"Venv executable: {sys.executable}")
PY
    # The release tree is owned by the deployment account (deploy_sana.sh uses the invoking user).
    # Transfer the completed environment to that same owner before publication so the service
    # account can traverse and execute it; keep the venv root non-writable to group/others.
    chown -R --reference="$release_dir" "$staging_venv"
    chmod 0750 "$staging_venv"
    mv -T -- "$staging_venv" "$venv_dir"
    log "Release-local venv ownership and access match the release directory."
    log "Release-local venv published at $venv_dir."
    log "This environment is independent from every other SANA release."
}



system_prerequisite_packages() {
    # Deliberately excludes product components such as PostgreSQL, PostGIS,
    # Node.js, Java, Traccar, and Nginx. Those belong to later dedicated stages.
    SYSTEM_PREREQUISITE_PACKAGES=(
        curl
        git
        wget
        ca-certificates
        gnupg
        unzip
        xz-utils
        build-essential
        pkg-config
        libssl-dev
        zlib1g-dev
        libbz2-dev
        libreadline-dev
        libsqlite3-dev
        libffi-dev
        liblzma-dev
        libncurses-dev
    )
}

check_apt_locks_free() {
    local lock_file
    for lock_file in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock; do
        if command_exists fuser && fuser "$lock_file" >/dev/null 2>&1; then
            die "Package manager lock is busy ($lock_file). Wait for the active package operation to finish."
        fi
    done
}

plan_system_prerequisites() {
    section "SYSTEM PREREQUISITES PLAN"
    [[ "$EUID" -eq 0 ]] || die "Run this planning command with sudo/root."
    command_exists apt-get || die "System preparation supports APT-based systems only."
    for tool in apt-cache dpkg-query dpkg fuser; do
        command_exists "$tool" || die "Required planning tool '$tool' is unavailable."
    done

    ensure_package_index_fresh
    check_apt_locks_free
    system_prerequisite_packages

    local missing_packages=() package candidate
    for package in "${SYSTEM_PREREQUISITE_PACKAGES[@]}"; do
        if [[ "$(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true)" == "installed" ]]; then
            printf 'PRESENT             %s\n' "$package"
        else
            candidate="$(apt_candidate "$package")"
            [[ -n "$candidate" && "$candidate" != "(none)" ]] ||
                die "No APT candidate is available for required package '$package'."
            missing_packages+=("$package")
            printf 'PLANNED             %s (candidate %s)\n' "$package" "$candidate"
        fi
    done

    section "APT INSTALL SIMULATION"
    if (( ${#missing_packages[@]} == 0 )); then
        printf 'Missing packages    none\n'
        log "All approved system prerequisites are already installed."
        return 0
    fi

    printf 'Requested packages:\n'
    printf '  %s\n' "${missing_packages[@]}"
    local simulation_output
    if ! simulation_output="$(apt-get -s --no-install-recommends --no-upgrade --no-remove install "${missing_packages[@]}" 2>&1)"; then
        printf '%s\n' "$simulation_output" | sed -E 's#https?://[^ ]+# [repository URL redacted]#g'
        die "APT prerequisite simulation failed. No packages were changed."
    fi
    if printf '%s\n' "$simulation_output" | grep -q '^Remv '; then
        printf '%s\n' "$simulation_output" | awk '/^Remv / {print "  " $0}'
        die "APT proposes removing installed packages. System preparation is blocked."
    fi
    if printf '%s\n' "$simulation_output" | grep -Eq '^Inst [^ ]+ \['; then
        printf '%s\n' "$simulation_output" | awk '/^Inst [^ ]+ \\[/ {print "  " $0}'
        die "APT proposes upgrading an installed package. System preparation is blocked."
    fi
    printf '%s\n' "$simulation_output" | awk '
        /^Inst / {print "INSTALL " $2}
        /^Conf / {print "CONFIG  " $2}
        /^[0-9]+ upgraded, / {print "SUMMARY " $0}
    '
    log "Simulation passed: only missing prerequisites and their new dependencies may be installed."
}

prepare_system() {
    section "SYSTEM PREPARATION — STAGE 2"
    [[ "$EUID" -eq 0 ]] || die "Run system preparation with sudo/root."
    command_exists apt-get || die "System preparation supports APT-based systems only."
    for tool in apt-cache dpkg-query dpkg fuser; do
        command_exists "$tool" || die "Required installation tool '$tool' is unavailable."
    done

    ensure_package_index_fresh
    check_apt_locks_free
    system_prerequisite_packages

    local missing_packages=() package candidate
    for package in "${SYSTEM_PREREQUISITE_PACKAGES[@]}"; do
        if [[ "$(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true)" == "installed" ]]; then
            printf 'PRESENT             %s\n' "$package"
        else
            candidate="$(apt_candidate "$package")"
            [[ -n "$candidate" && "$candidate" != "(none)" ]] ||
                die "No APT candidate is available for required package '$package'."
            missing_packages+=("$package")
            printf 'PLANNED             %s (candidate %s)\n' "$package" "$candidate"
        fi
    done

    if (( ${#missing_packages[@]} > 0 )); then
        section "SAFE APT INSTALL SIMULATION"
        printf 'Requested packages:\n'
        printf '  %s\n' "${missing_packages[@]}"
        local simulation_output
        if ! simulation_output="$(apt-get -s --no-install-recommends --no-upgrade --no-remove install "${missing_packages[@]}" 2>&1)"; then
            printf '%s\n' "$simulation_output" | sed -E 's#https?://[^ ]+# [repository URL redacted]#g'
            die "APT prerequisite simulation failed. No packages were installed."
        fi
        if printf '%s\n' "$simulation_output" | grep -q '^Remv '; then
            printf '%s\n' "$simulation_output" | awk '/^Remv / {print "  " $0}'
            die "APT proposes removing installed packages. No installation was attempted."
        fi
        if printf '%s\n' "$simulation_output" | grep -Eq '^Inst [^ ]+ \['; then
            printf '%s\n' "$simulation_output" | awk '/^Inst [^ ]+ \\[/ {print "  " $0}'
            die "APT proposes upgrading an installed package. No installation was attempted."
        fi
        printf '%s\n' "$simulation_output" | awk '
            /^Inst / {print "INSTALL " $2}
            /^Conf / {print "CONFIG  " $2}
            /^[0-9]+ upgraded, / {print "SUMMARY " $0}
        '

        check_apt_locks_free
        log "Installing missing prerequisites only; package upgrades and removals are disabled."
        DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --no-upgrade --no-remove "${missing_packages[@]}"
    else
        log "All approved system prerequisites are already installed; no APT installation is needed."
    fi

    section "POST-INSTALL VERIFICATION"
    local failed=0
    for package in "${SYSTEM_PREREQUISITE_PACKAGES[@]}"; do
        if [[ "$(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true)" == "installed" ]]; then
            printf 'VERIFIED            %s\n' "$package"
        else
            printf 'MISSING             %s\n' "$package"
            failed=1
        fi
    done
    (( failed == 0 )) || die "One or more system prerequisites failed post-install verification."

    for tool in curl git wget gpg unzip xz make gcc pkg-config; do
        command_exists "$tool" || die "Expected command '$tool' is still unavailable after package preparation."
    done

    section "STAGE 2 RESULT"
    log "System preparation completed: base tools and Python source-build prerequisites are installed and verified."
    log "No installed package was upgraded or removed."
    log "PostgreSQL/PostGIS, Node.js, Java, Traccar, and Nginx were not included in this stage."
    log "No SANA application files, services, firewall rules, or databases were changed."
}

run_read_only_check() {
    load_installer_configuration

    local os_name="unknown"
    local os_version="unknown"
    local db_name="${SANA_DB_NAME:-$DEFAULT_DB_NAME}"
    local db_role="${SANA_DB_USER:-$DEFAULT_DB_ROLE}"

    section "OPERATING SYSTEM"
    if [[ -r /etc/os-release ]]; then
        # shellcheck disable=SC1091
        . /etc/os-release
        os_name="${PRETTY_NAME:-${NAME:-unknown}}"
        os_version="${VERSION_ID:-unknown}"
    fi
    printf 'OS                 %s\n' "$os_name"
    printf 'OS version         %s\n' "$os_version"
    printf 'Architecture       %s\n' "$(uname -m)"
    printf 'Kernel             %s\n' "$(uname -r)"
    printf 'Effective user     %s (uid=%s)\n' "$(id -un)" "$EUID"

    section "REQUIRED / USEFUL COMMANDS"
    show_command_version bash bash --version
    show_command_version git git --version
    show_command_version python3 python3 --version
    show_command_version node node --version
    show_command_version npm npm --version
    show_command_version java java -version
    show_command_version psql psql --version
    show_command_version nginx nginx -v
    show_command_version systemctl systemctl --version
    show_command_version curl curl --version
    show_command_version ufw ufw --version

    show_host_capacity
    show_network_state
    show_package_manager_state
    show_security_state

    section "SANA FILESYSTEM"
    if [[ -d "$APP_ROOT" ]]; then
        printf 'SANA root          present: %s\n' "$APP_ROOT"
    else
        printf 'SANA root          absent: %s\n' "$APP_ROOT"
    fi
    if [[ -L "$APP_ROOT/current" ]]; then
        printf 'Current release    %s\n' "$(readlink "$APP_ROOT/current")"
    elif [[ -e "$APP_ROOT/current" ]]; then
        printf 'Current release    present but not a symlink\n'
    else
        printf 'Current release    absent\n'
    fi
    if [[ -d "$APP_ROOT/releases" ]]; then
        printf 'Release directory  present\n'
        find "$APP_ROOT/releases" -mindepth 1 -maxdepth 1 -type d -printf '  %f\n' 2>/dev/null | sort -r | head -n 5 || true
    else
        printf 'Release directory  absent\n'
    fi
    if [[ -d "$TRACCAR_ROOT" ]]; then
        printf 'Traccar directory  present: %s\n' "$TRACCAR_ROOT"
    else
        printf 'Traccar directory  absent: %s\n' "$TRACCAR_ROOT"
    fi

    section "SYSTEMD SERVICES"
    show_unit_state "postgresql.service"
    show_unit_state "nginx.service"
    show_unit_state "sana-backend.service"
    show_unit_state "sana-backend-production.service"
    show_unit_state "sana-gps.service"
    show_unit_state "traccar.service"

    section "POSTGRESQL DATABASE"
    printf 'Expected database  %s\n' "$db_name"
    printf 'Expected role      %s\n' "$db_role"
    run_postgres_diagnostics "$db_name" "$db_role"

    section "LISTENING TCP PORTS"
    if command_exists ss; then
        ss -lnt 2>/dev/null | awk 'NR == 1 || /:5432([[:space:]]|$)|:8082([[:space:]]|$)|:8000([[:space:]]|$)|:8001([[:space:]]|$)|:80([[:space:]]|$)|:443([[:space:]]|$)/'
    else
        warn "ss is unavailable; listening ports were not checked."
    fi

    section "DIAGNOSTIC RESULT"
    log "Read-only check completed."
    log "No files, services, packages, firewall rules, or databases were changed."
    log "This diagnostic phase does not install or upgrade packages."
}

run_automatic_installer() {
    # Canonical one-command entry point. As later phases are implemented and
    # approved, they are added here in their agreed order.
    initialize_run_context

    section "AUTOMATIC INSTALLER — STAGE 1"
    log "Starting the approved bootstrap and host-diagnostics phase."

    # Diagnostics are read-only. Validate the selected Release before any
    # package-manager preparation.
    run_read_only_check
    check_dependencies
    run_metadata_manager reconcile
    ensure_package_index_fresh

    section "STAGE 1 RESULT"
    log "Stage 1 completed: host diagnostics, Release manifest audit, and package-index preparation passed."

    # Stage 2 installs only the explicitly approved base tools and Python
    # source-build prerequisites. It never installs product components.
    prepare_system

    section "STAGE 3 — ISOLATED PYTHON RUNTIME"
    install_python_runtime

    section "AUTOMATIC INSTALLER RESULT"
    log "Stages 1, 2, and 3 completed successfully."
    log "The pinned Python runtime is installed under /opt/sana/runtimes; Ubuntu's system Python remains unchanged."
    log "Release-local backend venvs are created later, after the verified SANA Release archive has been staged."
    log "No SANA application release, service activation, firewall changes, or database changes occurred."
    log "PostgreSQL/PostGIS, Node.js, Java, Traccar, Nginx, and SANA application activation remain deferred to later stages."
}

main() {
    if [[ "$#" -eq 0 ]]; then
        run_automatic_installer
        return 0
    fi

    if [[ "$#" -ne 1 ]]; then
        usage
        exit 2
    fi

    case "$1" in
        --install-python-runtime|--prepare-release-venv|--prepare-system|--plan-system-prerequisites|--refresh-package-index|--ensure-package-index|--plan-dependencies|--plan-python-runtime)
            initialize_run_context
            ;;
    esac

    case "$1" in
        --help|-h)
            usage
            ;;
        --version|-V)
            printf '%s %s\n' "$SCRIPT_NAME" "$SCRIPT_VERSION"
            ;;
        --check)
            run_read_only_check
            ;;
        --status)
            show_installer_status
            ;;
        --plan-system-update)
            run_system_update_plan
            ;;
        --refresh-package-index)
            run_package_index_refresh
            ;;
        --ensure-package-index)
            ensure_package_index_fresh
            ;;
        --plan-system-prerequisites)
            plan_system_prerequisites
            ;;
        --prepare-system)
            prepare_system
            ;;
        --check-dependencies)
            check_dependencies
            ;;
        --plan-dependencies)
            plan_dependencies
            ;;
        --plan-python-runtime)
            plan_python_runtime
            ;;
        --install-python-runtime)
            install_python_runtime
            ;;
        --prepare-release-venv)
            prepare_release_python_environment
            ;;
        *)
            usage >&2
            die "Unknown option: $1"
            ;;
    esac
}

main "$@"\t' read -r key value; do
        case "$key" in
            SANA_INSTALL_ROOT)
                [[ "$value" == "/opt/sana" ]] || die "Unsupported SANA installation root in installer.conf."
                ;;
            SANA_DB_NAME)
                SANA_DB_NAME="$value"
                ;;
            SANA_DB_USER)
                SANA_DB_USER="$value"
                ;;
        esac
    done <<< "$output"
}

show_installer_status() {
    printf 'Configuration      %s\n' "$([[ -f "$CONFIG_FILE" ]] && printf 'present' || printf 'not initialized')"
    printf 'Secrets             %s\n' "$([[ -f "$SECRETS_FILE" ]] && printf 'present' || printf 'not initialized')"
    printf 'State               %s\n' "$([[ -f "$STATE_FILE" ]] && printf 'present' || printf 'not initialized')"
    if [[ -e "$CONFIG_FILE" || -e "$SECRETS_FILE" || -e "$STATE_FILE" ]]; then
        [[ "$EUID" -eq 0 ]] || die "Run --status with sudo to inspect protected installer metadata."
        run_metadata_manager status
    else
        log "Installer metadata is not initialized."
    fi
}

usage() {
    cat <<EOF
$SCRIPT_NAME v$SCRIPT_VERSION

Usage:
  $SCRIPT_NAME                 Run all completed installer phases automatically.
  $SCRIPT_NAME --check
  $SCRIPT_NAME --status
  $SCRIPT_NAME --check-dependencies
  $SCRIPT_NAME --plan-dependencies
  $SCRIPT_NAME --plan-python-runtime
  $SCRIPT_NAME --install-python-runtime
  $SCRIPT_NAME --prepare-release-venv
  $SCRIPT_NAME --plan-system-update
  $SCRIPT_NAME --refresh-package-index
  $SCRIPT_NAME --ensure-package-index
  $SCRIPT_NAME --plan-system-prerequisites
  $SCRIPT_NAME --prepare-system
  $SCRIPT_NAME --help
  $SCRIPT_NAME --version

Options:
  --check     Run read-only host, resources, network, package and SANA diagnostics.
  --status    Show installer configuration and saved installation state.
  --plan-system-update
              Simulate APT package upgrades without changing the system.
  --refresh-package-index
              Force-refresh APT package indexes without installing/upgrading packages.
  --ensure-package-index
              Refresh APT indexes automatically only when missing or older than 24 hours.
  --plan-system-prerequisites
              Simulate installation of base tools and Python source-build prerequisites.
  --prepare-system
              Install only missing base tools and Python source-build prerequisites safely.
  --check-dependencies
              Read-only audit of project manifests and required build/runtime commands.
  --plan-dependencies
              Simulate missing baseline dependencies; automatically refresh stale APT indexes first.
  --plan-python-runtime
              Plan an isolated project Python runtime; refresh stale APT indexes if needed.
  --install-python-runtime
              Build, install, and verify the pinned isolated Python runtime; requires root.
  --prepare-release-venv
              Prepare a release-local backend venv using SANA_INSTALLER_RELEASE_DIR.
  --help      Show this help.
  --version   Show the script version.

Dependency planning and --plan-system-prerequisites may refresh stale APT indexes but do not install packages.
--prepare-system installs only the approved missing prerequisites; it never upgrades or removes packages.
--check and --plan-system-update remain read-only.
EOF
}


apt_candidate() {
    local package="$1"
    apt-cache policy "$package" 2>/dev/null | awk '/Candidate:/ {candidate=$2} END {if (candidate != "") print candidate}'
}

add_package_if_missing() {
    local package="$1"
    local candidate
    if [[ "$(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true)" == "installed" ]]; then
        printf 'PRESENT             %s\n' "$package"
        return 0
    fi
    candidate="$(apt_candidate "$package")"
    [[ -n "$candidate" && "$candidate" != "(none)" ]] ||
        die "No APT candidate is available for required package '$package'."
    packages+=("$package")
    printf 'PLANNED             %s (candidate %s)\n' "$package" "$candidate"
}

command_exists() {
    command -v "$1" >/dev/null 2>&1
}

section() {
    printf '\n========== %s ==========\n' "$1"
}

show_command_version() {
    local command_name="$1"
    shift

    if command_exists "$command_name"; then
        printf '%-16s %s\n' "$command_name" "$("$@" 2>&1 | head -n 1 || true)"
    else
        printf '%-16s %s\n' "$command_name" "not installed"
    fi
}

show_unit_state() {
    local unit="$1"
    local state="not available"

    if command_exists systemctl; then
        state="$(systemctl is-active "$unit" 2>/dev/null || true)"
        [[ -n "$state" ]] || state="unknown"
    fi

    printf '%-34s %s\n' "$unit" "$state"
}

run_postgres_diagnostics() {
    local db_name="$1"
    local db_role="$2"
    local sql
    local psql_output

    if ! command_exists psql; then
        warn "psql is unavailable; PostgreSQL database details were not checked."
        return 0
    fi

    # These values are interpolated into SQL identifiers/literals below.
    # Restrict them to conventional PostgreSQL role/database names.
    if [[ ! "$db_name" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]]; then
        warn "SANA_DB_NAME contains unsupported characters; skipping database inspection."
        return 0
    fi
    if [[ ! "$db_role" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]]; then
        warn "SANA_DB_USER contains unsupported characters; skipping role inspection."
        return 0
    fi

    sql="SELECT datname || E'\\t' || pg_get_userbyid(datdba) || E'\\t' || pg_size_pretty(pg_database_size(datname)) FROM pg_database WHERE datname = '$db_name';"

    if [[ "$EUID" -eq 0 ]]; then
        if ! command_exists runuser; then
            warn "runuser is unavailable; cannot safely query PostgreSQL as its service account."
            return 0
        fi
        if ! psql_output="$(runuser -u postgres -- psql -X -A -t -v ON_ERROR_STOP=1 -d postgres -c "$sql" 2>&1)"; then
            warn "Could not query PostgreSQL database metadata: $psql_output"
            return 0
        fi
    elif command_exists sudo; then
        if ! psql_output="$(sudo -u postgres psql -X -A -t -v ON_ERROR_STOP=1 -d postgres -c "$sql" 2>&1)"; then
            warn "Could not query PostgreSQL database metadata: $psql_output"
            return 0
        fi
    else
        warn "Neither root access nor sudo is available; PostgreSQL database details were not checked."
        return 0
    fi

    if [[ -n "$psql_output" ]]; then
        local found_name found_owner found_size
        IFS=$'\t' read -r found_name found_owner found_size <<< "$psql_output"
        printf 'Database           %s\n' "$found_name"
        printf 'Database owner     %s\n' "$found_owner"
        printf 'Database size      %s\n' "$found_size"
    else
        printf 'Database           %s (not found)\n' "$db_name"
    fi

    if [[ -n "$psql_output" ]]; then
        local role_sql role_output
        role_sql="SELECT rolname || E'\\t' || rolcanlogin::text || E'\\t' || has_database_privilege(rolname, '$db_name', 'CONNECT')::text FROM pg_roles WHERE rolname = '$db_role';"
        if [[ "$EUID" -eq 0 ]]; then
            role_output="$(runuser -u postgres -- psql -X -A -t -v ON_ERROR_STOP=1 -d postgres -c "$role_sql" 2>/dev/null || true)"
        else
            role_output="$(sudo -u postgres psql -X -A -t -v ON_ERROR_STOP=1 -d postgres -c "$role_sql" 2>/dev/null || true)"
        fi

        if [[ -n "$role_output" ]]; then
            local role_name can_login can_connect
            IFS=$'\t' read -r role_name can_login can_connect <<< "$role_output"
            printf 'Database role      %s\n' "$role_name"
            printf 'Role can login     %s\n' "$can_login"
            printf 'Role can connect   %s\n' "$can_connect"
        else
            printf 'Database role      %s (not found)\n' "$db_role"
        fi
    fi
}


show_host_capacity() {
    section "HOST CAPACITY"
    printf 'Hostname           %s\n' "$(hostnamectl --static 2>/dev/null || hostname)"
    printf 'Uptime             %s\n' "$(uptime -p 2>/dev/null || uptime)"
    if command_exists nproc; then
        printf 'CPU cores          %s\n' "$(nproc)"
    fi
    if command_exists free; then
        free -h | awk 'NR == 1 || NR == 2'
    else
        warn "free is unavailable; memory capacity was not checked."
    fi
    if command_exists df; then
        df -hT / /opt /var 2>/dev/null | awk '!seen[$1 FS $7]++'
    fi
}

show_network_state() {
    section "NETWORK"
    if command_exists ip; then
        printf '%s\n' "Network addresses:"
        ip -brief address show 2>/dev/null || true
        printf '%s\n' "Default route:"
        ip route show default 2>/dev/null || true
    else
        warn "ip command is unavailable; network interfaces were not inspected."
    fi

    if command_exists getent; then
        if getent ahosts github.com >/dev/null 2>&1; then
            printf 'DNS github.com     available\n'
        else
            printf 'DNS github.com     unavailable\n'
        fi
    fi

    if command_exists curl; then
        if curl --connect-timeout 5 --max-time 8 -fsSI https://github.com >/dev/null 2>&1; then
            printf 'HTTPS github.com   reachable\n'
        else
            printf 'HTTPS github.com   unavailable\n'
        fi
    else
        printf 'HTTPS github.com   not checked (curl not installed)\n'
    fi
}

show_package_manager_state() {
    section "PACKAGE MANAGER"
    if command_exists apt-get; then
        printf 'Package manager    apt/dpkg\n'
        if [[ -d /var/lib/apt/lists ]]; then
            local newest_list
            newest_list="$(find /var/lib/apt/lists -maxdepth 1 -type f ! -name lock -printf '%T@\n' 2>/dev/null | sort -nr | head -n 1 || true)"
            if [[ -n "$newest_list" ]]; then
                printf 'APT list timestamp %s\n' "$(date -d "@${newest_list%.*}" '+%Y-%m-%d %H:%M:%S %Z' 2>/dev/null || printf 'unknown')"
            else
                printf 'APT package lists empty\n'
            fi
        fi

        if command_exists fuser; then
            local lock_busy=0
            for lock_file in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock; do
                if fuser "$lock_file" >/dev/null 2>&1; then
                    printf 'Package lock busy  %s\n' "$lock_file"
                    lock_busy=1
                fi
            done
            if [[ "$lock_busy" -eq 0 ]]; then
                printf 'Package locks      no active holder detected\n'
            fi
        else
            printf 'Package locks      not checked (fuser unavailable)\n'
        fi

        if [[ -d /var/lib/apt/lists ]] && find /var/lib/apt/lists -maxdepth 1 -type f -print -quit 2>/dev/null | grep -q .; then
            local simulated_upgrades
            simulated_upgrades="$(apt-get -s upgrade 2>/dev/null | awk '/^Inst / {count++} END {print count+0}')"
            printf 'Upgradable packages (cached metadata) %s\n' "$simulated_upgrades"
        else
            printf 'Upgradable packages not checked (APT lists are empty)\n'
        fi
    elif command_exists dnf; then
        printf 'Package manager    dnf\n'
        printf 'Package updates    not queried in read-only check\n'
    elif command_exists yum; then
        printf 'Package manager    yum\n'
        printf 'Package updates    not queried in read-only check\n'
    else
        printf 'Package manager    unsupported / not detected\n'
    fi

    if command_exists sudo; then
        if sudo -n true >/dev/null 2>&1; then
            printf 'Privilege access   passwordless sudo available\n'
        else
            printf 'Privilege access   sudo available (may require password)\n'
        fi
    else
        printf 'Privilege access   sudo not installed\n'
    fi
}

show_security_state() {
    section "FIREWALL"
    if command_exists ufw; then
        local ufw_state
        ufw_state="$(ufw status 2>/dev/null | head -n 1 || true)"
        if [[ -z "$ufw_state" ]] && command_exists sudo; then
            ufw_state="$(sudo -n ufw status 2>/dev/null | head -n 1 || true)"
        fi
        printf 'UFW                %s\n' "${ufw_state:-status unavailable without elevated privileges}"
    elif command_exists firewall-cmd; then
        printf 'firewalld          detected\n'
    else
        printf 'Firewall           UFW/firewalld not detected\n'
    fi
}

run_system_update_plan() {
    section "SYSTEM UPDATE PLAN"

    if ! command_exists apt-get; then
        die "This update planner currently supports APT-based systems only. No changes were made."
    fi

    if ! command_exists fuser; then
        die "fuser is required to check package-manager locks safely. Install it separately, then retry."
    fi

    local lock_file
    for lock_file in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock; do
        if fuser "$lock_file" >/dev/null 2>&1; then
            die "Package manager lock is busy ($lock_file). Wait for the active package operation to finish."
        fi
    done

    if [[ ! -d /var/lib/apt/lists ]] || ! find /var/lib/apt/lists -maxdepth 1 -type f -print -quit 2>/dev/null | grep -q .; then
        die "APT package lists are empty. Run the approved package-index refresh before planning updates."
    fi

    local simulation_output
    if ! simulation_output="$(apt-get -s upgrade 2>&1)"; then
        die "APT upgrade simulation failed. No changes were made. Details: $simulation_output"
    fi

    printf 'Operation          apt-get upgrade (simulation only)\n'
    printf 'Package index      existing cached metadata; not refreshed\n'
    printf 'Package changes    none (simulation)\n'

    local summary
    summary="$(printf '%s\n' "$simulation_output" | awk '/^[0-9]+ upgraded, / {print; found=1} END {if (!found) print "APT summary unavailable"}')"
    printf 'Simulation summary %s\n' "$summary"

    local package_names
    package_names="$(printf '%s\n' "$simulation_output" | awk '/^Inst / {print "  " $2}')"
    if [[ -n "$package_names" ]]; then
        printf 'Planned packages:\n%s\n' "$package_names"
    else
        printf 'Planned packages  none reported by APT\n'
    fi

    if printf '%s\n' "$simulation_output" | grep -q 'kept back'; then
        printf '\nPackages kept back by apt-get upgrade:\n'
        printf '%s\n' "$simulation_output" | sed -n '/kept back/,$p' | head -n 12
    fi

    log "Read-only update plan completed. No package indexes, packages, services, or configuration were changed."
    log "This plan uses cached APT metadata and does not authorize or execute updates."
}

run_package_index_refresh() {
    section "APT PACKAGE-INDEX REFRESH"

    if ! command_exists apt-get; then
        die "This operation supports APT-based systems only. No changes were made."
    fi

    if ! command_exists fuser; then
        die "fuser is required to check package-manager locks safely. No changes were made."
    fi

    if [[ "$EUID" -ne 0 ]] && ! command_exists sudo; then
        die "Root privileges or sudo are required. No changes were made."
    fi

    local lock_file
    for lock_file in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock; do
        if fuser "$lock_file" >/dev/null 2>&1; then
            die "Package manager lock is busy ($lock_file). Wait for the active package operation to finish."
        fi
    done

    printf 'Operation          apt-get update\n'
    printf 'Purpose            Refresh local APT package indexes only\n'
    printf 'Package changes    none (no install/upgrade/remove/configure)\n'
    printf 'Service/database   no service restart or database modification\n'
    printf '\n'

    # Recheck locks immediately before invoking APT to reduce race conditions.
    for lock_file in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock; do
        if fuser "$lock_file" >/dev/null 2>&1; then
            die "Package manager lock became busy ($lock_file). Refresh was not started."
        fi
    done

    log "Starting automatic APT package-index refresh. No package installation or upgrade will be run."
    if [[ "$EUID" -eq 0 ]]; then
        apt-get update
    else
        sudo apt-get update
    fi

    log "APT package-index refresh command completed successfully."
    log "No package upgrades, installations, removals, service restarts, or database changes were requested."
}


ensure_package_index_fresh() {
    section "APT PACKAGE-INDEX FRESHNESS"

    if ! command_exists apt-get; then
        die "Automatic APT index checks currently support APT-based systems only."
    fi

    local newest_list now age index_file file_timestamp
    newest_list=0
    if [[ -d /var/lib/apt/lists ]]; then
        while IFS= read -r -d '' index_file; do
            file_timestamp="$(stat -c '%Y' "$index_file" 2>/dev/null || true)"
            [[ "$file_timestamp" =~ ^[0-9]+$ ]] || continue
            if (( file_timestamp > newest_list )); then
                newest_list="$file_timestamp"
            fi
        done < <(find /var/lib/apt/lists -maxdepth 1 -type f -print0 2>/dev/null)
    fi

    now="$(date +%s)"
    if (( newest_list > 0 )); then
        age=$(( now - newest_list ))
        if (( age < 0 )); then
            age=0
        fi
        printf 'Newest index age  %s seconds\n' "$age"
        if (( age < 86400 )); then
            log "APT package indexes are fresh (less than 24 hours old); refresh skipped."
            return 0
        fi
    else
        printf 'APT package lists  missing or empty\n'
    fi

    log "APT package indexes are missing or at least 24 hours old; refreshing automatically."
    run_package_index_refresh
}



fetch_release_manifest() {
    local destination="$1"
    local release_json release_metadata manifest_url

    if [[ -n "${SANA_INSTALLER_MANIFEST_URL:-}" ]]; then
        manifest_url="$SANA_INSTALLER_MANIFEST_URL"
        [[ "$manifest_url" == https://raw.githubusercontent.com/IrajAzarvand/SANA/*/release/manifest.json ]] ||
            die "Test manifest override must point to the SANA release/manifest.json on raw.githubusercontent.com."
        printf 'Manifest source     explicit test override\n'
    else
        if ! release_json="$(curl --connect-timeout 8 --max-time 20 -fsS \
            -H 'Accept: application/vnd.github+json' \
            -H 'X-GitHub-Api-Version: 2022-11-28' \
            https://api.github.com/repos/IrajAzarvand/SANA/releases/latest)"; then
            die "Could not retrieve the latest stable SANA GitHub Release. No changes were made."
        fi
        if ! release_metadata="$(printf '%s' "$release_json" | python3 -c '
import json, re, sys
from urllib.parse import urlparse
try:
    release = json.load(sys.stdin)
    if release.get("draft") or release.get("prerelease"):
        raise ValueError("latest endpoint returned a draft or prerelease")
    tag = release.get("tag_name", "")
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise ValueError("release tag is not a stable semantic version")
    assets = {item.get("name"): item for item in release.get("assets", [])}
    manifest = assets.get("manifest.json")
    if not manifest:
        raise ValueError("Release asset manifest.json is missing")
    url = manifest.get("browser_download_url", "")
    parsed = urlparse(url)
    expected = f"/IrajAzarvand/SANA/releases/download/{tag}/manifest.json"
    if parsed.scheme != "https" or parsed.hostname != "github.com" or parsed.path != expected:
        raise ValueError("manifest URL is not the expected official SANA Release asset")
    print(tag)
    print(url)
except Exception as exc:
    print(f"Invalid GitHub Release metadata: {exc}", file=sys.stderr)
    sys.exit(1)
')"; then
            die "GitHub Release metadata is invalid or incomplete. No changes were made."
        fi
        local release_fields=()
        mapfile -t release_fields <<< "$release_metadata"
        (( ${#release_fields[@]} == 2 )) || die "Unexpected GitHub Release metadata format."
        printf 'Stable release tag  %s\n' "${release_fields[0]}"
        manifest_url="${release_fields[1]}"
        printf 'Manifest source     GitHub Release asset\n'
    fi

    curl --connect-timeout 8 --max-time 45 --fail --location --silent --show-error \
        --proto '=https' --tlsv1.2 --output "$destination" "$manifest_url" ||
        die "Could not download the selected SANA Release manifest. No changes were made."
}

validate_release_manifest() {
    local manifest_file="$1"
    python3 - "$manifest_file" <<'PY'
import json, os, re, sys
from urllib.parse import urlparse

def require(condition, message):
    if not condition:
        raise ValueError(message)

def valid_https_url(value, host, path=None):
    parsed = urlparse(value)
    return (parsed.scheme == "https" and parsed.hostname == host
            and (path is None or parsed.path == path))

try:
    with open(sys.argv[1], encoding="utf-8") as stream:
        data = json.load(stream)

    require(data.get("schema_version") == 2, "unsupported schema_version; expected 2")
    require(data.get("metadata_revision") == 2, "unsupported metadata_revision")
    product = data["product"]
    tag, version = product["release_tag"], product["version"]
    require(re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag) and tag == "v" + version,
            "product version and release tag do not match")
    require(product.get("name") == "SANA", "unexpected product name")
    require(product.get("release_channel") == "stable", "only stable product Releases are accepted")

    platform = data["platform"]
    require(platform["os"]["family"] == "ubuntu", "unsupported operating-system family")
    minimum_os_version = platform["os"]["minimum_version"]
    require(isinstance(minimum_os_version, str)
            and re.fullmatch(r"[0-9]+\.[0-9]+", minimum_os_version),
            "invalid minimum Ubuntu version format")
    require(tuple(map(int, minimum_os_version.split("."))) >= (24, 4),
            "manifest minimum Ubuntu version must be 24.04 or newer")
    require("x86_64" in platform["architecture"], "x86_64 platform support is missing")

    components = data["components"]
    for name in ("backend", "panel", "gps_worker", "map", "traccar",
                 "postgresql", "postgis", "nginx"):
        require(isinstance(components.get(name), dict), f"missing component: {name}")
    require(components["backend"]["framework"] == "Django"
            and components["backend"]["framework_version"], "invalid backend framework metadata")
    require(components["panel"]["framework"] == "React"
            and components["panel"]["build_tool"] == "Vite", "invalid panel metadata")
    require(re.fullmatch(r"[0-9]+", str(components["panel"]["node_series"])),
            "invalid Node.js series")
    require(components["gps_worker"]["python_series"] == data["runtime"]["python"]["series"],
            "GPS worker and shared Python series do not match")

    traccar = components["traccar"]
    traccar_asset = traccar["linux_x86_64"]
    require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", traccar["version"]),
            "invalid Traccar version")
    require(valid_https_url(traccar_asset["url"], "github.com")
            and traccar_asset["url"].endswith("/" + traccar_asset["asset"]),
            "invalid Traccar release asset URL")
    require(re.fullmatch(r"[0-9a-f]{64}", traccar_asset["sha256"]),
            "invalid Traccar SHA-256")

    runtime = data["runtime"]
    python = runtime["python"]
    series, py_version = python["series"], python["version"]
    source = python["source"]
    url, digest = source["url"], source["sha256"]
    require(re.fullmatch(r"3\.\d+", series), "invalid Python series")
    require(re.fullmatch(re.escape(series) + r"\.\d+", py_version),
            "Python version does not match declared series")
    require(valid_https_url(url, "www.python.org",
            f"/ftp/python/{py_version}/Python-{py_version}.tar.xz"),
            "Python source is not the expected official Python.org archive")
    require(re.fullmatch(r"[0-9a-f]{64}", digest), "invalid Python SHA-256")
    require(runtime["node"]["series"] == components["panel"]["node_series"],
            "Node.js runtime and panel series do not match")
    require(isinstance(runtime["java"]["major"], int) and runtime["java"]["major"] >= 17,
            "invalid Java major version")
    database = runtime["database"]
    require(database["postgresql_major"] == components["postgresql"]["major"],
            "PostgreSQL major version mismatch")
    require(database["postgis_series"] == components["postgis"]["version_series"],
            "PostGIS version mismatch")
    require(components["postgis"]["compatible_postgresql_major"] == database["postgresql_major"],
            "PostGIS/PostgreSQL compatibility mismatch")

    dependencies = data["dependencies"]
    expected_dependencies = {
        "backend": ["python", "postgresql"],
        "panel_build": ["node"],
        "gps_worker": ["python", "postgresql"],
        "traccar": ["java"],
        "postgis": ["postgresql"],
        "nginx": ["backend", "panel", "traccar"],
    }
    require(dependencies == expected_dependencies, "dependency graph is missing, unexpected, or inconsistent")
    for name, expected in {
        "backend": ["python", "postgresql"],
        "panel": ["node"],
        "gps_worker": ["python", "postgresql"],
        "traccar": ["java"],
        "postgis": ["postgresql"],
    }.items():
        require(components[name].get("depends_on") == expected,
                f"component dependency declaration mismatch: {name}")

    services = data["services"]
    for name in ("postgresql", "sana_backend", "traccar", "nginx", "ssh"):
        require(isinstance(services.get(name), dict), f"missing service definition: {name}")
    for name in ("postgresql", "sana_backend", "traccar"):
        service = services[name]
        port = service["default_port"]
        require(isinstance(port, int) and 1 <= port <= 65535, f"invalid default port: {name}")
        require(service["protocol"] == "tcp" and service["public_exposure"] is False,
                f"internal service must not be public: {name}")
        require(service["preserve_existing_port"] is True,
                f"existing service port must be preserved: {name}")
    require(services["sana_backend"]["bind_address"] == "127.0.0.1",
            "backend must bind to loopback by default")
    require(services["traccar"]["bind_address"] == "127.0.0.1",
            "Traccar management endpoint must bind to loopback by default")
    require(services["nginx"]["public_ports"] == [80, 443]
            and services["nginx"]["public_exposure"] is True,
            "invalid public reverse-proxy ports")
    require(services["ssh"]["never_assume_default_port"] is True
            and services["ssh"]["port_policy"] == "detect-active-listener-and-preserve",
            "SSH port must be detected and preserved")

    firewall = data["firewall"]
    for key in ("preserve_existing_rules", "never_flush_existing_rules",
                "protect_active_ssh_access", "backup_before_changes",
                "verify_management_access_after_changes", "rollback_on_failed_verification"):
        require(firewall.get(key) is True, f"unsafe or missing firewall policy: {key}")
    require(set(firewall["deny_public_access_to"]) >=
            {"postgresql", "sana_backend", "traccar"},
            "internal services are not all protected from public exposure")
    require(firewall["policy"] == "least-privilege", "unsupported firewall policy")

    installation = data["installation"]
    package_policy = installation["package_manager"]
    require(package_policy["install_missing_only"] is True
            and package_policy["allow_unrelated_upgrades"] is False
            and package_policy["allow_package_removals"] is False,
            "unsafe package-manager policy")
    existing = installation["existing_components"]
    require(all(existing.get(key) is True for key in
            ("detect_before_install", "reuse_if_compatible_and_healthy",
             "preserve_user_configuration", "preserve_application_and_database_data",
             "do_not_overwrite_unknown_files")),
            "unsafe existing-component policy")
    recovery = installation["recovery"]
    require(all(recovery.get(key) is True for key in
            ("inspect_actual_host_before_recovery", "verify_recorded_state_against_actual_host",
             "prefer_resume_or_repair_over_reinstall", "backup_before_irreversible_or_high_impact_changes",
             "require_explicit_approval_for_data_loss", "keep_failed_release_and_logs")),
            "unsafe recovery policy")
    require(installation["release_retention"]["keep_active_and_previous_releases"] == 3,
            "unexpected release retention policy")

    artifact = data["release_artifact"]
    name, artifact_digest = artifact["name"], artifact["sha256"]
    require(re.fullmatch(r"sana-" + re.escape(tag) + r"\.tar\.gz", name),
            "invalid SANA source package filename")
    test_override = bool(os.environ.get("SANA_INSTALLER_MANIFEST_URL"))
    if artifact_digest is None and test_override and product.get("source_commit") == "resolved-from-release-tag":
        pass
    else:
        require(re.fullmatch(r"[0-9a-f]{64}", artifact_digest or ""),
                "invalid or missing SANA source package SHA-256")
    require(artifact.get("format") == "tar.gz", "unsupported SANA source package format")
    require(artifact.get("includes") == ["sana-backend", "sana-gps", "sana-map", "sana-panel"],
            "unexpected SANA source package component list")
    source_commit = product.get("source_commit", "")
    require((test_override and source_commit == "resolved-from-release-tag")
            or re.fullmatch(r"[0-9a-f]{40}", source_commit),
            "invalid source commit in Release manifest")

    print(tag)
    print(version)
    print(series)
    print(py_version)
    print(url)
    print(digest)
    print(name)
    print(artifact_digest)
except Exception as exc:
    print(f"Invalid SANA Release manifest: {exc}", file=sys.stderr)
    sys.exit(1)
PY
}

check_dependencies() {
    local manifest_tmp metadata
    section "SANA RELEASE DEPENDENCY MANIFEST"
    manifest_tmp="$(mktemp)"
    fetch_release_manifest "$manifest_tmp"
    metadata="$(validate_release_manifest "$manifest_tmp")"
    rm -f -- "$manifest_tmp"

    local fields=()
    mapfile -t fields <<< "$metadata"
    (( ${#fields[@]} == 8 )) || die "Release manifest returned an unexpected metadata field count."
    printf 'Product release     %s (%s)\n' "${fields[0]}" "${fields[1]}"
    printf 'Python runtime      %s (series %s)\n' "${fields[3]}" "${fields[2]}"
    printf 'Python source       %s\n' "${fields[4]}"
    printf 'Python SHA-256      %s\n' "${fields[5]}"
    printf 'SANA source package %s\n' "${fields[6]}"
    if [[ "${fields[7]}" == "None" ]]; then
        printf 'Package SHA-256     NOT PROVIDED (test override only)\n'
    else
        printf 'Package SHA-256     %s\n' "${fields[7]}"
    fi

    section "BOOTSTRAP TOOLS"
    local missing=0 tool
    for tool in curl python3 sha256sum tar; do
        if command_exists "$tool"; then
            printf 'AVAILABLE           %s\n' "$tool"
        else
            printf 'MISSING             %s\n' "$tool"
            missing=1
        fi
    done
    (( missing == 0 )) || die "One or more bootstrap tools are missing. No changes were made."

    section "RELEASE COMPONENTS"
    printf '%s\n' "SANA source is distributed as a dedicated Release archive; the installer does not clone or download the full repository."
    if [[ "${fields[7]}" == "None" ]]; then
        warn "The test manifest intentionally has no SANA archive checksum; package integrity is NOT verified and this manifest cannot authorize a package download or installation."
        printf '%s\n' "Pinned Python source checksum is present and validated."
    else
        printf '%s\n' "SANA archive checksum is declared and format-validated; the archive itself has not yet been downloaded or hashed."
        printf '%s\n' "Pinned Python source checksum is present and format-validated."
    fi
    log "Read-only SANA Release manifest audit completed."
    log "No application package, repository clone, service, configuration, or database was changed."
}

plan_dependencies() {
    ensure_package_index_fresh

    local repo_root python_version
    local backend_lock frontend_manifest frontend_lock gps_requirements
    local node_major node_minor
    local packages=()
    repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
    backend_lock="$repo_root/sana-backend/requirements-production.lock"
    frontend_manifest="$repo_root/sana-panel/package.json"
    frontend_lock="$repo_root/sana-panel/package-lock.json"
    gps_requirements="$repo_root/sana-gps/requirements.txt"

    section "PROJECT DEPENDENCY MANIFESTS"
    for manifest in "$backend_lock" "$frontend_manifest" "$frontend_lock" "$gps_requirements"; do
        if [[ -s "$manifest" ]]; then
            printf 'PRESENT             %s\n' "${manifest#"$repo_root"/}"
        else
            printf 'MISSING/EMPTY       %s\n' "${manifest#"$repo_root"/}"
        fi
    done

    section "BUILD / SOURCE TOOLS"
    for tool in git node npm curl; do
        if command_exists "$tool"; then
            printf 'AVAILABLE           %s\n' "$tool"
        else
            printf 'MISSING             %s\n' "$tool"
        fi
    done

    section "BACKEND DEPLOYMENT TOOLCHAIN"
    printf '%s\n' "Project Python runtime is planned separately with --plan-python-runtime (isolated under /opt/sana)."

    local node_needed=0 installed_node node_candidate candidate_node_version
    if command_exists node; then
        installed_node="$(node --version 2>/dev/null | sed 's/^v//' || true)"
        if [[ "$installed_node" =~ ^([0-9]+)\.([0-9]+)\. ]]; then
            local node_major="${BASH_REMATCH[1]}" node_minor="${BASH_REMATCH[2]}"
            if (( (node_major == 20 && node_minor >= 19) || (node_major == 22 && node_minor >= 12) || node_major > 22 )); then
                printf 'PRESENT             nodejs (%s; Vite-compatible)\n' "$installed_node"
            else
                node_needed=1
                warn "Installed Node.js $installed_node does not satisfy Vite's engine requirement."
            fi
        else
            die "Installed Node.js version could not be evaluated safely."
        fi
    else
        node_needed=1
    fi
    if (( node_needed == 1 )); then
        node_candidate="$(apt_candidate nodejs)"
        [[ -n "$node_candidate" && "$node_candidate" != "(none)" ]] ||
            die "No APT candidate for Node.js. A compatible source must be configured deliberately; no repository will be added automatically."
        candidate_node_version="${node_candidate#*:}"
        if [[ ! "$candidate_node_version" =~ ^([0-9]+\.[0-9]+\.[0-9]+) ]]; then
            die "Cannot evaluate APT Node.js candidate version '$node_candidate'."
        fi
        candidate_node_version="${BASH_REMATCH[1]}"
        if ! { dpkg --compare-versions "$candidate_node_version" ge 22.12.0 ||
               { dpkg --compare-versions "$candidate_node_version" ge 20.19.0 &&
                 dpkg --compare-versions "$candidate_node_version" lt 21.0.0; }; }; then
            die "APT Node.js candidate ($node_candidate) is outside Vite's supported range (^20.19.0 or >=22.12.0). No repository will be added automatically."
        fi
        packages+=(nodejs)
        printf 'PLANNED             nodejs (candidate %s; Vite-compatible)\n' "$node_candidate"
    fi

    local installed_npm npm_candidate
    if command_exists npm; then
        installed_npm="$(npm --version 2>/dev/null || true)"
        if [[ "$installed_npm" =~ ^([0-9]+)\. ]] && (( BASH_REMATCH[1] >= 9 )); then
            printf 'PRESENT             npm (%s; package-lock v3 compatible)\n' "$installed_npm"
        else
            npm_candidate="$(apt_candidate npm)"
            [[ -n "$npm_candidate" && "$npm_candidate" != "(none)" ]] || die "No APT candidate for npm."
            local candidate_npm_version="${npm_candidate#*:}"
            [[ "$candidate_npm_version" =~ ^([0-9]+)\.[0-9]+ ]] || die "Cannot evaluate APT npm candidate version '$npm_candidate'."
            local candidate_npm_major="${BASH_REMATCH[1]}"
            (( candidate_npm_major >= 9 )) || die "APT npm candidate ($npm_candidate) is below the package-lock v3 baseline (>=9)."
            packages+=(npm)
            printf 'PLANNED             npm (candidate %s)\n' "$npm_candidate"
        fi
    else
        npm_candidate="$(apt_candidate npm)"
        [[ -n "$npm_candidate" && "$npm_candidate" != "(none)" ]] || die "No APT candidate for npm."
        local candidate_npm_version="${npm_candidate#*:}"
        [[ "$candidate_npm_version" =~ ^([0-9]+)\.[0-9]+ ]] || die "Cannot evaluate APT npm candidate version '$npm_candidate'."
        local candidate_npm_major="${BASH_REMATCH[1]}"
        (( candidate_npm_major >= 9 )) || die "APT npm candidate ($npm_candidate) is below the package-lock v3 baseline (>=9)."
        packages+=(npm)
        printf 'PLANNED             npm (candidate %s)\n' "$npm_candidate"
    fi

    add_package_if_missing nginx
    add_package_if_missing postgresql
    add_package_if_missing postgresql-client

    section "DEFERRED RELEASE-SPECIFIC COMPONENTS"
    printf '%s\n' "Java/Traccar: deferred until the selected SANA release declares Traccar and Java compatibility."
    printf '%s\n' "PostGIS extension: deferred until PostgreSQL major-version compatibility is resolved."
    printf '%s\n' "Firewall, network configuration, and service activation are excluded from this plan."

    section "APT INSTALL SIMULATION"
    if (( ${#packages[@]} == 0 )); then
        printf 'Missing packages    none\n'
        log "Baseline APT dependencies are already installed."
    else
        printf 'Requested packages:\n'
        printf '  %s\n' "${packages[@]}"
        local simulation_output
        if ! simulation_output="$(apt-get -s --no-install-recommends --no-upgrade --no-remove install "${packages[@]}" 2>&1)"; then
            printf '%s\n' "$simulation_output" | sed -E 's#https?://[^ ]+# [repository URL redacted]#g'
            die "APT dependency simulation failed. No changes were made."
        fi
        if printf '%s\n' "$simulation_output" | grep -q '^Remv '; then
            printf '%s\n' "$simulation_output" | awk '/^Remv / {print "  " $0}'
            die "APT simulation proposes removing installed packages. Automatic dependency installation is blocked."
        fi
        if printf '%s\n' "$simulation_output" | grep -Eq '^Inst [^ ]+ \['; then
            printf '%s\n' "$simulation_output" | awk '/^Inst [^ ]+ \[/ {print "  " $0}'
            die "APT simulation proposes upgrading already-installed packages. The planner will not perform system upgrades."
        fi
        printf '%s\n' "$simulation_output" | awk '
            /^Inst / {print "INSTALL " $2}
            /^Conf / {print "CONFIG  " $2}
            /^[0-9]+ upgraded, / {print "SUMMARY " $0}
        '
    fi

    section "PLAN SAFETY SUMMARY"
    log "Dependency plan completed; no packages were installed, upgraded, removed, or configured."
    log "Compatible installed packages are preserved; only missing baseline packages were considered."
    log "No package source, firewall, network, service, application configuration, or database was changed."
    log "This option simulates package installation only; stale APT indexes may have been refreshed automatically."
}


plan_python_runtime() {
    section "ISOLATED PROJECT PYTHON RUNTIME PLAN"

    local os_id=""
    if [[ -r /etc/os-release ]]; then
        # shellcheck disable=SC1091
        . /etc/os-release
        os_id="${ID:-}"
    fi
    case "$os_id" in
        ubuntu|debian) ;;
        *) die "Python runtime planning supports Ubuntu/Debian APT hosts only (detected: ${os_id:-unknown}). No changes were made." ;;
    esac

    local release_manifest metadata python_series python_version source_url source_sha256
    release_manifest="$(mktemp)"
    fetch_release_manifest "$release_manifest"
    metadata="$(validate_release_manifest "$release_manifest")"
    rm -f -- "$release_manifest"
    local metadata_fields=()
    mapfile -t metadata_fields <<< "$metadata"
    (( ${#metadata_fields[@]} == 8 )) || die "Release manifest returned an unexpected metadata field count."
    python_series="${metadata_fields[2]}"
    python_version="${metadata_fields[3]}"
    source_url="${metadata_fields[4]}"
    source_sha256="${metadata_fields[5]}"

    printf 'Required Python    %s (from release manifest)\n' "$python_version"
    printf 'Runtime prefix     %s/runtimes/python-%s\n' "$APP_ROOT" "$python_series"

    printf 'Source URL         %s\n' "$source_url"
    printf 'SHA-256            %s\n' "$source_sha256"

    for tool in python3 apt-get apt-cache dpkg-query dpkg fuser stat; do
        command_exists "$tool" || die "Required planning tool '$tool' is unavailable. No changes were made."
    done

    local lock_file
    for lock_file in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock; do
        fuser "$lock_file" >/dev/null 2>&1 && die "Package manager lock is busy ($lock_file). No changes were made."
    done

    ensure_package_index_fresh

    local interpreter="python${python_series}"
    local full_interpreter="$APP_ROOT/runtimes/python-$python_series/bin/$interpreter"
    if [[ -x "$full_interpreter" ]]; then
        local runtime_version
        runtime_version="$("$full_interpreter" -c 'import sys; print(".".join(map(str, sys.version_info[:3])))' 2>/dev/null || true)"
        [[ "$runtime_version" == "$python_version" ]] ||
            die "An interpreter exists at the planned runtime path but does not match pinned release version $python_version."
        printf 'Runtime status     PRESENT (%s)\n' "$runtime_version"
        printf 'Build prerequisites Existing runtime means no source build is needed for this host.\n'
        log "Python runtime plan completed. No packages were installed or upgraded; stale APT indexes may have been refreshed."
        return 0
    fi

    if command_exists "$interpreter"; then
        local system_version
        system_version="$("$interpreter" -c 'import sys; print(".".join(map(str, sys.version_info[:3])))' 2>/dev/null || true)"
        if [[ "$system_version" == "$python_series".* ]]; then
            printf 'System interpreter PRESENT (%s), but it will not be used as the SANA runtime.\n' "$system_version"
        else
            printf 'System interpreter MISMATCH (%s); it will not be modified.\n' "${system_version:-unavailable}"
        fi
    else
        printf 'System interpreter NOT FOUND; no system Python package will be installed.\n'
    fi

    section "SOURCE-BUILD PREREQUISITES"
    printf '%s\n' "The project interpreter will be built into an isolated /opt/sana runtime prefix."
    printf '%s\n' "The Ubuntu system Python and its default interpreter links will remain untouched."
    printf '%s\n' "This command does not change PATH; legacy deploy_sana.sh continues to use system python3.12."
    printf '%s\n' "The pinned Python patch release, official source URL, and SHA-256 were loaded and validated from release/manifest.json."

    local build_packages=(
        build-essential
        pkg-config
        libssl-dev
        zlib1g-dev
        libbz2-dev
        libreadline-dev
        libsqlite3-dev
        libffi-dev
        liblzma-dev
        libncurses-dev
        xz-utils
    )
    local missing_packages=() package candidate
    for package in "${build_packages[@]}"; do
        if [[ "$(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true)" == "installed" ]]; then
            printf 'PRESENT             %s\n' "$package"
        else
            candidate="$(apt_candidate "$package")"
            [[ -n "$candidate" && "$candidate" != "(none)" ]] ||
                die "No APT candidate is available for build prerequisite '$package'."
            missing_packages+=("$package")
            printf 'PLANNED             %s (candidate %s)\n' "$package" "$candidate"
        fi
    done

    section "APT BUILD-DEPENDENCY SIMULATION"
    if (( ${#missing_packages[@]} == 0 )); then
        printf 'Missing packages    none\n'
        log "All listed Python source-build prerequisites are already installed."
    else
        printf 'Requested packages:\n'
        printf '  %s\n' "${missing_packages[@]}"
        local simulation_output
        if ! simulation_output="$(apt-get -s --no-install-recommends --no-upgrade --no-remove install "${missing_packages[@]}" 2>&1)"; then
            printf '%s\n' "$simulation_output" | sed -E 's#https?://[^ ]+# [repository URL redacted]#g'
            die "APT build-dependency simulation failed. No changes were made."
        fi
        if printf '%s\n' "$simulation_output" | grep -q '^Remv '; then
            printf '%s\n' "$simulation_output" | awk '/^Remv / {print "  " $0}'
            die "APT simulation proposes removing installed packages. Python runtime preparation is blocked."
        fi
        if printf '%s\n' "$simulation_output" | grep -Eq '^Inst [^ ]+ \['; then
            printf '%s\n' "$simulation_output" | awk '/^Inst [^ ]+ \[/ {print "  " $0}'
            die "APT simulation proposes upgrading already-installed packages. The planner will not perform system upgrades."
        fi
        printf '%s\n' "$simulation_output" | awk '
            /^Inst / {print "INSTALL " $2}
            /^Conf / {print "CONFIG  " $2}
            /^[0-9]+ upgraded, / {print "SUMMARY " $0}
        '
    fi

    section "PLAN SAFETY SUMMARY"
    log "Runtime plan completed; no packages were installed, upgraded, removed, or configured."
    log "No system Python, interpreter symlink, application file, service, or database was changed."
    log "This plan may refresh stale APT indexes, but it does not install or upgrade packages. The separate --install-python-runtime command performs the explicit source build and installation."
}



install_python_runtime() {
    section "INSTALL ISOLATED PYTHON RUNTIME"
    [[ "$EUID" -eq 0 ]] || die "Run this explicit installation command with sudo/root. No changes were made."
    for tool in python3 apt-get apt-cache dpkg-query dpkg fuser stat curl sha256sum tar make flock getconf install mv mktemp chmod grep sort tail awk sed find date; do
        command_exists "$tool" || die "Required installation tool '$tool' is unavailable. No changes were made."
    done

    local os_id=""
    if [[ -r /etc/os-release ]]; then
        # shellcheck disable=SC1091
        . /etc/os-release
        os_id="${ID:-}"
    fi
    case "$os_id" in
        ubuntu|debian) ;;
        *) die "Python runtime installation supports Ubuntu/Debian APT hosts only (detected: ${os_id:-unknown})." ;;
    esac

    local release_manifest metadata
    release_manifest="$(mktemp)"
    fetch_release_manifest "$release_manifest"
    metadata="$(validate_release_manifest "$release_manifest")"
    rm -f -- "$release_manifest"
    local metadata_fields=()
    mapfile -t metadata_fields <<< "$metadata"
    (( ${#metadata_fields[@]} == 8 )) || die "Release manifest returned an unexpected metadata field count."
    local python_series="${metadata_fields[2]}"
    local python_version="${metadata_fields[3]}"
    local source_url="${metadata_fields[4]}"
    local source_sha256="${metadata_fields[5]}"
    local runtime_prefix="/opt/sana/runtimes/python-$python_series"

    local interpreter="python${python_series}"

    printf 'Pinned Python       %s\n' "$python_version"
    printf 'Runtime destination %s\n' "$runtime_prefix"

    if [[ -e "$runtime_prefix" || -L "$runtime_prefix" ]]; then
        [[ -x "$runtime_prefix/bin/$interpreter" && ! -L "$runtime_prefix" ]] ||
            die "Runtime destination exists but is not a valid isolated Python installation; refusing to overwrite it."
        local existing_version
        existing_version="$("$runtime_prefix/bin/$interpreter" -c 'import sys; print(".".join(map(str, sys.version_info[:3])))' 2>/dev/null || true)"
        [[ "$existing_version" == "$python_version" ]] ||
            die "Existing isolated runtime version $existing_version does not match pinned $python_version; refusing to overwrite it."
        "$runtime_prefix/bin/$interpreter" -c 'import bz2, ctypes, ensurepip, lzma, readline, sqlite3, ssl, venv' ||
            die "Existing isolated runtime failed its standard-library verification."
        "$runtime_prefix/bin/$interpreter" -m pip --version >/dev/null ||
            die "Existing isolated runtime has no working pip installation."
        log "Pinned Python $python_version already exists and passed verification; source build skipped."
        return 0
    fi

    local sana_root="/opt/sana"
    local runtime_parent="$sana_root/runtimes"
    local work_parent="$sana_root/.staging"
    [[ ! -L "$sana_root" && ! -L "$runtime_parent" && ! -L "$work_parent" ]] ||
        die "A SANA installation/staging path is a symbolic link. Refusing to write through it."

    local lock_file
    for lock_file in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock; do
        fuser "$lock_file" >/dev/null 2>&1 && die "Package manager lock is busy ($lock_file). Wait and retry."
    done

    ensure_package_index_fresh

    local build_packages=(
        build-essential pkg-config libssl-dev zlib1g-dev libbz2-dev
        libreadline-dev libsqlite3-dev libffi-dev liblzma-dev
        libncurses-dev xz-utils
    )
    local missing_packages=() package simulation_output
    for package in "${build_packages[@]}"; do
        if [[ "$(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true)" != "installed" ]]; then
            local candidate
            candidate="$(apt_candidate "$package")"
            [[ -n "$candidate" && "$candidate" != "(none)" ]] ||
                die "No APT candidate for required build package '$package'."
            missing_packages+=("$package")
        fi
    done

    if (( ${#missing_packages[@]} > 0 )); then
        section "SAFE BUILD-DEPENDENCY INSTALLATION PLAN"
        printf 'Missing packages:\n'
        printf '  %s\n' "${missing_packages[@]}"
        if ! simulation_output="$(apt-get -s --no-install-recommends --no-upgrade --no-remove install "${missing_packages[@]}" 2>&1)"; then
            printf '%s\n' "$simulation_output" | sed -E 's#https?://[^ ]+# [repository URL redacted]#g'
            die "APT dependency simulation failed. No build dependencies were installed."
        fi
        if printf '%s\n' "$simulation_output" | grep -q '^Remv '; then
            printf '%s\n' "$simulation_output" | awk '/^Remv / {print "  " $0}'
            die "APT proposes removing installed packages. Installation is blocked."
        fi
        if printf '%s\n' "$simulation_output" | grep -Eq '^Inst [^ ]+ \['; then
            printf '%s\n' "$simulation_output" | awk '/^Inst [^ ]+ \[/ {print "  " $0}'
            die "APT proposes upgrading existing packages. Installation is blocked."
        fi
        printf '%s\n' "$simulation_output" | awk '/^Inst / {print "INSTALL " $2} /^[0-9]+ upgraded, / {print "SUMMARY " $0}'
        for lock_file in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock; do
            fuser "$lock_file" >/dev/null 2>&1 && die "Package manager lock became busy ($lock_file)."
        done
        log "Installing only missing Python build prerequisites; no upgrades/removals are permitted."
        DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --no-upgrade --no-remove "${missing_packages[@]}"
    else
        log "All required Python build prerequisites are already installed."
    fi

    install -d -o root -g root -m 0755 "$runtime_parent" "$work_parent"

    local work_dir
    work_dir="$(mktemp -d "$work_parent/python-${python_version}.XXXXXXXX")"
    chmod 0700 "$work_dir"
    local archive="$work_dir/Python-${python_version}.tar.xz"
    local source_dir="$work_dir/Python-${python_version}"
    local stage_root="$work_dir/destdir"
    local staged_prefix="$stage_root$runtime_prefix"

    section "PYTHON SOURCE DOWNLOAD"
    log "Downloading the official Python source archive."
    if ( : >/dev/tty ) 2>/dev/null; then
        if ! curl --fail --location --progress-bar --show-error --proto '=https' --tlsv1.2 \
            --retry 3 --retry-delay 2 --output "$archive" --stderr /dev/tty "$source_url"; then
            die "Python source download failed. Review curl's terminal message; partial archive retained at $work_dir."
        fi
    else
        log "No interactive terminal is attached; download progress cannot be drawn, so curl will report errors normally."
        if ! curl --fail --location --silent --show-error --proto '=https' --tlsv1.2 \
            --retry 3 --retry-delay 2 --output "$archive" "$source_url"; then
            die "Python source download failed. Partial archive retained at $work_dir."
        fi
    fi
    local actual_sha256
    actual_sha256="$(sha256sum "$archive" | awk '{print $1}')"
    [[ "$actual_sha256" == "$source_sha256" ]] ||
        die "Python source SHA-256 mismatch. Archive retained at $work_dir; nothing was extracted."

    log "SHA-256 verified. Extracting source archive."
    section "PYTHON SOURCE EXTRACTION"
    tar -xJf "$archive" -C "$work_dir"
    [[ -d "$source_dir" ]] || die "Expected extracted Python source directory is missing. Build workspace retained: $work_dir"

    cd "$source_dir"
    section "PYTHON SOURCE CONFIGURATION"
    log "Configuring Python $python_version for isolated prefix $runtime_prefix."
    ./configure --prefix="$runtime_prefix" --with-ensurepip=install
    local jobs
    jobs="$(getconf _NPROCESSORS_ONLN 2>/dev/null || printf '1')"
    [[ "$jobs" =~ ^[0-9]+$ ]] || jobs=1
    (( jobs > 2 )) && jobs=2
    (( jobs < 1 )) && jobs=1
    section "PYTHON SOURCE COMPILATION"
    log "Compiling Python using $jobs build job(s). Compiler commands are streamed as they run."
    make -j"$jobs"

    section "PYTHON STAGED INSTALLATION"
    log "Installing into an isolated staging directory; final runtime path is not written yet."
    make DESTDIR="$stage_root" altinstall
    local staged_interpreter="$staged_prefix/bin/$interpreter"
    [[ -x "$staged_interpreter" && -d "$staged_prefix/lib/$interpreter" ]] ||
        die "Staged interpreter or standard library is missing. Build workspace retained: $work_dir"

    [[ ! -e "$runtime_prefix" && ! -L "$runtime_prefix" ]] ||
        die "Runtime destination appeared during build. Staged files retained at $work_dir; no overwrite attempted."
    log "Publishing staged runtime to its permanent location."
    mv -T "$staged_prefix" "$runtime_prefix"

    local installed_interpreter="$runtime_prefix/bin/$interpreter"
    if ! "$installed_interpreter" - "$python_series" "$python_version" <<'PY'
import bz2, ctypes, ensurepip, lzma, readline, sqlite3, ssl, sys, venv
expected_series = tuple(map(int, sys.argv[1].split(".")))
expected_version = sys.argv[2]
if sys.version_info[:2] != expected_series or ".".join(map(str, sys.version_info[:3])) != expected_version:
    raise SystemExit(f"Unexpected Python version: {sys.version}; expected {expected_version}")
print("Python:", sys.version.split()[0])
print("Executable:", sys.executable)
print("OpenSSL:", ssl.OPENSSL_VERSION)
print("SQLite:", sqlite3.sqlite_version)
print("Core modules: OK")
PY
    then
        die "Permanent runtime was published but verification failed. It remains for diagnosis and will not be used automatically."
    fi
    "$installed_interpreter" -m pip --version >/dev/null ||
        die "Python runtime passed module checks but pip verification failed. Runtime retained for diagnosis."

    rm -rf -- "$work_dir"
    log "Python $python_version is installed and verified at $runtime_prefix."
    log "Temporary source/build/staging files were removed after successful verification."
    log "No system Python, interpreter symlink, application release, service, firewall, or database was changed."
}


prepare_release_python_environment() {
    section "RELEASE-LOCAL PYTHON VIRTUAL ENVIRONMENT"
    [[ "$EUID" -eq 0 ]] || die "Run release Python environment preparation with sudo/root."
    command_exists realpath || die "realpath is required to validate the release directory."
    local requested_release="${SANA_INSTALLER_RELEASE_DIR:-}"
    [[ -n "$requested_release" ]] || die "Set SANA_INSTALLER_RELEASE_DIR to an existing /opt/sana/releases/<release> directory."
    [[ -d "$requested_release" && ! -L "$requested_release" ]] || die "Release directory is missing or is a symbolic link."
    local release_dir
    release_dir="$(realpath -e -- "$requested_release")"
    [[ "$release_dir" == "$APP_ROOT"/releases/* ]] || die "Release directory must be directly under $APP_ROOT/releases."
    local release_name="${release_dir#"$APP_ROOT/releases/"}"
    [[ -n "$release_name" && "$release_name" != */* && "$release_name" != "." && "$release_name" != ".." ]] || die "Release directory must have one safe path component."
    local backend_dir="$release_dir/backend"
    [[ -d "$backend_dir" && ! -L "$backend_dir" ]] || die "Release backend directory is missing or is a symbolic link."
    local requirements="$backend_dir/requirements-production.lock"
    [[ -s "$requirements" && ! -L "$requirements" ]] || die "Release backend requirements-production.lock is missing, empty, or a symbolic link."

    local manifest_tmp metadata
    manifest_tmp="$(mktemp)"
    fetch_release_manifest "$manifest_tmp"
    metadata="$(validate_release_manifest "$manifest_tmp")"
    rm -f -- "$manifest_tmp"
    local fields=()
    mapfile -t fields <<< "$metadata"
    (( ${#fields[@]} == 8 )) || die "Release manifest returned an unexpected metadata field count."
    local series="${fields[2]}" version="${fields[3]}"
    local interpreter="$APP_ROOT/runtimes/python-$series/bin/python$series"
    [[ -x "$interpreter" ]] || die "Pinned isolated Python runtime is missing. Run --install-python-runtime first."
    local actual_version
    actual_version="$("$interpreter" -c 'import sys; print(".".join(map(str, sys.version_info[:3])))' 2>/dev/null || true)"
    [[ "$actual_version" == "$version" ]] || die "Installed Python runtime $actual_version does not match Release-pinned $version."

    local venv_dir="$backend_dir/.venv"
    [[ ! -L "$venv_dir" ]] || die "Release virtual environment path is a symbolic link; refusing to follow it."
    if [[ -e "$venv_dir" ]]; then
        [[ -x "$venv_dir/bin/python" ]] || die "An incomplete .venv already exists; it will not be overwritten automatically."
        local venv_version
        venv_version="$("$venv_dir/bin/python" -c 'import sys; print(".".join(map(str, sys.version_info[:3])))' 2>/dev/null || true)"
        [[ "$venv_version" == "$version" ]] || die "Existing release venv uses Python $venv_version, expected $version; refusing to overwrite it."
        log "Existing release venv found; verifying it against the release lock without modifying it."
        local dependency_plan
        dependency_plan="$("$venv_dir/bin/python" -m pip install --disable-pip-version-check --dry-run --no-deps -r "$requirements" 2>&1)" ||
            die "Could not verify existing release venv against its lockfile."
        if grep -q '^Would install ' <<< "$dependency_plan"; then
            printf '%s\n' "$dependency_plan"
            die "Existing release venv does not match its lockfile; it will not be modified automatically."
        fi
        "$venv_dir/bin/python" -m pip check
        log "Existing release venv passed Python, lockfile, and dependency verification without modification."
        return 0
    fi

    local staging_venv
    staging_venv="$(mktemp -d "$backend_dir/.venv.staging.XXXXXX")"
    chmod 0700 "$staging_venv"
    log "Creating isolated venv for SANA release $release_name using Python $version."
    if ! "$interpreter" -m venv "$staging_venv"; then
        rm -rf -- "$staging_venv"
        die "Could not create release-local Python virtual environment."
    fi
    if ! "$staging_venv/bin/python" -m pip install --disable-pip-version-check --no-cache-dir -r "$requirements"; then
        rm -rf -- "$staging_venv"
        die "Locked backend dependency installation failed; incomplete staging venv was removed."
    fi
    if ! "$staging_venv/bin/python" -m pip check; then
        rm -rf -- "$staging_venv"
        die "Release venv dependency consistency check failed; staging venv was removed."
    fi
    "$staging_venv/bin/python" - "$version" <<'PY'
import sys
expected = sys.argv[1]
actual = ".".join(map(str, sys.version_info[:3]))
if actual != expected:
    raise SystemExit(f"venv Python {actual} does not match pinned {expected}")
print(f"Release venv Python: {actual}")
print(f"Venv executable: {sys.executable}")
PY
    # The release tree is owned by the deployment account (deploy_sana.sh uses the invoking user).
    # Transfer the completed environment to that same owner before publication so the service
    # account can traverse and execute it; keep the venv root non-writable to group/others.
    chown -R --reference="$release_dir" "$staging_venv"
    chmod 0750 "$staging_venv"
    mv -T -- "$staging_venv" "$venv_dir"
    log "Release-local venv ownership and access match the release directory."
    log "Release-local venv published at $venv_dir."
    log "This environment is independent from every other SANA release."
}



system_prerequisite_packages() {
    # Deliberately excludes product components such as PostgreSQL, PostGIS,
    # Node.js, Java, Traccar, and Nginx. Those belong to later dedicated stages.
    SYSTEM_PREREQUISITE_PACKAGES=(
        curl
        git
        wget
        ca-certificates
        gnupg
        unzip
        xz-utils
        build-essential
        pkg-config
        libssl-dev
        zlib1g-dev
        libbz2-dev
        libreadline-dev
        libsqlite3-dev
        libffi-dev
        liblzma-dev
        libncurses-dev
    )
}

check_apt_locks_free() {
    local lock_file
    for lock_file in /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock; do
        if command_exists fuser && fuser "$lock_file" >/dev/null 2>&1; then
            die "Package manager lock is busy ($lock_file). Wait for the active package operation to finish."
        fi
    done
}

plan_system_prerequisites() {
    section "SYSTEM PREREQUISITES PLAN"
    [[ "$EUID" -eq 0 ]] || die "Run this planning command with sudo/root."
    command_exists apt-get || die "System preparation supports APT-based systems only."
    for tool in apt-cache dpkg-query dpkg fuser; do
        command_exists "$tool" || die "Required planning tool '$tool' is unavailable."
    done

    ensure_package_index_fresh
    check_apt_locks_free
    system_prerequisite_packages

    local missing_packages=() package candidate
    for package in "${SYSTEM_PREREQUISITE_PACKAGES[@]}"; do
        if [[ "$(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true)" == "installed" ]]; then
            printf 'PRESENT             %s\n' "$package"
        else
            candidate="$(apt_candidate "$package")"
            [[ -n "$candidate" && "$candidate" != "(none)" ]] ||
                die "No APT candidate is available for required package '$package'."
            missing_packages+=("$package")
            printf 'PLANNED             %s (candidate %s)\n' "$package" "$candidate"
        fi
    done

    section "APT INSTALL SIMULATION"
    if (( ${#missing_packages[@]} == 0 )); then
        printf 'Missing packages    none\n'
        log "All approved system prerequisites are already installed."
        return 0
    fi

    printf 'Requested packages:\n'
    printf '  %s\n' "${missing_packages[@]}"
    local simulation_output
    if ! simulation_output="$(apt-get -s --no-install-recommends --no-upgrade --no-remove install "${missing_packages[@]}" 2>&1)"; then
        printf '%s\n' "$simulation_output" | sed -E 's#https?://[^ ]+# [repository URL redacted]#g'
        die "APT prerequisite simulation failed. No packages were changed."
    fi
    if printf '%s\n' "$simulation_output" | grep -q '^Remv '; then
        printf '%s\n' "$simulation_output" | awk '/^Remv / {print "  " $0}'
        die "APT proposes removing installed packages. System preparation is blocked."
    fi
    if printf '%s\n' "$simulation_output" | grep -Eq '^Inst [^ ]+ \['; then
        printf '%s\n' "$simulation_output" | awk '/^Inst [^ ]+ \\[/ {print "  " $0}'
        die "APT proposes upgrading an installed package. System preparation is blocked."
    fi
    printf '%s\n' "$simulation_output" | awk '
        /^Inst / {print "INSTALL " $2}
        /^Conf / {print "CONFIG  " $2}
        /^[0-9]+ upgraded, / {print "SUMMARY " $0}
    '
    log "Simulation passed: only missing prerequisites and their new dependencies may be installed."
}

prepare_system() {
    section "SYSTEM PREPARATION — STAGE 2"
    [[ "$EUID" -eq 0 ]] || die "Run system preparation with sudo/root."
    command_exists apt-get || die "System preparation supports APT-based systems only."
    for tool in apt-cache dpkg-query dpkg fuser; do
        command_exists "$tool" || die "Required installation tool '$tool' is unavailable."
    done

    ensure_package_index_fresh
    check_apt_locks_free
    system_prerequisite_packages

    local missing_packages=() package candidate
    for package in "${SYSTEM_PREREQUISITE_PACKAGES[@]}"; do
        if [[ "$(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true)" == "installed" ]]; then
            printf 'PRESENT             %s\n' "$package"
        else
            candidate="$(apt_candidate "$package")"
            [[ -n "$candidate" && "$candidate" != "(none)" ]] ||
                die "No APT candidate is available for required package '$package'."
            missing_packages+=("$package")
            printf 'PLANNED             %s (candidate %s)\n' "$package" "$candidate"
        fi
    done

    if (( ${#missing_packages[@]} > 0 )); then
        section "SAFE APT INSTALL SIMULATION"
        printf 'Requested packages:\n'
        printf '  %s\n' "${missing_packages[@]}"
        local simulation_output
        if ! simulation_output="$(apt-get -s --no-install-recommends --no-upgrade --no-remove install "${missing_packages[@]}" 2>&1)"; then
            printf '%s\n' "$simulation_output" | sed -E 's#https?://[^ ]+# [repository URL redacted]#g'
            die "APT prerequisite simulation failed. No packages were installed."
        fi
        if printf '%s\n' "$simulation_output" | grep -q '^Remv '; then
            printf '%s\n' "$simulation_output" | awk '/^Remv / {print "  " $0}'
            die "APT proposes removing installed packages. No installation was attempted."
        fi
        if printf '%s\n' "$simulation_output" | grep -Eq '^Inst [^ ]+ \['; then
            printf '%s\n' "$simulation_output" | awk '/^Inst [^ ]+ \\[/ {print "  " $0}'
            die "APT proposes upgrading an installed package. No installation was attempted."
        fi
        printf '%s\n' "$simulation_output" | awk '
            /^Inst / {print "INSTALL " $2}
            /^Conf / {print "CONFIG  " $2}
            /^[0-9]+ upgraded, / {print "SUMMARY " $0}
        '

        check_apt_locks_free
        log "Installing missing prerequisites only; package upgrades and removals are disabled."
        DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --no-upgrade --no-remove "${missing_packages[@]}"
    else
        log "All approved system prerequisites are already installed; no APT installation is needed."
    fi

    section "POST-INSTALL VERIFICATION"
    local failed=0
    for package in "${SYSTEM_PREREQUISITE_PACKAGES[@]}"; do
        if [[ "$(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true)" == "installed" ]]; then
            printf 'VERIFIED            %s\n' "$package"
        else
            printf 'MISSING             %s\n' "$package"
            failed=1
        fi
    done
    (( failed == 0 )) || die "One or more system prerequisites failed post-install verification."

    for tool in curl git wget gpg unzip xz make gcc pkg-config; do
        command_exists "$tool" || die "Expected command '$tool' is still unavailable after package preparation."
    done

    section "STAGE 2 RESULT"
    log "System preparation completed: base tools and Python source-build prerequisites are installed and verified."
    log "No installed package was upgraded or removed."
    log "PostgreSQL/PostGIS, Node.js, Java, Traccar, and Nginx were not included in this stage."
    log "No SANA application files, services, firewall rules, or databases were changed."
}

run_read_only_check() {
    local os_name="unknown"
    local os_version="unknown"
    local db_name="${SANA_DB_NAME:-$DEFAULT_DB_NAME}"
    local db_role="${SANA_DB_USER:-$DEFAULT_DB_ROLE}"

    section "OPERATING SYSTEM"
    if [[ -r /etc/os-release ]]; then
        # shellcheck disable=SC1091
        . /etc/os-release
        os_name="${PRETTY_NAME:-${NAME:-unknown}}"
        os_version="${VERSION_ID:-unknown}"
    fi
    printf 'OS                 %s\n' "$os_name"
    printf 'OS version         %s\n' "$os_version"
    printf 'Architecture       %s\n' "$(uname -m)"
    printf 'Kernel             %s\n' "$(uname -r)"
    printf 'Effective user     %s (uid=%s)\n' "$(id -un)" "$EUID"

    section "REQUIRED / USEFUL COMMANDS"
    show_command_version bash bash --version
    show_command_version git git --version
    show_command_version python3 python3 --version
    show_command_version node node --version
    show_command_version npm npm --version
    show_command_version java java -version
    show_command_version psql psql --version
    show_command_version nginx nginx -v
    show_command_version systemctl systemctl --version
    show_command_version curl curl --version
    show_command_version ufw ufw --version

    show_host_capacity
    show_network_state
    show_package_manager_state
    show_security_state

    section "SANA FILESYSTEM"
    if [[ -d "$APP_ROOT" ]]; then
        printf 'SANA root          present: %s\n' "$APP_ROOT"
    else
        printf 'SANA root          absent: %s\n' "$APP_ROOT"
    fi
    if [[ -L "$APP_ROOT/current" ]]; then
        printf 'Current release    %s\n' "$(readlink "$APP_ROOT/current")"
    elif [[ -e "$APP_ROOT/current" ]]; then
        printf 'Current release    present but not a symlink\n'
    else
        printf 'Current release    absent\n'
    fi
    if [[ -d "$APP_ROOT/releases" ]]; then
        printf 'Release directory  present\n'
        find "$APP_ROOT/releases" -mindepth 1 -maxdepth 1 -type d -printf '  %f\n' 2>/dev/null | sort -r | head -n 5 || true
    else
        printf 'Release directory  absent\n'
    fi
    if [[ -d "$TRACCAR_ROOT" ]]; then
        printf 'Traccar directory  present: %s\n' "$TRACCAR_ROOT"
    else
        printf 'Traccar directory  absent: %s\n' "$TRACCAR_ROOT"
    fi

    section "SYSTEMD SERVICES"
    show_unit_state "postgresql.service"
    show_unit_state "nginx.service"
    show_unit_state "sana-backend.service"
    show_unit_state "sana-backend-production.service"
    show_unit_state "sana-gps.service"
    show_unit_state "traccar.service"

    section "POSTGRESQL DATABASE"
    printf 'Expected database  %s\n' "$db_name"
    printf 'Expected role      %s\n' "$db_role"
    run_postgres_diagnostics "$db_name" "$db_role"

    section "LISTENING TCP PORTS"
    if command_exists ss; then
        ss -lnt 2>/dev/null | awk 'NR == 1 || /:5432([[:space:]]|$)|:8082([[:space:]]|$)|:8000([[:space:]]|$)|:8001([[:space:]]|$)|:80([[:space:]]|$)|:443([[:space:]]|$)/'
    else
        warn "ss is unavailable; listening ports were not checked."
    fi

    section "DIAGNOSTIC RESULT"
    log "Read-only check completed."
    log "No files, services, packages, firewall rules, or databases were changed."
    log "This diagnostic phase does not install or upgrade packages."
}

run_automatic_installer() {
    # Canonical one-command entry point. As later phases are implemented and
    # approved, they are added here in their agreed order.
    initialize_run_context

    section "AUTOMATIC INSTALLER — STAGE 1"
    log "Starting the approved bootstrap and host-diagnostics phase."

    # Diagnostics are read-only. Validate the selected Release before any
    # package-manager preparation.
    run_read_only_check
    check_dependencies
    run_metadata_manager reconcile
    ensure_package_index_fresh

    section "STAGE 1 RESULT"
    log "Stage 1 completed: host diagnostics, Release manifest audit, and package-index preparation passed."

    # Stage 2 installs only the explicitly approved base tools and Python
    # source-build prerequisites. It never installs product components.
    prepare_system

    section "STAGE 3 — ISOLATED PYTHON RUNTIME"
    install_python_runtime

    section "AUTOMATIC INSTALLER RESULT"
    log "Stages 1, 2, and 3 completed successfully."
    log "The pinned Python runtime is installed under /opt/sana/runtimes; Ubuntu's system Python remains unchanged."
    log "Release-local backend venvs are created later, after the verified SANA Release archive has been staged."
    log "No SANA application release, service activation, firewall changes, or database changes occurred."
    log "PostgreSQL/PostGIS, Node.js, Java, Traccar, Nginx, and SANA application activation remain deferred to later stages."
}

main() {
    if [[ "$#" -eq 0 ]]; then
        run_automatic_installer
        return 0
    fi

    if [[ "$#" -ne 1 ]]; then
        usage
        exit 2
    fi

    case "$1" in
        --install-python-runtime|--prepare-release-venv|--prepare-system|--plan-system-prerequisites|--refresh-package-index|--ensure-package-index|--plan-dependencies|--plan-python-runtime)
            initialize_run_context
            ;;
    esac

    case "$1" in
        --help|-h)
            usage
            ;;
        --version|-V)
            printf '%s %s\n' "$SCRIPT_NAME" "$SCRIPT_VERSION"
            ;;
        --check)
            run_read_only_check
            ;;
        --status)
            show_installer_status
            ;;
        --plan-system-update)
            run_system_update_plan
            ;;
        --refresh-package-index)
            run_package_index_refresh
            ;;
        --ensure-package-index)
            ensure_package_index_fresh
            ;;
        --plan-system-prerequisites)
            plan_system_prerequisites
            ;;
        --prepare-system)
            prepare_system
            ;;
        --check-dependencies)
            check_dependencies
            ;;
        --plan-dependencies)
            plan_dependencies
            ;;
        --plan-python-runtime)
            plan_python_runtime
            ;;
        --install-python-runtime)
            install_python_runtime
            ;;
        --prepare-release-venv)
            prepare_release_python_environment
            ;;
        *)
            usage >&2
            die "Unknown option: $1"
            ;;
    esac
}

main "$@"