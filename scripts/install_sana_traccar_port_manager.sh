#!/usr/bin/env bash
set -Eeuo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SOURCE="$REPO_ROOT/scripts/sana-traccar-port-manager"
LIVE_CAPTURE_SOURCE="$REPO_ROOT/scripts/sana-traccar-live-capture"
TARGET="/usr/local/sbin/sana-traccar-port-manager"
LIVE_CAPTURE_TARGET="/usr/local/sbin/sana-traccar-live-capture"
SUDOERS="/etc/sudoers.d/sana-full-admin"

if [[ $EUID -ne 0 ]]; then
    echo "Run with sudo: sudo $0" >&2
    exit 1
fi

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

# Explicit product/security decision: SANA receives the same unrestricted
# passwordless sudo authority as the deployment administrator.
usermod -aG sudo sana
install -o root -g root -m 0750 "$SOURCE" "$TARGET"
install -o root -g root -m 0750 "$LIVE_CAPTURE_SOURCE" "$LIVE_CAPTURE_TARGET"
install -d -o root -g root -m 0750 /var/backups/sana-traccar

sudoers_tmp="$(mktemp /etc/sudoers.d/sana-full-admin.XXXXXX)"
trap 'rm -f "$sudoers_tmp"' EXIT
printf '%s\n' 'sana ALL=(ALL:ALL) NOPASSWD: ALL' > "$sudoers_tmp"
chown root:root "$sudoers_tmp"
chmod 0440 "$sudoers_tmp"
visudo -cf "$sudoers_tmp"
mv -f "$sudoers_tmp" "$SUDOERS"
trap - EXIT

rm -f /etc/sudoers.d/sana-traccar-port-manager
visudo -c

id -nG sana | tr ' ' '\n' | grep -Fxq sudo || {
    echo "SANA account did not acquire the sudo group membership." >&2
    exit 1
}
echo "Installed root-owned Traccar helpers."
echo "SANA account has unrestricted passwordless sudo via group sudo and $SUDOERS."
