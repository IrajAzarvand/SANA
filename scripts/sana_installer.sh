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
readonly SCRIPT_VERSION="0.20.31"
readonly DEFAULT_DB_NAME="sana_db"
readonly DEFAULT_DB_ROLE="sana_user"
readonly APP_ROOT="/opt/sana"
readonly TRACCAR_ROOT="/opt/traccar"
readonly CONFIG_ROOT="/etc/sana"
readonly CONFIG_FILE="$CONFIG_ROOT/installer.conf"
readonly SECRETS_FILE="$CONFIG_ROOT/secrets.env.cred"
readonly LEGACY_SECRETS_FILE="$CONFIG_ROOT/secrets.env"
readonly STATE_ROOT="/var/lib/sana-installer"
readonly STATE_FILE="$STATE_ROOT/state.json"
readonly TRACCAR_DOWNLOAD_ROOT="$STATE_ROOT/downloads"
readonly LOG_ROOT="/var/log/sana-installer"
readonly SERVICE_USER="sana"
readonly SERVICE_GROUP="sana"
readonly SERVICE_HOME="/nonexistent"
readonly DATA_ROOT="/var/lib/sana"
readonly SERVICE_LOG_ROOT="/var/log/sana"
readonly LOCK_FILE="/run/lock/sana-installer.lock"
JOURNAL_STAGE=""
ACTIVE_CHILD_PID=""
ACTIVE_PROGRESS_PID=""
ACTIVE_PROGRESS_TTY_PATH=""
CURRENT_STAGE_PROGRESS_LABEL=""
ACTIVE_WORK_DIR=""

TRACCAR_ROLLBACK_ACTIVE=false
TRACCAR_EXISTING_INSTALL_ACTIVE=false
TRACCAR_FRESH_INSTALL_ACTIVE=false
TRACCAR_ROLLBACK_ARCHIVE=""
TRACCAR_ROLLBACK_UNIT_PATH=""
TRACCAR_ROLLBACK_UNIT_TARGET=""
TRACCAR_ROLLBACK_UNIT_LINK=""
TRACCAR_ROLLBACK_UNIT_BACKUP=""
TRACCAR_ROLLBACK_WAS_ENABLED=""
TRACCAR_ROLLBACK_WAS_ACTIVE=""

rollback_traccar_installation() {
    [[ "$TRACCAR_ROLLBACK_ACTIVE" == true || "$TRACCAR_EXISTING_INSTALL_ACTIVE" == true || "$TRACCAR_FRESH_INSTALL_ACTIVE" == true ]] || return 0
    local was_existing_install="$TRACCAR_EXISTING_INSTALL_ACTIVE"
    local was_enabled="$TRACCAR_ROLLBACK_WAS_ENABLED"
    local was_active="$TRACCAR_ROLLBACK_WAS_ACTIVE"
    TRACCAR_ROLLBACK_ACTIVE=false
    TRACCAR_EXISTING_INSTALL_ACTIVE=false
    TRACCAR_FRESH_INSTALL_ACTIVE=false
    warn "Traccar installation did not pass all health checks; rolling back the changed installation."
    systemctl stop traccar.service >/dev/null 2>&1 || true
    if [[ "$was_existing_install" != true ]]; then
        systemctl disable traccar.service >/dev/null 2>&1 || true
        rm -rf --one-file-system "$TRACCAR_ROOT" || warn "Could not remove the failed fresh Traccar installation."
        local candidate_unit
        for candidate_unit in /etc/systemd/system/traccar.service /lib/systemd/system/traccar.service /usr/lib/systemd/system/traccar.service; do
            [[ -f "$candidate_unit" || -L "$candidate_unit" ]] && rm -f -- "$candidate_unit"
        done
        rm -f -- /etc/systemd/system/multi-user.target.wants/traccar.service
        systemctl daemon-reload >/dev/null 2>&1 || warn "systemd daemon-reload failed after fresh-install rollback."
        log "Failed fresh Traccar installation was removed; no pre-existing Traccar data or configuration was changed."
        return 0
    fi
    if [[ -n "$TRACCAR_ROLLBACK_ARCHIVE" && -s "$TRACCAR_ROLLBACK_ARCHIVE" ]]; then
        rm -rf --one-file-system "$TRACCAR_ROOT" || warn "Could not remove the failed Traccar tree."
        if ! tar -C /opt -xzf "$TRACCAR_ROLLBACK_ARCHIVE"; then
            warn "Previous Traccar files could not be restored from $TRACCAR_ROLLBACK_ARCHIVE."
            return 1
        fi
    else
        warn "No verified Traccar snapshot was available; the existing installation tree was left in place."
    fi
    if [[ -n "$TRACCAR_ROLLBACK_UNIT_TARGET" && -n "$TRACCAR_ROLLBACK_UNIT_BACKUP" && -s "$TRACCAR_ROLLBACK_UNIT_BACKUP" ]]; then
        install -d -m 0755 "$(dirname "$TRACCAR_ROLLBACK_UNIT_TARGET")"
        cp -a -- "$TRACCAR_ROLLBACK_UNIT_BACKUP" "$TRACCAR_ROLLBACK_UNIT_TARGET" ||
            warn "Previous Traccar systemd unit target could not be restored."
        if [[ -n "$TRACCAR_ROLLBACK_UNIT_LINK" && -n "$TRACCAR_ROLLBACK_UNIT_PATH" ]]; then
            rm -f -- "$TRACCAR_ROLLBACK_UNIT_PATH"
            ln -s -- "$TRACCAR_ROLLBACK_UNIT_LINK" "$TRACCAR_ROLLBACK_UNIT_PATH" ||
                warn "Previous Traccar systemd unit symlink could not be restored."
        fi
    fi
    systemctl daemon-reload >/dev/null 2>&1 || warn "systemd daemon-reload failed after Traccar rollback."
    case "$was_enabled" in
        enabled) systemctl enable traccar.service >/dev/null 2>&1 || warn "Previous Traccar enabled state could not be restored." ;;
        disabled) systemctl disable traccar.service >/dev/null 2>&1 || warn "Previous Traccar disabled state could not be restored." ;;
    esac
    case "$was_active" in
        active) systemctl start traccar.service >/dev/null 2>&1 || warn "Previous Traccar service did not restart; manual inspection is required." ;;
        inactive) systemctl stop traccar.service >/dev/null 2>&1 || warn "Previous inactive Traccar state could not be restored." ;;
    esac
    TRACCAR_ROLLBACK_WAS_ENABLED=""
    TRACCAR_ROLLBACK_WAS_ACTIVE=""
    log "Traccar rollback procedure completed; prior service enabled/active states were restored where applicable."
}

log() {
    printf '[%s] %s\n' "$SCRIPT_NAME" "$*"
}

warn() {
    printf '[%s] WARNING: %s\n' "$SCRIPT_NAME" "$*" >&2
}

die() {
    rollback_traccar_installation || true
    printf '[%s] ERROR: %s\n' "$SCRIPT_NAME" "$*" >&2
    if [[ "$ACTIVE_WORK_DIR" == /run/sana-db-provision-???????? || "$ACTIVE_WORK_DIR" == /run/sana-traccar-credentials-???????? ]]; then
        cleanup_interrupted_workspace || true
    fi
    if [[ -n "$JOURNAL_STAGE" ]]; then
        local failed_stage="$JOURNAL_STAGE"
        JOURNAL_STAGE=""
        record_stage_failure "$failed_stage" || true
    fi
    exit 1
}

handle_unexpected_error() {
    rollback_traccar_installation || true
    local line="$1" status="$2" failed_stage="$JOURNAL_STAGE"
    if [[ "$ACTIVE_WORK_DIR" == /run/sana-db-provision-???????? || "$ACTIVE_WORK_DIR" == /run/sana-traccar-credentials-???????? ]]; then
        cleanup_interrupted_workspace || true
    fi
    if [[ -n "$failed_stage" ]]; then
        JOURNAL_STAGE=""
        record_stage_failure "$failed_stage" || true
        warn "Stage '$failed_stage' was interrupted by an unexpected command failure (line $line, exit $status); the failure was recorded for safe retry."
    fi
    return "$status"
}
trap 'handle_unexpected_error "$LINENO" "$?"' ERR

installer_progress_label() {
    local argument
    for argument in "$@"; do
        case "${argument##*/}" in
            apt-get) printf 'Installing or refreshing approved system packages'; return 0 ;;
            curl|wget) printf 'Downloading a verified release artifact'; return 0 ;;
            make) printf 'Compiling the isolated application runtime'; return 0 ;;
            configure|./configure) printf 'Configuring the isolated application runtime'; return 0 ;;
            unzip|tar) printf 'Extracting and validating an installation archive'; return 0 ;;
            systemctl) printf 'Configuring and checking a system service'; return 0 ;;
            systemd-creds) printf 'Verifying encrypted credential support'; return 0 ;;
        esac
    done
    printf 'Running installer operation: %s' "${1##*/}"
}

installer_progress_loop() {
    local label="$1" child_pid="$2" tty_path="$3" frames='|/-\\' frame=0
    [[ -n "$tty_path" ]] || return 0
    while kill -0 "$child_pid" 2>/dev/null; do
        printf '\r\033[K[SANA] %s %s' "$label" "${frames:frame%4:1}" > "$tty_path" 2>/dev/null || return 0
        frame=$((frame + 1))
        sleep 0.2
    done
}

stop_installer_progress() {
    local pid="${ACTIVE_PROGRESS_PID:-}" tty_path="${ACTIVE_PROGRESS_TTY_PATH:-}"
    if [[ -n "$pid" ]]; then
        kill "$pid" 2>/dev/null || true
        wait "$pid" 2>/dev/null || true
        ACTIVE_PROGRESS_PID=""
    fi
    if [[ -n "$tty_path" ]]; then
        printf '\r\033[K' > "$tty_path" 2>/dev/null || true
        ACTIVE_PROGRESS_TTY_PATH=""
    fi
}

start_installer_progress() {
    local label="$1" child_pid="$2" tty_path="$3" native_progress=false argument previous=""
    shift 3
    for argument in "$@"; do
        if [[ "$argument" == "--progress-bar" ]]; then native_progress=true; fi
        if [[ "$previous" == "--stderr" && "$argument" == "$tty_path" ]]; then native_progress=true; fi
        previous="$argument"
    done
    log "Started: $label"
    [[ -n "$tty_path" ]] || return 0
    [[ "$native_progress" == true ]] && return 0
    ACTIVE_PROGRESS_TTY_PATH="$tty_path"
    installer_progress_loop "$label" "$child_pid" "$tty_path" >/dev/null 2>&1 &
    ACTIVE_PROGRESS_PID=$!
}

finish_installer_progress() {
    local label="$1" status="$2" tty_path="$3"
    stop_installer_progress
    if [[ -n "$tty_path" ]]; then
        if (( status == 0 )); then
            printf '[SANA] OK — %s\n' "$label" > "$tty_path" 2>/dev/null || true
        else
            printf '[SANA] FAILED (exit %s) — %s\n' "$status" "$label" > "$tty_path" 2>/dev/null || true
        fi
    fi
    if (( status == 0 )); then
        log "Completed: $label"
    else
        warn "Failed (exit $status): $label"
    fi
}

terminate_tracked_child() {
    # Bash registers COPROC_PID as part of the coproc command. This fallback
    # closes the signal window before ACTIVE_CHILD_PID is copied below.
    local pid="${ACTIVE_CHILD_PID:-${SANA_CHILD_PID:-}}" pgid=""
    [[ -n "$pid" ]] || { stop_installer_progress; return 0; }
    pgid="$pid"
    if kill -0 -- "-$pgid" 2>/dev/null; then
        kill -TERM -- "-$pgid" 2>/dev/null || true
    else
        kill -TERM "$pid" 2>/dev/null || true
    fi
    local attempt
    for ((attempt = 0; attempt < 20; attempt++)); do
        kill -0 -- "-$pgid" 2>/dev/null || break
        sleep 0.1
    done
    kill -KILL -- "-$pgid" 2>/dev/null || kill -KILL "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
    ACTIVE_CHILD_PID=""
    stop_installer_progress
}

run_tracked_command() {
    # A named coprocess makes its PID available to the signal handler as soon
    # as Bash has created it; the handler can therefore stop it even before
    # ACTIVE_CHILD_PID is assigned in the next statement.
    command_exists setsid || die "setsid is required for safely supervised installer operations."
    local output_fd error_fd child_pid status=0 progress_label tty_fd="" tty_path="" native_progress=false argument
    local -a child_args=("$@")
    progress_label="$(installer_progress_label "$@")"
    if [[ -n "${CURRENT_STAGE_PROGRESS_LABEL:-}" ]]; then
        progress_label="$CURRENT_STAGE_PROGRESS_LABEL — $progress_label"
    fi
    # setsid detaches the child from its controlling terminal. Keep a
    # parent-owned terminal descriptor and duplicate it directly onto the
    # child's stderr for native progress tools. Do not make curl reopen a
    # /proc/<parent>/fd path: that can fail under procfs access restrictions.
    { exec {tty_fd}>/dev/tty; } 2>/dev/null || tty_fd=""
    if [[ -n "$tty_fd" ]]; then tty_path="/proc/$BASHPID/fd/$tty_fd"; fi
    for argument in "${child_args[@]}"; do
        [[ "$argument" == "--progress-bar" ]] && native_progress=true
    done
    exec {output_fd}>&1
    exec {error_fd}>&2
    coproc SANA_CHILD {
        if [[ "$native_progress" == true && -n "$tty_fd" ]]; then
            exec setsid -- "${child_args[@]}" </dev/null 1>&"$output_fd" 2>&"$tty_fd"
        else
            exec setsid -- "${child_args[@]}" </dev/null 1>&"$output_fd" 2>&"$error_fd"
        fi
    }
    child_pid="${SANA_CHILD_PID:-}"
    [[ -n "$child_pid" ]] || die "Bash did not expose the supervised child PID."
    ACTIVE_CHILD_PID="$child_pid"
    exec {output_fd}>&-
    exec {error_fd}>&-
    local coproc_read_fd="${SANA_CHILD[0]}" coproc_write_fd="${SANA_CHILD[1]}"
    exec {coproc_read_fd}<&- || true
    exec {coproc_write_fd}>&- || true
    start_installer_progress "$progress_label" "$child_pid" "$tty_path" "${child_args[@]}"
    wait "$child_pid" || status=$?
    ACTIVE_CHILD_PID=""
    finish_installer_progress "$progress_label" "$status" "$tty_path"
    [[ -z "$tty_fd" ]] || exec {tty_fd}>&-
    return "$status"
}

cleanup_interrupted_workspace() {
    local path="${ACTIVE_WORK_DIR:-}"
    [[ -n "$path" ]] || return 0
    if [[ ( "$path" == /opt/sana/.staging/python-*.???????? ||
            "$path" == /run/sana-installer-encryption.???????? ||
            "$path" == /run/sana-db-provision-???????? ||
            "$path" == /run/sana-traccar-credentials-???????? ) &&
          -d "$path" && ! -L "$path" &&
          ( "$(dirname -- "$path")" == "/opt/sana/.staging" ||
            "$(dirname -- "$path")" == "/run" ) &&
          "$(stat -c '%u' -- "$path" 2>/dev/null || printf 'unknown')" == "0" ]]; then
        if ! rm -rf --one-file-system -- "$path"; then
            warn "Failed to remove the interrupted Python workspace; it was retained at $path."
            return 1
        fi
        log "Removed the interrupted installer temporary workspace created by this run."
    else
        warn "Could not safely identify the interrupted build workspace; it was retained at $path."
    fi
    ACTIVE_WORK_DIR=""
}

handle_interruption() {
    local signal_name="$1" exit_status="$2" failed_stage="$JOURNAL_STAGE"
    trap - INT TERM
    terminate_tracked_child
    rollback_traccar_installation || true
    cleanup_interrupted_workspace || true
    if [[ -n "$failed_stage" ]]; then
        JOURNAL_STAGE=""
        record_stage_failure "$failed_stage" || true
        warn "Stage '$failed_stage' received $signal_name; child processes were stopped, interrupted workspace cleanup was attempted, and the failure was recorded for safe retry."
    fi
    exit "$exit_status"
}
trap 'handle_interruption INT 130' INT
trap 'handle_interruption TERM 143' TERM

initialize_run_context() {
    [[ "$EUID" -eq 0 ]] || die "This operation requires root. Run with sudo."

    install -d -o root -g root -m 0700 "$LOG_ROOT"
    chmod 0700 "$LOG_ROOT"
    install -d -o root -g root -m 0755 /run/lock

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
    local init_mode="${2:-install}"
    local init_config_json="${3-}"
    local extra_arg="${4-}"
    [[ -n "$init_config_json" ]] || init_config_json='{}'
    python3 - "$action" "$CONFIG_ROOT" "$CONFIG_FILE" "$SECRETS_FILE" "$STATE_ROOT" "$STATE_FILE" "$SCRIPT_VERSION" "$init_mode" "$init_config_json" "$extra_arg" <<'PY'
import datetime
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

action, config_root_s, config_s, secrets_s, state_root_s, state_s, installer_version, init_mode, init_config_json, extra_arg = sys.argv[1:]
config_root, config_path, secrets_path = map(Path, (config_root_s, config_s, secrets_s))
legacy_secrets_path = config_root / "secrets.env"
CREDENTIAL_NAME = "sana-secrets"
ACTIVE_WORKSPACES = set()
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
    if stat.S_IMODE(info.st_mode) != 0o700:
        fail(f"{path} must have mode 0700; refusing to change existing directory permissions automatically")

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
    stage_status = state.get("stage_status")
    if stage_status is not None and stage_status not in {"running", "completed", "failed"}:
        fail("state.json stage_status is unsupported")
    for key in ("stage_started_at", "stage_finished_at", "last_error_code"):
        value = state.get(key)
        if value is not None and not isinstance(value, str):
            fail(f"state.json field {key} must be a string or null")
    current_stage_number = state.get("current_stage_number")
    if current_stage_number is not None and (
        not isinstance(current_stage_number, int) or isinstance(current_stage_number, bool)
        or not 0 <= current_stage_number <= 12
    ):
        fail("state.json current_stage_number must be an official stage number from 0 to 12")
    completed_stage_numbers = state.get("completed_stage_numbers", [])
    if (not isinstance(completed_stage_numbers, list)
            or any(not isinstance(item, int) or isinstance(item, bool) or not 0 <= item <= 12
                   for item in completed_stage_numbers)
            or len(set(completed_stage_numbers)) != len(completed_stage_numbers)):
        fail("state.json completed_stage_numbers must contain unique official stage numbers from 0 to 12")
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
        mode = "wb" if isinstance(content, bytes) else "w"
        kwargs = {} if mode == "wb" else {"encoding": "utf-8"}
        with os.fdopen(fd, mode, **kwargs) as stream:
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

def private_workspace():
    run_root = Path("/run")
    if run_root.is_symlink() or not run_root.is_dir() or run_root.stat().st_uid != 0:
        fail("/run is not a trusted root-owned directory")
    if stat.S_IMODE(run_root.stat().st_mode) & 0o022:
        fail("/run has unsafe write permissions")
    path = Path(tempfile.mkdtemp(prefix="sana-secrets-", dir="/run"))
    os.chown(path, 0, 0)
    os.chmod(path, 0o700)
    ACTIVE_WORKSPACES.add(path)
    return path

def cleanup_workspace(path):
    try:
        shutil.rmtree(path)
    except FileNotFoundError:
        pass
    except OSError:
        fail("could not securely clean the temporary secrets workspace")
    ACTIVE_WORKSPACES.discard(path)

def cleanup_on_signal(signum, _frame):
    for workspace in list(ACTIVE_WORKSPACES):
        try:
            shutil.rmtree(workspace)
        except OSError:
            os.write(2, b"WARNING: temporary secrets workspace cleanup failed under /run\\n")
    raise SystemExit(128 + signum)

signal.signal(signal.SIGINT, cleanup_on_signal)
signal.signal(signal.SIGTERM, cleanup_on_signal)

def run_creds(args):
    try:
        result = subprocess.run(
            ["systemd-creds", *args], stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
            timeout=30,
        )
    except subprocess.TimeoutExpired:
        fail("systemd-creds operation timed out; temporary credential workspace will be cleaned")
    except OSError:
        fail("systemd-creds is unavailable")
    if result.returncode:
        fail("encrypted credential operation failed")

def decrypt_secret_file(path):
    if path.is_symlink() or not path.is_file():
        fail(f"{path} is not a regular encrypted credential")
    info = path.stat()
    if info.st_uid != 0 or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o077:
        fail(f"{path} has unsafe ownership, links, or permissions")
    workspace = private_workspace()
    try:
        plaintext = workspace / "secrets.env"
        run_creds([f"--name={CREDENTIAL_NAME}", "decrypt", str(path), str(plaintext)])
        os.chmod(plaintext, 0o600)
        os.chown(plaintext, 0, 0)
        return parse_kv(plaintext, secrets=True)
    finally:
        cleanup_workspace(workspace)

def encrypt_secret_content(content, destination):
    workspace = private_workspace()
    try:
        plaintext = workspace / "secrets.env"
        plaintext.write_text(content, encoding="utf-8")
        os.chmod(plaintext, 0o600)
        os.chown(plaintext, 0, 0)
        encrypted = workspace / "secrets.env.cred"
        run_creds(["--with-key=host", f"--name={CREDENTIAL_NAME}", "encrypt", str(plaintext), str(encrypted)])
        restored = workspace / "roundtrip"
        run_creds([f"--name={CREDENTIAL_NAME}", "decrypt", str(encrypted), str(restored)])
        if restored.read_bytes() != plaintext.read_bytes() or encrypted.read_bytes() == plaintext.read_bytes():
            fail("encrypted credential round-trip verification failed")
        atomic_write(destination, encrypted.read_bytes())
    finally:
        cleanup_workspace(workspace)

def parse_encrypted_secrets(path):
    return decrypt_secret_file(path)

def validate_existing_nonsecret_metadata(strict=True):
    if config_path.exists() or config_path.is_symlink():
        if config_path.is_symlink() or not config_path.is_file():
            fail("installer.conf is not a regular file; refusing secret migration")
        try:
            existing_config, _ = parse_kv(config_path)
            validate_config(dict(existing_config))
        except SystemExit as exc:
            if "unsupported" in str(exc) or strict:
                raise
        except Exception:
            if strict:
                fail("installer.conf is invalid; refusing secret migration")
    if state_path.exists() or state_path.is_symlink():
        if state_path.is_symlink() or not state_path.is_file():
            if strict:
                fail("state.json is not a valid regular metadata file; refusing secret migration")
        elif state_path.stat().st_size > 4 * 1024 * 1024:
            if strict:
                fail("state.json is oversized; refusing secret migration")
        else:
            try:
                existing_state = json.loads(
                    state_path.read_text(encoding="utf-8"),
                    object_pairs_hook=reject_duplicate_json_keys,
                )
                validate_state(existing_state)
            except SystemExit as exc:
                if "unsupported" in str(exc) or strict:
                    raise
            except Exception:
                if strict:
                    fail("state.json is invalid; refusing secret migration")

def migrate_legacy_snapshots():
    if config_root.is_symlink():
        fail("installer configuration directory is a symlink; refusing legacy snapshot migration")
    if not config_root.exists():
        return
    if not config_root.is_dir() or config_root.stat().st_uid != 0 or stat.S_IMODE(config_root.stat().st_mode) & 0o022:
        fail("installer configuration directory is not a trusted root-owned directory")
    validate_existing_nonsecret_metadata(strict=False)
    prefix = "secrets.env.pre-schema-migration-"
    for old_backup in sorted(config_root.glob(prefix + "*")):
        if old_backup.is_symlink() or not old_backup.is_file():
            fail("legacy plaintext secrets snapshot is not a regular file")
        info = old_backup.stat()
        if info.st_uid != 0 or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o077:
            fail("legacy plaintext secrets snapshot has unsafe ownership, links, or permissions")
        suffix = old_backup.name[len(prefix):]
        encrypted_backup = config_root / f"secrets.env.cred.pre-schema-migration-{suffix}"
        if encrypted_backup.exists() or encrypted_backup.is_symlink():
            fail("both plaintext and encrypted copies of a legacy secrets snapshot exist")
        values, schema = parse_kv(old_backup, secrets=True)
        validate_secrets(values, schema)
        encrypt_secret_content(kv_text(values, f"# SANA_SECRETS_SCHEMA_VERSION={SECRETS_SCHEMA}"), encrypted_backup)
        recovered, recovered_schema = parse_encrypted_secrets(encrypted_backup)
        if recovered != values or recovered_schema != SECRETS_SCHEMA:
            fail("legacy encrypted snapshot verification failed; plaintext snapshot was preserved")
        old_backup.unlink()

def migrate_legacy_secrets():
    if not legacy_secrets_path.exists() and not legacy_secrets_path.is_symlink():
        migrate_legacy_snapshots()
        return
    if secrets_path.exists() or secrets_path.is_symlink():
        fail("both legacy plaintext and encrypted secrets exist; refusing ambiguous migration")
    if config_root.is_symlink() or not config_root.is_dir():
        fail("legacy secrets directory is not a real directory")
    root_info = config_root.stat()
    if root_info.st_uid != 0 or stat.S_IMODE(root_info.st_mode) & 0o022:
        fail("legacy secrets directory has unsafe ownership or permissions")
    validate_existing_nonsecret_metadata(strict=True)
    for metadata_path in (config_path, state_path):
        if metadata_path.is_symlink() or not metadata_path.is_file():
            fail("legacy plaintext secrets were found without a complete regular metadata set; refusing automatic migration")
        metadata_info = metadata_path.stat()
        if metadata_info.st_uid != 0 or metadata_info.st_nlink != 1 or stat.S_IMODE(metadata_info.st_mode) & 0o077:
            fail("legacy metadata has unsafe ownership, links, or permissions; refusing automatic migration")
    if legacy_secrets_path.is_symlink() or not legacy_secrets_path.is_file():
        fail("legacy secrets path is not a regular file")
    for unit_root in (Path("/etc/systemd/system"), Path("/run/systemd/system"), Path("/usr/lib/systemd/system"), Path("/lib/systemd/system")):
        if unit_root.is_dir() and not unit_root.is_symlink():
            for unit_file in unit_root.glob("*.service"):
                if unit_file.is_symlink() or not unit_file.is_file():
                    continue
                try:
                    unit_text = unit_file.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                if "/etc/sana/secrets.env" in unit_text:
                    fail(f"{unit_file} references the legacy plaintext secrets path; service migration is required before converting it")
    info = legacy_secrets_path.stat()
    if info.st_uid != 0 or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o077:
        fail("legacy secrets file has unsafe ownership, links, or permissions")
    values, schema = parse_kv(legacy_secrets_path, secrets=True)
    validate_secrets(values, schema)
    migrate_legacy_snapshots()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    recovery = config_root / f"secrets.env.legacy-{stamp}.cred"
    encrypt_secret_content(kv_text(values, f"# SANA_SECRETS_SCHEMA_VERSION={SECRETS_SCHEMA}"), recovery)
    recovered, recovered_schema = parse_encrypted_secrets(recovery)
    if recovered != values or recovered_schema != SECRETS_SCHEMA:
        fail("encrypted legacy recovery copy failed validation; original plaintext was preserved")
    encrypt_secret_content(kv_text(values, f"# SANA_SECRETS_SCHEMA_VERSION={SECRETS_SCHEMA}"), secrets_path)
    final_values, final_schema = parse_encrypted_secrets(secrets_path)
    if final_values != values or final_schema != SECRETS_SCHEMA:
        try:
            secrets_path.unlink()
        except FileNotFoundError:
            pass
        fail("new encrypted secrets failed validation; original plaintext was preserved")
    legacy_secrets_path.unlink()
    dir_fd = os.open(config_root, os.O_DIRECTORY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)
    print("Migrated legacy secrets to encrypted storage; verified encrypted recovery copy retained.")

def backup_files(paths):
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    suffix = 0
    while any(
        path.with_name(path.name + ".pre-schema-migration-" + (stamp if suffix == 0 else f"{stamp}-{suffix}")).exists()
        for path in paths
    ):
        suffix += 1
    if suffix:
        stamp = f"{stamp}-{suffix}"
    backups = {}
    try:
        for path in paths:
            backup = path.with_name(path.name + ".pre-schema-migration-" + stamp)
            shutil.copy2(path, backup)
            os.chmod(backup, 0o600)
            os.chown(backup, 0, 0)
            backups[path] = backup
        # A snapshot is not considered complete until every member decrypts/parses
        # and the full config/secrets/state set passes validation.
        validate_backup_snapshot([backups[path] for path in paths])
    except Exception:
        for backup in backups.values():
            try:
                backup.unlink()
            except FileNotFoundError:
                pass
        raise
    return backups

def backup_suffixes(path):
    prefix = path.name + ".pre-schema-migration-"
    if not path.parent.is_dir():
        return set()
    return {
        item.name[len(prefix):]
        for item in path.parent.glob(prefix + "*")
        if item.name.startswith(prefix)
    }

def validate_backup_snapshot(snapshot_paths):
    for path in snapshot_paths:
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"backup {path} is not a regular file")
        info = path.stat()
        if info.st_uid != 0 or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError(f"backup {path} has unsafe ownership, links, or permissions")
    backup_config, _ = parse_kv(snapshot_paths[0])
    validate_config(dict(backup_config))
    backup_secrets, backup_secrets_schema = parse_encrypted_secrets(snapshot_paths[1])
    validate_secrets(backup_secrets, backup_secrets_schema)
    try:
        backup_state = json.loads(
            snapshot_paths[2].read_text(encoding="utf-8"),
            object_pairs_hook=reject_duplicate_json_keys,
        )
    except Exception as exc:
        raise ValueError(f"backup state is invalid JSON ({exc})") from exc
    validate_state(backup_state)

