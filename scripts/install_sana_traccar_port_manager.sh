#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SOURCE="$REPO_ROOT/scripts/sana-traccar-port-manager"
LIVE_CAPTURE_SOURCE="$REPO_ROOT/scripts/sana-traccar-live-capture"
TARGET="/usr/local/sbin/sana-traccar-port-manager"
LIVE_CAPTURE_TARGET="/usr/local/sbin/sana-traccar-live-capture"
SUDOERS="/etc/sudoers.d/sana-full-admin"
LEGACY_SUDOERS="/etc/sudoers.d/sana-traccar-port-manager"
BACKUP_DIR="/var/backups/sana-traccar"
STATE_ROOT="/var/lib/sana-installer"
TRANSACTION="$STATE_ROOT/admin-access-transaction"

if [[ $EUID -ne 0 ]]; then
    echo "Run with sudo: sudo $0 [install|rollback|commit]" >&2
    exit 1
fi

action="${1:-install}"
[[ $# -le 1 ]] || { echo "Usage: $0 [install|rollback|commit]" >&2; exit 64; }

restore_path() {
    local path="$1" backup="$2" existed="$3"
    if [[ "$existed" == "1" ]]; then
        [[ -e "$backup" || -L "$backup" ]] || {
            echo "Required administrative-access backup is missing: $backup" >&2
            return 1
        }
        rm -rf -- "$path"
        cp -a -- "$backup" "$path"
    else
        rm -rf -- "$path"
    fi
}

rollback_transaction() {
    [[ -d "$TRANSACTION" && -f "$TRANSACTION/state" ]] || {
        echo "No administrative-access transaction is available to roll back." >&2
        return 1
    }

    [[ "$(wc -l < "$TRANSACTION/state")" -eq 7 ]] || {
        echo "Administrative-access transaction state is incomplete; no rollback was attempted." >&2
        return 1
    }

    local target_existed live_capture_existed sudoers_existed legacy_existed backup_dir_existed state_root_existed old_groups
    {
        read -r target_existed
        read -r live_capture_existed
        read -r sudoers_existed
        read -r legacy_existed
        read -r backup_dir_existed
        read -r state_root_existed
        read -r old_groups
    } < "$TRANSACTION/state"
    for flag in "$target_existed" "$live_capture_existed" "$sudoers_existed" "$legacy_existed" "$backup_dir_existed" "$state_root_existed"; do
        [[ "$flag" == "0" || "$flag" == "1" ]] || {
            echo "Administrative-access transaction contains an invalid state flag." >&2
            return 1
        }
    done

    echo "Rolling back SANA administrative access and Traccar helper installation..."
    if [[ -n "$old_groups" ]]; then
        usermod -G "$old_groups" sana
    else
        usermod -G '' sana
    fi

    restore_path "$TARGET" "$TRANSACTION/port-manager" "$target_existed"
    restore_path "$LIVE_CAPTURE_TARGET" "$TRANSACTION/live-capture" "$live_capture_existed"
    restore_path "$SUDOERS" "$TRANSACTION/sudoers" "$sudoers_existed"
    restore_path "$LEGACY_SUDOERS" "$TRANSACTION/legacy-sudoers" "$legacy_existed"

    if [[ "$backup_dir_existed" == "0" ]]; then
        rmdir "$BACKUP_DIR" 2>/dev/null || true
    fi

    visudo -c
    rm -rf -- "$TRANSACTION"
    if [[ "$state_root_existed" == "0" ]]; then
        rmdir "$STATE_ROOT" 2>/dev/null || true
    fi
    echo "Previous SANA administrative access and helper state restored."
}

case "$action" in
    rollback)
        rollback_transaction
        exit 0
        ;;
    commit)
        [[ -d "$TRANSACTION" && -f "$TRANSACTION/state" ]] || {
            echo "No administrative-access transaction is available to commit." >&2
            exit 1
        }
        state_root_existed="$(sed -n '6p' "$TRANSACTION/state")"
        rm -rf -- "$TRANSACTION"
        if [[ "$state_root_existed" == "0" ]]; then
            rmdir "$STATE_ROOT" 2>/dev/null || true
        fi
        echo "SANA administrative-access transaction committed."
        exit 0
        ;;
    install)
        ;;
    *)
        echo "Usage: $0 [install|rollback|commit]" >&2
        exit 64
        ;;
esac

for required in "$SOURCE" "$LIVE_CAPTURE_SOURCE"; do
    [[ -f "$required" ]] || {
        echo "Missing required helper: $required" >&2
        exit 1
    }
done

id sana >/dev/null 2>&1 || {
    echo "Required SANA service account 'sana' does not exist." >&2
    exit 1
}
getent group sudo >/dev/null || {
    echo "Required administrative group 'sudo' does not exist." >&2
    exit 1
}

