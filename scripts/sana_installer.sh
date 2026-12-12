#!/usr/bin/env bash
#
# SANA installer / upgrader
# Initial bootstrap: read-only host and installation diagnostics only.
#
# This script is intentionally separate from deploy_sana.sh and
# reset_sana_db.sh. It must not modify the host or database in this phase.
#
set -Eeuo pipefail
IFS=$'\n\t'

readonly SCRIPT_NAME="sana_installer.sh"
readonly SCRIPT_VERSION="0.1.0"
readonly DEFAULT_DB_NAME="sana_db"
readonly DEFAULT_DB_ROLE="sana_user"
readonly APP_ROOT="/opt/sana"
readonly TRACCAR_ROOT="/opt/traccar"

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

usage() {
    cat <<EOF
$SCRIPT_NAME v$SCRIPT_VERSION

Usage:
  $SCRIPT_NAME --check
  $SCRIPT_NAME --help
  $SCRIPT_NAME --version

Options:
  --check     Run read-only host and SANA installation diagnostics.
  --help      Show this help.
  --version   Show the script version.

This initial version is diagnostic-only. It does not install, upgrade,
remove, migrate, restart, or reconfigure anything.
EOF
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
    log "This version does not yet support installation or upgrades."
}

main() {
    if [[ "$#" -ne 1 ]]; then
        usage
        exit 2
    fi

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
        *)
            usage >&2
            die "Unknown option: $1"
            ;;
    esac
}

main "$@"