def backup_suffix_sort_key(suffix):
    match = re.fullmatch(r"(\d{8}T\d{6})(\d{0,6})Z(?:-(\d+))?", suffix)
    if not match:
        return (datetime.datetime.min.replace(tzinfo=datetime.timezone.utc), 0, 0)
    moment = datetime.datetime.strptime(match.group(1), "%Y%m%dT%H%M%S").replace(tzinfo=datetime.timezone.utc)
    micros = int((match.group(2) or "0").ljust(6, "0"))
    ordinal = int(match.group(3) or "0")
    return (moment, micros, ordinal)

def latest_valid_snapshot_matches_current():
    suffix_sets = [backup_suffixes(path) for path in FILES]
    common = set.intersection(*suffix_sets) if suffix_sets else set()
    for suffix in sorted(common, key=backup_suffix_sort_key, reverse=True):
        snapshot_paths = [
            path.with_name(path.name + ".pre-schema-migration-" + suffix)
            for path in FILES
        ]
        try:
            validate_backup_snapshot(snapshot_paths)
        except (Exception, SystemExit):
            continue
        return all(
            path.read_bytes() == backup.read_bytes()
            for path, backup in zip(FILES, snapshot_paths)
        )
    return False

def ensure_current_metadata_snapshot():
    if not latest_valid_snapshot_matches_current():
        backup_files(FILES)
        print("Created a protected recovery snapshot of the validated metadata set.")

def restore_metadata_snapshot():
    suffix_sets = [backup_suffixes(path) for path in FILES]
    common = set.intersection(*suffix_sets) if suffix_sets else set()
    for suffix in sorted(common, key=backup_suffix_sort_key, reverse=True):
        snapshot_paths = [
            path.with_name(path.name + ".pre-schema-migration-" + suffix)
            for path in FILES
        ]
        try:
            validate_backup_snapshot(snapshot_paths)
            snapshot_contents = [backup.read_bytes() if backup == snapshot_paths[1] else backup.read_text(encoding="utf-8") for backup in snapshot_paths]
        except (Exception, SystemExit):
            continue
        # Validate the complete three-file snapshot before replacing any live file.
        for path, content in zip(FILES, snapshot_contents):
            atomic_write(path, content)
        print("Recovered installer metadata from a validated protected backup snapshot.")
        print("Configuration values and secret values were not displayed.")
        return True
    fail("metadata is missing or corrupt and no complete, valid protected backup snapshot is available; no files were recreated")

def reject_duplicate_json_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result

def current_metadata_needs_recovery(present):
    # Never replace symlinks, non-regular files, foreign-owned files, or
    # hard-linked files as an automatic recovery shortcut.
    for path, exists in zip(FILES, present):
        if exists:
            if path.is_symlink() or not path.is_file():
                fail(f"{path} is not a regular non-symlink file; refusing automatic recovery")
            info = path.stat()
            if info.st_uid != 0 or info.st_nlink != 1:
                fail(f"{path} has unsafe ownership or hard links; refusing automatic recovery")
    # A future schema is never rolled back automatically, even if another
    # member of the metadata set is missing.
    if present[0]:
        try:
            current_config, _ = parse_kv(config_path)
            if int(current_config.get("CONFIG_SCHEMA_VERSION", "0")) > CONFIG_SCHEMA:
                fail(f"unsupported installer.conf schema {current_config['CONFIG_SCHEMA_VERSION']}")
            if int(current_config.get("MANIFEST_SCHEMA_VERSION", str(MANIFEST_SCHEMA))) > MANIFEST_SCHEMA:
                fail("installer.conf requires unsupported Manifest schema")
            if int(current_config.get("MANIFEST_METADATA_REVISION", str(MANIFEST_REVISION))) > MANIFEST_REVISION:
                fail("installer.conf requires unsupported Manifest metadata revision")
        except SystemExit as exc:
            if "unsupported" in str(exc) or "requires unsupported" in str(exc):
                raise
        except Exception:
            pass
    if present[1]:
        try:
            _, current_secrets_schema = parse_encrypted_secrets(secrets_path)
            if current_secrets_schema is not None and current_secrets_schema > SECRETS_SCHEMA:
                fail(f"unsupported secrets.env schema {current_secrets_schema}")
        except SystemExit as exc:
            if "unsupported" in str(exc) or "requires unsupported" in str(exc):
                raise
        except Exception:
            pass
    if present[2]:
        try:
            current_state = json.loads(state_path.read_text(encoding="utf-8"))
            current_state_schema = current_state.get("schema_version")
            if isinstance(current_state_schema, int) and current_state_schema > STATE_SCHEMA:
                fail(f"unsupported state.json schema {current_state_schema}")
        except SystemExit:
            raise
        except Exception:
            pass
    if not all(present):
        return True
    for path in FILES:
        if path.is_symlink() or not path.is_file():
            fail(f"{path} is not a regular non-symlink file; refusing automatic recovery")
        info = path.stat()
        if info.st_uid != 0 or info.st_nlink != 1:
            fail(f"{path} has unsafe ownership or hard links; refusing automatic recovery")
    try:
        candidate_config, _ = parse_kv(config_path)
        validate_config(dict(candidate_config))
        candidate_secrets, candidate_secrets_schema = parse_encrypted_secrets(secrets_path)
        validate_secrets(candidate_secrets, candidate_secrets_schema)
        candidate_state = json.loads(
            state_path.read_text(encoding="utf-8"),
            object_pairs_hook=reject_duplicate_json_keys,
        )
        validate_state(candidate_state)
    except SystemExit as exc:
        message = str(exc)
        if "unsupported" in message or "requires unsupported" in message:
            raise
        return True
    except Exception:
        return True
    return False

def main():
    if action not in {"initialize", "reconcile", "status", "load", "stage-start", "stage-complete", "stage-fail", "store-db-password", "store-traccar-credentials"}:
        fail("unknown metadata operation")
    if init_mode not in {"install", "adopt"}:
        fail("unknown metadata initialization mode")
    if action == "status" and (legacy_secrets_path.exists() or legacy_secrets_path.is_symlink()):
        print("Legacy plaintext secrets detected; status is read-only and no migration was attempted.")
        return
    if action in {"reconcile", "initialize"}:
        # Validate existing metadata-directory ownership and mode before any
        # legacy secret conversion or snapshot migration can mutate files.
        for metadata_dir in (config_root, state_root):
            if metadata_dir.exists() or metadata_dir.is_symlink() or action == "initialize":
                ensure_directory(metadata_dir)
        migrate_legacy_secrets()
    present = [path.exists() or path.is_symlink() for path in FILES]
    if action == "reconcile" and any(present):
        if current_metadata_needs_recovery(present):
            restore_metadata_snapshot()
            present = [path.exists() or path.is_symlink() for path in FILES]
    if not any(present) and action != "initialize":
        if config_root.is_symlink() or state_root.is_symlink():
            fail("installer metadata directory is a symlink; refusing to follow it")
        if action != "load":
            print("Installer metadata is not initialized; no files were created.")
        return

    ensure_directory(config_root)
    ensure_directory(state_root)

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
        try:
            supplied_config = json.loads(init_config_json)
        except Exception as exc:
            fail(f"initialization settings are invalid JSON ({exc})")
        if not isinstance(supplied_config, dict) or any(
            not isinstance(key, str) or not isinstance(value, str)
            for key, value in supplied_config.items()
        ):
            fail("initialization settings must be a JSON object of string values")
        allowed_init_keys = {
            "SANA_DOMAIN", "SANA_INSTALL_ROOT", "SANA_DB_NAME", "SANA_DB_USER",
            "POSTGRES_PORT", "BACKEND_PORT", "TRACCAR_PORT", "SSH_PORT",
            "NGINX_HTTP_PORT", "NGINX_HTTPS_PORT",
        }
        unknown_keys = set(supplied_config) - allowed_init_keys
        if unknown_keys:
            fail("unsupported initialization setting(s): " + ", ".join(sorted(unknown_keys)))
        config.update(supplied_config)
        config = validate_config(config)
        if init_mode == "adopt":
            required_adoption_keys = {
                "SANA_DB_NAME", "SANA_DB_USER", "POSTGRES_PORT", "BACKEND_PORT",
                "TRACCAR_PORT", "SSH_PORT", "NGINX_HTTP_PORT", "NGINX_HTTPS_PORT",
            }
            missing_adoption_keys = sorted(required_adoption_keys - set(supplied_config))
            if missing_adoption_keys:
                fail("adoption requires explicitly verified settings: " + ", ".join(missing_adoption_keys))
        state = {
            "schema_version": STATE_SCHEMA,
            "manifest_schema_version": MANIFEST_SCHEMA,
            "manifest_metadata_revision": MANIFEST_REVISION,
            "installer_version": installer_version,
            "installation_status": "in_progress",
            "operation": init_mode,
            "sana_version": None,
            "components": {},
            "completed_stages": [],
            "completed_stage_numbers": [],
            "current_stage": "accepted",
            "current_stage_number": 0,
            "last_successful_operation": None,
        }
        try:
            atomic_write(config_path, kv_text(config, "# SANA installer configuration; do not source this file as shell."))
            encrypt_secret_content(kv_text({}, f"# SANA_SECRETS_SCHEMA_VERSION={SECRETS_SCHEMA}"), secrets_path)
            atomic_write(state_path, json.dumps(state, indent=2) + "\n")
        except Exception:
            for path in FILES:
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
            raise
        print(f"Created versioned installer metadata for {init_mode}.")
        print("Configuration values and secret values were not displayed.")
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

    secrets, secrets_version = parse_encrypted_secrets(secrets_path)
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
        for key in (
            "SANA_INSTALL_ROOT", "SANA_DB_NAME", "SANA_DB_USER",
            "POSTGRES_PORT", "BACKEND_PORT", "TRACCAR_PORT",
            "SSH_PORT", "NGINX_HTTP_PORT", "NGINX_HTTPS_PORT",
        ):
            if key in config:
                print(f"{key}\t{config[key]}")
        return
    if action == "store-db-password":
        password_path = Path(extra_arg)
        workspace = password_path.parent
        if (
            workspace.parent != Path("/run")
            or not workspace.name.startswith("sana-db-provision-")
            or workspace.is_symlink()
            or not workspace.is_dir()
            or workspace.stat().st_uid != 0
            or stat.S_IMODE(workspace.stat().st_mode) != 0o700
            or password_path.is_symlink()
            or not password_path.is_file()
        ):
            fail("temporary database credential workspace is not trusted")
        info = password_path.stat()
        if info.st_uid != 0 or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
            fail("temporary database password file has unsafe ownership or permissions")
        password = password_path.read_text(encoding="utf-8")
        if not password or len(password) > 1024 or any(ch in password for ch in ("\\x00", "\\n", "\\r")):
            fail("temporary database password is invalid")
        backup_files(FILES)
        secrets["SANA_DB_PASSWORD"] = password
        encrypt_secret_content(kv_text(secrets, f"# SANA_SECRETS_SCHEMA_VERSION={SECRETS_SCHEMA}"), secrets_path)
        print("Stored the SANA PostgreSQL credential in encrypted metadata.")
        return
    if action == "store-traccar-credentials":
        credential_path = Path(extra_arg)
        workspace = credential_path.parent
        if (workspace.parent != Path("/run") or not workspace.name.startswith("sana-traccar-credentials-")
                or workspace.is_symlink() or not workspace.is_dir() or workspace.stat().st_uid != 0
                or stat.S_IMODE(workspace.stat().st_mode) != 0o700
                or credential_path.is_symlink() or not credential_path.is_file()):
            fail("temporary Traccar credential workspace is not trusted")
        info = credential_path.stat()
        if info.st_uid != 0 or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
            fail("temporary Traccar credential file has unsafe ownership or permissions")
        try:
            payload = json.loads(credential_path.read_text(encoding="utf-8"))
        except Exception:
            fail("temporary Traccar credential file is invalid")
        email, password = payload.get("email"), payload.get("password")
        if (not isinstance(email, str) or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email)
                or len(email) > 254 or not isinstance(password, str) or not password
                or len(password) > 1024 or any(ch in password for ch in ("\x00", "\n", "\r"))):
            fail("Traccar credentials are invalid")
        backup_files(FILES)
        secrets["TRACCAR_API_USERNAME"] = email.strip().lower()
        secrets["TRACCAR_API_PASSWORD"] = password
        secrets["SANA_GPS_TRACCAR_API_USERNAME"] = email.strip().lower()
        secrets["SANA_GPS_TRACCAR_API_PASSWORD"] = password
        encrypt_secret_content(kv_text(secrets, f"# SANA_SECRETS_SCHEMA_VERSION={SECRETS_SCHEMA}"), secrets_path)
        print("Stored Traccar API credentials in encrypted metadata.")
        return
    if action in {"stage-start", "stage-complete", "stage-fail"}:
        if not all(present):
            fail("stage journaling requires a complete initialized metadata set")
        stage_name = os.environ.get("SANA_INSTALLER_STAGE_NAME", "")
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", stage_name):
            fail("stage journal name is invalid")
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        # Current-stage attribution includes partial contributions. Completion
        # numbers are derived separately so a bootstrap subphase cannot mark an
        # entire official stage complete prematurely.
        official_stage_numbers = {
            "host-diagnostics": 1,
            "system-prerequisites": 2,
            "service-filesystem": 3,
            "python-runtime": 4,
            "application-runtime": 4,
            "database-engine": 5,
            "database-provision": 5,
            "traccar": 6,
        }
        official_stage_number = official_stage_numbers.get(stage_name)
        official_stage_completion_numbers = {
            "host-diagnostics": 1,
            "system-prerequisites": 2,
            "service-filesystem": 3,
            "application-runtime": 4,
            "database-provision": 5,
            "traccar": 6,
        }
        state["current_stage"] = stage_name
        state["current_stage_number"] = official_stage_number
        if action == "stage-start":
            state["installation_status"] = "in_progress"
            state["stage_status"] = "running"
            state["stage_started_at"] = now
            state["stage_finished_at"] = None
            state["last_error_code"] = None
        elif action == "stage-complete":
            state["installation_status"] = "in_progress"
            state["stage_status"] = "completed"
            state["stage_finished_at"] = now
            state["last_successful_operation"] = stage_name
            if stage_name not in state["completed_stages"]:
                state["completed_stages"].append(stage_name)
            state["last_error_code"] = None
        else:
            state["installation_status"] = "failed"
            state["stage_status"] = "failed"
            state["stage_finished_at"] = now
            state["last_error_code"] = "stage_failed"
        if action in {"stage-start", "stage-complete"}:
            completed_names = set(state.get("completed_stages", []))
            state["completed_stage_numbers"] = sorted({
                number
                for completed_name, number in official_stage_completion_numbers.items()
                if completed_name in completed_names
            })
        backup_files(FILES)
        atomic_write(state_path, json.dumps(state, indent=2) + "\n")
        print(f"Recorded stage status: {stage_name} ({action[6:]}).")
        return
    if action == "status":
        migration_needed = config_changed or secrets_changed or state_changed
        print("Metadata            valid")
        print(f"Config schema       {config_schema_report}")
        print(f"Secrets schema      {secrets_version or 'legacy'}")
        print(f"State schema        {state_schema_report}")
        print(f"Manifest schema     {config.get('MANIFEST_SCHEMA_VERSION')}")
        print(f"State status        {state.get('installation_status')}")
        current_stage = state.get("current_stage")
        current_stage_number = state.get("current_stage_number")
        current_stage_is_partial = (
            current_stage_number is not None
            and current_stage not in {
                "host-diagnostics", "system-prerequisites",
                "service-filesystem", "application-runtime", "database-provision",
            }
        )
        official_stage_label = (
            f"{current_stage_number} (partial contribution)"
            if current_stage_is_partial
            else str(current_stage_number) if current_stage_number is not None
            else "not mapped"
        )
        completed_official_numbers = sorted({
            number
            for completed_name, number in {
                "host-diagnostics": 1,
                "system-prerequisites": 2,
                "service-filesystem": 3,
                "application-runtime": 4,
                "database-provision": 5,
            "traccar": 6,
            }.items()
            if completed_name in state.get("completed_stages", [])
        })
        print(f"Current stage       {current_stage}")
        print(f"Official stage      {official_stage_label}")
        print(f"Stage status        {state.get('stage_status', 'not recorded')}")
        print(f"Completed official  {', '.join(map(str, completed_official_numbers)) or 'none'}")
        print(f"Last successful     {state.get('last_successful_operation') or 'none'}")
        print(f"Completed stages    {', '.join(state.get('completed_stages', [])) or 'none'}")
        print(f"Last error code     {state.get('last_error_code') or 'none'}")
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
                if path == secrets_path:
                    encrypt_secret_content(content, path)
                else:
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
    if action == "reconcile":
        ensure_current_metadata_snapshot()
    print("Configuration values and secret values were not displayed.")

try:
    main()
except SystemExit:
    raise
except Exception as exc:
    fail(str(exc))
PY
}

record_stage_state() {
    local action="$1" stage="$2"
    [[ "$EUID" -eq 0 ]] || die "Stage journaling requires root."
    [[ -f "$CONFIG_FILE" && -f "$SECRETS_FILE" && -f "$STATE_FILE" ]] ||
        die "Installer metadata must be initialized before mutating installation stages."
    SANA_INSTALLER_STAGE_NAME="$stage" run_metadata_manager "$action"
}

official_stage_progress_label() {
    case "$1" in
        host-diagnostics) printf 'Stage 1/12 — Initial server inspection' ;;
        system-prerequisites) printf 'Stage 2/12 — System preparation' ;;
        service-filesystem) printf 'Stage 3/12 — Service account and filesystem' ;;
        python-runtime|application-runtime) printf 'Stage 4/12 — Application runtimes' ;;
        database-engine|database-provision) printf 'Stage 5/12 — PostgreSQL/PostGIS database' ;;
        traccar) printf 'Stage 6/12 — Traccar' ;;
        *) printf 'Installer operation — %s' "$1" ;;
    esac
}

begin_stage() {
    local stage="$1"
    CURRENT_STAGE_PROGRESS_LABEL="$(official_stage_progress_label "$stage")"
    if [[ -f "$CONFIG_FILE" && -f "$SECRETS_FILE" && -f "$STATE_FILE" ]]; then
        # Arm the interruption handler before persisting stage-start so a signal
        # cannot land in the gap and leave an unjournaled active stage.
        JOURNAL_STAGE="$stage"
        log "Starting $CURRENT_STAGE_PROGRESS_LABEL ($stage)."
        if ! record_stage_state stage-start "$stage"; then
            JOURNAL_STAGE=""
            return 1
        fi
    elif has_installer_metadata; then
        die "Installer metadata is incomplete; refusing to run an unjournaled installation stage."
    else
        warn "No accepted installer metadata exists; this explicitly invoked bootstrap stage will run without persistent stage journaling."
        JOURNAL_STAGE=""
    fi
}

complete_stage() {
    local stage="$1"
    if [[ "$JOURNAL_STAGE" == "$stage" ]]; then
        record_stage_state stage-complete "$stage"
        log "Completed $CURRENT_STAGE_PROGRESS_LABEL ($stage)."
        JOURNAL_STAGE=""
    fi
}

record_stage_failure() {
    local stage="$1"
    record_stage_state stage-fail "$stage"
}

installer_stage_completed() {
    local stage="$1"
    [[ -f "$STATE_FILE" ]] || return 1
    python3 - "$STATE_FILE" "$stage" <<'PY'
import json
import sys
from pathlib import Path
state = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
raise SystemExit(0 if sys.argv[2] in state.get("completed_stages", []) else 1)
PY
}

database_provisioning_state_matches() {
    local db_port="${POSTGRES_PORT:-5432}" verification
    verification="$(runuser -u postgres -- psql --no-psqlrc --no-password --host=/var/run/postgresql --username=postgres --quiet --tuples-only --no-align --port="$db_port" --dbname=postgres --command="SELECT (r.rolcanlogin AND r.rolsuper AND d.datdba = r.oid)::text FROM pg_roles r CROSS JOIN pg_database d WHERE r.rolname = '$SANA_DB_USER' AND d.datname = '$SANA_DB_NAME';")" ||
        die "Could not inspect the SANA database provisioning state."
    [[ "$verification" == "true" ]]
}

verify_database_provisioning_state() {
    database_provisioning_state_matches ||
        die "Database provisioning was previously journaled as complete, but the SANA role/database no longer match the accepted configuration. Automatic provisioning is blocked; inspect the database before continuing."
}

initialize_installation_metadata() {
    # This is called only after an administrator accepts installation/adoption.
    local mode="${1:-install}" config_json="${2-}"
    run_metadata_manager initialize "$mode" "$config_json"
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
            POSTGRES_PORT|BACKEND_PORT|TRACCAR_PORT|SSH_PORT|NGINX_HTTP_PORT|NGINX_HTTPS_PORT)
                printf -v "$key" '%s' "$value"
                ;;
        esac
    done <<< "$output"
}

has_installer_metadata() {
    [[ -e "$CONFIG_FILE" || -L "$CONFIG_FILE" || -e "$SECRETS_FILE" || -L "$SECRETS_FILE" || -e "$LEGACY_SECRETS_FILE" || -L "$LEGACY_SECRETS_FILE" || -e "$STATE_FILE" || -L "$STATE_FILE" ]]
}

detect_sana_installation_footprint() {
    [[ -e "$APP_ROOT/current" || -L "$APP_ROOT/current" ]] && return 0
    if [[ -d "$APP_ROOT/releases" ]] && find "$APP_ROOT/releases" -mindepth 3 -maxdepth 3 -type f -path '*/backend/manage.py' -print -quit | grep -q .; then
        return 0
    fi
    if [[ -f "$TRACCAR_ROOT/tracker-server.jar" || -f "$TRACCAR_ROOT/conf/traccar.xml" ]]; then
        return 0
    fi
    if command_exists systemctl; then
        if systemctl list-unit-files --no-legend 'sana-*.service' 2>/dev/null | grep -q .; then
            return 0
        fi
        if systemctl list-unit-files --no-legend 'traccar.service' 2>/dev/null | grep -q .; then
            return 0
        fi
    fi
    return 1
}

require_interactive_terminal() {
    local tty_fd
    { exec {tty_fd}<>/dev/tty; } 2>/dev/null || die "This operation requires an interactive terminal; no metadata was changed."
    exec {tty_fd}>&-
}

require_typed_confirmation() {
    local expected="$1"
    local response
    local tty_fd

    # Keep one controlling-terminal descriptor for both prompt and input.
    # Print the prompt to stderr so it remains in the same captured/visible
    # output stream as the preceding audit instead of appearing out of order.
    { exec {tty_fd}<>/dev/tty; } 2>/dev/null ||
        die "This operation requires an interactive terminal; no metadata was changed."

    printf '\nConfirmation required.\nType exactly "%s" to continue: ' "$expected" >&2
    if ! IFS= read -r -u "$tty_fd" response; then
        exec {tty_fd}>&-
        die "Could not read confirmation from the terminal; no metadata was changed."
    fi
    exec {tty_fd}>&-

    [[ "$response" == "$expected" ]] ||
        die "Confirmation did not match; no metadata was changed."
}

prompt_installation_settings() {
    local domain
    printf '\nSANA public domain (leave empty to use the server IP address): ' > /dev/tty
    IFS= read -r domain < /dev/tty || die "Could not read installation settings."
    SANA_INIT_CONFIG_JSON="$(python3 - "$domain" <<'PY'
import json
import sys
print(json.dumps({"SANA_DOMAIN": sys.argv[1]}, ensure_ascii=False))
PY
)"
}

prompt_adoption_settings() {
    local domain db_name db_user postgres_port backend_port traccar_port ssh_port nginx_http_port nginx_https_port
    printf '\nExisting SANA-related files or services were detected. Verify these values from the current host configuration.\n' > /dev/tty
    printf 'SANA domain (leave empty if not configured): ' > /dev/tty
    IFS= read -r domain < /dev/tty || die "Could not read adoption settings."
    printf 'PostgreSQL database name: ' > /dev/tty
    IFS= read -r db_name < /dev/tty || die "Could not read adoption settings."
    SANA_DB_NAME="$db_name"
    printf 'PostgreSQL role/user: ' > /dev/tty
    IFS= read -r db_user < /dev/tty || die "Could not read adoption settings."
    SANA_DB_USER="$db_user"
    printf 'PostgreSQL port: ' > /dev/tty
    IFS= read -r postgres_port < /dev/tty || die "Could not read adoption settings."
    POSTGRES_PORT="$postgres_port"
    printf 'SANA backend port: ' > /dev/tty
    IFS= read -r backend_port < /dev/tty || die "Could not read adoption settings."
    printf 'Traccar API/web port: ' > /dev/tty
    IFS= read -r traccar_port < /dev/tty || die "Could not read adoption settings."
    printf 'Active SSH port: ' > /dev/tty
    IFS= read -r ssh_port < /dev/tty || die "Could not read adoption settings."
    printf 'Nginx HTTP port: ' > /dev/tty
    IFS= read -r nginx_http_port < /dev/tty || die "Could not read adoption settings."
    printf 'Nginx HTTPS port: ' > /dev/tty
    IFS= read -r nginx_https_port < /dev/tty || die "Could not read adoption settings."

    SANA_INIT_CONFIG_JSON="$(python3 - "$domain" "$db_name" "$db_user" "$postgres_port" "$backend_port" "$traccar_port" "$ssh_port" "$nginx_http_port" "$nginx_https_port" <<'PY'
import json
import sys
keys = (
    "SANA_DOMAIN", "SANA_DB_NAME", "SANA_DB_USER", "POSTGRES_PORT",
    "BACKEND_PORT", "TRACCAR_PORT", "SSH_PORT", "NGINX_HTTP_PORT", "NGINX_HTTPS_PORT",
)
print(json.dumps(dict(zip(keys, sys.argv[1:])), ensure_ascii=False))
PY
)"
}

initialize_installation() {
    local mode="$1"
    local context_ready="${2:-false}"
    [[ "$EUID" -eq 0 ]] || die "This operation requires root. Run with sudo."
    if [[ "$context_ready" != "true" ]]; then
        initialize_run_context
    fi

    if has_installer_metadata; then
        log "Installer metadata already exists; validating it without reinitializing."
        run_metadata_manager reconcile
        log "No metadata initialization or overwrite was performed."
        return 0
    fi

    require_interactive_terminal

    section "READ-ONLY PRE-INITIALIZATION AUDIT"
    check_dependencies
    check_encryption_support

    if [[ "$mode" == "install" ]]; then
        if detect_sana_installation_footprint; then
            die "An existing SANA/Traccar footprint was detected. Use --adopt-installation after verifying its settings."
        fi
        prompt_installation_settings
        run_read_only_check
        section "ACCEPT NEW SANA INSTALLATION"
        log "The SANA domain was collected; leaving it empty selects the server IP fallback for the later web/network stage."
        require_typed_confirmation "INITIALIZE SANA"
        initialize_installation_metadata install "$SANA_INIT_CONFIG_JSON"
    else
        if ! detect_sana_installation_footprint; then
            die "No existing SANA/Traccar installation footprint was detected. Use --initialize-installation for a new installation."
        fi
        section "ADOPT EXISTING SANA INSTALLATION"
        log "An existing SANA/Traccar footprint was detected. No existing files or services will be changed."
        prompt_adoption_settings
        run_read_only_check
        require_typed_confirmation "ADOPT SANA"
        run_metadata_manager initialize adopt "$SANA_INIT_CONFIG_JSON"
    fi

    run_metadata_manager status
    log "Installer metadata initialization completed. No packages, services, firewall rules, application files, or databases were changed."
}