state_root_existed=0
[[ -d "$STATE_ROOT" ]] && state_root_existed=1
[[ ! -L "$STATE_ROOT" ]] || {
    echo "SANA installer state directory must not be a symbolic link: $STATE_ROOT" >&2
    exit 1
}
mkdir -p "$STATE_ROOT"
[[ "$(stat -c '%U' "$STATE_ROOT")" == "root" ]] || {
    echo "SANA installer state directory must be owned by root: $STATE_ROOT" >&2
    exit 1
}
if [[ -e "$TRANSACTION" ]]; then
    echo "An unfinished SANA administrative-access transaction already exists: $TRANSACTION" >&2
    echo "Resolve it with this installer’s rollback or commit action before retrying." >&2
    exit 1
fi

# Snapshot every system state changed by this installer before the first mutation.
mkdir -m 0700 "$TRANSACTION"
sudoers_tmp=""
on_install_exit() {
    local rc=$?
    trap - EXIT
    if [[ -n "${sudoers_tmp:-}" ]]; then
        rm -f -- "$sudoers_tmp"
    fi
    if [[ "$rc" -ne 0 ]]; then
        if [[ -f "$TRANSACTION/state" ]]; then
            rollback_transaction || echo "WARNING: Automatic rollback failed; transaction snapshot retained at $TRANSACTION." >&2
        else
            rm -rf -- "$TRANSACTION"
            if [[ "${state_root_existed:-1}" == "0" ]]; then
                rmdir "$STATE_ROOT" 2>/dev/null || true
            fi
        fi
    fi
    exit "$rc"
}
trap on_install_exit EXIT

target_existed=0
live_capture_existed=0
sudoers_existed=0
legacy_existed=0
backup_dir_existed=0
[[ -e "$TARGET" || -L "$TARGET" ]] && target_existed=1
[[ -e "$LIVE_CAPTURE_TARGET" || -L "$LIVE_CAPTURE_TARGET" ]] && live_capture_existed=1
[[ -e "$SUDOERS" || -L "$SUDOERS" ]] && sudoers_existed=1
[[ -e "$LEGACY_SUDOERS" || -L "$LEGACY_SUDOERS" ]] && legacy_existed=1
[[ -d "$BACKUP_DIR" ]] && backup_dir_existed=1
old_groups="$(id -nG sana | tr ' ' '\n' | grep -vx "$(id -gn sana)" | paste -sd, - || true)"

[[ "$target_existed" == "0" ]] || cp -a -- "$TARGET" "$TRANSACTION/port-manager"
[[ "$live_capture_existed" == "0" ]] || cp -a -- "$LIVE_CAPTURE_TARGET" "$TRANSACTION/live-capture"
[[ "$sudoers_existed" == "0" ]] || cp -a -- "$SUDOERS" "$TRANSACTION/sudoers"
[[ "$legacy_existed" == "0" ]] || cp -a -- "$LEGACY_SUDOERS" "$TRANSACTION/legacy-sudoers"
state_tmp="$TRANSACTION/state.tmp"
printf '%s\n' "$target_existed" "$live_capture_existed" "$sudoers_existed" "$legacy_existed" "$backup_dir_existed" "$state_root_existed" "$old_groups" > "$state_tmp"
chmod 0600 "$state_tmp"
mv -f "$state_tmp" "$TRANSACTION/state"

# If any installation step fails, restore the pre-install snapshot immediately.
# Explicit product/security decision: SANA receives unrestricted passwordless sudo.
usermod -aG sudo sana
install -o root -g root -m 0750 "$SOURCE" "$TARGET"
install -o root -g root -m 0750 "$LIVE_CAPTURE_SOURCE" "$LIVE_CAPTURE_TARGET"
install -d -o root -g root -m 0750 "$BACKUP_DIR"

sudoers_tmp="$(mktemp /etc/sudoers.d/sana-full-admin.XXXXXX)"
printf '%s\n' 'sana ALL=(ALL:ALL) NOPASSWD: ALL' > "$sudoers_tmp"
chown root:root "$sudoers_tmp"
chmod 0440 "$sudoers_tmp"
visudo -cf "$sudoers_tmp"
mv -f "$sudoers_tmp" "$SUDOERS"
rm -f "$LEGACY_SUDOERS"
visudo -c

id -nG sana | tr ' ' '\n' | grep -Fxq sudo || {
    echo "SANA account did not acquire the sudo group membership." >&2
    exit 1
}
echo "Installed root-owned Traccar helpers."
echo "SANA account has unrestricted passwordless sudo via group sudo and $SUDOERS."
echo "Administrative-access rollback snapshot retained until the deployment commits."
trap - EXIT