show_installer_status() {
    [[ "$EUID" -eq 0 ]] || die "Run --status with sudo to inspect protected installer metadata."
    printf 'Configuration      %s\n' "$([[ -f "$CONFIG_FILE" ]] && printf 'present' || printf 'not initialized')"
    printf 'Secrets             %s\n' "$([[ -f "$SECRETS_FILE" ]] && printf 'encrypted' || { [[ -f "$LEGACY_SECRETS_FILE" ]] && printf 'legacy plaintext pending migration' || printf 'not initialized'; })"
    printf 'State               %s\n' "$([[ -f "$STATE_FILE" ]] && printf 'present' || printf 'not initialized')"
    if [[ -e "$CONFIG_FILE" || -e "$SECRETS_FILE" || -e "$LEGACY_SECRETS_FILE" || -e "$STATE_FILE" ]]; then
        run_metadata_manager status
    else
        log "Installer metadata is not initialized."
    fi
}

check_encryption_support() {
    [[ "$EUID" -eq 0 ]] || die "Encryption capability check requires root. Run with sudo."
    command_exists systemd-creds || die "systemd-creds is required; no plaintext secrets fallback is permitted."

    local version_output major tmpdir
    version_output="$(systemd-creds --version 2>&1)" || die "Could not query systemd-creds version."
    major="$(sed -nE 's/.*systemd ([0-9]+).*/\1/p' <<< "$version_output")"
    [[ "$major" =~ ^[0-9]+$ ]] && (( major >= 250 )) ||
        die "systemd-creds version 250 or newer is required for encrypted credentials."

    tmpdir="$(mktemp -d /run/sana-installer-encryption.XXXXXXXX)" ||
        die "Could not create a private encryption self-test workspace under /run."
    chmod 0700 "$tmpdir"
    ACTIVE_WORK_DIR="$tmpdir"

    printf 'SANA installer encryption self-test sentinel\n' > "$tmpdir/plain"
    chmod 0600 "$tmpdir/plain"

    if ! run_tracked_command systemd-creds --with-key=host --name=sana-installer-selftest encrypt "$tmpdir/plain" "$tmpdir/encrypted"; then
        rm -rf --one-file-system -- "$tmpdir"
        ACTIVE_WORK_DIR=""
        die "systemd-creds could not encrypt a test credential with the host key."
    fi
    if ! run_tracked_command systemd-creds --name=sana-installer-selftest decrypt "$tmpdir/encrypted" "$tmpdir/decrypted"; then
        rm -rf --one-file-system -- "$tmpdir"
        ACTIVE_WORK_DIR=""
        die "systemd-creds could not decrypt its test credential with the host key."
    fi
    if ! cmp -s "$tmpdir/plain" "$tmpdir/decrypted"; then
        rm -rf --one-file-system -- "$tmpdir"
        ACTIVE_WORK_DIR=""
        die "systemd-creds encryption round-trip verification failed."
    fi
    if cmp -s "$tmpdir/plain" "$tmpdir/encrypted"; then
        rm -rf --one-file-system -- "$tmpdir"
        ACTIVE_WORK_DIR=""
        die "systemd-creds output did not differ from plaintext; refusing to accept encryption support."
    fi

    rm -rf --one-file-system -- "$tmpdir"
    ACTIVE_WORK_DIR=""
    log "Encryption capability verified: systemd-creds >= 250, host-key encryption, decryption, and round-trip integrity passed."
    log "Only a temporary non-secret self-test value was used; no SANA configuration, secrets, services, or databases were changed."
}

usage() {
    cat <<EOF
$SCRIPT_NAME v$SCRIPT_VERSION

Usage:
  $SCRIPT_NAME                 Run all completed installer phases automatically.
  $SCRIPT_NAME --check
  $SCRIPT_NAME --status
  $SCRIPT_NAME --check-encryption
  $SCRIPT_NAME --initialize-installation
  $SCRIPT_NAME --adopt-installation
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
  $SCRIPT_NAME --plan-service-filesystem
  $SCRIPT_NAME --prepare-service-filesystem
  $SCRIPT_NAME --plan-database
  $SCRIPT_NAME --prepare-database
  $SCRIPT_NAME --plan-database-provision
  $SCRIPT_NAME --prepare-database-provision
  $SCRIPT_NAME --plan-traccar
  $SCRIPT_NAME --prepare-traccar
  $SCRIPT_NAME --help
  $SCRIPT_NAME --version

Options:
  --check     Run read-only host, resources, network, package and SANA diagnostics.
  --status    Show installer configuration and saved installation state.
  --check-encryption  Verify encrypted-credential support without creating SANA metadata.
  --initialize-installation
              Explicitly accept a fresh installation and create protected metadata.
  --adopt-installation
              Explicitly adopt an existing SANA/Traccar installation after verifying its settings.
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
  --plan-service-filesystem
              Read-only plan for the dedicated SANA service account and filesystem layout.
  --prepare-service-filesystem
              Create and verify the SANA system account and managed directories safely.
  --plan-database
              Read-only PostgreSQL/PostGIS package and cluster preflight.
  --prepare-database
              Install missing manifest-pinned PostgreSQL/PostGIS packages only.
  --plan-database-provision
              Read-only check that the PostgreSQL cluster is ready and target role/database are absent.
  --prepare-database-provision
              Create a new SUPERUSER SANA role and database; refuses pre-existing targets.
  --plan-traccar
              Read-only plan for manifest-pinned Traccar and Java.
  --prepare-traccar
              Install/upgrade Traccar, register or verify its first administrator, and test the local API.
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
--plan-service-filesystem is read-only; --prepare-service-filesystem creates only missing managed paths and never recursively changes existing ownership or permissions.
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
    local db_port="${3:-}"
    local sql
    local psql_output
    local psql_port_args=()
    [[ -z "$db_port" ]] || psql_port_args=(-p "$db_port")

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
        if ! psql_output="$(runuser -u postgres -- psql "${psql_port_args[@]}" -X -A -t -v ON_ERROR_STOP=1 -d postgres -c "$sql" 2>&1)"; then
            warn "Could not query PostgreSQL database metadata: $psql_output"
            return 0
        fi
    elif command_exists sudo; then
        if ! psql_output="$(sudo -u postgres psql "${psql_port_args[@]}" -X -A -t -v ON_ERROR_STOP=1 -d postgres -c "$sql" 2>&1)"; then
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
            role_output="$(runuser -u postgres -- psql "${psql_port_args[@]}" -X -A -t -v ON_ERROR_STOP=1 -d postgres -c "$role_sql" 2>/dev/null || true)"
        else
            role_output="$(sudo -u postgres psql "${psql_port_args[@]}" -X -A -t -v ON_ERROR_STOP=1 -d postgres -c "$role_sql" 2>/dev/null || true)"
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
        run_tracked_command apt-get update
    else
        run_tracked_command sudo apt-get update
    fi

    log "APT package-index refresh command completed successfully."
    log "No package upgrades, installations, removals, service restarts, or database changes were requested."
}


require_package_index_fresh_readonly() {
    local lists_dir="$1"
    local newest_list=0 now age index_file file_timestamp

    command_exists apt-get || die "APT is required for the database package preflight."
    if [[ -d "$lists_dir" ]]; then
        while IFS= read -r -d '' index_file; do
            file_timestamp="$(stat -c '%Y' "$index_file" 2>/dev/null || true)"
            [[ "$file_timestamp" =~ ^[0-9]+$ ]] || continue
            if (( file_timestamp > newest_list )); then
                newest_list="$file_timestamp"
            fi
        done < <(find "$lists_dir" -maxdepth 1 -type f -print0 2>/dev/null)
    fi

    if (( newest_list == 0 )); then
        die "APT package indexes are missing. Run --refresh-package-index, then retry."
    fi

    now="$(date +%s)"
    age=$(( now - newest_list ))
    (( age >= 0 )) || age=0
    printf 'Newest index age  %s seconds\n' "$age"
    if (( age >= 86400 )); then
        die "APT package indexes are at least 24 hours old. Run --refresh-package-index, then retry."
    fi
    log "APT package indexes are fresh (less than 24 hours old); database planning will not refresh them."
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
        [[ "$manifest_url" =~ ^https://raw\.githubusercontent\.com/IrajAzarvand/SANA/[0-9a-f]{40}/release/manifest\.json$ ]] ||
            die "Test manifest override must point to a commit-pinned SANA release/manifest.json on raw.githubusercontent.com."
        unset SANA_INSTALLER_EXPECTED_RELEASE_TAG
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
    try:
        port = parsed.port
    except ValueError:
        port = -1
    if (parsed.scheme != "https" or parsed.hostname != "github.com"
            or parsed.username is not None or parsed.password is not None
            or port is not None or parsed.path != expected
            or parsed.params or parsed.query or parsed.fragment):
        raise ValueError("manifest URL is not the canonical official SANA Release asset")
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
        export SANA_INSTALLER_EXPECTED_RELEASE_TAG="${release_fields[0]}"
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

def reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result

def reject_nonstandard_constant(value):
    raise ValueError(f"non-standard JSON constant: {value}")

def valid_https_url(value, host, path=None):
    if type(value) is not str:
        return False
    parsed = urlparse(value)
    try:
        port = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and parsed.hostname == host
        and parsed.username is None
        and parsed.password is None
        and port is None
        and (path is None or parsed.path == path)
        and not parsed.params
        and not parsed.query
        and not parsed.fragment
    )

try:
    manifest_path = sys.argv[1]
    require(os.path.getsize(manifest_path) <= 256 * 1024, "manifest exceeds the 256 KiB safety limit")
    with open(manifest_path, encoding="utf-8") as stream:
        data = json.load(
            stream,
            object_pairs_hook=reject_duplicate_keys,
            parse_constant=reject_nonstandard_constant,
        )

    require(type(data) is dict, "manifest root must be a JSON object")
    require(type(data.get("schema_version")) is int and data["schema_version"] == 2,
            "unsupported schema_version; expected integer 2")
    require(type(data.get("metadata_revision")) is int and data["metadata_revision"] == 2,
            "unsupported metadata_revision; expected integer 2")
    product = data["product"]
    tag, version = product["release_tag"], product["version"]
    require(re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag) and tag == "v" + version,
            "product version and release tag do not match")
    require(product.get("name") == "SANA", "unexpected product name")
    require(product.get("release_channel") == "stable", "only stable product Releases are accepted")
    expected_release_tag = os.environ.get("SANA_INSTALLER_EXPECTED_RELEASE_TAG")
    if expected_release_tag:
        require(tag == expected_release_tag,
                "Manifest release tag does not match the selected GitHub Release")

    platform = data["platform"]
    require(platform["os"]["family"] == "ubuntu", "unsupported operating-system family")
    minimum_os_version = platform["os"]["minimum_version"]
    require(isinstance(minimum_os_version, str)
            and re.fullmatch(r"[0-9]+\.[0-9]+", minimum_os_version),
            "invalid minimum Ubuntu version format")
    require(tuple(map(int, minimum_os_version.split("."))) >= (24, 4),
            "manifest minimum Ubuntu version must be 24.04 or newer")
    require(type(platform["architecture"]) is list
            and all(type(item) is str for item in platform["architecture"])
            and "x86_64" in platform["architecture"],
            "x86_64 platform support is missing or architecture list is invalid")

    components = data["components"]
    for name in ("backend", "panel", "gps_worker", "map", "traccar",
                 "postgresql", "postgis", "nginx"):
        require(isinstance(components.get(name), dict), f"missing component: {name}")
    require(components["backend"]["framework"] == "Django"
            and components["backend"]["framework_version"], "invalid backend framework metadata")
    require(components["panel"]["framework"] == "React"
            and components["panel"]["build_tool"] == "Vite", "invalid panel metadata")
    require(type(components["panel"]["node_series"]) is str
            and re.fullmatch(r"[0-9]+", components["panel"]["node_series"]),
            "invalid Node.js series")
    require(components["gps_worker"]["python_series"] == data["runtime"]["python"]["series"],
            "GPS worker and shared Python series do not match")

    traccar = components["traccar"]
    traccar_asset = traccar["linux_x86_64"]
    require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", traccar["version"]),
            "invalid Traccar version")
    require(valid_https_url(traccar["source"], "github.com", "/traccar/traccar"),
            "invalid Traccar upstream source URL")
    expected_traccar_asset = f"traccar-linux-64-{traccar['version']}.zip"
    require(type(traccar_asset["asset"]) is str
            and traccar_asset["asset"] == expected_traccar_asset,
            "unexpected Traccar asset filename")
    require(valid_https_url(
                traccar_asset["url"],
                "github.com",
                f"/traccar/traccar/releases/download/v{traccar['version']}/{expected_traccar_asset}",
            ),
            "invalid or non-canonical Traccar release asset URL")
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
    require(source.get("archive") == "tar.xz", "unsupported Python source archive format")
    require(valid_https_url(
                source["checksum_source"],
                "www.python.org",
                f"/downloads/release/python-{series.replace('.', '')}{py_version.split('.')[-1]}/",
            ),
            "Python checksum source is not the expected official Python.org release page")
    require(python["install_prefix"] == "/opt/sana/runtimes/python-{series}",
            "Python install prefix must use the managed SANA runtime directory")
    require(re.fullmatch(r"[0-9a-f]{64}", digest), "invalid Python SHA-256")
    require(type(runtime["node"]["series"]) is str
            and runtime["node"]["series"] == components["panel"]["node_series"],
            "Node.js runtime and panel series do not match")
    require(type(runtime["java"]["major"]) is int and runtime["java"]["major"] >= 17,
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
        require(type(port) is int and 1 <= port <= 65535, f"invalid default port: {name}")
        require(service["protocol"] == "tcp" and service["public_exposure"] is False,
                f"internal service must not be public: {name}")
        require(service["preserve_existing_port"] is True,
                f"existing service port must be preserved: {name}")
    require(services["sana_backend"]["bind_address"] == "127.0.0.1",
            "backend must bind to loopback by default")
    require(services["traccar"]["bind_address"] == "127.0.0.1",
            "Traccar management endpoint must bind to loopback by default")
    require(type(services["nginx"]["public_ports"]) is list
            and services["nginx"]["public_ports"] == [80, 443]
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
    require(type(firewall["deny_public_access_to"]) is list
            and all(type(item) is str for item in firewall["deny_public_access_to"])
            and set(firewall["deny_public_access_to"]) >=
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
    override_url = os.environ.get("SANA_INSTALLER_MANIFEST_URL", "")
    test_override = bool(re.fullmatch(
        r"https://raw\.githubusercontent\.com/IrajAzarvand/SANA/[0-9a-f]{40}/release/manifest\.json",
        override_url,
    ))
    if artifact_digest is None:
        require(test_override and product.get("source_commit") == "resolved-from-release-tag",
                "a missing SANA archive checksum is allowed only for a commit-pinned test manifest")
    else:
        require(type(artifact_digest) is str
                and re.fullmatch(r"[0-9a-f]{64}", artifact_digest),
                "invalid SANA source package SHA-256")
    require(artifact.get("format") == "tar.gz", "unsupported SANA source package format")
    require(artifact.get("checksum_file") == "SHA256SUMS",
            "unexpected SANA checksum filename")
    require(artifact.get("generated_by") == ".github/workflows/sana-release.yml",
            "unexpected SANA release artifact builder")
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

    local release_manifest metadata
    local fields=()
    local packages=()
    release_manifest="$(mktemp)"
    fetch_release_manifest "$release_manifest"
    metadata="$(validate_release_manifest "$release_manifest")"
    rm -f -- "$release_manifest"

    mapfile -t fields <<< "$metadata"
    (( ${#fields[@]} == 8 )) || die "Release manifest returned an unexpected metadata field count."

    section "VALIDATED RELEASE ARTIFACT"
    printf 'Product release     %s (%s)\n' "${fields[0]}" "${fields[1]}"
    printf 'Python runtime      %s (series %s)\n' "${fields[3]}" "${fields[2]}"
    printf 'SANA release archive %s\n' "${fields[6]}"
    if [[ "${fields[7]}" == "None" ]]; then
        warn "The test manifest has no SANA archive checksum; it cannot authorize an application download or installation."
    else
        printf 'Archive SHA-256     %s (declared; archive not downloaded in planning mode)\n' "${fields[7]}"
    fi
    printf '%s\n' "Dependency planning uses the validated Release contract; a full development checkout is not required on the target server."

    section "TARGET-SERVER RUNTIME"
    printf '%s\n' "Python runtime is planned separately with --plan-python-runtime (isolated under /opt/sana)."
    printf '%s\n' "PostgreSQL and Nginx are target-server packages and are evaluated below."
    printf '%s\n' "Node.js/npm are frontend BUILD dependencies for the Release pipeline, not target-server runtime dependencies; they will not be installed on this host."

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
    log "Compatible installed packages are preserved; only missing target-server runtime packages were considered."
    log "No source checkout, build toolchain, package source, firewall, network, service, application configuration, or database was changed."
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
    begin_stage "python-runtime"
    section "STAGE 4 — ISOLATED PYTHON RUNTIME"
    [[ "$EUID" -eq 0 ]] || die "Run this explicit installation command with sudo/root. No changes were made."
    for tool in python3 apt-get apt-cache dpkg-query dpkg fuser stat curl sha256sum tar make flock getconf install mv mktemp chmod grep sort tail awk sed find date setsid dirname sleep; do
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
    local sana_root="$APP_ROOT"
    local runtime_parent="$sana_root/runtimes"
    local work_parent="$sana_root/.staging"

    # Stage 3 owns the parent layout. Stage 4 must validate it, never reset
    # its group or mode with install -d when a runtime is built or retried.
    filesystem_require_tools
    local runtime_group_gid
    runtime_group_gid="$(read_service_group_gid)" ||
        die "The SANA service group is missing; complete official Stage 3 before installing Python."
    validate_service_user "$runtime_group_gid" >/dev/null ||
        die "The SANA service account is missing; complete official Stage 3 before installing Python."
    [[ -d "$sana_root" && ! -L "$sana_root" &&
       -d "$runtime_parent" && ! -L "$runtime_parent" &&
       -d "$work_parent" && ! -L "$work_parent" ]] ||
        die "The Stage 3 SANA directory layout is incomplete; run --prepare-service-filesystem first."
    inspect_service_directory "$sana_root" 0 0 755
    inspect_service_directory "$runtime_parent" 0 "$runtime_group_gid" 750
    inspect_service_directory "$work_parent" 0 "$runtime_group_gid" 750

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
        complete_stage "python-runtime"
        return 0
    fi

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
        run_tracked_command env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --no-upgrade --no-remove "${missing_packages[@]}"
    else
        log "All required Python build prerequisites are already installed."
    fi

    local work_dir
    work_dir="$(mktemp -d "$work_parent/python-${python_version}.XXXXXXXX")"
    ACTIVE_WORK_DIR="$work_dir"
    chmod 0700 "$work_dir"
    local archive="$work_dir/Python-${python_version}.tar.xz"
    local source_dir="$work_dir/Python-${python_version}"
    local stage_root="$work_dir/destdir"
    local staged_prefix="$stage_root$runtime_prefix"

    section "PYTHON SOURCE DOWNLOAD"
    log "Downloading the official Python source archive."
    if ( : >/dev/tty ) 2>/dev/null; then
        if ! run_tracked_command curl --fail --location --progress-bar --show-error --proto '=https' --tlsv1.2 \
            --retry 3 --retry-delay 2 --output "$archive" "$source_url"; then
            die "Python source download failed. Review curl's terminal message; partial archive retained at $work_dir."
        fi
    else
        log "No interactive terminal is attached; download progress cannot be drawn, so curl will report errors normally."
        if ! run_tracked_command curl --fail --location --silent --show-error --proto '=https' --tlsv1.2 \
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
    run_tracked_command tar -xJf "$archive" -C "$work_dir"
    [[ -d "$source_dir" ]] || die "Expected extracted Python source directory is missing. Build workspace retained: $work_dir"

    cd "$source_dir"
    section "PYTHON SOURCE CONFIGURATION"
    log "Configuring Python $python_version for isolated prefix $runtime_prefix."
    run_tracked_command ./configure --prefix="$runtime_prefix" --with-ensurepip=install
    local jobs
    jobs="$(getconf _NPROCESSORS_ONLN 2>/dev/null || printf '1')"
    [[ "$jobs" =~ ^[0-9]+$ ]] || jobs=1
    (( jobs > 2 )) && jobs=2
    (( jobs < 1 )) && jobs=1
    section "PYTHON SOURCE COMPILATION"
    log "Compiling Python using $jobs build job(s). Compiler commands are streamed as they run."
    run_tracked_command make -j"$jobs"

    section "PYTHON STAGED INSTALLATION"
    log "Installing into an isolated staging directory; final runtime path is not written yet."
    run_tracked_command make DESTDIR="$stage_root" altinstall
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
    ACTIVE_WORK_DIR=""
    log "Python $python_version is installed and verified at $runtime_prefix."
    log "Temporary source/build/staging files were removed after successful verification."
    log "No system Python, interpreter symlink, application release, service, firewall, or database was changed."
    complete_stage "python-runtime"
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



validate_postgis_package_version() {
    local package="$1" version="$2" source="$3" actual_series
    if [[ "$version" =~ ^([0-9]+:)?([0-9]+)\.([0-9]+)([.+~:-].*)?$ ]]; then
        actual_series="${BASH_REMATCH[2]}.${BASH_REMATCH[3]}"
    else
        die "Unrecognized PostGIS version '$version' for $package ($source)."
    fi
    [[ "$actual_series" == "$DATABASE_POSTGIS_SERIES" ]] ||
        die "PostGIS $package $source version '$version' belongs to series $actual_series; manifest requires $DATABASE_POSTGIS_SERIES."
    printf 'VERSION OK %s %s (%s)\n' "$package" "$version" "$source"
}


plan_database_provision() {
    section "DATABASE ROLE AND DATABASE PLAN — STAGE 5"
    [[ "$EUID" -eq 0 ]] || die "Run with sudo/root."
    [[ -f "$CONFIG_FILE" && -f "$SECRETS_FILE" && -f "$STATE_FILE" ]] ||
        die "Initialize installer metadata before database provisioning."
    load_installer_configuration
    local db_port="${POSTGRES_PORT:-5432}" manifest_file expected_major cluster_rows cluster_count cluster_status existence role_exists database_exists
    [[ -n "$db_port" ]] || db_port=5432
    manifest_file="$(mktemp)"
    fetch_release_manifest "$manifest_file"
    validate_release_manifest "$manifest_file" >/dev/null || die "Release manifest validation failed."
    expected_major="$(python3 - "$manifest_file" <<'PY'
import json, sys
print(json.load(open(sys.argv[1], encoding="utf-8"))["components"]["postgresql"]["major"])
PY
)"
    rm -f "$manifest_file"
    [[ "$expected_major" =~ ^[0-9]+$ ]] || die "Invalid PostgreSQL major in Release manifest."
    command_exists pg_lsclusters || die "pg_lsclusters is unavailable; complete the database-engine stage first."
    command_exists pg_isready || die "pg_isready is unavailable."
    command_exists psql || die "psql is unavailable."
    command_exists runuser || die "runuser is unavailable."
    cluster_rows="$(pg_lsclusters --no-header 2>/dev/null | awk -v major="$expected_major" -v port="$db_port" '$1 == major && $3 == port {print $0}')"
    cluster_count="$(printf '%s\n' "$cluster_rows" | awk 'NF {count++} END {print count+0}')"
    [[ "$cluster_count" == "1" ]] || die "Expected exactly one PostgreSQL $expected_major cluster on configured port $db_port; found $cluster_count."
    cluster_status="$(awk 'NF {print $4}' <<< "$cluster_rows")"
    [[ "$cluster_status" == "online" ]] || die "The PostgreSQL cluster on port $db_port is not online."
    pg_isready -q -h /var/run/postgresql -p "$db_port" -d postgres ||
        die "PostgreSQL is not accepting local connections on configured port $db_port."
    existence="$(runuser -u postgres -- psql --no-psqlrc --no-password --host=/var/run/postgresql --username=postgres --quiet --tuples-only --no-align --field-separator='|' --port="$db_port" --dbname=postgres --command="SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$SANA_DB_USER')::text || '|' || EXISTS (SELECT 1 FROM pg_database WHERE datname = '$SANA_DB_NAME')::text;")" ||
        die "Could not inspect target PostgreSQL role/database catalog."
    IFS='|' read -r role_exists database_exists <<< "$existence"
    [[ "$role_exists" == "false" && "$database_exists" == "false" ]] ||
        die "Initial provisioning is blocked: target role exists=$role_exists; target database exists=$database_exists. Existing resources were not modified."
    printf 'READY PostgreSQL %s on port %s; target role %s and database %s are both absent. Role will be LOGIN SUPERUSER.\n' "$expected_major" "$db_port" "$SANA_DB_USER" "$SANA_DB_NAME"
}

plan_database() {
    section "DATABASE ENGINE PLAN — STAGE 5 (PARTIAL)"
    [[ "$EUID" -eq 0 ]] || die "Run with sudo/root."
    load_installer_configuration
    require_package_index_fresh_readonly /var/lib/apt/lists
    check_apt_locks_free
    local f major package candidate simulation installed_version
    f="$(mktemp)"
    fetch_release_manifest "$f"
    validate_release_manifest "$f" >/dev/null || die "Release manifest validation failed."
    mapfile -t _dbmeta < <(python3 - "$f" <<'PY'
import json,sys
d=json.load(open(sys.argv[1])); p=d["components"]["postgresql"]; g=d["components"]["postgis"]
assert p["version_policy"]=="distribution-major" and p["package_source"]=="ubuntu-apt" and p["data_policy"]=="preserve-existing"
assert g["package_source"]=="ubuntu-apt" and g["compatible_postgresql_major"]==p["major"]
print(p["major"]); print(g["version_series"])
PY
)
    rm -f "$f"
    (( ${#_dbmeta[@]} == 2 )) || die "Invalid PostgreSQL manifest metadata."
    DATABASE_POSTGRES_MAJOR="${_dbmeta[0]}"; DATABASE_POSTGIS_SERIES="${_dbmeta[1]}"
    [[ "$DATABASE_POSTGRES_MAJOR" =~ ^[0-9]+$ ]] || die "Invalid PostgreSQL major in manifest metadata."
    [[ "$DATABASE_POSTGIS_SERIES" =~ ^[0-9]+\.[0-9]+$ ]] || die "Invalid PostGIS version series in manifest metadata."
    while read -r package; do
        [[ "$package" =~ ^postgresql-([0-9]+)$ ]] || continue
        [[ "${BASH_REMATCH[1]}" == "$DATABASE_POSTGRES_MAJOR" ]] || die "Conflicting installed PostgreSQL major ${BASH_REMATCH[1]}."
    done < <(dpkg-query -W -f='${binary:Package}\n' 'postgresql-[0-9]*' 2>/dev/null || true)
    if command_exists pg_lsclusters; then
        while read -r major; do [[ -z "$major" || "$major" == "$DATABASE_POSTGRES_MAJOR" ]] || die "Existing PostgreSQL cluster major $major conflicts with manifest."; done < <(pg_lsclusters --no-header 2>/dev/null | awk '{print $1}')
    fi
    DATABASE_PACKAGES=("postgresql-$DATABASE_POSTGRES_MAJOR" "postgresql-client-$DATABASE_POSTGRES_MAJOR" "postgresql-$DATABASE_POSTGRES_MAJOR-postgis-3" "postgresql-$DATABASE_POSTGRES_MAJOR-postgis-3-scripts")
    DATABASE_MISSING_PACKAGES=()
    printf 'Manifest PostgreSQL major %s; PostGIS series %s; data policy preserve-existing.\n' "$DATABASE_POSTGRES_MAJOR" "$DATABASE_POSTGIS_SERIES"
    for package in "${DATABASE_PACKAGES[@]}"; do
        if [[ "$(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true)" == installed ]]; then
            if [[ "$package" == *-postgis-3* ]]; then
                installed_version="$(dpkg-query -W -f='${Version}' "$package" 2>/dev/null)" ||
                    die "Could not read installed version for $package."
                validate_postgis_package_version "$package" "$installed_version" "installed"
            fi
            printf 'PRESENT %s\n' "$package"
        else
            candidate="$(apt_candidate "$package")"
            [[ -n "$candidate" && "$candidate" != "(none)" ]] || die "No APT candidate for $package."
            if [[ "$package" == *-postgis-3* ]]; then
                validate_postgis_package_version "$package" "$candidate" "APT candidate"
            fi
            DATABASE_MISSING_PACKAGES+=("$package")
            printf 'PLANNED %s %s\n' "$package" "$candidate"
        fi
    done
    if (( ${#DATABASE_MISSING_PACKAGES[@]} )); then
        simulation="$(apt-get -s --no-install-recommends --no-upgrade --no-remove install "${DATABASE_MISSING_PACKAGES[@]}" 2>&1)" || die "APT simulation failed."
        if grep -q '^Remv ' <<< "$simulation" || grep -Eq '^Inst [^ ]+ \[' <<< "$simulation"; then printf '%s\n' "$simulation"; die "APT proposed removals/upgrades; blocked."; fi
        printf '%s\n' "$simulation" | awk '/^Inst / {print "INSTALL " $2}'
    fi
    printf 'Configured port %s; SANA DB %s and role %s will not be created or modified.\n' "${POSTGRES_PORT:-5432}" "$SANA_DB_NAME" "$SANA_DB_USER"
}
plan_traccar() {
    section "TRACCAR — STAGE 6 PLAN"
    [[ "$EUID" -eq 0 ]] || die "Run this command with sudo/root."
    load_installer_configuration
    local mf
    mf="$(mktemp)"; fetch_release_manifest "$mf"
    validate_release_manifest "$mf" >/dev/null || die "Release manifest validation failed."
    mapfile -t _tm < <(python3 - "$mf" <<'PY'
import json,sys
d=json.load(open(sys.argv[1],encoding="utf-8")); c=d["components"]["traccar"]; a=c["linux_x86_64"]; v=d["services"]["traccar"]
for x in (c["version"],a["asset"],a["url"],a["sha256"],d["runtime"]["java"]["major"],v["default_port"],v["bind_address"]): print(x)
PY
)
    rm -f "$mf"
    (( ${#_tm[@]} == 7 )) || die "Traccar manifest metadata is incomplete."
    TRACCAR_VERSION="${_tm[0]}"; TRACCAR_ASSET="${_tm[1]}"; TRACCAR_ASSET_URL="${_tm[2]}"
    TRACCAR_SHA256="${_tm[3]}"; TRACCAR_JAVA_MAJOR="${_tm[4]}"
    local requested_traccar_port="${TRACCAR_PORT:-}"
    TRACCAR_BIND_ADDRESS="${_tm[6]}"
    if [[ -d "$TRACCAR_ROOT" ]]; then
        local detected_traccar_port
        detected_traccar_port="$(python3 - "$TRACCAR_ROOT/conf/traccar.xml" "${_tm[5]}" <<'PY'
import sys
import xml.etree.ElementTree as ET
path, default_port = sys.argv[1:]
try:
    root = ET.parse(path).getroot()
except Exception as exc:
    raise SystemExit(f"Cannot safely parse existing Traccar configuration: {exc}")
values = {node.attrib.get("key"): (node.text or "").strip() for node in root.findall("entry")}
port = values.get("web.port", default_port)
if not port.isdigit() or not 1 <= int(port) <= 65535:
    raise SystemExit("Existing Traccar web.port is invalid.")
print(port)
PY
)" || die "Could not determine the existing Traccar API port."
        if [[ -n "$requested_traccar_port" && "$requested_traccar_port" != "$detected_traccar_port" ]]; then
            die "Configured TRACCAR_PORT ($requested_traccar_port) differs from existing Traccar web.port ($detected_traccar_port). The installer will not rewrite traccar.xml."
        fi
        TRACCAR_PORT="$detected_traccar_port"
    else
        TRACCAR_PORT="${_tm[5]}"
        if [[ -n "$requested_traccar_port" && "$requested_traccar_port" != "$TRACCAR_PORT" ]]; then
            die "A fresh Traccar install uses Manifest default port $TRACCAR_PORT. The installer will not edit traccar.xml to apply TRACCAR_PORT=$requested_traccar_port."
        fi
    fi
    [[ "$TRACCAR_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ && "$TRACCAR_ASSET" == "traccar-linux-64-$TRACCAR_VERSION.zip" ]] || die "Invalid Traccar version or asset in manifest."
    [[ "$TRACCAR_SHA256" =~ ^[0-9a-f]{64}$ && "$TRACCAR_JAVA_MAJOR" =~ ^[0-9]+$ ]] || die "Invalid Traccar checksum or Java major in manifest."
    [[ "$TRACCAR_PORT" =~ ^[0-9]{1,5}$ ]] && (( TRACCAR_PORT > 0 && TRACCAR_PORT <= 65535 )) || die "Invalid Traccar API port."
    [[ "$TRACCAR_BIND_ADDRESS" == "127.0.0.1" ]] || die "Manifest does not specify the expected local-only Traccar API bind address."
    [[ "$(dpkg --print-architecture)" == amd64 ]] || die "The selected Traccar asset requires x86_64."
    require_package_index_fresh_readonly /var/lib/apt/lists; check_apt_locks_free
    local java_package="openjdk-${TRACCAR_JAVA_MAJOR}-jre-headless" candidate simulation
    TRACCAR_MISSING_PACKAGES=()
    if [[ "$(dpkg-query -W -f='${db:Status-Status}' "$java_package" 2>/dev/null || true)" != installed ]]; then
        candidate="$(apt_candidate "$java_package")"
        [[ -n "$candidate" && "$candidate" != "(none)" ]] || die "No APT candidate for $java_package."
        TRACCAR_MISSING_PACKAGES+=("$java_package")
        simulation="$(apt-get -s --no-install-recommends --no-upgrade --no-remove install "$java_package" 2>&1)" || die "Java APT simulation failed."
        if grep -q '^Remv ' <<< "$simulation" || grep -Eq '^Inst [^ ]+ \[' <<< "$simulation"; then printf '%s\n' "$simulation"; die "APT proposed removals or upgrades; blocked."; fi
        printf 'PLANNED %s %s\n' "$java_package" "$candidate"
    else printf 'PRESENT %s\n' "$java_package"; fi
    if [[ -e "$TRACCAR_ROOT" || -L "$TRACCAR_ROOT" ]]; then
        [[ -d "$TRACCAR_ROOT" && ! -L "$TRACCAR_ROOT" && -f "$TRACCAR_ROOT/tracker-server.jar" && ! -L "$TRACCAR_ROOT/tracker-server.jar" && -f "$TRACCAR_ROOT/conf/traccar.xml" && ! -L "$TRACCAR_ROOT/conf/traccar.xml" ]] || die "Existing Traccar installation is incomplete or unsafe."
        TRACCAR_INSTALLED_VERSION="$(unzip -p "$TRACCAR_ROOT/tracker-server.jar" META-INF/MANIFEST.MF 2>/dev/null | tr -d '\r' | awk -F': ' '$1=="Implementation-Version"{print $2;exit}')"
        [[ "$TRACCAR_INSTALLED_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "Could not determine installed Traccar version."
        printf 'Installed version: %s\nManifest version: %s\n' "$TRACCAR_INSTALLED_VERSION" "$TRACCAR_VERSION"
        [[ "$TRACCAR_INSTALLED_VERSION" == "$TRACCAR_VERSION" ]] || die "Existing Traccar version ($TRACCAR_INSTALLED_VERSION) differs from manifest version ($TRACCAR_VERSION). Version upgrades and downgrades are blocked until database and external-data backup/restore is implemented and verified."
        [[ -f /etc/systemd/system/traccar.service || -f /lib/systemd/system/traccar.service || -f /usr/lib/systemd/system/traccar.service ]] || die "Existing Traccar service unit was not found."
    else
        [[ ! -e /etc/systemd/system/traccar.service && ! -e /lib/systemd/system/traccar.service && ! -e /usr/lib/systemd/system/traccar.service ]] || die "Traccar service exists without /opt/traccar."
        printf 'Fresh installation planned.\n'
    fi
    printf 'Asset: %s\nSHA256: %s\nJava: %s\nAPI: http://127.0.0.1:%s/api\n' "$TRACCAR_ASSET" "$TRACCAR_SHA256" "$TRACCAR_JAVA_MAJOR" "$TRACCAR_PORT"
    printf 'Traccar storage and database remain Traccar-managed; no DB or firewall changes are planned.\n'
}

configure_traccar_admin() {
    local email password confirmation workspace result
    [[ -f "$CONFIG_FILE" && -f "$SECRETS_FILE" && -f "$STATE_FILE" ]] || die "Initialize accepted installer metadata before storing Traccar credentials."
    printf '\nTraccar administrator email: ' > /dev/tty
    IFS= read -r email < /dev/tty || die "Could not read Traccar email."
    printf 'Traccar administrator password (hidden): ' > /dev/tty
    IFS= read -r -s password < /dev/tty || die "Could not read Traccar password."
    printf '\n' > /dev/tty
    printf 'Confirm Traccar administrator password: ' > /dev/tty
    IFS= read -r -s confirmation < /dev/tty || die "Could not read Traccar password confirmation."
    printf '\n' > /dev/tty
    [[ -n "$email" && "$password" == "$confirmation" ]] || die "Traccar email is empty or password confirmation does not match."
    (( ${#email} <= 254 && ${#password} <= 1024 )) || die "Traccar credentials exceed supported limits."
    [[ "$password" != *$'\r'* ]] || die "Traccar password must not contain carriage returns."
    email="$(printf '%s' "$email" | tr '[:upper:]' '[:lower:]')"
    [[ "$email" =~ ^[^[:space:]@]+@[^[:space:]@]+\.[^[:space:]@]+$ ]] || die "Traccar administrator email is invalid."
    workspace="$(mktemp -d /run/sana-traccar-credentials-XXXXXXXX)"; ACTIVE_WORK_DIR="$workspace"
    printf '%s\0%s' "$email" "$password" | python3 -c 'import json,sys; e,p=sys.stdin.buffer.read().split(b"\0",1); json.dump({"email":e.decode(),"password":p.decode()},open(sys.argv[1],"w"))' "$workspace/credentials.json"
    chown root:root "$workspace/credentials.json"; chmod 0600 "$workspace/credentials.json"
    unset password confirmation
    result="$(python3 - "$TRACCAR_PORT" "$workspace/credentials.json" <<'PY'
import base64,json,sys,urllib.error,urllib.request
from pathlib import Path
port,path=sys.argv[1:]; c=json.loads(Path(path).read_text()); email=c["email"].strip().lower(); password=c["password"]
if not email or "@" not in email or not password: raise SystemExit("Traccar email/password is invalid.")
base=f"http://127.0.0.1:{port}/api"; auth="Basic "+base64.b64encode(f"{email}:{password}".encode()).decode()
def call(path,method="GET",payload=None,authenticated=False):
    data=None if payload is None else json.dumps(payload).encode()
    req=urllib.request.Request(base+path,data=data,method=method)
    if data is not None: req.add_header("Content-Type","application/json")
    if authenticated: req.add_header("Authorization",auth)
    try:
        with urllib.request.urlopen(req,timeout=12) as response: return response.status,response.read()
    except urllib.error.HTTPError as error: return error.code,error.read()
    except Exception: raise SystemExit("Could not communicate with local Traccar API.")
server_status,server_body=call("/server")
if server_status!=200: raise SystemExit(f"Traccar server endpoint failed (HTTP {server_status}).")
try: server=json.loads(server_body)
except Exception: raise SystemExit("Traccar returned invalid server metadata.")
if server.get("newServer") is True:
    status,body=call("/users","POST",{"name":email,"email":email,"password":password})
    if status not in (200,201): raise SystemExit(f"First-user registration failed (HTTP {status}); no existing user was changed.")
    outcome="registered"
else:
    status,body=call("/users",authenticated=True)
    if status!=200: raise SystemExit(f"Existing Traccar account authentication failed (HTTP {status}); no user was created or changed.")
    outcome="existing"
status,body=call("/users",authenticated=True)
if status!=200: raise SystemExit(f"Traccar account did not authenticate (HTTP {status}).")
try: users=json.loads(body)
except Exception: raise SystemExit("Traccar returned an invalid user list.")
user=next((x for x in users if str(x.get("email","")).strip().lower()==email),None) if isinstance(users,list) else None
if user is None: raise SystemExit("Authenticated Traccar user was not found.")
if user.get("administrator") is not True: raise SystemExit("Traccar account is not an administrator.")
device_status,_=call("/devices",authenticated=True)
if device_status!=200: raise SystemExit(f"Traccar device API authentication failed (HTTP {device_status}).")
position_status,_=call("/positions",authenticated=True)
if position_status!=200: raise SystemExit(f"Traccar positions API authentication failed (HTTP {position_status}).")
print(outcome)
PY
)"
    case "$result" in
        registered) log "Registered the first Traccar user; Traccar granted administrator rights automatically." ;;
        existing) log "Verified the supplied existing Traccar administrator account." ;;
        *) die "Unexpected Traccar registration result." ;;
    esac
    run_metadata_manager store-traccar-credentials install '{}' "$workspace/credentials.json"
    rm -rf --one-file-system "$workspace"; ACTIVE_WORK_DIR=""
}

installer_has_controlling_terminal() {
    local tty_fd=""
    { exec {tty_fd}>/dev/tty; } 2>/dev/null || return 1
    exec {tty_fd}>&-
    return 0
}

download_traccar_archive() {
    local url="$1" destination="$2" attempt=1 status=0 resume=true
    local max_attempts="${TRACCAR_DOWNLOAD_MAX_ATTEMPTS:-5}"
    local delay="${TRACCAR_DOWNLOAD_RETRY_DELAY:-5}"
    local max_time="${TRACCAR_DOWNLOAD_MAX_TIME:-7200}"
    local -a curl_options=(
        --connect-timeout 30 --max-time "$max_time"
        --retry 2 --retry-delay 5 --retry-max-time "$max_time"
        --fail --location --show-error --proto '=https' --tlsv1.2
        --speed-limit 1024 --speed-time 300
    )
    [[ "$max_attempts" =~ ^[1-9][0-9]?$ ]] || die "Invalid internal Traccar download retry limit."
    [[ "$delay" =~ ^[0-9]+$ && "$max_time" =~ ^[1-9][0-9]*$ ]] || die "Invalid internal Traccar download timing configuration."
    [[ "$destination" == "$TRACCAR_DOWNLOAD_ROOT/"* ]] || die "Traccar partial archive destination is outside the protected persistent download directory."
    install -d -m 0700 "$TRACCAR_DOWNLOAD_ROOT"
    [[ ! -L "$TRACCAR_DOWNLOAD_ROOT" && -d "$TRACCAR_DOWNLOAD_ROOT" ]] || die "Persistent Traccar download directory is not a real directory."
    chmod 0700 "$TRACCAR_DOWNLOAD_ROOT"
    [[ ! -L "$destination" ]] || die "Persistent Traccar partial archive must not be a symbolic link."
    if [[ -e "$destination" ]]; then
        [[ -f "$destination" ]] || die "Persistent Traccar partial archive is not a regular file."
        chmod 0600 "$destination"
        [[ ! -s "$destination" ]] || log "Found a previous partial Traccar archive ($(stat -c '%s' "$destination") bytes); attempting HTTP Range resume."
    else
        : > "$destination"; chmod 0600 "$destination"
    fi
    while (( attempt <= max_attempts )); do
        log "Traccar archive download attempt $attempt/$max_attempts (up to $max_time seconds per attempt)."
        if installer_has_controlling_terminal; then
            if [[ "$resume" == true ]]; then run_tracked_command curl "${curl_options[@]}" --progress-bar --continue-at - --output "$destination" "$url"
            else run_tracked_command curl "${curl_options[@]}" --progress-bar --output "$destination" "$url"; fi
        else
            if [[ "$resume" == true ]]; then run_tracked_command curl "${curl_options[@]}" --silent --continue-at - --output "$destination" "$url"
            else run_tracked_command curl "${curl_options[@]}" --silent --output "$destination" "$url"; fi
        fi
        status=$?
        if (( status == 0 )); then log "Traccar archive download completed."; return 0; fi
        if (( status == 33 )) && [[ "$resume" == true ]]; then
            warn "The Traccar release server refused HTTP Range resume; restarting this archive from byte zero."
            : > "$destination"; chmod 0600 "$destination"; resume=false; continue
        fi
        case "$status" in
            5|6|7|18|28|52|55|56|92)
                if (( attempt < max_attempts )); then
                    warn "Traccar download encountered a temporary network error (curl exit $status); partial data is preserved. Retrying in $delay seconds."
                    sleep "$delay"; (( attempt += 1 )); (( delay < 60 )) && delay=$((delay * 2)); (( delay > 60 )) && delay=60; continue
                fi ;;
        esac
        warn "Traccar partial archive was preserved at $destination for a later safe resume."; return "$status"
    done
    warn "Traccar partial archive was preserved at $destination for a later safe resume."; return "$status"
}
java_major_from_version_output() {
    local output="${1:-}" major
    major="$(awk -F '"' '/version "/ { split($2, parts, /\./); print parts[1]; exit }' <<< "$output")"
    [[ "$major" =~ ^[0-9]+$ ]] || return 1
    printf '%s\n' "$major"
}
    if [[ -f "$TRACCAR_ROOT/tracker-server.jar" ]]; then
        local installed_version
        installed_version="$(unzip -p "$TRACCAR_ROOT/tracker-server.jar" META-INF/MANIFEST.MF 2>/dev/null | tr -d '\r' | awk -F': ' '$1=="Implementation-Version"{print $2;exit}')"
        [[ "$installed_version" == "$TRACCAR_VERSION" ]] && install_needed=false
    fi
    if [[ "$install_needed" == true ]]; then
        local workspace archive backup_archive="" config_backup=""
        workspace="$(mktemp -d /run/sana-traccar-credentials-XXXXXXXX)"; ACTIVE_WORK_DIR="$workspace"
        [[ "$TRACCAR_SHA256" =~ ^[a-fA-F0-9]{64}$ ]] || die "Manifest Traccar SHA256 is malformed."
        install -d -m 0700 "$TRACCAR_DOWNLOAD_ROOT"
        archive="$TRACCAR_DOWNLOAD_ROOT/traccar-${TRACCAR_VERSION}-${TRACCAR_SHA256,,}.zip.part"
        download_traccar_archive "$TRACCAR_ASSET_URL" "$archive" || die "Traccar archive download failed; the partial file is preserved for the next run."
        if ! echo "$TRACCAR_SHA256  $archive" | sha256sum --check --status; then
            rm -f -- "$archive" || die "Traccar archive checksum failed and the invalid partial file could not be removed."
            die "Traccar archive SHA256 mismatch; the invalid file was discarded and must be downloaded again."
        fi
        chmod 0600 "$archive"
        local verified_archive="$workspace/$TRACCAR_ASSET"
        mv -- "$archive" "$verified_archive" || die "Could not move the verified Traccar archive into the private installation workspace."
        archive="$verified_archive"
        run_tracked_command unzip -tq "$archive"; run_tracked_command unzip -q "$archive" -d "$workspace"
        [[ -f "$workspace/traccar.run" && ! -L "$workspace/traccar.run" ]] || die "Official Traccar archive lacks traccar.run."
        chmod 0700 "$workspace/traccar.run"
        if [[ -d "$TRACCAR_ROOT" ]]; then
            local stamp
            stamp="$(date -u '+%Y%m%dT%H%M%SZ')"
            install -d -o root -g root -m 0700 /var/backups/sana-installer
            backup_archive="$(mktemp "/var/backups/sana-installer/traccar-${TRACCAR_INSTALLED_VERSION:-existing}-$stamp-XXXXXXXX")"
            TRACCAR_ROLLBACK_ACTIVE=true
            TRACCAR_EXISTING_INSTALL_ACTIVE=true
            TRACCAR_ROLLBACK_WAS_ENABLED="$(systemctl is-enabled traccar.service 2>/dev/null || true)"
            TRACCAR_ROLLBACK_WAS_ACTIVE="$(systemctl is-active traccar.service 2>/dev/null || true)"
            run_tracked_command systemctl stop traccar.service
            run_tracked_command tar -C /opt -czf "$backup_archive" traccar
            chmod 0600 "$backup_archive"
            local backup_listing="$workspace/traccar-backup-list"
            tar -tzf "$backup_archive" > "$backup_listing" ||
                die "Traccar backup archive could not be read back."
            grep -Fxq 'traccar/tracker-server.jar' "$backup_listing" ||
                die "Traccar backup archive failed content verification."
            grep -Fxq 'traccar/conf/traccar.xml' "$backup_listing" ||
                die "Traccar backup archive does not contain its existing configuration."
            config_backup="$workspace/traccar.xml"
            cp -a -- "$TRACCAR_ROOT/conf/traccar.xml" "$config_backup"
            chmod 0600 "$config_backup"
            TRACCAR_ROLLBACK_ARCHIVE="$backup_archive"
            TRACCAR_ROLLBACK_UNIT_PATH="$(systemctl show -p FragmentPath --value traccar.service 2>/dev/null || true)"
            [[ "$TRACCAR_ROLLBACK_UNIT_PATH" == /etc/systemd/system/* || "$TRACCAR_ROLLBACK_UNIT_PATH" == /lib/systemd/system/* || "$TRACCAR_ROLLBACK_UNIT_PATH" == /usr/lib/systemd/system/* ]] ||
                die "Could not safely identify the existing Traccar systemd unit for rollback."
            if [[ -L "$TRACCAR_ROLLBACK_UNIT_PATH" ]]; then
                TRACCAR_ROLLBACK_UNIT_LINK="$(readlink -- "$TRACCAR_ROLLBACK_UNIT_PATH")"
            fi
            TRACCAR_ROLLBACK_UNIT_TARGET="$(readlink -f -- "$TRACCAR_ROLLBACK_UNIT_PATH")"
            [[ "$TRACCAR_ROLLBACK_UNIT_TARGET" == /etc/systemd/system/* ||
               "$TRACCAR_ROLLBACK_UNIT_TARGET" == /lib/systemd/system/* ||
               "$TRACCAR_ROLLBACK_UNIT_TARGET" == /usr/lib/systemd/system/* ||
               "$TRACCAR_ROLLBACK_UNIT_TARGET" == /opt/traccar/* ]] ||
                die "The existing Traccar systemd unit resolves outside approved rollback paths."
            [[ -f "$TRACCAR_ROLLBACK_UNIT_TARGET" && ! -L "$TRACCAR_ROLLBACK_UNIT_TARGET" ]] ||
                die "The existing Traccar systemd unit target is not a regular file."
            TRACCAR_ROLLBACK_UNIT_BACKUP="$backup_archive.unit"
            cp -a -- "$TRACCAR_ROLLBACK_UNIT_TARGET" "$TRACCAR_ROLLBACK_UNIT_BACKUP"
            cmp -s -- "$TRACCAR_ROLLBACK_UNIT_TARGET" "$TRACCAR_ROLLBACK_UNIT_BACKUP" ||
                die "Traccar systemd unit backup failed verification."
        fi
        if [[ ! -d "$TRACCAR_ROOT" ]]; then
            TRACCAR_FRESH_INSTALL_ACTIVE=true
        fi
        if ! run_tracked_command "$workspace/traccar.run"; then
            rollback_traccar_installation || true
            die "Official Traccar installer failed."
        fi
        [[ -z "$config_backup" ]] || cp -a "$config_backup" "$TRACCAR_ROOT/conf/traccar.xml"
        local actual_version
        actual_version="$(unzip -p "$TRACCAR_ROOT/tracker-server.jar" META-INF/MANIFEST.MF 2>/dev/null | tr -d '\r' | awk -F': ' '$1=="Implementation-Version"{print $2;exit}')"
        if [[ "$actual_version" != "$TRACCAR_VERSION" ]]; then
            rollback_traccar_installation || true
            die "Installed Traccar version differs from the selected SANA manifest."
        fi
        rm -rf --one-file-system "$workspace"; ACTIVE_WORK_DIR=""
    fi
    [[ -f /etc/systemd/system/traccar.service || -f /lib/systemd/system/traccar.service || -f /usr/lib/systemd/system/traccar.service ]] || die "Traccar systemd service unit is missing."
    run_tracked_command systemctl daemon-reload; run_tracked_command systemctl enable --now traccar.service
    systemctl is-active --quiet traccar.service || die "Traccar service is not active."
    local attempt api_code=""
    for ((attempt=1; attempt<=30; attempt++)); do
        api_code="$(curl --silent --output /dev/null --write-out '%{http_code}' --connect-timeout 2 --max-time 5 "http://127.0.0.1:$TRACCAR_PORT/api/server" 2>/dev/null || true)"
        [[ "$api_code" == 200 ]] && break; sleep 2
    done
    [[ "$api_code" == 200 ]] || die "Traccar local API did not become ready."
    configure_traccar_admin
    local listener_report
    if command_exists ss; then
        listener_report="$(ss -H -lntp "sport = :$TRACCAR_PORT" 2>/dev/null || true)"
    else
        listener_report=""
        warn "The ss command is unavailable; the actual Traccar API bind address could not be audited."
    fi
    if [[ -n "$listener_report" ]] && grep -Eq '0\.0\.0\.0:|\[::\]:' <<< "$listener_report"; then
        warn "Traccar API listener on port $TRACCAR_PORT is bound to a wildcard address. Existing Traccar bind configuration was preserved; restrict access using the host's existing network/firewall policy."
    elif [[ -n "$listener_report" ]] && ! grep -Eq '127\.0\.0\.1:|\[::1\]:' <<< "$listener_report"; then
        warn "Could not confirm that the Traccar API listener is loopback-only. Existing Traccar configuration was preserved."
    fi
    complete_stage "traccar"
    TRACCAR_ROLLBACK_ACTIVE=false
    TRACCAR_EXISTING_INSTALL_ACTIVE=false
    TRACCAR_FRESH_INSTALL_ACTIVE=false
    log "Traccar $TRACCAR_VERSION is running; its administrator credentials were verified through the API."
    log "Traccar database, data files, and device protocol ports remain under Traccar control."
}

run_postgres_sql_file() {
    # The SQL file contains the database password and is deliberately mode 0600
    # inside a root-only workspace. Root opens it and streams bytes over stdin;
    # psql runs as postgres but never needs pathname access to the private file.
    local db_port="$1" sql_file="$2"
    run_tracked_command bash -o pipefail -c '
        cat -- "$1" | runuser -u postgres -- psql \
            --no-psqlrc --no-password --host=/var/run/postgresql \
            --username=postgres --quiet --set=ON_ERROR_STOP=1 \
            --port="$2" --dbname=postgres
    ' _ "$sql_file" "$db_port"
}

prepare_database_provision() {
    begin_stage "database-provision"
    plan_database_provision
    local db_port="${POSTGRES_PORT:-5432}" password confirmation workspace existence role_exists database_exists verification
    [[ -n "$db_port" ]] || db_port=5432
    IFS= read -r -s -p "New PostgreSQL password for SANA role (input hidden): " password < /dev/tty ||
        die "Could not read the PostgreSQL password from the terminal."
    printf '\n' > /dev/tty
    IFS= read -r -s -p "Confirm PostgreSQL password: " confirmation < /dev/tty ||
        die "Could not read the PostgreSQL password confirmation."
    printf '\n' > /dev/tty
    [[ -n "$password" && "$password" == "$confirmation" ]] ||
        die "Password is empty or confirmation does not match; no database changes were made."
    (( ${#password} <= 1024 )) || die "Password exceeds the 1024-character limit."
    workspace="$(mktemp -d /run/sana-db-provision-XXXXXXXX)"
    ACTIVE_WORK_DIR="$workspace"
    chmod 0700 "$workspace"
    install -o root -g root -m 0600 /dev/null "$workspace/password"
    printf '%s' "$password" > "$workspace/password"
    unset password confirmation
    python3 - "$workspace" "$SANA_DB_USER" "$SANA_DB_NAME" <<'PY'
import os
import secrets
import sys
from pathlib import Path
workspace = Path(sys.argv[1])
role, database = sys.argv[2:]
password = (workspace / "password").read_text(encoding="utf-8")
delimiter = "$sana_" + secrets.token_hex(16) + "$"
while delimiter in password:
    delimiter = "$sana_" + secrets.token_hex(16) + "$"
role_sql = '"' + role.replace('"', '""') + '"'
database_sql = '"' + database.replace('"', '""') + '"'
(workspace / "role.sql").write_text(
    f"CREATE ROLE {role_sql} WITH LOGIN SUPERUSER PASSWORD {delimiter}{password}{delimiter};\n",
    encoding="utf-8",
)
(workspace / "database.sql").write_text(
    f"CREATE DATABASE {database_sql} OWNER {role_sql};\n",
    encoding="utf-8",
)
for path in workspace.iterdir():
    os.chown(path, 0, 0)
    os.chmod(path, 0o600)
PY
    run_metadata_manager store-db-password install '{}' "$workspace/password"
    existence="$(runuser -u postgres -- psql --no-psqlrc --no-password --host=/var/run/postgresql --username=postgres --quiet --tuples-only --no-align --field-separator='|' --port="$db_port" --dbname=postgres --command="SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$SANA_DB_USER')::text || '|' || EXISTS (SELECT 1 FROM pg_database WHERE datname = '$SANA_DB_NAME')::text;")" ||
        die "Could not recheck PostgreSQL role/database before creation."
    IFS='|' read -r role_exists database_exists <<< "$existence"
    [[ "$role_exists" == "false" && "$database_exists" == "false" ]] ||
        die "Target role or database appeared during provisioning; stopped without modifying either resource."
    log "Creating the new SANA PostgreSQL role with LOGIN and SUPERUSER."
    if ! run_postgres_sql_file "$db_port" "$workspace/role.sql" >"$workspace/role-create.log" 2>&1; then
        chmod 0600 "$workspace/role-create.log"
        die "PostgreSQL role creation failed; SQL output was kept out of installer logs."
    fi
    chmod 0600 "$workspace/role-create.log"
    log "Creating the SANA database with the new role as owner."
    if ! run_postgres_sql_file "$db_port" "$workspace/database.sql" >"$workspace/database-create.log" 2>&1; then
        chmod 0600 "$workspace/database-create.log"
        existence="$(runuser -u postgres -- psql --no-psqlrc --no-password --host=/var/run/postgresql --username=postgres --quiet --tuples-only --no-align --field-separator='|' --port="$db_port" --dbname=postgres --command="SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$SANA_DB_USER')::text || '|' || EXISTS (SELECT 1 FROM pg_database WHERE datname = '$SANA_DB_NAME')::text;" 2>/dev/null || true)"
        IFS='|' read -r role_exists database_exists <<< "$existence"
        if [[ "$role_exists" == "true" && "$database_exists" == "false" ]]; then
            warn "Database creation failed; attempting to roll back the role created by this run."
            if ! run_tracked_command runuser -u postgres -- psql --no-psqlrc --no-password --host=/var/run/postgresql --username=postgres --quiet --set=ON_ERROR_STOP=1 --port="$db_port" --dbname=postgres --command="DROP ROLE \"$SANA_DB_USER\";"; then
                warn "The role could not be rolled back safely; manual inspection is required."
            fi
        else
            warn "Database creation failed and the target state changed; existing resources were left untouched."
        fi
        die "SANA database creation failed."
    fi
    chmod 0600 "$workspace/database-create.log"
    verification="$(runuser -u postgres -- psql --no-psqlrc --no-password --host=/var/run/postgresql --username=postgres --quiet --tuples-only --no-align --field-separator='|' --port="$db_port" --dbname=postgres --command="SELECT r.rolcanlogin::text || '|' || r.rolsuper::text || '|' || (d.datdba = r.oid)::text FROM pg_roles r CROSS JOIN pg_database d WHERE r.rolname = '$SANA_DB_USER' AND d.datname = '$SANA_DB_NAME';")" ||
        die "Could not verify the newly created SANA role and database."
    [[ "$verification" == "true|true|true" ]] ||
        die "PostgreSQL role/database verification failed; no automatic changes were made."
    rm -rf --one-file-system -- "$workspace"
    ACTIVE_WORK_DIR=""
    complete_stage "database-provision"
    log "SANA PostgreSQL role and database were created and verified. The role currently has SUPERUSER privileges."
}

prepare_database() {
    begin_stage "database-engine"
    plan_database
    local simulation package installed_version
    if (( ${#DATABASE_MISSING_PACKAGES[@]} )); then
        check_apt_locks_free
        simulation="$(apt-get -s --no-install-recommends --no-upgrade --no-remove install "${DATABASE_MISSING_PACKAGES[@]}" 2>&1)" || die "Final APT simulation failed."
        if grep -q '^Remv ' <<< "$simulation" || grep -Eq '^Inst [^ ]+ \[' <<< "$simulation"; then die "APT proposed removals/upgrades; blocked."; fi
        log "Installing missing PostgreSQL/PostGIS packages only. Ubuntu package scripts may create/start a default cluster."
        run_tracked_command env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --no-upgrade --no-remove "${DATABASE_MISSING_PACKAGES[@]}"
    fi
    for package in "${DATABASE_PACKAGES[@]}"; do
        [[ "$(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true)" == installed ]] || die "Package verification failed: $package"
        if [[ "$package" == *-postgis-3* ]]; then
            installed_version="$(dpkg-query -W -f='${Version}' "$package" 2>/dev/null)" ||
                die "Could not read installed version for $package."
            validate_postgis_package_version "$package" "$installed_version" "post-install"
        fi
    done
    command_exists pg_lsclusters || die "pg_lsclusters unavailable after installation."
    complete_stage "database-engine"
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
    begin_stage "system-prerequisites"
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
        run_tracked_command env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --no-upgrade --no-remove "${missing_packages[@]}"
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
    complete_stage "system-prerequisites"
}

filesystem_require_tools() {
    local tool
    for tool in getent groupadd useradd id stat install passwd; do
        command_exists "$tool" || die "Required filesystem/account-management command '$tool' is unavailable."
    done
    [[ -x /usr/sbin/nologin ]] || die "The expected non-interactive service shell /usr/sbin/nologin is unavailable."
}

read_service_group_gid() {
    local entry gid
    entry="$(getent group "$SERVICE_GROUP" || true)"
    [[ -n "$entry" ]] || return 1
    IFS=: read -r _ _ gid _ <<< "$entry"
    [[ "$gid" =~ ^[0-9]+$ ]] || die "The existing '$SERVICE_GROUP' group has an invalid GID."
    (( gid < 1000 )) || die "The existing '$SERVICE_GROUP' group is not a system group (GID must be below 1000); refusing to adopt it."
    printf '%s\n' "$gid"
}

validate_service_user() {
    local expected_gid="$1" entry uid gid home shell password_status
    entry="$(getent passwd "$SERVICE_USER" || true)"
    [[ -n "$entry" ]] || return 1
    IFS=: read -r _ _ uid gid _ home shell <<< "$entry"
    [[ "$uid" =~ ^[0-9]+$ && "$gid" =~ ^[0-9]+$ ]] ||
        die "The existing '$SERVICE_USER' account has invalid numeric identifiers."
    (( uid < 1000 )) ||
        die "The existing '$SERVICE_USER' account is not a system account (UID must be below 1000); refusing to adopt it."
    [[ "$gid" == "$expected_gid" ]] ||
        die "The existing '$SERVICE_USER' account does not use the '$SERVICE_GROUP' primary group."
    [[ "$home" == "$SERVICE_HOME" ]] ||
        die "The existing '$SERVICE_USER' account has an unexpected home directory; refusing to modify it."
    [[ "$shell" == "/usr/sbin/nologin" ]] ||
        die "The existing '$SERVICE_USER' account does not use /usr/sbin/nologin; refusing to modify it."
    password_status="$(passwd -S "$SERVICE_USER" 2>/dev/null | awk '{print $2}')"
    [[ "$password_status" == "L" || "$password_status" == "LK" ]] ||
        die "The existing '$SERVICE_USER' account is not password-locked; refusing to adopt an interactive account."
    printf 'VALID               user %s (uid %s, locked, nologin)\n' "$SERVICE_USER" "$uid"
}

inspect_service_directory() {
    local path="$1" expected_uid="$2" expected_gid="$3" expected_mode="$4"
    if [[ -L "$path" ]]; then
        die "Managed SANA directory is a symlink: $path. No ownership or permission changes were made."
    fi
    if [[ ! -e "$path" ]]; then
        printf 'PLANNED             create %s (uid:gid %s:%s, mode %s)\n' "$path" "$expected_uid" "$expected_gid" "$expected_mode"
        return 0
    fi
    [[ -d "$path" ]] || die "Managed SANA path exists but is not a directory: $path"
    local actual
    actual="$(stat -c '%u:%g:%a' -- "$path")"
    [[ "$actual" == "$expected_uid:$expected_gid:$expected_mode" ]] ||
        die "Existing directory $path has uid:gid:mode $actual; expected $expected_uid:$expected_gid:$expected_mode. Refusing recursive or implicit ownership/permission changes."
    printf 'VALID               %s (uid:gid %s, mode %s)\n' "$path" "$expected_uid:$expected_gid" "$expected_mode"
}

plan_service_filesystem() {
    section "SERVICE ACCOUNT AND FILESYSTEM PLAN — STAGE 3"
    [[ "$EUID" -eq 0 ]] || die "Run this planning command with sudo/root."
    filesystem_require_tools

    local group_gid service_uid path
    if group_gid="$(read_service_group_gid)"; then
        printf 'VALID               system group %s (gid %s)\n' "$SERVICE_GROUP" "$group_gid"
    else
        printf 'PLANNED             create system group %s\n' "$SERVICE_GROUP"
        group_gid=""
    fi

    if [[ -n "$group_gid" ]]; then
        if validate_service_user "$group_gid"; then
            service_uid="$(id -u "$SERVICE_USER")"
        else
            printf 'PLANNED             create locked system user %s (group %s, shell /usr/sbin/nologin)\n' "$SERVICE_USER" "$SERVICE_GROUP"
            service_uid=""
        fi
    else
        if getent passwd "$SERVICE_USER" >/dev/null 2>&1; then
            die "The '$SERVICE_USER' user exists but its required '$SERVICE_GROUP' group is missing; refusing to infer or repair account ownership."
        fi
        printf 'PLANNED             create locked system user %s (group %s, shell /usr/sbin/nologin)\n' "$SERVICE_USER" "$SERVICE_GROUP"
        service_uid=""
    fi

    inspect_service_directory "$APP_ROOT" 0 0 755
    if [[ -n "$group_gid" ]]; then
        inspect_service_directory "$APP_ROOT/releases" 0 "$group_gid" 750
        inspect_service_directory "$APP_ROOT/runtimes" 0 "$group_gid" 750
        inspect_service_directory "$APP_ROOT/.staging" 0 "$group_gid" 750
    else
        for path in "$APP_ROOT/releases" "$APP_ROOT/runtimes" "$APP_ROOT/.staging"; do
            if [[ -e "$path" || -L "$path" ]]; then
                die "Cannot validate existing SANA directory $path until the service group is established."
            fi
            printf 'PLANNED             create %s (root:%s, mode 750)\n' "$path" "$SERVICE_GROUP"
        done
    fi
    if [[ -n "$service_uid" ]]; then
        inspect_service_directory "$DATA_ROOT" "$service_uid" "$group_gid" 750
        inspect_service_directory "$SERVICE_LOG_ROOT" "$service_uid" "$group_gid" 750
    else
        for path in "$DATA_ROOT" "$SERVICE_LOG_ROOT"; do
            if [[ -e "$path" || -L "$path" ]]; then
                die "Cannot validate existing SANA directory $path until the service account is established."
            fi
            printf 'PLANNED             create %s (%s:%s, mode 750)\n' "$path" "$SERVICE_USER" "$SERVICE_GROUP"
        done
    fi
    log "Filesystem plan passed. This command made no account, directory, ownership, or permission changes."
}

ensure_service_account() {
    local group_gid
    if ! group_gid="$(read_service_group_gid)"; then
        log "Creating the dedicated SANA system group."
        run_tracked_command groupadd --system "$SERVICE_GROUP"
        group_gid="$(read_service_group_gid)" || die "The SANA system group was not created successfully."
    fi

    if ! getent passwd "$SERVICE_USER" >/dev/null 2>&1; then
        log "Creating the locked, non-login SANA service account."
        run_tracked_command useradd --system --gid "$group_gid" --home-dir "$SERVICE_HOME" --no-create-home --shell /usr/sbin/nologin --password '!' --comment "SANA service account" "$SERVICE_USER"
    fi
    validate_service_user "$group_gid" || die "The SANA service account could not be verified after creation."
}

ensure_service_directory() {
    local path="$1" owner="$2" group="$3" expected_uid="$4" expected_gid="$5" mode="$6"
    if [[ ! -e "$path" && ! -L "$path" ]]; then
        log "Creating managed directory $path."
        run_tracked_command install -d -o "$owner" -g "$group" -m "$mode" -- "$path"
    fi
    inspect_service_directory "$path" "$expected_uid" "$expected_gid" "$mode"
}

prepare_service_filesystem() {
    begin_stage "service-filesystem"
    section "SERVICE ACCOUNT AND FILESYSTEM — STAGE 3"
    [[ "$EUID" -eq 0 ]] || die "Run filesystem preparation with sudo/root."
    filesystem_require_tools

    # Preflight every managed path before creating the account or any directory.
    plan_service_filesystem
    ensure_service_account
    local service_uid service_gid
    service_uid="$(id -u "$SERVICE_USER")"
    service_gid="$(getent group "$SERVICE_GROUP" | awk -F: '{print $3}')"

    ensure_service_directory "$APP_ROOT" root root 0 0 755
    ensure_service_directory "$APP_ROOT/releases" root "$SERVICE_GROUP" 0 "$service_gid" 750
    ensure_service_directory "$APP_ROOT/runtimes" root "$SERVICE_GROUP" 0 "$service_gid" 750
    ensure_service_directory "$APP_ROOT/.staging" root "$SERVICE_GROUP" 0 "$service_gid" 750
    ensure_service_directory "$DATA_ROOT" "$SERVICE_USER" "$SERVICE_GROUP" "$service_uid" "$service_gid" 750
    ensure_service_directory "$SERVICE_LOG_ROOT" "$SERVICE_USER" "$SERVICE_GROUP" "$service_uid" "$service_gid" 750

    section "STAGE 3 VERIFICATION"
    [[ "$(id -g "$SERVICE_USER")" == "$service_gid" ]] ||
        die "SANA service account primary group verification failed."
    [[ "$(getent passwd "$SERVICE_USER" | awk -F: '{print $6 ":" $7}')" == "$SERVICE_HOME:/usr/sbin/nologin" ]] ||
        die "SANA service account home/shell verification failed."
    log "SANA service account is locked, non-login, and uses its dedicated system group."
    log "Release/runtime directories are root-owned and readable only by root and the SANA service group."
    log "Persistent data and service logs are writable only by the SANA service account."
    log "Existing paths were validated in place; no recursive chown/chmod was performed."
    log "Traccar account, files, directories, services, ports, and database were not changed."
    complete_stage "service-filesystem"
}

run_read_only_check() {
    load_installer_configuration

    local os_name="unknown"
    local os_version="unknown"
    local db_name="${SANA_DB_NAME:-$DEFAULT_DB_NAME}"
    local db_role="${SANA_DB_USER:-$DEFAULT_DB_ROLE}"
    local db_port="${POSTGRES_PORT:-}"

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
    printf 'Expected DB port   %s\n' "${db_port:-default}"
    run_postgres_diagnostics "$db_name" "$db_role" "$db_port"

    section "LISTENING TCP PORTS"
    if command_exists ss; then
        ss -lntp 2>/dev/null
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

    # Reconcile the complete metadata set before trusting any saved progress.
    # The stages below are deliberately idempotent: on every invocation we
    # re-check host reality and safely re-run a stage whose prior completion
    # cannot be proven from both State and the host.
    if ! has_installer_metadata; then
        if detect_sana_installation_footprint; then
            log "An existing manual SANA/Traccar footprint was detected; explicit adoption is required."
            initialize_installation adopt true
        else
            log "No existing SANA/Traccar footprint was detected; starting the accepted fresh-install flow."
            initialize_installation install true
        fi
    fi
    # Reconcile the accepted metadata set before trusting any saved progress.
    run_metadata_manager reconcile
    [[ -f "$CONFIG_FILE" && -f "$SECRETS_FILE" && -f "$STATE_FILE" ]] ||
        die "Installer metadata could not be initialized or recovered safely. No installation stages were started."
    load_installer_configuration
    section "RECOVERY / RESUME ASSESSMENT"
    run_metadata_manager status
    log "The installer will verify actual host state and safely re-run incomplete or unverified bootstrap stages; completed stages are not blindly trusted."

    begin_stage "host-diagnostics"
    check_dependencies
    run_read_only_check
    complete_stage "host-diagnostics"

    section "STAGE 1 RESULT"
    log "Official Stage 1 completed: read-only host diagnostics and Release Manifest audit passed and were journaled."
    log "No APT indexes, packages, services, firewall rules, or databases were changed in Stage 1."

    # Stage 2 installs only the explicitly approved base tools and Python
    # source-build prerequisites. It never installs product components.
    prepare_system

    # Official Stage 3 creates and validates the locked service account and
    # filesystem layout before any application runtime is published.
    prepare_service_filesystem

    section "STAGE 4 — ISOLATED PYTHON RUNTIME"
    install_python_runtime

    # The disposable CI integration test exercises the real automatic
    # bootstrap through Python compilation, then stops before provisioning
    # PostgreSQL/Traccar. This guard is inert outside GitHub Actions.
    if [[ "${GITHUB_ACTIONS:-}" == "true" &&
          "${SANA_INSTALLER_CI_TEST_STOP_AFTER_STAGE:-}" == "python-runtime" ]]; then
        log "CI test stop requested after Python runtime; product stages 5 and 6 were intentionally not started."
        return 0
    fi

    # Stage 5 is split into an engine install and a separately journaled,
    # credential-bearing role/database provisioning operation. The latter is
    # never repeated blindly on resume: its saved completion is cross-checked
    # against the live PostgreSQL catalogs before Stage 6 is allowed to start.
    section "STAGE 5 — POSTGRESQL / POSTGIS"
    prepare_database
    load_installer_configuration
    if installer_stage_completed "database-provision"; then
        log "Database provisioning is already journaled as complete; verifying the live role, database, ownership, and privileges before continuing."
        verify_database_provisioning_state
    elif database_provisioning_state_matches; then
        # The encrypted password is persisted before either SQL object is
        # created. If the process was interrupted after both objects were
        # created but before stage completion was journaled, verify the live
        # catalog state and safely reconcile the journal without re-creating
        # or altering either object.
        log "Both SANA database objects already match the accepted role/ownership contract; reconciling an interrupted Stage 5 completion."
        begin_stage "database-provision"
        complete_stage "database-provision"
    else
        prepare_database_provision
    fi

    # Stage 6 performs the Java preflight/install, persistent resumable
    # Traccar download, checksum verification, service activation, first-user
    # registration (or existing-admin verification), and authenticated API
    # checks. A failed/interrupted download can be resumed by re-running this
    # same no-argument entry point.
    section "STAGE 6 — TRACCAR"
    prepare_traccar

    section "AUTOMATIC INSTALLER RESULT"
    log "Automatic bootstrap through official Stage 6 completed successfully."
    log "Official stages 1, 2, 3, 5, and 6 are complete; Python runtime is a partial contribution to official Stage 4."
    log "Traccar $TRACCAR_VERSION is active and its administrator credentials were verified against the local API."
    log "SANA application release, release-local backend dependencies, Nginx, domain/SSL, firewall changes, and SANA application activation remain deferred to their later dedicated stages."
    log "Node.js is a frontend build-time dependency and is not installed on this target server; the release build must provide the built frontend artifacts."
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
        --install-python-runtime|--prepare-release-venv|--prepare-system|--plan-system-prerequisites|--plan-service-filesystem|--prepare-service-filesystem|--plan-database|--prepare-database|--plan-database-provision|--prepare-database-provision|--plan-traccar|--prepare-traccar|--refresh-package-index|--ensure-package-index|--plan-dependencies|--plan-python-runtime|--check-encryption)
            initialize_run_context
            ;;
    esac

    case "$1" in
        --help|-h)
            usage
            ;;
        --initialize-installation)
            initialize_installation install
            ;;
        --adopt-installation)
            initialize_installation adopt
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
        --check-encryption)
            check_encryption_support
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
        --plan-service-filesystem)
            plan_service_filesystem
            ;;
        --prepare-service-filesystem)
            prepare_service_filesystem
            ;;
        --plan-database)
            plan_database
            ;;
        --prepare-database)
            prepare_database
            ;;
        --plan-database-provision)
            plan_database_provision
            ;;
        --prepare-database-provision)
            prepare_database_provision
            ;;
        --plan-traccar)
            plan_traccar
            ;;
        --prepare-traccar)
            prepare_traccar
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
\\n'/; }"
        die "Active Java major does not match the Traccar manifest."
    fi
    log "Active Java major ${java_detected_major} matches the Traccar manifest."
    if [[ -f "$TRACCAR_ROOT/tracker-server.jar" ]]; then
        local installed_version
        installed_version="$(unzip -p "$TRACCAR_ROOT/tracker-server.jar" META-INF/MANIFEST.MF 2>/dev/null | tr -d '\r' | awk -F': ' '$1=="Implementation-Version"{print $2;exit}')"
        [[ "$installed_version" == "$TRACCAR_VERSION" ]] && install_needed=false
    fi
    if [[ "$install_needed" == true ]]; then
        local workspace archive backup_archive="" config_backup=""
        workspace="$(mktemp -d /run/sana-traccar-credentials-XXXXXXXX)"; ACTIVE_WORK_DIR="$workspace"
        [[ "$TRACCAR_SHA256" =~ ^[a-fA-F0-9]{64}$ ]] || die "Manifest Traccar SHA256 is malformed."
        install -d -m 0700 "$TRACCAR_DOWNLOAD_ROOT"
        archive="$TRACCAR_DOWNLOAD_ROOT/traccar-${TRACCAR_VERSION}-${TRACCAR_SHA256,,}.zip.part"
        download_traccar_archive "$TRACCAR_ASSET_URL" "$archive" || die "Traccar archive download failed; the partial file is preserved for the next run."
        if ! echo "$TRACCAR_SHA256  $archive" | sha256sum --check --status; then
            rm -f -- "$archive" || die "Traccar archive checksum failed and the invalid partial file could not be removed."
            die "Traccar archive SHA256 mismatch; the invalid file was discarded and must be downloaded again."
        fi
        chmod 0600 "$archive"
        local verified_archive="$workspace/$TRACCAR_ASSET"
        mv -- "$archive" "$verified_archive" || die "Could not move the verified Traccar archive into the private installation workspace."
        archive="$verified_archive"
        run_tracked_command unzip -tq "$archive"; run_tracked_command unzip -q "$archive" -d "$workspace"
        [[ -f "$workspace/traccar.run" && ! -L "$workspace/traccar.run" ]] || die "Official Traccar archive lacks traccar.run."
        chmod 0700 "$workspace/traccar.run"
        if [[ -d "$TRACCAR_ROOT" ]]; then
            local stamp
            stamp="$(date -u '+%Y%m%dT%H%M%SZ')"
            install -d -o root -g root -m 0700 /var/backups/sana-installer
            backup_archive="$(mktemp "/var/backups/sana-installer/traccar-${TRACCAR_INSTALLED_VERSION:-existing}-$stamp-XXXXXXXX")"
            TRACCAR_ROLLBACK_ACTIVE=true
            TRACCAR_EXISTING_INSTALL_ACTIVE=true
            TRACCAR_ROLLBACK_WAS_ENABLED="$(systemctl is-enabled traccar.service 2>/dev/null || true)"
            TRACCAR_ROLLBACK_WAS_ACTIVE="$(systemctl is-active traccar.service 2>/dev/null || true)"
            run_tracked_command systemctl stop traccar.service
            run_tracked_command tar -C /opt -czf "$backup_archive" traccar
            chmod 0600 "$backup_archive"
            local backup_listing="$workspace/traccar-backup-list"
            tar -tzf "$backup_archive" > "$backup_listing" ||
                die "Traccar backup archive could not be read back."
            grep -Fxq 'traccar/tracker-server.jar' "$backup_listing" ||
                die "Traccar backup archive failed content verification."
            grep -Fxq 'traccar/conf/traccar.xml' "$backup_listing" ||
                die "Traccar backup archive does not contain its existing configuration."
            config_backup="$workspace/traccar.xml"
            cp -a -- "$TRACCAR_ROOT/conf/traccar.xml" "$config_backup"
            chmod 0600 "$config_backup"
            TRACCAR_ROLLBACK_ARCHIVE="$backup_archive"
            TRACCAR_ROLLBACK_UNIT_PATH="$(systemctl show -p FragmentPath --value traccar.service 2>/dev/null || true)"
            [[ "$TRACCAR_ROLLBACK_UNIT_PATH" == /etc/systemd/system/* || "$TRACCAR_ROLLBACK_UNIT_PATH" == /lib/systemd/system/* || "$TRACCAR_ROLLBACK_UNIT_PATH" == /usr/lib/systemd/system/* ]] ||
                die "Could not safely identify the existing Traccar systemd unit for rollback."
            if [[ -L "$TRACCAR_ROLLBACK_UNIT_PATH" ]]; then
                TRACCAR_ROLLBACK_UNIT_LINK="$(readlink -- "$TRACCAR_ROLLBACK_UNIT_PATH")"
            fi
            TRACCAR_ROLLBACK_UNIT_TARGET="$(readlink -f -- "$TRACCAR_ROLLBACK_UNIT_PATH")"
            [[ "$TRACCAR_ROLLBACK_UNIT_TARGET" == /etc/systemd/system/* ||
               "$TRACCAR_ROLLBACK_UNIT_TARGET" == /lib/systemd/system/* ||
               "$TRACCAR_ROLLBACK_UNIT_TARGET" == /usr/lib/systemd/system/* ||
               "$TRACCAR_ROLLBACK_UNIT_TARGET" == /opt/traccar/* ]] ||
                die "The existing Traccar systemd unit resolves outside approved rollback paths."
            [[ -f "$TRACCAR_ROLLBACK_UNIT_TARGET" && ! -L "$TRACCAR_ROLLBACK_UNIT_TARGET" ]] ||
                die "The existing Traccar systemd unit target is not a regular file."
            TRACCAR_ROLLBACK_UNIT_BACKUP="$backup_archive.unit"
            cp -a -- "$TRACCAR_ROLLBACK_UNIT_TARGET" "$TRACCAR_ROLLBACK_UNIT_BACKUP"
            cmp -s -- "$TRACCAR_ROLLBACK_UNIT_TARGET" "$TRACCAR_ROLLBACK_UNIT_BACKUP" ||
                die "Traccar systemd unit backup failed verification."
        fi
        if [[ ! -d "$TRACCAR_ROOT" ]]; then
            TRACCAR_FRESH_INSTALL_ACTIVE=true
        fi
        if ! run_tracked_command "$workspace/traccar.run"; then
            rollback_traccar_installation || true
            die "Official Traccar installer failed."
        fi
        [[ -z "$config_backup" ]] || cp -a "$config_backup" "$TRACCAR_ROOT/conf/traccar.xml"
        local actual_version
        actual_version="$(unzip -p "$TRACCAR_ROOT/tracker-server.jar" META-INF/MANIFEST.MF 2>/dev/null | tr -d '\r' | awk -F': ' '$1=="Implementation-Version"{print $2;exit}')"
        if [[ "$actual_version" != "$TRACCAR_VERSION" ]]; then
            rollback_traccar_installation || true
            die "Installed Traccar version differs from the selected SANA manifest."
        fi
        rm -rf --one-file-system "$workspace"; ACTIVE_WORK_DIR=""
    fi
    [[ -f /etc/systemd/system/traccar.service || -f /lib/systemd/system/traccar.service || -f /usr/lib/systemd/system/traccar.service ]] || die "Traccar systemd service unit is missing."
    run_tracked_command systemctl daemon-reload; run_tracked_command systemctl enable --now traccar.service
    systemctl is-active --quiet traccar.service || die "Traccar service is not active."
    local attempt api_code=""
    for ((attempt=1; attempt<=30; attempt++)); do
        api_code="$(curl --silent --output /dev/null --write-out '%{http_code}' --connect-timeout 2 --max-time 5 "http://127.0.0.1:$TRACCAR_PORT/api/server" 2>/dev/null || true)"
        [[ "$api_code" == 200 ]] && break; sleep 2
    done
    [[ "$api_code" == 200 ]] || die "Traccar local API did not become ready."
    configure_traccar_admin
    local listener_report
    if command_exists ss; then
        listener_report="$(ss -H -lntp "sport = :$TRACCAR_PORT" 2>/dev/null || true)"
    else
        listener_report=""
        warn "The ss command is unavailable; the actual Traccar API bind address could not be audited."
    fi
    if [[ -n "$listener_report" ]] && grep -Eq '0\.0\.0\.0:|\[::\]:' <<< "$listener_report"; then
        warn "Traccar API listener on port $TRACCAR_PORT is bound to a wildcard address. Existing Traccar bind configuration was preserved; restrict access using the host's existing network/firewall policy."
    elif [[ -n "$listener_report" ]] && ! grep -Eq '127\.0\.0\.1:|\[::1\]:' <<< "$listener_report"; then
        warn "Could not confirm that the Traccar API listener is loopback-only. Existing Traccar configuration was preserved."
    fi
    complete_stage "traccar"
    TRACCAR_ROLLBACK_ACTIVE=false
    TRACCAR_EXISTING_INSTALL_ACTIVE=false
    TRACCAR_FRESH_INSTALL_ACTIVE=false
    log "Traccar $TRACCAR_VERSION is running; its administrator credentials were verified through the API."
    log "Traccar database, data files, and device protocol ports remain under Traccar control."
}

run_postgres_sql_file() {
    # The SQL file contains the database password and is deliberately mode 0600
    # inside a root-only workspace. Root opens it and streams bytes over stdin;
    # psql runs as postgres but never needs pathname access to the private file.
    local db_port="$1" sql_file="$2"
    run_tracked_command bash -o pipefail -c '
        cat -- "$1" | runuser -u postgres -- psql \
            --no-psqlrc --no-password --host=/var/run/postgresql \
            --username=postgres --quiet --set=ON_ERROR_STOP=1 \
            --port="$2" --dbname=postgres
    ' _ "$sql_file" "$db_port"
}

prepare_database_provision() {
    begin_stage "database-provision"
    plan_database_provision
    local db_port="${POSTGRES_PORT:-5432}" password confirmation workspace existence role_exists database_exists verification
    [[ -n "$db_port" ]] || db_port=5432
    IFS= read -r -s -p "New PostgreSQL password for SANA role (input hidden): " password < /dev/tty ||
        die "Could not read the PostgreSQL password from the terminal."
    printf '\n' > /dev/tty
    IFS= read -r -s -p "Confirm PostgreSQL password: " confirmation < /dev/tty ||
        die "Could not read the PostgreSQL password confirmation."
    printf '\n' > /dev/tty
    [[ -n "$password" && "$password" == "$confirmation" ]] ||
        die "Password is empty or confirmation does not match; no database changes were made."
    (( ${#password} <= 1024 )) || die "Password exceeds the 1024-character limit."
    workspace="$(mktemp -d /run/sana-db-provision-XXXXXXXX)"
    ACTIVE_WORK_DIR="$workspace"
    chmod 0700 "$workspace"
    install -o root -g root -m 0600 /dev/null "$workspace/password"
    printf '%s' "$password" > "$workspace/password"
    unset password confirmation
    python3 - "$workspace" "$SANA_DB_USER" "$SANA_DB_NAME" <<'PY'
import os
import secrets
import sys
from pathlib import Path
workspace = Path(sys.argv[1])
role, database = sys.argv[2:]
password = (workspace / "password").read_text(encoding="utf-8")
delimiter = "$sana_" + secrets.token_hex(16) + "$"
while delimiter in password:
    delimiter = "$sana_" + secrets.token_hex(16) + "$"
role_sql = '"' + role.replace('"', '""') + '"'
database_sql = '"' + database.replace('"', '""') + '"'
(workspace / "role.sql").write_text(
    f"CREATE ROLE {role_sql} WITH LOGIN SUPERUSER PASSWORD {delimiter}{password}{delimiter};\n",
    encoding="utf-8",
)
(workspace / "database.sql").write_text(
    f"CREATE DATABASE {database_sql} OWNER {role_sql};\n",
    encoding="utf-8",
)
for path in workspace.iterdir():
    os.chown(path, 0, 0)
    os.chmod(path, 0o600)
PY
    run_metadata_manager store-db-password install '{}' "$workspace/password"
    existence="$(runuser -u postgres -- psql --no-psqlrc --no-password --host=/var/run/postgresql --username=postgres --quiet --tuples-only --no-align --field-separator='|' --port="$db_port" --dbname=postgres --command="SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$SANA_DB_USER')::text || '|' || EXISTS (SELECT 1 FROM pg_database WHERE datname = '$SANA_DB_NAME')::text;")" ||
        die "Could not recheck PostgreSQL role/database before creation."
    IFS='|' read -r role_exists database_exists <<< "$existence"
    [[ "$role_exists" == "false" && "$database_exists" == "false" ]] ||
        die "Target role or database appeared during provisioning; stopped without modifying either resource."
    log "Creating the new SANA PostgreSQL role with LOGIN and SUPERUSER."
    if ! run_postgres_sql_file "$db_port" "$workspace/role.sql" >"$workspace/role-create.log" 2>&1; then
        chmod 0600 "$workspace/role-create.log"
        die "PostgreSQL role creation failed; SQL output was kept out of installer logs."
    fi
    chmod 0600 "$workspace/role-create.log"
    log "Creating the SANA database with the new role as owner."
    if ! run_postgres_sql_file "$db_port" "$workspace/database.sql" >"$workspace/database-create.log" 2>&1; then
        chmod 0600 "$workspace/database-create.log"
        existence="$(runuser -u postgres -- psql --no-psqlrc --no-password --host=/var/run/postgresql --username=postgres --quiet --tuples-only --no-align --field-separator='|' --port="$db_port" --dbname=postgres --command="SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$SANA_DB_USER')::text || '|' || EXISTS (SELECT 1 FROM pg_database WHERE datname = '$SANA_DB_NAME')::text;" 2>/dev/null || true)"
        IFS='|' read -r role_exists database_exists <<< "$existence"
        if [[ "$role_exists" == "true" && "$database_exists" == "false" ]]; then
            warn "Database creation failed; attempting to roll back the role created by this run."
            if ! run_tracked_command runuser -u postgres -- psql --no-psqlrc --no-password --host=/var/run/postgresql --username=postgres --quiet --set=ON_ERROR_STOP=1 --port="$db_port" --dbname=postgres --command="DROP ROLE \"$SANA_DB_USER\";"; then
                warn "The role could not be rolled back safely; manual inspection is required."
            fi
        else
            warn "Database creation failed and the target state changed; existing resources were left untouched."
        fi
        die "SANA database creation failed."
    fi
    chmod 0600 "$workspace/database-create.log"
    verification="$(runuser -u postgres -- psql --no-psqlrc --no-password --host=/var/run/postgresql --username=postgres --quiet --tuples-only --no-align --field-separator='|' --port="$db_port" --dbname=postgres --command="SELECT r.rolcanlogin::text || '|' || r.rolsuper::text || '|' || (d.datdba = r.oid)::text FROM pg_roles r CROSS JOIN pg_database d WHERE r.rolname = '$SANA_DB_USER' AND d.datname = '$SANA_DB_NAME';")" ||
        die "Could not verify the newly created SANA role and database."
    [[ "$verification" == "true|true|true" ]] ||
        die "PostgreSQL role/database verification failed; no automatic changes were made."
    rm -rf --one-file-system -- "$workspace"
    ACTIVE_WORK_DIR=""
    complete_stage "database-provision"
    log "SANA PostgreSQL role and database were created and verified. The role currently has SUPERUSER privileges."
}

prepare_database() {
    begin_stage "database-engine"
    plan_database
    local simulation package installed_version
    if (( ${#DATABASE_MISSING_PACKAGES[@]} )); then
        check_apt_locks_free
        simulation="$(apt-get -s --no-install-recommends --no-upgrade --no-remove install "${DATABASE_MISSING_PACKAGES[@]}" 2>&1)" || die "Final APT simulation failed."
        if grep -q '^Remv ' <<< "$simulation" || grep -Eq '^Inst [^ ]+ \[' <<< "$simulation"; then die "APT proposed removals/upgrades; blocked."; fi
        log "Installing missing PostgreSQL/PostGIS packages only. Ubuntu package scripts may create/start a default cluster."
        run_tracked_command env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --no-upgrade --no-remove "${DATABASE_MISSING_PACKAGES[@]}"
    fi
    for package in "${DATABASE_PACKAGES[@]}"; do
        [[ "$(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true)" == installed ]] || die "Package verification failed: $package"
        if [[ "$package" == *-postgis-3* ]]; then
            installed_version="$(dpkg-query -W -f='${Version}' "$package" 2>/dev/null)" ||
                die "Could not read installed version for $package."
            validate_postgis_package_version "$package" "$installed_version" "post-install"
        fi
    done
    command_exists pg_lsclusters || die "pg_lsclusters unavailable after installation."
    complete_stage "database-engine"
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
    begin_stage "system-prerequisites"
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
        run_tracked_command env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --no-upgrade --no-remove "${missing_packages[@]}"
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
    complete_stage "system-prerequisites"
}

filesystem_require_tools() {
    local tool
    for tool in getent groupadd useradd id stat install passwd; do
        command_exists "$tool" || die "Required filesystem/account-management command '$tool' is unavailable."
    done
    [[ -x /usr/sbin/nologin ]] || die "The expected non-interactive service shell /usr/sbin/nologin is unavailable."
}

read_service_group_gid() {
    local entry gid
    entry="$(getent group "$SERVICE_GROUP" || true)"
    [[ -n "$entry" ]] || return 1
    IFS=: read -r _ _ gid _ <<< "$entry"
    [[ "$gid" =~ ^[0-9]+$ ]] || die "The existing '$SERVICE_GROUP' group has an invalid GID."
    (( gid < 1000 )) || die "The existing '$SERVICE_GROUP' group is not a system group (GID must be below 1000); refusing to adopt it."
    printf '%s\n' "$gid"
}

validate_service_user() {
    local expected_gid="$1" entry uid gid home shell password_status
    entry="$(getent passwd "$SERVICE_USER" || true)"
    [[ -n "$entry" ]] || return 1
    IFS=: read -r _ _ uid gid _ home shell <<< "$entry"
    [[ "$uid" =~ ^[0-9]+$ && "$gid" =~ ^[0-9]+$ ]] ||
        die "The existing '$SERVICE_USER' account has invalid numeric identifiers."
    (( uid < 1000 )) ||
        die "The existing '$SERVICE_USER' account is not a system account (UID must be below 1000); refusing to adopt it."
    [[ "$gid" == "$expected_gid" ]] ||
        die "The existing '$SERVICE_USER' account does not use the '$SERVICE_GROUP' primary group."
    [[ "$home" == "$SERVICE_HOME" ]] ||
        die "The existing '$SERVICE_USER' account has an unexpected home directory; refusing to modify it."
    [[ "$shell" == "/usr/sbin/nologin" ]] ||
        die "The existing '$SERVICE_USER' account does not use /usr/sbin/nologin; refusing to modify it."
    password_status="$(passwd -S "$SERVICE_USER" 2>/dev/null | awk '{print $2}')"
    [[ "$password_status" == "L" || "$password_status" == "LK" ]] ||
        die "The existing '$SERVICE_USER' account is not password-locked; refusing to adopt an interactive account."
    printf 'VALID               user %s (uid %s, locked, nologin)\n' "$SERVICE_USER" "$uid"
}

inspect_service_directory() {
    local path="$1" expected_uid="$2" expected_gid="$3" expected_mode="$4"
    if [[ -L "$path" ]]; then
        die "Managed SANA directory is a symlink: $path. No ownership or permission changes were made."
    fi
    if [[ ! -e "$path" ]]; then
        printf 'PLANNED             create %s (uid:gid %s:%s, mode %s)\n' "$path" "$expected_uid" "$expected_gid" "$expected_mode"
        return 0
    fi
    [[ -d "$path" ]] || die "Managed SANA path exists but is not a directory: $path"
    local actual
    actual="$(stat -c '%u:%g:%a' -- "$path")"
    [[ "$actual" == "$expected_uid:$expected_gid:$expected_mode" ]] ||
        die "Existing directory $path has uid:gid:mode $actual; expected $expected_uid:$expected_gid:$expected_mode. Refusing recursive or implicit ownership/permission changes."
    printf 'VALID               %s (uid:gid %s, mode %s)\n' "$path" "$expected_uid:$expected_gid" "$expected_mode"
}

plan_service_filesystem() {
    section "SERVICE ACCOUNT AND FILESYSTEM PLAN — STAGE 3"
    [[ "$EUID" -eq 0 ]] || die "Run this planning command with sudo/root."
    filesystem_require_tools

    local group_gid service_uid path
    if group_gid="$(read_service_group_gid)"; then
        printf 'VALID               system group %s (gid %s)\n' "$SERVICE_GROUP" "$group_gid"
    else
        printf 'PLANNED             create system group %s\n' "$SERVICE_GROUP"
        group_gid=""
    fi

    if [[ -n "$group_gid" ]]; then
        if validate_service_user "$group_gid"; then
            service_uid="$(id -u "$SERVICE_USER")"
        else
            printf 'PLANNED             create locked system user %s (group %s, shell /usr/sbin/nologin)\n' "$SERVICE_USER" "$SERVICE_GROUP"
            service_uid=""
        fi
    else
        if getent passwd "$SERVICE_USER" >/dev/null 2>&1; then
            die "The '$SERVICE_USER' user exists but its required '$SERVICE_GROUP' group is missing; refusing to infer or repair account ownership."
        fi
        printf 'PLANNED             create locked system user %s (group %s, shell /usr/sbin/nologin)\n' "$SERVICE_USER" "$SERVICE_GROUP"
        service_uid=""
    fi

    inspect_service_directory "$APP_ROOT" 0 0 755
    if [[ -n "$group_gid" ]]; then
        inspect_service_directory "$APP_ROOT/releases" 0 "$group_gid" 750
        inspect_service_directory "$APP_ROOT/runtimes" 0 "$group_gid" 750
        inspect_service_directory "$APP_ROOT/.staging" 0 "$group_gid" 750
    else
        for path in "$APP_ROOT/releases" "$APP_ROOT/runtimes" "$APP_ROOT/.staging"; do
            if [[ -e "$path" || -L "$path" ]]; then
                die "Cannot validate existing SANA directory $path until the service group is established."
            fi
            printf 'PLANNED             create %s (root:%s, mode 750)\n' "$path" "$SERVICE_GROUP"
        done
    fi
    if [[ -n "$service_uid" ]]; then
        inspect_service_directory "$DATA_ROOT" "$service_uid" "$group_gid" 750
        inspect_service_directory "$SERVICE_LOG_ROOT" "$service_uid" "$group_gid" 750
    else
        for path in "$DATA_ROOT" "$SERVICE_LOG_ROOT"; do
            if [[ -e "$path" || -L "$path" ]]; then
                die "Cannot validate existing SANA directory $path until the service account is established."
            fi
            printf 'PLANNED             create %s (%s:%s, mode 750)\n' "$path" "$SERVICE_USER" "$SERVICE_GROUP"
        done
    fi
    log "Filesystem plan passed. This command made no account, directory, ownership, or permission changes."
}

ensure_service_account() {
    local group_gid
    if ! group_gid="$(read_service_group_gid)"; then
        log "Creating the dedicated SANA system group."
        run_tracked_command groupadd --system "$SERVICE_GROUP"
        group_gid="$(read_service_group_gid)" || die "The SANA system group was not created successfully."
    fi

    if ! getent passwd "$SERVICE_USER" >/dev/null 2>&1; then
        log "Creating the locked, non-login SANA service account."
        run_tracked_command useradd --system --gid "$group_gid" --home-dir "$SERVICE_HOME" --no-create-home --shell /usr/sbin/nologin --password '!' --comment "SANA service account" "$SERVICE_USER"
    fi
    validate_service_user "$group_gid" || die "The SANA service account could not be verified after creation."
}

ensure_service_directory() {
    local path="$1" owner="$2" group="$3" expected_uid="$4" expected_gid="$5" mode="$6"
    if [[ ! -e "$path" && ! -L "$path" ]]; then
        log "Creating managed directory $path."
        run_tracked_command install -d -o "$owner" -g "$group" -m "$mode" -- "$path"
    fi
    inspect_service_directory "$path" "$expected_uid" "$expected_gid" "$mode"
}

prepare_service_filesystem() {
    begin_stage "service-filesystem"
    section "SERVICE ACCOUNT AND FILESYSTEM — STAGE 3"
    [[ "$EUID" -eq 0 ]] || die "Run filesystem preparation with sudo/root."
    filesystem_require_tools

    # Preflight every managed path before creating the account or any directory.
    plan_service_filesystem
    ensure_service_account
    local service_uid service_gid
    service_uid="$(id -u "$SERVICE_USER")"
    service_gid="$(getent group "$SERVICE_GROUP" | awk -F: '{print $3}')"

    ensure_service_directory "$APP_ROOT" root root 0 0 755
    ensure_service_directory "$APP_ROOT/releases" root "$SERVICE_GROUP" 0 "$service_gid" 750
    ensure_service_directory "$APP_ROOT/runtimes" root "$SERVICE_GROUP" 0 "$service_gid" 750
    ensure_service_directory "$APP_ROOT/.staging" root "$SERVICE_GROUP" 0 "$service_gid" 750
    ensure_service_directory "$DATA_ROOT" "$SERVICE_USER" "$SERVICE_GROUP" "$service_uid" "$service_gid" 750
    ensure_service_directory "$SERVICE_LOG_ROOT" "$SERVICE_USER" "$SERVICE_GROUP" "$service_uid" "$service_gid" 750

    section "STAGE 3 VERIFICATION"
    [[ "$(id -g "$SERVICE_USER")" == "$service_gid" ]] ||
        die "SANA service account primary group verification failed."
    [[ "$(getent passwd "$SERVICE_USER" | awk -F: '{print $6 ":" $7}')" == "$SERVICE_HOME:/usr/sbin/nologin" ]] ||
        die "SANA service account home/shell verification failed."
    log "SANA service account is locked, non-login, and uses its dedicated system group."
    log "Release/runtime directories are root-owned and readable only by root and the SANA service group."
    log "Persistent data and service logs are writable only by the SANA service account."
    log "Existing paths were validated in place; no recursive chown/chmod was performed."
    log "Traccar account, files, directories, services, ports, and database were not changed."
    complete_stage "service-filesystem"
}

run_read_only_check() {
    load_installer_configuration

    local os_name="unknown"
    local os_version="unknown"
    local db_name="${SANA_DB_NAME:-$DEFAULT_DB_NAME}"
    local db_role="${SANA_DB_USER:-$DEFAULT_DB_ROLE}"
    local db_port="${POSTGRES_PORT:-}"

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
    printf 'Expected DB port   %s\n' "${db_port:-default}"
    run_postgres_diagnostics "$db_name" "$db_role" "$db_port"

    section "LISTENING TCP PORTS"
    if command_exists ss; then
        ss -lntp 2>/dev/null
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

    # Reconcile the complete metadata set before trusting any saved progress.
    # The stages below are deliberately idempotent: on every invocation we
    # re-check host reality and safely re-run a stage whose prior completion
    # cannot be proven from both State and the host.
    if ! has_installer_metadata; then
        if detect_sana_installation_footprint; then
            log "An existing manual SANA/Traccar footprint was detected; explicit adoption is required."
            initialize_installation adopt true
        else
            log "No existing SANA/Traccar footprint was detected; starting the accepted fresh-install flow."
            initialize_installation install true
        fi
    fi
    # Reconcile the accepted metadata set before trusting any saved progress.
    run_metadata_manager reconcile
    [[ -f "$CONFIG_FILE" && -f "$SECRETS_FILE" && -f "$STATE_FILE" ]] ||
        die "Installer metadata could not be initialized or recovered safely. No installation stages were started."
    load_installer_configuration
    section "RECOVERY / RESUME ASSESSMENT"
    run_metadata_manager status
    log "The installer will verify actual host state and safely re-run incomplete or unverified bootstrap stages; completed stages are not blindly trusted."

    begin_stage "host-diagnostics"
    check_dependencies
    run_read_only_check
    complete_stage "host-diagnostics"

    section "STAGE 1 RESULT"
    log "Official Stage 1 completed: read-only host diagnostics and Release Manifest audit passed and were journaled."
    log "No APT indexes, packages, services, firewall rules, or databases were changed in Stage 1."

    # Stage 2 installs only the explicitly approved base tools and Python
    # source-build prerequisites. It never installs product components.
    prepare_system

    # Official Stage 3 creates and validates the locked service account and
    # filesystem layout before any application runtime is published.
    prepare_service_filesystem

    section "STAGE 4 — ISOLATED PYTHON RUNTIME"
    install_python_runtime

    # The disposable CI integration test exercises the real automatic
    # bootstrap through Python compilation, then stops before provisioning
    # PostgreSQL/Traccar. This guard is inert outside GitHub Actions.
    if [[ "${GITHUB_ACTIONS:-}" == "true" &&
          "${SANA_INSTALLER_CI_TEST_STOP_AFTER_STAGE:-}" == "python-runtime" ]]; then
        log "CI test stop requested after Python runtime; product stages 5 and 6 were intentionally not started."
        return 0
    fi

    # Stage 5 is split into an engine install and a separately journaled,
    # credential-bearing role/database provisioning operation. The latter is
    # never repeated blindly on resume: its saved completion is cross-checked
    # against the live PostgreSQL catalogs before Stage 6 is allowed to start.
    section "STAGE 5 — POSTGRESQL / POSTGIS"
    prepare_database
    load_installer_configuration
    if installer_stage_completed "database-provision"; then
        log "Database provisioning is already journaled as complete; verifying the live role, database, ownership, and privileges before continuing."
        verify_database_provisioning_state
    elif database_provisioning_state_matches; then
        # The encrypted password is persisted before either SQL object is
        # created. If the process was interrupted after both objects were
        # created but before stage completion was journaled, verify the live
        # catalog state and safely reconcile the journal without re-creating
        # or altering either object.
        log "Both SANA database objects already match the accepted role/ownership contract; reconciling an interrupted Stage 5 completion."
        begin_stage "database-provision"
        complete_stage "database-provision"
    else
        prepare_database_provision
    fi

    # Stage 6 performs the Java preflight/install, persistent resumable
    # Traccar download, checksum verification, service activation, first-user
    # registration (or existing-admin verification), and authenticated API
    # checks. A failed/interrupted download can be resumed by re-running this
    # same no-argument entry point.
    section "STAGE 6 — TRACCAR"
    prepare_traccar

    section "AUTOMATIC INSTALLER RESULT"
    log "Automatic bootstrap through official Stage 6 completed successfully."
    log "Official stages 1, 2, 3, 5, and 6 are complete; Python runtime is a partial contribution to official Stage 4."
    log "Traccar $TRACCAR_VERSION is active and its administrator credentials were verified against the local API."
    log "SANA application release, release-local backend dependencies, Nginx, domain/SSL, firewall changes, and SANA application activation remain deferred to their later dedicated stages."
    log "Node.js is a frontend build-time dependency and is not installed on this target server; the release build must provide the built frontend artifacts."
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
        --install-python-runtime|--prepare-release-venv|--prepare-system|--plan-system-prerequisites|--plan-service-filesystem|--prepare-service-filesystem|--plan-database|--prepare-database|--plan-database-provision|--prepare-database-provision|--plan-traccar|--prepare-traccar|--refresh-package-index|--ensure-package-index|--plan-dependencies|--plan-python-runtime|--check-encryption)
            initialize_run_context
            ;;
    esac

    case "$1" in
        --help|-h)
            usage
            ;;
        --initialize-installation)
            initialize_installation install
            ;;
        --adopt-installation)
            initialize_installation adopt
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
        --check-encryption)
            check_encryption_support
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
        --plan-service-filesystem)
            plan_service_filesystem
            ;;
        --prepare-service-filesystem)
            prepare_service_filesystem
            ;;
        --plan-database)
            plan_database
            ;;
        --prepare-database)
            prepare_database
            ;;
        --plan-database-provision)
            plan_database_provision
            ;;
        --prepare-database-provision)
            prepare_database_provision
            ;;
        --plan-traccar)
            plan_traccar
            ;;
        --prepare-traccar)
            prepare_traccar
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

main "$@"    java_version="$(java -version 2>&1 || true)"
    java_detected_major="$(java_major_from_version_output "$java_version" || true)"
    if [[ "$java_detected_major" != "$TRACCAR_JAVA_MAJOR" ]]; then
        log "Traccar Manifest requires Java major: ${TRACCAR_JAVA_MAJOR}"
        log "Detected active Java major: ${java_detected_major:-unrecognized}"
        log "Active Java executable: $(command -v java 2>/dev/null || true) -> $(readlink -f "$(command -v java 2>/dev/null)" 2>/dev/null || true)"
        log "Active Java version output: ${java_version//$'\n'/; }"
        die "Active Java major does not match the Traccar manifest."
    fi
    log "Active Java major ${java_detected_major} matches the Traccar manifest."
    if [[ -f "$TRACCAR_ROOT/tracker-server.jar" ]]; then
        local installed_version
        installed_version="$(unzip -p "$TRACCAR_ROOT/tracker-server.jar" META-INF/MANIFEST.MF 2>/dev/null | tr -d '\r' | awk -F': ' '$1=="Implementation-Version"{print $2;exit}')"
        [[ "$installed_version" == "$TRACCAR_VERSION" ]] && install_needed=false
    fi
    if [[ "$install_needed" == true ]]; then
        local workspace archive backup_archive="" config_backup=""
        workspace="$(mktemp -d /run/sana-traccar-credentials-XXXXXXXX)"; ACTIVE_WORK_DIR="$workspace"
        [[ "$TRACCAR_SHA256" =~ ^[a-fA-F0-9]{64}$ ]] || die "Manifest Traccar SHA256 is malformed."
        install -d -m 0700 "$TRACCAR_DOWNLOAD_ROOT"
        archive="$TRACCAR_DOWNLOAD_ROOT/traccar-${TRACCAR_VERSION}-${TRACCAR_SHA256,,}.zip.part"
        download_traccar_archive "$TRACCAR_ASSET_URL" "$archive" || die "Traccar archive download failed; the partial file is preserved for the next run."
        if ! echo "$TRACCAR_SHA256  $archive" | sha256sum --check --status; then
            rm -f -- "$archive" || die "Traccar archive checksum failed and the invalid partial file could not be removed."
            die "Traccar archive SHA256 mismatch; the invalid file was discarded and must be downloaded again."
        fi
        chmod 0600 "$archive"
        local verified_archive="$workspace/$TRACCAR_ASSET"
        mv -- "$archive" "$verified_archive" || die "Could not move the verified Traccar archive into the private installation workspace."
        archive="$verified_archive"
        run_tracked_command unzip -tq "$archive"; run_tracked_command unzip -q "$archive" -d "$workspace"
        [[ -f "$workspace/traccar.run" && ! -L "$workspace/traccar.run" ]] || die "Official Traccar archive lacks traccar.run."
        chmod 0700 "$workspace/traccar.run"
        if [[ -d "$TRACCAR_ROOT" ]]; then
            local stamp
            stamp="$(date -u '+%Y%m%dT%H%M%SZ')"
            install -d -o root -g root -m 0700 /var/backups/sana-installer
            backup_archive="$(mktemp "/var/backups/sana-installer/traccar-${TRACCAR_INSTALLED_VERSION:-existing}-$stamp-XXXXXXXX")"
            TRACCAR_ROLLBACK_ACTIVE=true
            TRACCAR_EXISTING_INSTALL_ACTIVE=true
            TRACCAR_ROLLBACK_WAS_ENABLED="$(systemctl is-enabled traccar.service 2>/dev/null || true)"
            TRACCAR_ROLLBACK_WAS_ACTIVE="$(systemctl is-active traccar.service 2>/dev/null || true)"
            run_tracked_command systemctl stop traccar.service
            run_tracked_command tar -C /opt -czf "$backup_archive" traccar
            chmod 0600 "$backup_archive"
            local backup_listing="$workspace/traccar-backup-list"
            tar -tzf "$backup_archive" > "$backup_listing" ||
                die "Traccar backup archive could not be read back."
            grep -Fxq 'traccar/tracker-server.jar' "$backup_listing" ||
                die "Traccar backup archive failed content verification."
            grep -Fxq 'traccar/conf/traccar.xml' "$backup_listing" ||
                die "Traccar backup archive does not contain its existing configuration."
            config_backup="$workspace/traccar.xml"
            cp -a -- "$TRACCAR_ROOT/conf/traccar.xml" "$config_backup"
            chmod 0600 "$config_backup"
            TRACCAR_ROLLBACK_ARCHIVE="$backup_archive"
            TRACCAR_ROLLBACK_UNIT_PATH="$(systemctl show -p FragmentPath --value traccar.service 2>/dev/null || true)"
            [[ "$TRACCAR_ROLLBACK_UNIT_PATH" == /etc/systemd/system/* || "$TRACCAR_ROLLBACK_UNIT_PATH" == /lib/systemd/system/* || "$TRACCAR_ROLLBACK_UNIT_PATH" == /usr/lib/systemd/system/* ]] ||
                die "Could not safely identify the existing Traccar systemd unit for rollback."
            if [[ -L "$TRACCAR_ROLLBACK_UNIT_PATH" ]]; then
                TRACCAR_ROLLBACK_UNIT_LINK="$(readlink -- "$TRACCAR_ROLLBACK_UNIT_PATH")"
            fi
            TRACCAR_ROLLBACK_UNIT_TARGET="$(readlink -f -- "$TRACCAR_ROLLBACK_UNIT_PATH")"
            [[ "$TRACCAR_ROLLBACK_UNIT_TARGET" == /etc/systemd/system/* ||
               "$TRACCAR_ROLLBACK_UNIT_TARGET" == /lib/systemd/system/* ||
               "$TRACCAR_ROLLBACK_UNIT_TARGET" == /usr/lib/systemd/system/* ||
               "$TRACCAR_ROLLBACK_UNIT_TARGET" == /opt/traccar/* ]] ||
                die "The existing Traccar systemd unit resolves outside approved rollback paths."
            [[ -f "$TRACCAR_ROLLBACK_UNIT_TARGET" && ! -L "$TRACCAR_ROLLBACK_UNIT_TARGET" ]] ||
                die "The existing Traccar systemd unit target is not a regular file."
            TRACCAR_ROLLBACK_UNIT_BACKUP="$backup_archive.unit"
            cp -a -- "$TRACCAR_ROLLBACK_UNIT_TARGET" "$TRACCAR_ROLLBACK_UNIT_BACKUP"
            cmp -s -- "$TRACCAR_ROLLBACK_UNIT_TARGET" "$TRACCAR_ROLLBACK_UNIT_BACKUP" ||
                die "Traccar systemd unit backup failed verification."
        fi
        if [[ ! -d "$TRACCAR_ROOT" ]]; then
            TRACCAR_FRESH_INSTALL_ACTIVE=true
        fi
        if ! run_tracked_command "$workspace/traccar.run"; then
            rollback_traccar_installation || true
            die "Official Traccar installer failed."
        fi
        [[ -z "$config_backup" ]] || cp -a "$config_backup" "$TRACCAR_ROOT/conf/traccar.xml"
        local actual_version
        actual_version="$(unzip -p "$TRACCAR_ROOT/tracker-server.jar" META-INF/MANIFEST.MF 2>/dev/null | tr -d '\r' | awk -F': ' '$1=="Implementation-Version"{print $2;exit}')"
        if [[ "$actual_version" != "$TRACCAR_VERSION" ]]; then
            rollback_traccar_installation || true
            die "Installed Traccar version differs from the selected SANA manifest."
        fi
        rm -rf --one-file-system "$workspace"; ACTIVE_WORK_DIR=""
    fi
    [[ -f /etc/systemd/system/traccar.service || -f /lib/systemd/system/traccar.service || -f /usr/lib/systemd/system/traccar.service ]] || die "Traccar systemd service unit is missing."
    run_tracked_command systemctl daemon-reload; run_tracked_command systemctl enable --now traccar.service
    systemctl is-active --quiet traccar.service || die "Traccar service is not active."
    local attempt api_code=""
    for ((attempt=1; attempt<=30; attempt++)); do
        api_code="$(curl --silent --output /dev/null --write-out '%{http_code}' --connect-timeout 2 --max-time 5 "http://127.0.0.1:$TRACCAR_PORT/api/server" 2>/dev/null || true)"
        [[ "$api_code" == 200 ]] && break; sleep 2
    done
    [[ "$api_code" == 200 ]] || die "Traccar local API did not become ready."
    configure_traccar_admin
    local listener_report
    if command_exists ss; then
        listener_report="$(ss -H -lntp "sport = :$TRACCAR_PORT" 2>/dev/null || true)"
    else
        listener_report=""
        warn "The ss command is unavailable; the actual Traccar API bind address could not be audited."
    fi
    if [[ -n "$listener_report" ]] && grep -Eq '0\.0\.0\.0:|\[::\]:' <<< "$listener_report"; then
        warn "Traccar API listener on port $TRACCAR_PORT is bound to a wildcard address. Existing Traccar bind configuration was preserved; restrict access using the host's existing network/firewall policy."
    elif [[ -n "$listener_report" ]] && ! grep -Eq '127\.0\.0\.1:|\[::1\]:' <<< "$listener_report"; then
        warn "Could not confirm that the Traccar API listener is loopback-only. Existing Traccar configuration was preserved."
    fi
    complete_stage "traccar"
    TRACCAR_ROLLBACK_ACTIVE=false
    TRACCAR_EXISTING_INSTALL_ACTIVE=false
    TRACCAR_FRESH_INSTALL_ACTIVE=false
    log "Traccar $TRACCAR_VERSION is running; its administrator credentials were verified through the API."
    log "Traccar database, data files, and device protocol ports remain under Traccar control."
}

run_postgres_sql_file() {
    # The SQL file contains the database password and is deliberately mode 0600
    # inside a root-only workspace. Root opens it and streams bytes over stdin;
    # psql runs as postgres but never needs pathname access to the private file.
    local db_port="$1" sql_file="$2"
    run_tracked_command bash -o pipefail -c '
        cat -- "$1" | runuser -u postgres -- psql \
            --no-psqlrc --no-password --host=/var/run/postgresql \
            --username=postgres --quiet --set=ON_ERROR_STOP=1 \
            --port="$2" --dbname=postgres
    ' _ "$sql_file" "$db_port"
}

prepare_database_provision() {
    begin_stage "database-provision"
    plan_database_provision
    local db_port="${POSTGRES_PORT:-5432}" password confirmation workspace existence role_exists database_exists verification
    [[ -n "$db_port" ]] || db_port=5432
    IFS= read -r -s -p "New PostgreSQL password for SANA role (input hidden): " password < /dev/tty ||
        die "Could not read the PostgreSQL password from the terminal."
    printf '\n' > /dev/tty
    IFS= read -r -s -p "Confirm PostgreSQL password: " confirmation < /dev/tty ||
        die "Could not read the PostgreSQL password confirmation."
    printf '\n' > /dev/tty
    [[ -n "$password" && "$password" == "$confirmation" ]] ||
        die "Password is empty or confirmation does not match; no database changes were made."
    (( ${#password} <= 1024 )) || die "Password exceeds the 1024-character limit."
    workspace="$(mktemp -d /run/sana-db-provision-XXXXXXXX)"
    ACTIVE_WORK_DIR="$workspace"
    chmod 0700 "$workspace"
    install -o root -g root -m 0600 /dev/null "$workspace/password"
    printf '%s' "$password" > "$workspace/password"
    unset password confirmation
    python3 - "$workspace" "$SANA_DB_USER" "$SANA_DB_NAME" <<'PY'
import os
import secrets
import sys
from pathlib import Path
workspace = Path(sys.argv[1])
role, database = sys.argv[2:]
password = (workspace / "password").read_text(encoding="utf-8")
delimiter = "$sana_" + secrets.token_hex(16) + "$"
while delimiter in password:
    delimiter = "$sana_" + secrets.token_hex(16) + "$"
role_sql = '"' + role.replace('"', '""') + '"'
database_sql = '"' + database.replace('"', '""') + '"'
(workspace / "role.sql").write_text(
    f"CREATE ROLE {role_sql} WITH LOGIN SUPERUSER PASSWORD {delimiter}{password}{delimiter};\n",
    encoding="utf-8",
)
(workspace / "database.sql").write_text(
    f"CREATE DATABASE {database_sql} OWNER {role_sql};\n",
    encoding="utf-8",
)
for path in workspace.iterdir():
    os.chown(path, 0, 0)
    os.chmod(path, 0o600)
PY
    run_metadata_manager store-db-password install '{}' "$workspace/password"
    existence="$(runuser -u postgres -- psql --no-psqlrc --no-password --host=/var/run/postgresql --username=postgres --quiet --tuples-only --no-align --field-separator='|' --port="$db_port" --dbname=postgres --command="SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$SANA_DB_USER')::text || '|' || EXISTS (SELECT 1 FROM pg_database WHERE datname = '$SANA_DB_NAME')::text;")" ||
        die "Could not recheck PostgreSQL role/database before creation."
    IFS='|' read -r role_exists database_exists <<< "$existence"
    [[ "$role_exists" == "false" && "$database_exists" == "false" ]] ||
        die "Target role or database appeared during provisioning; stopped without modifying either resource."
    log "Creating the new SANA PostgreSQL role with LOGIN and SUPERUSER."
    if ! run_postgres_sql_file "$db_port" "$workspace/role.sql" >"$workspace/role-create.log" 2>&1; then
        chmod 0600 "$workspace/role-create.log"
        die "PostgreSQL role creation failed; SQL output was kept out of installer logs."
    fi
    chmod 0600 "$workspace/role-create.log"
    log "Creating the SANA database with the new role as owner."
    if ! run_postgres_sql_file "$db_port" "$workspace/database.sql" >"$workspace/database-create.log" 2>&1; then
        chmod 0600 "$workspace/database-create.log"
        existence="$(runuser -u postgres -- psql --no-psqlrc --no-password --host=/var/run/postgresql --username=postgres --quiet --tuples-only --no-align --field-separator='|' --port="$db_port" --dbname=postgres --command="SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$SANA_DB_USER')::text || '|' || EXISTS (SELECT 1 FROM pg_database WHERE datname = '$SANA_DB_NAME')::text;" 2>/dev/null || true)"
        IFS='|' read -r role_exists database_exists <<< "$existence"
        if [[ "$role_exists" == "true" && "$database_exists" == "false" ]]; then
            warn "Database creation failed; attempting to roll back the role created by this run."
            if ! run_tracked_command runuser -u postgres -- psql --no-psqlrc --no-password --host=/var/run/postgresql --username=postgres --quiet --set=ON_ERROR_STOP=1 --port="$db_port" --dbname=postgres --command="DROP ROLE \"$SANA_DB_USER\";"; then
                warn "The role could not be rolled back safely; manual inspection is required."
            fi
        else
            warn "Database creation failed and the target state changed; existing resources were left untouched."
        fi
        die "SANA database creation failed."
    fi
    chmod 0600 "$workspace/database-create.log"
    verification="$(runuser -u postgres -- psql --no-psqlrc --no-password --host=/var/run/postgresql --username=postgres --quiet --tuples-only --no-align --field-separator='|' --port="$db_port" --dbname=postgres --command="SELECT r.rolcanlogin::text || '|' || r.rolsuper::text || '|' || (d.datdba = r.oid)::text FROM pg_roles r CROSS JOIN pg_database d WHERE r.rolname = '$SANA_DB_USER' AND d.datname = '$SANA_DB_NAME';")" ||
        die "Could not verify the newly created SANA role and database."
    [[ "$verification" == "true|true|true" ]] ||
        die "PostgreSQL role/database verification failed; no automatic changes were made."
    rm -rf --one-file-system -- "$workspace"
    ACTIVE_WORK_DIR=""
    complete_stage "database-provision"
    log "SANA PostgreSQL role and database were created and verified. The role currently has SUPERUSER privileges."
}

prepare_database() {
    begin_stage "database-engine"
    plan_database
    local simulation package installed_version
    if (( ${#DATABASE_MISSING_PACKAGES[@]} )); then
        check_apt_locks_free
        simulation="$(apt-get -s --no-install-recommends --no-upgrade --no-remove install "${DATABASE_MISSING_PACKAGES[@]}" 2>&1)" || die "Final APT simulation failed."
        if grep -q '^Remv ' <<< "$simulation" || grep -Eq '^Inst [^ ]+ \[' <<< "$simulation"; then die "APT proposed removals/upgrades; blocked."; fi
        log "Installing missing PostgreSQL/PostGIS packages only. Ubuntu package scripts may create/start a default cluster."
        run_tracked_command env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --no-upgrade --no-remove "${DATABASE_MISSING_PACKAGES[@]}"
    fi
    for package in "${DATABASE_PACKAGES[@]}"; do
        [[ "$(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true)" == installed ]] || die "Package verification failed: $package"
        if [[ "$package" == *-postgis-3* ]]; then
            installed_version="$(dpkg-query -W -f='${Version}' "$package" 2>/dev/null)" ||
                die "Could not read installed version for $package."
            validate_postgis_package_version "$package" "$installed_version" "post-install"
        fi
    done
    command_exists pg_lsclusters || die "pg_lsclusters unavailable after installation."
    complete_stage "database-engine"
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
    begin_stage "system-prerequisites"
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
        run_tracked_command env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --no-upgrade --no-remove "${missing_packages[@]}"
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
    complete_stage "system-prerequisites"
}

filesystem_require_tools() {
    local tool
    for tool in getent groupadd useradd id stat install passwd; do
        command_exists "$tool" || die "Required filesystem/account-management command '$tool' is unavailable."
    done
    [[ -x /usr/sbin/nologin ]] || die "The expected non-interactive service shell /usr/sbin/nologin is unavailable."
}

read_service_group_gid() {
    local entry gid
    entry="$(getent group "$SERVICE_GROUP" || true)"
    [[ -n "$entry" ]] || return 1
    IFS=: read -r _ _ gid _ <<< "$entry"
    [[ "$gid" =~ ^[0-9]+$ ]] || die "The existing '$SERVICE_GROUP' group has an invalid GID."
    (( gid < 1000 )) || die "The existing '$SERVICE_GROUP' group is not a system group (GID must be below 1000); refusing to adopt it."
    printf '%s\n' "$gid"
}

validate_service_user() {
    local expected_gid="$1" entry uid gid home shell password_status
    entry="$(getent passwd "$SERVICE_USER" || true)"
    [[ -n "$entry" ]] || return 1
    IFS=: read -r _ _ uid gid _ home shell <<< "$entry"
    [[ "$uid" =~ ^[0-9]+$ && "$gid" =~ ^[0-9]+$ ]] ||
        die "The existing '$SERVICE_USER' account has invalid numeric identifiers."
    (( uid < 1000 )) ||
        die "The existing '$SERVICE_USER' account is not a system account (UID must be below 1000); refusing to adopt it."
    [[ "$gid" == "$expected_gid" ]] ||
        die "The existing '$SERVICE_USER' account does not use the '$SERVICE_GROUP' primary group."
    [[ "$home" == "$SERVICE_HOME" ]] ||
        die "The existing '$SERVICE_USER' account has an unexpected home directory; refusing to modify it."
    [[ "$shell" == "/usr/sbin/nologin" ]] ||
        die "The existing '$SERVICE_USER' account does not use /usr/sbin/nologin; refusing to modify it."
    password_status="$(passwd -S "$SERVICE_USER" 2>/dev/null | awk '{print $2}')"
    [[ "$password_status" == "L" || "$password_status" == "LK" ]] ||
        die "The existing '$SERVICE_USER' account is not password-locked; refusing to adopt an interactive account."
    printf 'VALID               user %s (uid %s, locked, nologin)\n' "$SERVICE_USER" "$uid"
}

inspect_service_directory() {
    local path="$1" expected_uid="$2" expected_gid="$3" expected_mode="$4"
    if [[ -L "$path" ]]; then
        die "Managed SANA directory is a symlink: $path. No ownership or permission changes were made."
    fi
    if [[ ! -e "$path" ]]; then
        printf 'PLANNED             create %s (uid:gid %s:%s, mode %s)\n' "$path" "$expected_uid" "$expected_gid" "$expected_mode"
        return 0
    fi
    [[ -d "$path" ]] || die "Managed SANA path exists but is not a directory: $path"
    local actual
    actual="$(stat -c '%u:%g:%a' -- "$path")"
    [[ "$actual" == "$expected_uid:$expected_gid:$expected_mode" ]] ||
        die "Existing directory $path has uid:gid:mode $actual; expected $expected_uid:$expected_gid:$expected_mode. Refusing recursive or implicit ownership/permission changes."
    printf 'VALID               %s (uid:gid %s, mode %s)\n' "$path" "$expected_uid:$expected_gid" "$expected_mode"
}

plan_service_filesystem() {
    section "SERVICE ACCOUNT AND FILESYSTEM PLAN — STAGE 3"
    [[ "$EUID" -eq 0 ]] || die "Run this planning command with sudo/root."
    filesystem_require_tools

    local group_gid service_uid path
    if group_gid="$(read_service_group_gid)"; then
        printf 'VALID               system group %s (gid %s)\n' "$SERVICE_GROUP" "$group_gid"
    else
        printf 'PLANNED             create system group %s\n' "$SERVICE_GROUP"
        group_gid=""
    fi

    if [[ -n "$group_gid" ]]; then
        if validate_service_user "$group_gid"; then
            service_uid="$(id -u "$SERVICE_USER")"
        else
            printf 'PLANNED             create locked system user %s (group %s, shell /usr/sbin/nologin)\n' "$SERVICE_USER" "$SERVICE_GROUP"
            service_uid=""
        fi
    else
        if getent passwd "$SERVICE_USER" >/dev/null 2>&1; then
            die "The '$SERVICE_USER' user exists but its required '$SERVICE_GROUP' group is missing; refusing to infer or repair account ownership."
        fi
        printf 'PLANNED             create locked system user %s (group %s, shell /usr/sbin/nologin)\n' "$SERVICE_USER" "$SERVICE_GROUP"
        service_uid=""
    fi

    inspect_service_directory "$APP_ROOT" 0 0 755
    if [[ -n "$group_gid" ]]; then
        inspect_service_directory "$APP_ROOT/releases" 0 "$group_gid" 750
        inspect_service_directory "$APP_ROOT/runtimes" 0 "$group_gid" 750
        inspect_service_directory "$APP_ROOT/.staging" 0 "$group_gid" 750
    else
        for path in "$APP_ROOT/releases" "$APP_ROOT/runtimes" "$APP_ROOT/.staging"; do
            if [[ -e "$path" || -L "$path" ]]; then
                die "Cannot validate existing SANA directory $path until the service group is established."
            fi
            printf 'PLANNED             create %s (root:%s, mode 750)\n' "$path" "$SERVICE_GROUP"
        done
    fi
    if [[ -n "$service_uid" ]]; then
        inspect_service_directory "$DATA_ROOT" "$service_uid" "$group_gid" 750
        inspect_service_directory "$SERVICE_LOG_ROOT" "$service_uid" "$group_gid" 750
    else
        for path in "$DATA_ROOT" "$SERVICE_LOG_ROOT"; do
            if [[ -e "$path" || -L "$path" ]]; then
                die "Cannot validate existing SANA directory $path until the service account is established."
            fi
            printf 'PLANNED             create %s (%s:%s, mode 750)\n' "$path" "$SERVICE_USER" "$SERVICE_GROUP"
        done
    fi
    log "Filesystem plan passed. This command made no account, directory, ownership, or permission changes."
}

ensure_service_account() {
    local group_gid
    if ! group_gid="$(read_service_group_gid)"; then
        log "Creating the dedicated SANA system group."
        run_tracked_command groupadd --system "$SERVICE_GROUP"
        group_gid="$(read_service_group_gid)" || die "The SANA system group was not created successfully."
    fi

    if ! getent passwd "$SERVICE_USER" >/dev/null 2>&1; then
        log "Creating the locked, non-login SANA service account."
        run_tracked_command useradd --system --gid "$group_gid" --home-dir "$SERVICE_HOME" --no-create-home --shell /usr/sbin/nologin --password '!' --comment "SANA service account" "$SERVICE_USER"
    fi
    validate_service_user "$group_gid" || die "The SANA service account could not be verified after creation."
}

ensure_service_directory() {
    local path="$1" owner="$2" group="$3" expected_uid="$4" expected_gid="$5" mode="$6"
    if [[ ! -e "$path" && ! -L "$path" ]]; then
        log "Creating managed directory $path."
        run_tracked_command install -d -o "$owner" -g "$group" -m "$mode" -- "$path"
    fi
    inspect_service_directory "$path" "$expected_uid" "$expected_gid" "$mode"
}

prepare_service_filesystem() {
    begin_stage "service-filesystem"
    section "SERVICE ACCOUNT AND FILESYSTEM — STAGE 3"
    [[ "$EUID" -eq 0 ]] || die "Run filesystem preparation with sudo/root."
    filesystem_require_tools

    # Preflight every managed path before creating the account or any directory.
    plan_service_filesystem
    ensure_service_account
    local service_uid service_gid
    service_uid="$(id -u "$SERVICE_USER")"
    service_gid="$(getent group "$SERVICE_GROUP" | awk -F: '{print $3}')"

    ensure_service_directory "$APP_ROOT" root root 0 0 755
    ensure_service_directory "$APP_ROOT/releases" root "$SERVICE_GROUP" 0 "$service_gid" 750
    ensure_service_directory "$APP_ROOT/runtimes" root "$SERVICE_GROUP" 0 "$service_gid" 750
    ensure_service_directory "$APP_ROOT/.staging" root "$SERVICE_GROUP" 0 "$service_gid" 750
    ensure_service_directory "$DATA_ROOT" "$SERVICE_USER" "$SERVICE_GROUP" "$service_uid" "$service_gid" 750
    ensure_service_directory "$SERVICE_LOG_ROOT" "$SERVICE_USER" "$SERVICE_GROUP" "$service_uid" "$service_gid" 750

    section "STAGE 3 VERIFICATION"
    [[ "$(id -g "$SERVICE_USER")" == "$service_gid" ]] ||
        die "SANA service account primary group verification failed."
    [[ "$(getent passwd "$SERVICE_USER" | awk -F: '{print $6 ":" $7}')" == "$SERVICE_HOME:/usr/sbin/nologin" ]] ||
        die "SANA service account home/shell verification failed."
    log "SANA service account is locked, non-login, and uses its dedicated system group."
    log "Release/runtime directories are root-owned and readable only by root and the SANA service group."
    log "Persistent data and service logs are writable only by the SANA service account."
    log "Existing paths were validated in place; no recursive chown/chmod was performed."
    log "Traccar account, files, directories, services, ports, and database were not changed."
    complete_stage "service-filesystem"
}

run_read_only_check() {
    load_installer_configuration

    local os_name="unknown"
    local os_version="unknown"
    local db_name="${SANA_DB_NAME:-$DEFAULT_DB_NAME}"
    local db_role="${SANA_DB_USER:-$DEFAULT_DB_ROLE}"
    local db_port="${POSTGRES_PORT:-}"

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
    printf 'Expected DB port   %s\n' "${db_port:-default}"
    run_postgres_diagnostics "$db_name" "$db_role" "$db_port"

    section "LISTENING TCP PORTS"
    if command_exists ss; then
        ss -lntp 2>/dev/null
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

    # Reconcile the complete metadata set before trusting any saved progress.
    # The stages below are deliberately idempotent: on every invocation we
    # re-check host reality and safely re-run a stage whose prior completion
    # cannot be proven from both State and the host.
    if ! has_installer_metadata; then
        if detect_sana_installation_footprint; then
            log "An existing manual SANA/Traccar footprint was detected; explicit adoption is required."
            initialize_installation adopt true
        else
            log "No existing SANA/Traccar footprint was detected; starting the accepted fresh-install flow."
            initialize_installation install true
        fi
    fi
    # Reconcile the accepted metadata set before trusting any saved progress.
    run_metadata_manager reconcile
    [[ -f "$CONFIG_FILE" && -f "$SECRETS_FILE" && -f "$STATE_FILE" ]] ||
        die "Installer metadata could not be initialized or recovered safely. No installation stages were started."
    load_installer_configuration
    section "RECOVERY / RESUME ASSESSMENT"
    run_metadata_manager status
    log "The installer will verify actual host state and safely re-run incomplete or unverified bootstrap stages; completed stages are not blindly trusted."

    begin_stage "host-diagnostics"
    check_dependencies
    run_read_only_check
    complete_stage "host-diagnostics"

    section "STAGE 1 RESULT"
    log "Official Stage 1 completed: read-only host diagnostics and Release Manifest audit passed and were journaled."
    log "No APT indexes, packages, services, firewall rules, or databases were changed in Stage 1."

    # Stage 2 installs only the explicitly approved base tools and Python
    # source-build prerequisites. It never installs product components.
    prepare_system

    # Official Stage 3 creates and validates the locked service account and
    # filesystem layout before any application runtime is published.
    prepare_service_filesystem

    section "STAGE 4 — ISOLATED PYTHON RUNTIME"
    install_python_runtime

    # The disposable CI integration test exercises the real automatic
    # bootstrap through Python compilation, then stops before provisioning
    # PostgreSQL/Traccar. This guard is inert outside GitHub Actions.
    if [[ "${GITHUB_ACTIONS:-}" == "true" &&
          "${SANA_INSTALLER_CI_TEST_STOP_AFTER_STAGE:-}" == "python-runtime" ]]; then
        log "CI test stop requested after Python runtime; product stages 5 and 6 were intentionally not started."
        return 0
    fi

    # Stage 5 is split into an engine install and a separately journaled,
    # credential-bearing role/database provisioning operation. The latter is
    # never repeated blindly on resume: its saved completion is cross-checked
    # against the live PostgreSQL catalogs before Stage 6 is allowed to start.
    section "STAGE 5 — POSTGRESQL / POSTGIS"
    prepare_database
    load_installer_configuration
    if installer_stage_completed "database-provision"; then
        log "Database provisioning is already journaled as complete; verifying the live role, database, ownership, and privileges before continuing."
        verify_database_provisioning_state
    elif database_provisioning_state_matches; then
        # The encrypted password is persisted before either SQL object is
        # created. If the process was interrupted after both objects were
        # created but before stage completion was journaled, verify the live
        # catalog state and safely reconcile the journal without re-creating
        # or altering either object.
        log "Both SANA database objects already match the accepted role/ownership contract; reconciling an interrupted Stage 5 completion."
        begin_stage "database-provision"
        complete_stage "database-provision"
    else
        prepare_database_provision
    fi

    # Stage 6 performs the Java preflight/install, persistent resumable
    # Traccar download, checksum verification, service activation, first-user
    # registration (or existing-admin verification), and authenticated API
    # checks. A failed/interrupted download can be resumed by re-running this
    # same no-argument entry point.
    section "STAGE 6 — TRACCAR"
    prepare_traccar

    section "AUTOMATIC INSTALLER RESULT"
    log "Automatic bootstrap through official Stage 6 completed successfully."
    log "Official stages 1, 2, 3, 5, and 6 are complete; Python runtime is a partial contribution to official Stage 4."
    log "Traccar $TRACCAR_VERSION is active and its administrator credentials were verified against the local API."
    log "SANA application release, release-local backend dependencies, Nginx, domain/SSL, firewall changes, and SANA application activation remain deferred to their later dedicated stages."
    log "Node.js is a frontend build-time dependency and is not installed on this target server; the release build must provide the built frontend artifacts."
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
        --install-python-runtime|--prepare-release-venv|--prepare-system|--plan-system-prerequisites|--plan-service-filesystem|--prepare-service-filesystem|--plan-database|--prepare-database|--plan-database-provision|--prepare-database-provision|--plan-traccar|--prepare-traccar|--refresh-package-index|--ensure-package-index|--plan-dependencies|--plan-python-runtime|--check-encryption)
            initialize_run_context
            ;;
    esac

    case "$1" in
        --help|-h)
            usage
            ;;
        --initialize-installation)
            initialize_installation install
            ;;
        --adopt-installation)
            initialize_installation adopt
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
        --check-encryption)
            check_encryption_support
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
        --plan-service-filesystem)
            plan_service_filesystem
            ;;
        --prepare-service-filesystem)
            prepare_service_filesystem
            ;;
        --plan-database)
            plan_database
            ;;
        --prepare-database)
            prepare_database
            ;;
        --plan-database-provision)
            plan_database_provision
            ;;
        --prepare-database-provision)
            prepare_database_provision
            ;;
        --plan-traccar)
            plan_traccar
            ;;
        --prepare-traccar)
            prepare_traccar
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
\\n'/; }"
        die "Active Java major does not match the Traccar manifest."
    fi
    log "Active Java major ${java_detected_major} matches the Traccar manifest."
    if [[ -f "$TRACCAR_ROOT/tracker-server.jar" ]]; then
        local installed_version
        installed_version="$(unzip -p "$TRACCAR_ROOT/tracker-server.jar" META-INF/MANIFEST.MF 2>/dev/null | tr -d '\r' | awk -F': ' '$1=="Implementation-Version"{print $2;exit}')"
        [[ "$installed_version" == "$TRACCAR_VERSION" ]] && install_needed=false
    fi
    if [[ "$install_needed" == true ]]; then
        local workspace archive backup_archive="" config_backup=""
        workspace="$(mktemp -d /run/sana-traccar-credentials-XXXXXXXX)"; ACTIVE_WORK_DIR="$workspace"
        [[ "$TRACCAR_SHA256" =~ ^[a-fA-F0-9]{64}$ ]] || die "Manifest Traccar SHA256 is malformed."
        install -d -m 0700 "$TRACCAR_DOWNLOAD_ROOT"
        archive="$TRACCAR_DOWNLOAD_ROOT/traccar-${TRACCAR_VERSION}-${TRACCAR_SHA256,,}.zip.part"
        download_traccar_archive "$TRACCAR_ASSET_URL" "$archive" || die "Traccar archive download failed; the partial file is preserved for the next run."
        if ! echo "$TRACCAR_SHA256  $archive" | sha256sum --check --status; then
            rm -f -- "$archive" || die "Traccar archive checksum failed and the invalid partial file could not be removed."
            die "Traccar archive SHA256 mismatch; the invalid file was discarded and must be downloaded again."
        fi
        chmod 0600 "$archive"
        local verified_archive="$workspace/$TRACCAR_ASSET"
        mv -- "$archive" "$verified_archive" || die "Could not move the verified Traccar archive into the private installation workspace."
        archive="$verified_archive"
        run_tracked_command unzip -tq "$archive"; run_tracked_command unzip -q "$archive" -d "$workspace"
        [[ -f "$workspace/traccar.run" && ! -L "$workspace/traccar.run" ]] || die "Official Traccar archive lacks traccar.run."
        chmod 0700 "$workspace/traccar.run"
        if [[ -d "$TRACCAR_ROOT" ]]; then
            local stamp
            stamp="$(date -u '+%Y%m%dT%H%M%SZ')"
            install -d -o root -g root -m 0700 /var/backups/sana-installer
            backup_archive="$(mktemp "/var/backups/sana-installer/traccar-${TRACCAR_INSTALLED_VERSION:-existing}-$stamp-XXXXXXXX")"
            TRACCAR_ROLLBACK_ACTIVE=true
            TRACCAR_EXISTING_INSTALL_ACTIVE=true
            TRACCAR_ROLLBACK_WAS_ENABLED="$(systemctl is-enabled traccar.service 2>/dev/null || true)"
            TRACCAR_ROLLBACK_WAS_ACTIVE="$(systemctl is-active traccar.service 2>/dev/null || true)"
            run_tracked_command systemctl stop traccar.service
            run_tracked_command tar -C /opt -czf "$backup_archive" traccar
            chmod 0600 "$backup_archive"
            local backup_listing="$workspace/traccar-backup-list"
            tar -tzf "$backup_archive" > "$backup_listing" ||
                die "Traccar backup archive could not be read back."
            grep -Fxq 'traccar/tracker-server.jar' "$backup_listing" ||
                die "Traccar backup archive failed content verification."
            grep -Fxq 'traccar/conf/traccar.xml' "$backup_listing" ||
                die "Traccar backup archive does not contain its existing configuration."
            config_backup="$workspace/traccar.xml"
            cp -a -- "$TRACCAR_ROOT/conf/traccar.xml" "$config_backup"
            chmod 0600 "$config_backup"
            TRACCAR_ROLLBACK_ARCHIVE="$backup_archive"
            TRACCAR_ROLLBACK_UNIT_PATH="$(systemctl show -p FragmentPath --value traccar.service 2>/dev/null || true)"
            [[ "$TRACCAR_ROLLBACK_UNIT_PATH" == /etc/systemd/system/* || "$TRACCAR_ROLLBACK_UNIT_PATH" == /lib/systemd/system/* || "$TRACCAR_ROLLBACK_UNIT_PATH" == /usr/lib/systemd/system/* ]] ||
                die "Could not safely identify the existing Traccar systemd unit for rollback."
            if [[ -L "$TRACCAR_ROLLBACK_UNIT_PATH" ]]; then
                TRACCAR_ROLLBACK_UNIT_LINK="$(readlink -- "$TRACCAR_ROLLBACK_UNIT_PATH")"
            fi
            TRACCAR_ROLLBACK_UNIT_TARGET="$(readlink -f -- "$TRACCAR_ROLLBACK_UNIT_PATH")"
            [[ "$TRACCAR_ROLLBACK_UNIT_TARGET" == /etc/systemd/system/* ||
               "$TRACCAR_ROLLBACK_UNIT_TARGET" == /lib/systemd/system/* ||
               "$TRACCAR_ROLLBACK_UNIT_TARGET" == /usr/lib/systemd/system/* ||
               "$TRACCAR_ROLLBACK_UNIT_TARGET" == /opt/traccar/* ]] ||
                die "The existing Traccar systemd unit resolves outside approved rollback paths."
            [[ -f "$TRACCAR_ROLLBACK_UNIT_TARGET" && ! -L "$TRACCAR_ROLLBACK_UNIT_TARGET" ]] ||
                die "The existing Traccar systemd unit target is not a regular file."
            TRACCAR_ROLLBACK_UNIT_BACKUP="$backup_archive.unit"
            cp -a -- "$TRACCAR_ROLLBACK_UNIT_TARGET" "$TRACCAR_ROLLBACK_UNIT_BACKUP"
            cmp -s -- "$TRACCAR_ROLLBACK_UNIT_TARGET" "$TRACCAR_ROLLBACK_UNIT_BACKUP" ||
                die "Traccar systemd unit backup failed verification."
        fi
        if [[ ! -d "$TRACCAR_ROOT" ]]; then
            TRACCAR_FRESH_INSTALL_ACTIVE=true
        fi
        if ! run_tracked_command "$workspace/traccar.run"; then
            rollback_traccar_installation || true
            die "Official Traccar installer failed."
        fi
        [[ -z "$config_backup" ]] || cp -a "$config_backup" "$TRACCAR_ROOT/conf/traccar.xml"
        local actual_version
        actual_version="$(unzip -p "$TRACCAR_ROOT/tracker-server.jar" META-INF/MANIFEST.MF 2>/dev/null | tr -d '\r' | awk -F': ' '$1=="Implementation-Version"{print $2;exit}')"
        if [[ "$actual_version" != "$TRACCAR_VERSION" ]]; then
            rollback_traccar_installation || true
            die "Installed Traccar version differs from the selected SANA manifest."
        fi
        rm -rf --one-file-system "$workspace"; ACTIVE_WORK_DIR=""
    fi
    [[ -f /etc/systemd/system/traccar.service || -f /lib/systemd/system/traccar.service || -f /usr/lib/systemd/system/traccar.service ]] || die "Traccar systemd service unit is missing."
    run_tracked_command systemctl daemon-reload; run_tracked_command systemctl enable --now traccar.service
    systemctl is-active --quiet traccar.service || die "Traccar service is not active."
    local attempt api_code=""
    for ((attempt=1; attempt<=30; attempt++)); do
        api_code="$(curl --silent --output /dev/null --write-out '%{http_code}' --connect-timeout 2 --max-time 5 "http://127.0.0.1:$TRACCAR_PORT/api/server" 2>/dev/null || true)"
        [[ "$api_code" == 200 ]] && break; sleep 2
    done
    [[ "$api_code" == 200 ]] || die "Traccar local API did not become ready."
    configure_traccar_admin
    local listener_report
    if command_exists ss; then
        listener_report="$(ss -H -lntp "sport = :$TRACCAR_PORT" 2>/dev/null || true)"
    else
        listener_report=""
        warn "The ss command is unavailable; the actual Traccar API bind address could not be audited."
    fi
    if [[ -n "$listener_report" ]] && grep -Eq '0\.0\.0\.0:|\[::\]:' <<< "$listener_report"; then
        warn "Traccar API listener on port $TRACCAR_PORT is bound to a wildcard address. Existing Traccar bind configuration was preserved; restrict access using the host's existing network/firewall policy."
    elif [[ -n "$listener_report" ]] && ! grep -Eq '127\.0\.0\.1:|\[::1\]:' <<< "$listener_report"; then
        warn "Could not confirm that the Traccar API listener is loopback-only. Existing Traccar configuration was preserved."
    fi
    complete_stage "traccar"
    TRACCAR_ROLLBACK_ACTIVE=false
    TRACCAR_EXISTING_INSTALL_ACTIVE=false
    TRACCAR_FRESH_INSTALL_ACTIVE=false
    log "Traccar $TRACCAR_VERSION is running; its administrator credentials were verified through the API."
    log "Traccar database, data files, and device protocol ports remain under Traccar control."
}

run_postgres_sql_file() {
    # The SQL file contains the database password and is deliberately mode 0600
    # inside a root-only workspace. Root opens it and streams bytes over stdin;
    # psql runs as postgres but never needs pathname access to the private file.
    local db_port="$1" sql_file="$2"
    run_tracked_command bash -o pipefail -c '
        cat -- "$1" | runuser -u postgres -- psql \
            --no-psqlrc --no-password --host=/var/run/postgresql \
            --username=postgres --quiet --set=ON_ERROR_STOP=1 \
            --port="$2" --dbname=postgres
    ' _ "$sql_file" "$db_port"
}

prepare_database_provision() {
    begin_stage "database-provision"
    plan_database_provision
    local db_port="${POSTGRES_PORT:-5432}" password confirmation workspace existence role_exists database_exists verification
    [[ -n "$db_port" ]] || db_port=5432
    IFS= read -r -s -p "New PostgreSQL password for SANA role (input hidden): " password < /dev/tty ||
        die "Could not read the PostgreSQL password from the terminal."
    printf '\n' > /dev/tty
    IFS= read -r -s -p "Confirm PostgreSQL password: " confirmation < /dev/tty ||
        die "Could not read the PostgreSQL password confirmation."
    printf '\n' > /dev/tty
    [[ -n "$password" && "$password" == "$confirmation" ]] ||
        die "Password is empty or confirmation does not match; no database changes were made."
    (( ${#password} <= 1024 )) || die "Password exceeds the 1024-character limit."
    workspace="$(mktemp -d /run/sana-db-provision-XXXXXXXX)"
    ACTIVE_WORK_DIR="$workspace"
    chmod 0700 "$workspace"
    install -o root -g root -m 0600 /dev/null "$workspace/password"
    printf '%s' "$password" > "$workspace/password"
    unset password confirmation
    python3 - "$workspace" "$SANA_DB_USER" "$SANA_DB_NAME" <<'PY'
import os
import secrets
import sys
from pathlib import Path
workspace = Path(sys.argv[1])
role, database = sys.argv[2:]
password = (workspace / "password").read_text(encoding="utf-8")
delimiter = "$sana_" + secrets.token_hex(16) + "$"
while delimiter in password:
    delimiter = "$sana_" + secrets.token_hex(16) + "$"
role_sql = '"' + role.replace('"', '""') + '"'
database_sql = '"' + database.replace('"', '""') + '"'
(workspace / "role.sql").write_text(
    f"CREATE ROLE {role_sql} WITH LOGIN SUPERUSER PASSWORD {delimiter}{password}{delimiter};\n",
    encoding="utf-8",
)
(workspace / "database.sql").write_text(
    f"CREATE DATABASE {database_sql} OWNER {role_sql};\n",
    encoding="utf-8",
)
for path in workspace.iterdir():
    os.chown(path, 0, 0)
    os.chmod(path, 0o600)
PY
    run_metadata_manager store-db-password install '{}' "$workspace/password"
    existence="$(runuser -u postgres -- psql --no-psqlrc --no-password --host=/var/run/postgresql --username=postgres --quiet --tuples-only --no-align --field-separator='|' --port="$db_port" --dbname=postgres --command="SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$SANA_DB_USER')::text || '|' || EXISTS (SELECT 1 FROM pg_database WHERE datname = '$SANA_DB_NAME')::text;")" ||
        die "Could not recheck PostgreSQL role/database before creation."
    IFS='|' read -r role_exists database_exists <<< "$existence"
    [[ "$role_exists" == "false" && "$database_exists" == "false" ]] ||
        die "Target role or database appeared during provisioning; stopped without modifying either resource."
    log "Creating the new SANA PostgreSQL role with LOGIN and SUPERUSER."
    if ! run_postgres_sql_file "$db_port" "$workspace/role.sql" >"$workspace/role-create.log" 2>&1; then
        chmod 0600 "$workspace/role-create.log"
        die "PostgreSQL role creation failed; SQL output was kept out of installer logs."
    fi
    chmod 0600 "$workspace/role-create.log"
    log "Creating the SANA database with the new role as owner."
    if ! run_postgres_sql_file "$db_port" "$workspace/database.sql" >"$workspace/database-create.log" 2>&1; then
        chmod 0600 "$workspace/database-create.log"
        existence="$(runuser -u postgres -- psql --no-psqlrc --no-password --host=/var/run/postgresql --username=postgres --quiet --tuples-only --no-align --field-separator='|' --port="$db_port" --dbname=postgres --command="SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$SANA_DB_USER')::text || '|' || EXISTS (SELECT 1 FROM pg_database WHERE datname = '$SANA_DB_NAME')::text;" 2>/dev/null || true)"
        IFS='|' read -r role_exists database_exists <<< "$existence"
        if [[ "$role_exists" == "true" && "$database_exists" == "false" ]]; then
            warn "Database creation failed; attempting to roll back the role created by this run."
            if ! run_tracked_command runuser -u postgres -- psql --no-psqlrc --no-password --host=/var/run/postgresql --username=postgres --quiet --set=ON_ERROR_STOP=1 --port="$db_port" --dbname=postgres --command="DROP ROLE \"$SANA_DB_USER\";"; then
                warn "The role could not be rolled back safely; manual inspection is required."
            fi
        else
            warn "Database creation failed and the target state changed; existing resources were left untouched."
        fi
        die "SANA database creation failed."
    fi
    chmod 0600 "$workspace/database-create.log"
    verification="$(runuser -u postgres -- psql --no-psqlrc --no-password --host=/var/run/postgresql --username=postgres --quiet --tuples-only --no-align --field-separator='|' --port="$db_port" --dbname=postgres --command="SELECT r.rolcanlogin::text || '|' || r.rolsuper::text || '|' || (d.datdba = r.oid)::text FROM pg_roles r CROSS JOIN pg_database d WHERE r.rolname = '$SANA_DB_USER' AND d.datname = '$SANA_DB_NAME';")" ||
        die "Could not verify the newly created SANA role and database."
    [[ "$verification" == "true|true|true" ]] ||
        die "PostgreSQL role/database verification failed; no automatic changes were made."
    rm -rf --one-file-system -- "$workspace"
    ACTIVE_WORK_DIR=""
    complete_stage "database-provision"
    log "SANA PostgreSQL role and database were created and verified. The role currently has SUPERUSER privileges."
}

prepare_database() {
    begin_stage "database-engine"
    plan_database
    local simulation package installed_version
    if (( ${#DATABASE_MISSING_PACKAGES[@]} )); then
        check_apt_locks_free
        simulation="$(apt-get -s --no-install-recommends --no-upgrade --no-remove install "${DATABASE_MISSING_PACKAGES[@]}" 2>&1)" || die "Final APT simulation failed."
        if grep -q '^Remv ' <<< "$simulation" || grep -Eq '^Inst [^ ]+ \[' <<< "$simulation"; then die "APT proposed removals/upgrades; blocked."; fi
        log "Installing missing PostgreSQL/PostGIS packages only. Ubuntu package scripts may create/start a default cluster."
        run_tracked_command env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --no-upgrade --no-remove "${DATABASE_MISSING_PACKAGES[@]}"
    fi
    for package in "${DATABASE_PACKAGES[@]}"; do
        [[ "$(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null || true)" == installed ]] || die "Package verification failed: $package"
        if [[ "$package" == *-postgis-3* ]]; then
            installed_version="$(dpkg-query -W -f='${Version}' "$package" 2>/dev/null)" ||
                die "Could not read installed version for $package."
            validate_postgis_package_version "$package" "$installed_version" "post-install"
        fi
    done
    command_exists pg_lsclusters || die "pg_lsclusters unavailable after installation."
    complete_stage "database-engine"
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
    begin_stage "system-prerequisites"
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
        run_tracked_command env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --no-upgrade --no-remove "${missing_packages[@]}"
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
    complete_stage "system-prerequisites"
}

filesystem_require_tools() {
    local tool
    for tool in getent groupadd useradd id stat install passwd; do
        command_exists "$tool" || die "Required filesystem/account-management command '$tool' is unavailable."
    done
    [[ -x /usr/sbin/nologin ]] || die "The expected non-interactive service shell /usr/sbin/nologin is unavailable."
}

read_service_group_gid() {
    local entry gid
    entry="$(getent group "$SERVICE_GROUP" || true)"
    [[ -n "$entry" ]] || return 1
    IFS=: read -r _ _ gid _ <<< "$entry"
    [[ "$gid" =~ ^[0-9]+$ ]] || die "The existing '$SERVICE_GROUP' group has an invalid GID."
    (( gid < 1000 )) || die "The existing '$SERVICE_GROUP' group is not a system group (GID must be below 1000); refusing to adopt it."
    printf '%s\n' "$gid"
}

validate_service_user() {
    local expected_gid="$1" entry uid gid home shell password_status
    entry="$(getent passwd "$SERVICE_USER" || true)"
    [[ -n "$entry" ]] || return 1
    IFS=: read -r _ _ uid gid _ home shell <<< "$entry"
    [[ "$uid" =~ ^[0-9]+$ && "$gid" =~ ^[0-9]+$ ]] ||
        die "The existing '$SERVICE_USER' account has invalid numeric identifiers."
    (( uid < 1000 )) ||
        die "The existing '$SERVICE_USER' account is not a system account (UID must be below 1000); refusing to adopt it."
    [[ "$gid" == "$expected_gid" ]] ||
        die "The existing '$SERVICE_USER' account does not use the '$SERVICE_GROUP' primary group."
    [[ "$home" == "$SERVICE_HOME" ]] ||
        die "The existing '$SERVICE_USER' account has an unexpected home directory; refusing to modify it."
    [[ "$shell" == "/usr/sbin/nologin" ]] ||
        die "The existing '$SERVICE_USER' account does not use /usr/sbin/nologin; refusing to modify it."
    password_status="$(passwd -S "$SERVICE_USER" 2>/dev/null | awk '{print $2}')"
    [[ "$password_status" == "L" || "$password_status" == "LK" ]] ||
        die "The existing '$SERVICE_USER' account is not password-locked; refusing to adopt an interactive account."
    printf 'VALID               user %s (uid %s, locked, nologin)\n' "$SERVICE_USER" "$uid"
}

inspect_service_directory() {
    local path="$1" expected_uid="$2" expected_gid="$3" expected_mode="$4"
    if [[ -L "$path" ]]; then
        die "Managed SANA directory is a symlink: $path. No ownership or permission changes were made."
    fi
    if [[ ! -e "$path" ]]; then
        printf 'PLANNED             create %s (uid:gid %s:%s, mode %s)\n' "$path" "$expected_uid" "$expected_gid" "$expected_mode"
        return 0
    fi
    [[ -d "$path" ]] || die "Managed SANA path exists but is not a directory: $path"
    local actual
    actual="$(stat -c '%u:%g:%a' -- "$path")"
    [[ "$actual" == "$expected_uid:$expected_gid:$expected_mode" ]] ||
        die "Existing directory $path has uid:gid:mode $actual; expected $expected_uid:$expected_gid:$expected_mode. Refusing recursive or implicit ownership/permission changes."
    printf 'VALID               %s (uid:gid %s, mode %s)\n' "$path" "$expected_uid:$expected_gid" "$expected_mode"
}

plan_service_filesystem() {
    section "SERVICE ACCOUNT AND FILESYSTEM PLAN — STAGE 3"
    [[ "$EUID" -eq 0 ]] || die "Run this planning command with sudo/root."
    filesystem_require_tools

    local group_gid service_uid path
    if group_gid="$(read_service_group_gid)"; then
        printf 'VALID               system group %s (gid %s)\n' "$SERVICE_GROUP" "$group_gid"
    else
        printf 'PLANNED             create system group %s\n' "$SERVICE_GROUP"
        group_gid=""
    fi

    if [[ -n "$group_gid" ]]; then
        if validate_service_user "$group_gid"; then
            service_uid="$(id -u "$SERVICE_USER")"
        else
            printf 'PLANNED             create locked system user %s (group %s, shell /usr/sbin/nologin)\n' "$SERVICE_USER" "$SERVICE_GROUP"
            service_uid=""
        fi
    else
        if getent passwd "$SERVICE_USER" >/dev/null 2>&1; then
            die "The '$SERVICE_USER' user exists but its required '$SERVICE_GROUP' group is missing; refusing to infer or repair account ownership."
        fi
        printf 'PLANNED             create locked system user %s (group %s, shell /usr/sbin/nologin)\n' "$SERVICE_USER" "$SERVICE_GROUP"
        service_uid=""
    fi

    inspect_service_directory "$APP_ROOT" 0 0 755
    if [[ -n "$group_gid" ]]; then
        inspect_service_directory "$APP_ROOT/releases" 0 "$group_gid" 750
        inspect_service_directory "$APP_ROOT/runtimes" 0 "$group_gid" 750
        inspect_service_directory "$APP_ROOT/.staging" 0 "$group_gid" 750
    else
        for path in "$APP_ROOT/releases" "$APP_ROOT/runtimes" "$APP_ROOT/.staging"; do
            if [[ -e "$path" || -L "$path" ]]; then
                die "Cannot validate existing SANA directory $path until the service group is established."
            fi
            printf 'PLANNED             create %s (root:%s, mode 750)\n' "$path" "$SERVICE_GROUP"
        done
    fi
    if [[ -n "$service_uid" ]]; then
        inspect_service_directory "$DATA_ROOT" "$service_uid" "$group_gid" 750
        inspect_service_directory "$SERVICE_LOG_ROOT" "$service_uid" "$group_gid" 750
    else
        for path in "$DATA_ROOT" "$SERVICE_LOG_ROOT"; do
            if [[ -e "$path" || -L "$path" ]]; then
                die "Cannot validate existing SANA directory $path until the service account is established."
            fi
            printf 'PLANNED             create %s (%s:%s, mode 750)\n' "$path" "$SERVICE_USER" "$SERVICE_GROUP"
        done
    fi
    log "Filesystem plan passed. This command made no account, directory, ownership, or permission changes."
}

ensure_service_account() {
    local group_gid
    if ! group_gid="$(read_service_group_gid)"; then
        log "Creating the dedicated SANA system group."
        run_tracked_command groupadd --system "$SERVICE_GROUP"
        group_gid="$(read_service_group_gid)" || die "The SANA system group was not created successfully."
    fi

    if ! getent passwd "$SERVICE_USER" >/dev/null 2>&1; then
        log "Creating the locked, non-login SANA service account."
        run_tracked_command useradd --system --gid "$group_gid" --home-dir "$SERVICE_HOME" --no-create-home --shell /usr/sbin/nologin --password '!' --comment "SANA service account" "$SERVICE_USER"
    fi
    validate_service_user "$group_gid" || die "The SANA service account could not be verified after creation."
}

ensure_service_directory() {
    local path="$1" owner="$2" group="$3" expected_uid="$4" expected_gid="$5" mode="$6"
    if [[ ! -e "$path" && ! -L "$path" ]]; then
        log "Creating managed directory $path."
        run_tracked_command install -d -o "$owner" -g "$group" -m "$mode" -- "$path"
    fi
    inspect_service_directory "$path" "$expected_uid" "$expected_gid" "$mode"
}

prepare_service_filesystem() {
    begin_stage "service-filesystem"
    section "SERVICE ACCOUNT AND FILESYSTEM — STAGE 3"
    [[ "$EUID" -eq 0 ]] || die "Run filesystem preparation with sudo/root."
    filesystem_require_tools

    # Preflight every managed path before creating the account or any directory.
    plan_service_filesystem
    ensure_service_account
    local service_uid service_gid
    service_uid="$(id -u "$SERVICE_USER")"
    service_gid="$(getent group "$SERVICE_GROUP" | awk -F: '{print $3}')"

    ensure_service_directory "$APP_ROOT" root root 0 0 755
    ensure_service_directory "$APP_ROOT/releases" root "$SERVICE_GROUP" 0 "$service_gid" 750
    ensure_service_directory "$APP_ROOT/runtimes" root "$SERVICE_GROUP" 0 "$service_gid" 750
    ensure_service_directory "$APP_ROOT/.staging" root "$SERVICE_GROUP" 0 "$service_gid" 750
    ensure_service_directory "$DATA_ROOT" "$SERVICE_USER" "$SERVICE_GROUP" "$service_uid" "$service_gid" 750
    ensure_service_directory "$SERVICE_LOG_ROOT" "$SERVICE_USER" "$SERVICE_GROUP" "$service_uid" "$service_gid" 750

    section "STAGE 3 VERIFICATION"
    [[ "$(id -g "$SERVICE_USER")" == "$service_gid" ]] ||
        die "SANA service account primary group verification failed."
    [[ "$(getent passwd "$SERVICE_USER" | awk -F: '{print $6 ":" $7}')" == "$SERVICE_HOME:/usr/sbin/nologin" ]] ||
        die "SANA service account home/shell verification failed."
    log "SANA service account is locked, non-login, and uses its dedicated system group."
    log "Release/runtime directories are root-owned and readable only by root and the SANA service group."
    log "Persistent data and service logs are writable only by the SANA service account."
    log "Existing paths were validated in place; no recursive chown/chmod was performed."
    log "Traccar account, files, directories, services, ports, and database were not changed."
    complete_stage "service-filesystem"
}

run_read_only_check() {
    load_installer_configuration

    local os_name="unknown"
    local os_version="unknown"
    local db_name="${SANA_DB_NAME:-$DEFAULT_DB_NAME}"
    local db_role="${SANA_DB_USER:-$DEFAULT_DB_ROLE}"
    local db_port="${POSTGRES_PORT:-}"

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
    printf 'Expected DB port   %s\n' "${db_port:-default}"
    run_postgres_diagnostics "$db_name" "$db_role" "$db_port"

    section "LISTENING TCP PORTS"
    if command_exists ss; then
        ss -lntp 2>/dev/null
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

    # Reconcile the complete metadata set before trusting any saved progress.
    # The stages below are deliberately idempotent: on every invocation we
    # re-check host reality and safely re-run a stage whose prior completion
    # cannot be proven from both State and the host.
    if ! has_installer_metadata; then
        if detect_sana_installation_footprint; then
            log "An existing manual SANA/Traccar footprint was detected; explicit adoption is required."
            initialize_installation adopt true
        else
            log "No existing SANA/Traccar footprint was detected; starting the accepted fresh-install flow."
            initialize_installation install true
        fi
    fi
    # Reconcile the accepted metadata set before trusting any saved progress.
    run_metadata_manager reconcile
    [[ -f "$CONFIG_FILE" && -f "$SECRETS_FILE" && -f "$STATE_FILE" ]] ||
        die "Installer metadata could not be initialized or recovered safely. No installation stages were started."
    load_installer_configuration
    section "RECOVERY / RESUME ASSESSMENT"
    run_metadata_manager status
    log "The installer will verify actual host state and safely re-run incomplete or unverified bootstrap stages; completed stages are not blindly trusted."

    begin_stage "host-diagnostics"
    check_dependencies
    run_read_only_check
    complete_stage "host-diagnostics"

    section "STAGE 1 RESULT"
    log "Official Stage 1 completed: read-only host diagnostics and Release Manifest audit passed and were journaled."
    log "No APT indexes, packages, services, firewall rules, or databases were changed in Stage 1."

    # Stage 2 installs only the explicitly approved base tools and Python
    # source-build prerequisites. It never installs product components.
    prepare_system

    # Official Stage 3 creates and validates the locked service account and
    # filesystem layout before any application runtime is published.
    prepare_service_filesystem

    section "STAGE 4 — ISOLATED PYTHON RUNTIME"
    install_python_runtime

    # The disposable CI integration test exercises the real automatic
    # bootstrap through Python compilation, then stops before provisioning
    # PostgreSQL/Traccar. This guard is inert outside GitHub Actions.
    if [[ "${GITHUB_ACTIONS:-}" == "true" &&
          "${SANA_INSTALLER_CI_TEST_STOP_AFTER_STAGE:-}" == "python-runtime" ]]; then
        log "CI test stop requested after Python runtime; product stages 5 and 6 were intentionally not started."
        return 0
    fi

    # Stage 5 is split into an engine install and a separately journaled,
    # credential-bearing role/database provisioning operation. The latter is
    # never repeated blindly on resume: its saved completion is cross-checked
    # against the live PostgreSQL catalogs before Stage 6 is allowed to start.
    section "STAGE 5 — POSTGRESQL / POSTGIS"
    prepare_database
    load_installer_configuration
    if installer_stage_completed "database-provision"; then
        log "Database provisioning is already journaled as complete; verifying the live role, database, ownership, and privileges before continuing."
        verify_database_provisioning_state
    elif database_provisioning_state_matches; then
        # The encrypted password is persisted before either SQL object is
        # created. If the process was interrupted after both objects were
        # created but before stage completion was journaled, verify the live
        # catalog state and safely reconcile the journal without re-creating
        # or altering either object.
        log "Both SANA database objects already match the accepted role/ownership contract; reconciling an interrupted Stage 5 completion."
        begin_stage "database-provision"
        complete_stage "database-provision"
    else
        prepare_database_provision
    fi

    # Stage 6 performs the Java preflight/install, persistent resumable
    # Traccar download, checksum verification, service activation, first-user
    # registration (or existing-admin verification), and authenticated API
    # checks. A failed/interrupted download can be resumed by re-running this
    # same no-argument entry point.
    section "STAGE 6 — TRACCAR"
    prepare_traccar

    section "AUTOMATIC INSTALLER RESULT"
    log "Automatic bootstrap through official Stage 6 completed successfully."
    log "Official stages 1, 2, 3, 5, and 6 are complete; Python runtime is a partial contribution to official Stage 4."
    log "Traccar $TRACCAR_VERSION is active and its administrator credentials were verified against the local API."
    log "SANA application release, release-local backend dependencies, Nginx, domain/SSL, firewall changes, and SANA application activation remain deferred to their later dedicated stages."
    log "Node.js is a frontend build-time dependency and is not installed on this target server; the release build must provide the built frontend artifacts."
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
        --install-python-runtime|--prepare-release-venv|--prepare-system|--plan-system-prerequisites|--plan-service-filesystem|--prepare-service-filesystem|--plan-database|--prepare-database|--plan-database-provision|--prepare-database-provision|--plan-traccar|--prepare-traccar|--refresh-package-index|--ensure-package-index|--plan-dependencies|--plan-python-runtime|--check-encryption)
            initialize_run_context
            ;;
    esac

    case "$1" in
        --help|-h)
            usage
            ;;
        --initialize-installation)
            initialize_installation install
            ;;
        --adopt-installation)
            initialize_installation adopt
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
        --check-encryption)
            check_encryption_support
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
        --plan-service-filesystem)
            plan_service_filesystem
            ;;
        --prepare-service-filesystem)
            prepare_service_filesystem
            ;;
        --plan-database)
            plan_database
            ;;
        --prepare-database)
            prepare_database
            ;;
        --plan-database-provision)
            plan_database_provision
            ;;
        --prepare-database-provision)
            prepare_database_provision
            ;;
        --plan-traccar)
            plan_traccar
            ;;
        --prepare-traccar)
            prepare_traccar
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
