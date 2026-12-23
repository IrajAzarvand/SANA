#!/usr/bin/env bash
set -Eeuo pipefail

APP_ROOT="/opt/sana"
RELEASES_DIR="$APP_ROOT/releases"
CURRENT_LINK="$APP_ROOT/current"
BACKEND_ENV="/etc/sana-backend.env"
DOMAIN="sana.etminan.net"
SERVICE="sana-backend-production.service"
GPS_SERVICE="sana-gps.service"
PRODUCTION_PORT=8001
DEPLOY_USER="$(id -un)"

SWITCHED=0
RELEASE_CREATED=0
RELEASE_DIR=""
PREVIOUS_TARGET=""
GPS_DIR=""
GPS_ENV_BACKUP=""
GPS_ENV_EXISTED=0
GPS_ENV_TOUCHED=0
BACKEND_UNIT_DIR="/etc/systemd/system/$SERVICE.d"
BACKEND_UNIT_DROPIN="$BACKEND_UNIT_DIR/zz-sana-gthread.conf"
BACKEND_UNIT_BACKUP=""
BACKEND_UNIT_EXISTED=0
BACKEND_UNIT_TOUCHED=0

fail() {
    echo
    echo "ERROR: $*" >&2
    exit 1
}

check_production_port() {
    echo "Checking production port $PRODUCTION_PORT..."

    sudo systemctl is-active --quiet "$SERVICE" ||
        fail "Production service is not active before deployment."

    local service_pid
    local listener_info

    service_pid="$(sudo systemctl show --property MainPID --value "$SERVICE")"

    [[ "$service_pid" =~ ^[1-9][0-9]*$ ]] ||
        fail "Could not determine production service PID."

    listener_info="$(sudo ss -H -ltnp "sport = :$PRODUCTION_PORT")"

    [[ -n "$listener_info" ]] ||
        fail "Production port $PRODUCTION_PORT has no listener."

    if ! grep -Eq "pid=${service_pid}([,)]|$)" <<< "$listener_info"; then
        echo "$listener_info" >&2
        fail "Port $PRODUCTION_PORT is not owned by the production service."
    fi

    echo "Production port $PRODUCTION_PORT is correctly owned by PID $service_pid."
}

validate_release_access() {
    echo "Validating runtime and Nginx access to the prepared release..."

    local static_sample

    sudo -u sana test -x "$BACKEND_DIR" ||
        fail "Production service user cannot traverse the release backend."
    sudo -u sana test -r "$BACKEND_DIR/manage.py" ||
        fail "Production service user cannot read manage.py."
    sudo -u sana test -r "$BACKEND_DIR/sana_core/wsgi.py" ||
        fail "Production service user cannot read the Django WSGI entry point."
    sudo -u sana test -x "$BACKEND_DIR/.venv/bin/gunicorn" ||
        fail "Production service user cannot execute Gunicorn."
    sudo -u sana test -x "$GPS_DIR" ||
        fail "Production service user cannot traverse the GPS worker directory."
    sudo -u sana test -r "$GPS_DIR/app/main.py" ||
        fail "Production service user cannot read the GPS worker entry point."
    sudo -u sana test -x "$GPS_DIR/.venv/bin/python" ||
        fail "Production service user cannot execute the GPS runtime."
    sudo -u sana test -r /etc/sana-gps.env ||
        fail "Production GPS environment file is not readable by the service user."
    [[ "$(sudo stat -c '%U:%G:%a' /etc/sana-gps.env)" == "root:sana:640" ]] ||
        fail "Production GPS environment file must be owned by root:sana with mode 0640."

    sudo -u www-data test -x "$RELEASE_DIR/frontend/dist" ||
        fail "Nginx cannot traverse the release frontend directory."
    sudo -u www-data test -r "$RELEASE_DIR/frontend/dist/index.html" ||
        fail "Nginx cannot read the frontend index."

    static_sample="$(find "$BACKEND_DIR/staticfiles" -type f -print -quit)"
    [[ -n "$static_sample" ]] ||
        fail "Django collectstatic produced no files to validate."

    sudo -u www-data test -r "$static_sample" ||
        fail "Nginx cannot read collected static files."

    echo "Release permissions are valid for both sana and www-data."
}

validate_systemd_release_start() {
    echo "Running the prepared release through the production systemd sandbox..."

    sudo systemd-run \
        --quiet --wait --pipe --collect \
        --uid=sana \
        --gid=sana \
        --working-directory="$BACKEND_DIR" \
        --property="EnvironmentFile=$BACKEND_ENV" \
        --property=UMask=0027 \
        --property=NoNewPrivileges=true \
        --property=PrivateTmp=true \
        --property=PrivateDevices=true \
        --property=ProtectSystem=strict \
        --property=ProtectHome=true \
        --property=ReadWritePaths="$APP_ROOT/shared/media" \
        --property="RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6" \
        "$BACKEND_DIR/.venv/bin/gunicorn" \
        --check-config \
        --bind 127.0.0.1:$PRODUCTION_PORT \
        --workers 2 \
        --worker-class gthread \
        --threads 4 \
        --timeout 60 \
        --access-logfile - \
        --error-logfile - \
        --no-control-socket \
        sana_core.wsgi:application ||
        fail "Prepared release failed the production systemd/Gunicorn preflight; current production release was not changed."

    echo "Prepared release passed the production systemd/Gunicorn preflight."
}

install_production_backend_unit() {
    echo "Installing SANA administrative access and Traccar helpers..."
    [[ -f "$RELEASE_DIR/scripts/install_sana_traccar_port_manager.sh" ]] ||
        fail "SANA administrative access installer is missing from the prepared release."
    sudo bash "$RELEASE_DIR/scripts/install_sana_traccar_port_manager.sh" ||
        fail "Could not install SANA administrative sudo access and Traccar helpers."
    sudo -u sana sudo -n true ||
        fail "SANA cannot execute passwordless sudo after administrative access installation."

    echo "Installing the Production Gunicorn gthread systemd drop-in..."

    sudo install -d -o root -g root -m 0755 "$BACKEND_UNIT_DIR"

    if sudo test -e "$BACKEND_UNIT_DROPIN"; then
        BACKEND_UNIT_BACKUP="$(sudo mktemp "$BACKEND_UNIT_DROPIN.backup.XXXXXX")"
        if ! sudo cp -p "$BACKEND_UNIT_DROPIN" "$BACKEND_UNIT_BACKUP"; then
            sudo rm -f "$BACKEND_UNIT_BACKUP"
            BACKEND_UNIT_BACKUP=""
            fail "Could not back up the existing Production Gunicorn systemd drop-in."
        fi
        BACKEND_UNIT_EXISTED=1
    fi

    BACKEND_UNIT_TOUCHED=1
    local temp_dropin
    temp_dropin="$(sudo mktemp "$BACKEND_UNIT_DROPIN.XXXXXX")"
    if ! sudo tee "$temp_dropin" >/dev/null <<'EOF'
[Service]
ExecStart=
ExecStart=/opt/sana/current/backend/.venv/bin/gunicorn sana_core.wsgi:application --bind 127.0.0.1:8001 --workers 2 --worker-class gthread --threads 4 --timeout 60 --access-logfile - --error-logfile - --no-control-socket
# The SANA service account intentionally has unrestricted passwordless sudo.
# Remove the systemd sandbox restrictions that would silently block privileged
# commands after sudo changes the effective UID.
NoNewPrivileges=false
PrivateDevices=false
ProtectSystem=no
ProtectHome=false
RestrictSUIDSGID=false
RestrictAddressFamilies=
CapabilityBoundingSet=
EOF
    then
        sudo rm -f "$temp_dropin"
        fail "Could not write the Production Gunicorn systemd drop-in."
    fi

    sudo chown root:root "$temp_dropin"
    sudo chmod 0644 "$temp_dropin"
    sudo mv -f "$temp_dropin" "$BACKEND_UNIT_DROPIN"
    sudo systemctl daemon-reload

    local effective_exec
    effective_exec="$(sudo systemctl show "$SERVICE" --property=ExecStart --value)"
    [[ "$effective_exec" == *"--worker-class gthread"* && "$effective_exec" == *"--threads 4"* ]] ||
        fail "Systemd did not load the expected Production Gunicorn gthread command."

    local effective_sandbox
    effective_sandbox="$(sudo systemctl show "$SERVICE" --property=NoNewPrivileges --property=PrivateDevices --property=ProtectSystem --property=ProtectHome --property=RestrictSUIDSGID --value)"
    [[ "$effective_sandbox" == 
}

validate_systemd_gps_start() {
    echo "Running the prepared GPS worker through its production systemd sandbox..."

    sudo systemd-run \
        --quiet --wait --pipe --collect \
        --uid=sana \
        --gid=sana \
        --working-directory="$GPS_DIR" \
        --property="EnvironmentFile=/etc/sana-gps.env" \
        --property=UMask=0027 \
        --property=NoNewPrivileges=true \
        --property=PrivateTmp=true \
        --property=PrivateDevices=true \
        --property=ProtectSystem=strict \
        --property=ProtectHome=true \
        --property=ProtectKernelTunables=true \
        --property=ProtectKernelModules=true \
        --property=ProtectControlGroups=true \
        --property=LockPersonality=true \
        --property=RestrictSUIDSGID=true \
        --property="RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6" \
        --property=SystemCallArchitectures=native \
        --property=Environment=PYTHONDONTWRITEBYTECODE=1 \
        "$GPS_DIR/.venv/bin/python" -m app.main --check ||
        fail "Prepared GPS worker failed its PostgreSQL/Traccar systemd preflight; current production release was not changed."

    echo "Prepared GPS worker passed the production systemd preflight."
}

ensure_production_security_env() {
    echo "Validating required production secrets..."

    for key in SECRET_KEY DB_PASSWORD ALLOWED_HOSTS; do
        if ! sudo grep -Eq "^${key}=.+" "$BACKEND_ENV"; then
            fail "Required non-empty ${key} is missing from $BACKEND_ENV. Add it securely before deploying."
        fi
    done

    # Keep existing secret values untouched. Replace only the security flags,
    # atomically, so both systemd and one-shot deployment commands read the
    # same production-safe configuration after this point.
    local temp_env
    temp_env="$(sudo mktemp "${BACKEND_ENV}.XXXXXX")"
    sudo awk '!/^(DEBUG|SECURE_SSL_REDIRECT|SESSION_COOKIE_SECURE|CSRF_COOKIE_SECURE|SECURE_HSTS_SECONDS)=/' "$BACKEND_ENV" |
        sudo tee "$temp_env" >/dev/null
    printf '%s\n' \
        'DEBUG=False' \
        'SECURE_SSL_REDIRECT=True' \
        'SESSION_COOKIE_SECURE=True' \
        'CSRF_COOKIE_SECURE=True' \
        'SECURE_HSTS_SECONDS=31536000' |
        sudo tee -a "$temp_env" >/dev/null
    sudo chmod --reference="$BACKEND_ENV" "$temp_env"
    sudo chown --reference="$BACKEND_ENV" "$temp_env"
    sudo mv -f "$temp_env" "$BACKEND_ENV"
    echo "Production DEBUG, HTTPS redirects, secure cookies, and HSTS are enforced."
}

rollback() {
    local rc=$?
    if [[ "$rc" -ne 0 ]]; then
        if [[ "$BACKEND_UNIT_TOUCHED" -eq 1 ]]; then
            echo "Restoring the previous Production Gunicorn systemd configuration..."
            if [[ "$BACKEND_UNIT_EXISTED" -eq 1 && -n "$BACKEND_UNIT_BACKUP" && -f "$BACKEND_UNIT_BACKUP" ]]; then
                sudo mv -f "$BACKEND_UNIT_BACKUP" "$BACKEND_UNIT_DROPIN"
                BACKEND_UNIT_BACKUP=""
            else
                sudo rm -f "$BACKEND_UNIT_DROPIN"
            fi
            sudo systemctl daemon-reload || echo "WARNING: Could not reload systemd after restoring the Gunicorn configuration."
            BACKEND_UNIT_TOUCHED=0
            BACKEND_UNIT_EXISTED=0
        elif [[ -n "$BACKEND_UNIT_BACKUP" ]]; then
            sudo rm -f "$BACKEND_UNIT_BACKUP"
            BACKEND_UNIT_BACKUP=""
        fi

        if [[ "$GPS_ENV_TOUCHED" -eq 1 ]]; then
            if [[ "$GPS_ENV_EXISTED" -eq 1 && -n "$GPS_ENV_BACKUP" && -f "$GPS_ENV_BACKUP" ]]; then
                sudo mv -f "$GPS_ENV_BACKUP" /etc/sana-gps.env
                GPS_ENV_BACKUP=""
                echo "Previous Production GPS environment restored."
            else
                sudo rm -f /etc/sana-gps.env
                echo "New Production GPS environment removed."
            fi
        elif [[ -n "$GPS_ENV_BACKUP" ]]; then
            sudo rm -f "$GPS_ENV_BACKUP"
            GPS_ENV_BACKUP=""
        fi

        if [[ "$SWITCHED" -eq 1 ]]; then
            echo
            echo "Deployment failed. Restoring previous release..."

            if [[ -n "$PREVIOUS_TARGET" && -d "$PREVIOUS_TARGET" ]]; then
                sudo rm -f "$APP_ROOT/current.rollback"
                sudo ln -s "$PREVIOUS_TARGET" "$APP_ROOT/current.rollback"
                sudo mv -Tf "$APP_ROOT/current.rollback" "$CURRENT_LINK"
                sudo systemctl restart "$SERVICE" || true
                if [[ -x "$PREVIOUS_TARGET/sana-gps/.venv/bin/python" ]]; then
                    sudo systemctl restart "$GPS_SERVICE" || true
                else
                    sudo systemctl disable --now "$GPS_SERVICE" || true
                fi
                echo "Previous release restored: $PREVIOUS_TARGET"

                if [[ -n "$RELEASE_DIR" && -d "$RELEASE_DIR" ]]; then
                    sudo rm -rf -- "$RELEASE_DIR"
                    echo "Failed release removed."
                fi
            else
                echo "WARNING: Previous release target is unavailable."
            fi
        elif [[ "$RELEASE_CREATED" -eq 1 && -n "$RELEASE_DIR" && -d "$RELEASE_DIR" ]]; then
            echo "Removing incomplete release..."
            sudo rm -rf -- "$RELEASE_DIR"
        fi
    fi
}
trap rollback EXIT

[[ "$DEPLOY_USER" != "root" ]] || fail "Run this script as the deploy user, not root."

cd "$(dirname "$0")/.."
REPO_ROOT="$(pwd)"

[[ "$(git branch --show-current)" == "main" ]] || fail "Current branch must be main."
[[ -z "$(git status --porcelain)" ]] || fail "Git working tree is not clean. Commit or stash changes first."
git remote get-url origin | grep -q 'IrajAzarvand/SANA' || fail "Unexpected Git remote."

[[ -f "$BACKEND_ENV" ]] || fail "Production backend environment file is missing."
ensure_production_security_env
check_production_port
[[ -f "sana-backend/requirements-production.lock" ]] || fail "Production requirements lock is missing."
[[ -f "sana-panel/package-lock.json" ]] || fail "Frontend package-lock.json is missing."
[[ -f "sana-panel/.env" ]] || fail "Frontend .env is missing on the server."
[[ -f "sana-panel/.env.production" ]] || fail "Frontend .env.production is missing on the server."

grep -qx 'VITE_API_URL=/api' "sana-panel/.env.production" || fail "Production frontend API URL must be /api."

echo "Fetching latest main..."
git fetch origin main
git merge --ff-only origin/main

[[ "$(git rev-parse HEAD)" == "$(git rev-parse origin/main)" ]] ||
    fail "Local main is not equal to origin/main. Push your changes first."

COMMIT="$(git rev-parse HEAD)"
SHORT_SHA="$(git rev-parse --short HEAD)"
RELEASE_ID="$(date +%Y%m%d-%H%M%S)-$SHORT_SHA"
RELEASE_DIR="$RELEASES_DIR/$RELEASE_ID"

echo "Preparing release: $RELEASE_ID"

getent group sana >/dev/null ||
    fail "Required service group 'sana' does not exist."

sudo mkdir -p "$RELEASES_DIR"
sudo mkdir -m 2750 "$RELEASE_DIR"
RELEASE_CREATED=1
sudo chown "$DEPLOY_USER:sana" "$RELEASE_DIR"
sudo chmod 2750 "$RELEASE_DIR"

PREVIOUS_TARGET="$(readlink -f "$CURRENT_LINK" || true)"
[[ -n "$PREVIOUS_TARGET" && -d "$PREVIOUS_TARGET" ]] ||
    fail "Current production release is missing; refusing deployment."

echo "Extracting source..."
git archive "$COMMIT" | tar -x -C "$RELEASE_DIR"

BACKEND_DIR="$RELEASE_DIR/sana-backend"
FRONTEND_DIR="$RELEASE_DIR/sana-panel"
GPS_DIR="$RELEASE_DIR/sana-gps"

[[ -d "$BACKEND_DIR" && -d "$FRONTEND_DIR" && -d "$GPS_DIR" ]] ||
    fail "Expected backend, GPS worker, or frontend source directory is missing."

echo "Preparing frontend environment..."
cp "$REPO_ROOT/sana-panel/.env" "$FRONTEND_DIR/.env"
cp "$REPO_ROOT/sana-panel/.env.production" "$FRONTEND_DIR/.env.production"

echo "Installing frontend dependencies..."
(
    cd "$FRONTEND_DIR"
    npm ci
    VITE_API_URL=/api npm run build
)

[[ -d "$FRONTEND_DIR/dist" ]] || fail "Frontend build did not produce dist."

mkdir -p "$RELEASE_DIR/frontend"
mv "$FRONTEND_DIR/dist" "$RELEASE_DIR/frontend/dist"
rm -rf "$FRONTEND_DIR"

echo "Preparing backend..."
mv "$BACKEND_DIR" "$RELEASE_DIR/backend"
BACKEND_DIR="$RELEASE_DIR/backend"

python3.12 -m venv "$BACKEND_DIR/.venv"
"$BACKEND_DIR/.venv/bin/pip" install --index-url https://package-mirror.liara.ir/repository/pypi/simple/ --no-cache-dir -r "$BACKEND_DIR/requirements-production.lock"

echo "Preparing GPS worker runtime..."
[[ -f "$GPS_DIR/requirements-runtime.lock" ]] ||
    fail "GPS runtime dependency lock is missing."
python3.12 -m venv "$GPS_DIR/.venv"
"$GPS_DIR/.venv/bin/pip" install --require-hashes --index-url https://package-mirror.liara.ir/repository/pypi/simple/ --no-cache-dir -r "$GPS_DIR/requirements-runtime.lock"

echo "Provisioning restricted Production GPS credentials..."
if sudo test -f /etc/sana-gps.env; then
    GPS_ENV_BACKUP="$(sudo mktemp /etc/sana-gps.env.backup.XXXXXX)"
    if ! sudo cp -p /etc/sana-gps.env "$GPS_ENV_BACKUP"; then
        sudo rm -f "$GPS_ENV_BACKUP"
        GPS_ENV_BACKUP=""
        fail "Could not back up the existing Production GPS environment."
    fi
    GPS_ENV_EXISTED=1
fi
GPS_ENV_TOUCHED=1
sudo systemd-run \
    --quiet --wait --pipe --collect \
    --working-directory="$GPS_DIR" \
    --property="EnvironmentFile=$BACKEND_ENV" \
    --property=Environment=PYTHONDONTWRITEBYTECODE=1 \
    "$GPS_DIR/.venv/bin/python" -m app.configure_env --output /etc/sana-gps.env

[[ -d "$APP_ROOT/shared/media" ]] || fail "Shared media directory is missing."
ln -s "$APP_ROOT/shared/media" "$BACKEND_DIR/media"

run_django() {
    sudo systemd-run \
        --quiet --wait --pipe --collect \
        --uid="$DEPLOY_USER" \
        --working-directory="$BACKEND_DIR" \
        --property="EnvironmentFile=$BACKEND_ENV" \
        "$BACKEND_DIR/.venv/bin/python" "$BACKEND_DIR/manage.py" "$@"
}

echo "Checking Django configuration..."
run_django check

echo "Applying database migrations..."
run_django migrate --noinput

echo "Collecting static files..."
run_django collectstatic --noinput

# The release root inherits Nginx's default ACL from /opt/sana/releases.
# Normalize the completed tree so the service group can read/traverse every
# runtime file, including nested directories created by archive extraction,
# npm, pip, and collectstatic.
echo "Applying production release permissions..."
sudo chgrp -R sana "$RELEASE_DIR"
sudo chmod -R g+rX "$RELEASE_DIR"
sudo chmod 2750 "$RELEASE_DIR"

validate_release_access
validate_systemd_release_start
validate_systemd_gps_start
install_production_backend_unit

echo "Installing the Production GPS systemd unit..."
sudo install -o root -g root -m 0644 \
    "$RELEASE_DIR/deploy/systemd/sana-gps.service" \
    "/etc/systemd/system/$GPS_SERVICE"
sudo systemctl daemon-reload

echo "Activating release..."
sudo rm -f "$APP_ROOT/current.next"
sudo ln -s "$RELEASE_DIR" "$APP_ROOT/current.next"
sudo mv -Tf "$APP_ROOT/current.next" "$CURRENT_LINK"
SWITCHED=1

echo "Restarting production backend..."
sudo systemctl restart "$SERVICE"
sudo systemctl is-active --quiet "$SERVICE" || fail "Production backend service is not active."

echo "Restarting Production GPS worker..."
sudo systemctl restart "$GPS_SERVICE"
sudo systemctl is-active --quiet "$GPS_SERVICE" ||
    fail "Production GPS worker service is not active."
sudo systemctl enable "$GPS_SERVICE" >/dev/null

echo "Waiting for backend on port $PRODUCTION_PORT..."

BACKEND_READY=0

for attempt in {1..30}; do
    if curl --fail --silent --max-time 5 \
        -H "Host: $DOMAIN" \
        -H "X-Forwarded-Proto: https" \
        "http://127.0.0.1:$PRODUCTION_PORT/admin/login/" \
        -o /dev/null 2>/dev/null; then

        BACKEND_READY=1
        echo "Backend is ready (attempt $attempt)."
        break
    fi

    sleep 1
done

[[ "$BACKEND_READY" -eq 1 ]] ||
    fail "Backend did not become ready within 30 seconds."

if grep -q '^NESHAN_MAP_MATCHING_API_KEY_B64=' /etc/sana-gps.env; then
    echo "Neshan map matching credentials are configured."
else
    echo "Neshan map matching is disabled until its optional API key is configured."
fi

echo "Checking frontend through local HTTPS..."
curl --insecure --fail --silent --show-error --max-time 15 \
    --resolve "$DOMAIN:443:127.0.0.1" \
    "https://$DOMAIN/" \
    -o /dev/null || fail "Frontend health check failed."

if [[ -n "$GPS_ENV_BACKUP" ]]; then
    sudo rm -f "$GPS_ENV_BACKUP"
    GPS_ENV_BACKUP=""
fi
if [[ -n "$BACKEND_UNIT_BACKUP" ]]; then
    sudo rm -f "$BACKEND_UNIT_BACKUP"
    BACKEND_UNIT_BACKUP=""
fi
BACKEND_UNIT_TOUCHED=0
BACKEND_UNIT_EXISTED=0
GPS_ENV_TOUCHED=0
GPS_ENV_EXISTED=0
SWITCHED=0
RELEASE_CREATED=0

echo "Deployment successful."

echo "Pruning old releases (keeping three)..."
mapfile -t RELEASE_NAMES < <(
    sudo find "$RELEASES_DIR" -mindepth 1 -maxdepth 1 -type d \
        -printf '%f\n' | sort -r
)

COUNT=0
CURRENT_NAME="$(basename "$(readlink -f "$CURRENT_LINK")")"
PREVIOUS_NAME="$(basename "$PREVIOUS_TARGET")"

for NAME in "${RELEASE_NAMES[@]}"; do
    if [[ "$NAME" == "$CURRENT_NAME" || "$NAME" == "$PREVIOUS_NAME" ]]; then
        COUNT=$((COUNT + 1))
        continue
    fi

    if [[ "$COUNT" -lt 3 ]]; then
        COUNT=$((COUNT + 1))
        continue
    fi

    TARGET="$RELEASES_DIR/$NAME"
    case "$TARGET" in
        "$RELEASES_DIR"/20*) sudo rm -rf -- "$TARGET" || echo "WARNING: Could not remove $TARGET" ;;
        *) echo "WARNING: Skipping unexpected release path: $TARGET" ;;
    esac
done

echo
echo "Release: $RELEASE_ID"
echo "Commit:  $COMMIT"
echo "Current: $(readlink -f "$CURRENT_LINK")"
no\nno\nno\nno\nno' ]] ||
        fail "Production Backend systemd sandbox still blocks the explicitly authorized full-sudo service account: $effective_sandbox"

    echo "Production Gunicorn is configured for gthread and unrestricted system administration."
}

validate_systemd_gps_start() {
    echo "Running the prepared GPS worker through its production systemd sandbox..."

    sudo systemd-run \
        --quiet --wait --pipe --collect \
        --uid=sana \
        --gid=sana \
        --working-directory="$GPS_DIR" \
        --property="EnvironmentFile=/etc/sana-gps.env" \
        --property=UMask=0027 \
        --property=NoNewPrivileges=true \
        --property=PrivateTmp=true \
        --property=PrivateDevices=true \
        --property=ProtectSystem=strict \
        --property=ProtectHome=true \
        --property=ProtectKernelTunables=true \
        --property=ProtectKernelModules=true \
        --property=ProtectControlGroups=true \
        --property=LockPersonality=true \
        --property=RestrictSUIDSGID=true \
        --property="RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6" \
        --property=SystemCallArchitectures=native \
        --property=Environment=PYTHONDONTWRITEBYTECODE=1 \
        "$GPS_DIR/.venv/bin/python" -m app.main --check ||
        fail "Prepared GPS worker failed its PostgreSQL/Traccar systemd preflight; current production release was not changed."

    echo "Prepared GPS worker passed the production systemd preflight."
}

ensure_production_security_env() {
    echo "Validating required production secrets..."

    for key in SECRET_KEY DB_PASSWORD ALLOWED_HOSTS; do
        if ! sudo grep -Eq "^${key}=.+" "$BACKEND_ENV"; then
            fail "Required non-empty ${key} is missing from $BACKEND_ENV. Add it securely before deploying."
        fi
    done

    # Keep existing secret values untouched. Replace only the security flags,
    # atomically, so both systemd and one-shot deployment commands read the
    # same production-safe configuration after this point.
    local temp_env
    temp_env="$(sudo mktemp "${BACKEND_ENV}.XXXXXX")"
    sudo awk '!/^(DEBUG|SECURE_SSL_REDIRECT|SESSION_COOKIE_SECURE|CSRF_COOKIE_SECURE|SECURE_HSTS_SECONDS)=/' "$BACKEND_ENV" |
        sudo tee "$temp_env" >/dev/null
    printf '%s\n' \
        'DEBUG=False' \
        'SECURE_SSL_REDIRECT=True' \
        'SESSION_COOKIE_SECURE=True' \
        'CSRF_COOKIE_SECURE=True' \
        'SECURE_HSTS_SECONDS=31536000' |
        sudo tee -a "$temp_env" >/dev/null
    sudo chmod --reference="$BACKEND_ENV" "$temp_env"
    sudo chown --reference="$BACKEND_ENV" "$temp_env"
    sudo mv -f "$temp_env" "$BACKEND_ENV"
    echo "Production DEBUG, HTTPS redirects, secure cookies, and HSTS are enforced."
}

rollback() {
    local rc=$?
    if [[ "$rc" -ne 0 ]]; then
        if [[ "$BACKEND_UNIT_TOUCHED" -eq 1 ]]; then
            echo "Restoring the previous Production Gunicorn systemd configuration..."
            if [[ "$BACKEND_UNIT_EXISTED" -eq 1 && -n "$BACKEND_UNIT_BACKUP" && -f "$BACKEND_UNIT_BACKUP" ]]; then
                sudo mv -f "$BACKEND_UNIT_BACKUP" "$BACKEND_UNIT_DROPIN"
                BACKEND_UNIT_BACKUP=""
            else
                sudo rm -f "$BACKEND_UNIT_DROPIN"
            fi
            sudo systemctl daemon-reload || echo "WARNING: Could not reload systemd after restoring the Gunicorn configuration."
            BACKEND_UNIT_TOUCHED=0
            BACKEND_UNIT_EXISTED=0
        elif [[ -n "$BACKEND_UNIT_BACKUP" ]]; then
            sudo rm -f "$BACKEND_UNIT_BACKUP"
            BACKEND_UNIT_BACKUP=""
        fi

        if [[ "$GPS_ENV_TOUCHED" -eq 1 ]]; then
            if [[ "$GPS_ENV_EXISTED" -eq 1 && -n "$GPS_ENV_BACKUP" && -f "$GPS_ENV_BACKUP" ]]; then
                sudo mv -f "$GPS_ENV_BACKUP" /etc/sana-gps.env
                GPS_ENV_BACKUP=""
                echo "Previous Production GPS environment restored."
            else
                sudo rm -f /etc/sana-gps.env
                echo "New Production GPS environment removed."
            fi
        elif [[ -n "$GPS_ENV_BACKUP" ]]; then
            sudo rm -f "$GPS_ENV_BACKUP"
            GPS_ENV_BACKUP=""
        fi

        if [[ "$SWITCHED" -eq 1 ]]; then
            echo
            echo "Deployment failed. Restoring previous release..."

            if [[ -n "$PREVIOUS_TARGET" && -d "$PREVIOUS_TARGET" ]]; then
                sudo rm -f "$APP_ROOT/current.rollback"
                sudo ln -s "$PREVIOUS_TARGET" "$APP_ROOT/current.rollback"
                sudo mv -Tf "$APP_ROOT/current.rollback" "$CURRENT_LINK"
                sudo systemctl restart "$SERVICE" || true
                if [[ -x "$PREVIOUS_TARGET/sana-gps/.venv/bin/python" ]]; then
                    sudo systemctl restart "$GPS_SERVICE" || true
                else
                    sudo systemctl disable --now "$GPS_SERVICE" || true
                fi
                echo "Previous release restored: $PREVIOUS_TARGET"

                if [[ -n "$RELEASE_DIR" && -d "$RELEASE_DIR" ]]; then
                    sudo rm -rf -- "$RELEASE_DIR"
                    echo "Failed release removed."
                fi
            else
                echo "WARNING: Previous release target is unavailable."
            fi
        elif [[ "$RELEASE_CREATED" -eq 1 && -n "$RELEASE_DIR" && -d "$RELEASE_DIR" ]]; then
            echo "Removing incomplete release..."
            sudo rm -rf -- "$RELEASE_DIR"
        fi
    fi
}
trap rollback EXIT

[[ "$DEPLOY_USER" != "root" ]] || fail "Run this script as the deploy user, not root."

cd "$(dirname "$0")/.."
REPO_ROOT="$(pwd)"

[[ "$(git branch --show-current)" == "main" ]] || fail "Current branch must be main."
[[ -z "$(git status --porcelain)" ]] || fail "Git working tree is not clean. Commit or stash changes first."
git remote get-url origin | grep -q 'IrajAzarvand/SANA' || fail "Unexpected Git remote."

[[ -f "$BACKEND_ENV" ]] || fail "Production backend environment file is missing."
ensure_production_security_env
check_production_port
[[ -f "sana-backend/requirements-production.lock" ]] || fail "Production requirements lock is missing."
[[ -f "sana-panel/package-lock.json" ]] || fail "Frontend package-lock.json is missing."
[[ -f "sana-panel/.env" ]] || fail "Frontend .env is missing on the server."
[[ -f "sana-panel/.env.production" ]] || fail "Frontend .env.production is missing on the server."

grep -qx 'VITE_API_URL=/api' "sana-panel/.env.production" || fail "Production frontend API URL must be /api."

echo "Fetching latest main..."
git fetch origin main
git merge --ff-only origin/main

[[ "$(git rev-parse HEAD)" == "$(git rev-parse origin/main)" ]] ||
    fail "Local main is not equal to origin/main. Push your changes first."

COMMIT="$(git rev-parse HEAD)"
SHORT_SHA="$(git rev-parse --short HEAD)"
RELEASE_ID="$(date +%Y%m%d-%H%M%S)-$SHORT_SHA"
RELEASE_DIR="$RELEASES_DIR/$RELEASE_ID"

echo "Preparing release: $RELEASE_ID"

getent group sana >/dev/null ||
    fail "Required service group 'sana' does not exist."

sudo mkdir -p "$RELEASES_DIR"
sudo mkdir -m 2750 "$RELEASE_DIR"
RELEASE_CREATED=1
sudo chown "$DEPLOY_USER:sana" "$RELEASE_DIR"
sudo chmod 2750 "$RELEASE_DIR"

PREVIOUS_TARGET="$(readlink -f "$CURRENT_LINK" || true)"
[[ -n "$PREVIOUS_TARGET" && -d "$PREVIOUS_TARGET" ]] ||
    fail "Current production release is missing; refusing deployment."

echo "Extracting source..."
git archive "$COMMIT" | tar -x -C "$RELEASE_DIR"

BACKEND_DIR="$RELEASE_DIR/sana-backend"
FRONTEND_DIR="$RELEASE_DIR/sana-panel"
GPS_DIR="$RELEASE_DIR/sana-gps"

[[ -d "$BACKEND_DIR" && -d "$FRONTEND_DIR" && -d "$GPS_DIR" ]] ||
    fail "Expected backend, GPS worker, or frontend source directory is missing."

echo "Preparing frontend environment..."
cp "$REPO_ROOT/sana-panel/.env" "$FRONTEND_DIR/.env"
cp "$REPO_ROOT/sana-panel/.env.production" "$FRONTEND_DIR/.env.production"

echo "Installing frontend dependencies..."
(
    cd "$FRONTEND_DIR"
    npm ci
    VITE_API_URL=/api npm run build
)

[[ -d "$FRONTEND_DIR/dist" ]] || fail "Frontend build did not produce dist."

mkdir -p "$RELEASE_DIR/frontend"
mv "$FRONTEND_DIR/dist" "$RELEASE_DIR/frontend/dist"
rm -rf "$FRONTEND_DIR"

echo "Preparing backend..."
mv "$BACKEND_DIR" "$RELEASE_DIR/backend"
BACKEND_DIR="$RELEASE_DIR/backend"

python3.12 -m venv "$BACKEND_DIR/.venv"
"$BACKEND_DIR/.venv/bin/pip" install --index-url https://package-mirror.liara.ir/repository/pypi/simple/ --no-cache-dir -r "$BACKEND_DIR/requirements-production.lock"

echo "Preparing GPS worker runtime..."
[[ -f "$GPS_DIR/requirements-runtime.lock" ]] ||
    fail "GPS runtime dependency lock is missing."
python3.12 -m venv "$GPS_DIR/.venv"
"$GPS_DIR/.venv/bin/pip" install --require-hashes --index-url https://package-mirror.liara.ir/repository/pypi/simple/ --no-cache-dir -r "$GPS_DIR/requirements-runtime.lock"

echo "Provisioning restricted Production GPS credentials..."
if sudo test -f /etc/sana-gps.env; then
    GPS_ENV_BACKUP="$(sudo mktemp /etc/sana-gps.env.backup.XXXXXX)"
    if ! sudo cp -p /etc/sana-gps.env "$GPS_ENV_BACKUP"; then
        sudo rm -f "$GPS_ENV_BACKUP"
        GPS_ENV_BACKUP=""
        fail "Could not back up the existing Production GPS environment."
    fi
    GPS_ENV_EXISTED=1
fi
GPS_ENV_TOUCHED=1
sudo systemd-run \
    --quiet --wait --pipe --collect \
    --working-directory="$GPS_DIR" \
    --property="EnvironmentFile=$BACKEND_ENV" \
    --property=Environment=PYTHONDONTWRITEBYTECODE=1 \
    "$GPS_DIR/.venv/bin/python" -m app.configure_env --output /etc/sana-gps.env

[[ -d "$APP_ROOT/shared/media" ]] || fail "Shared media directory is missing."
ln -s "$APP_ROOT/shared/media" "$BACKEND_DIR/media"

run_django() {
    sudo systemd-run \
        --quiet --wait --pipe --collect \
        --uid="$DEPLOY_USER" \
        --working-directory="$BACKEND_DIR" \
        --property="EnvironmentFile=$BACKEND_ENV" \
        "$BACKEND_DIR/.venv/bin/python" "$BACKEND_DIR/manage.py" "$@"
}

echo "Checking Django configuration..."
run_django check

echo "Applying database migrations..."
run_django migrate --noinput

echo "Collecting static files..."
run_django collectstatic --noinput

# The release root inherits Nginx's default ACL from /opt/sana/releases.
# Normalize the completed tree so the service group can read/traverse every
# runtime file, including nested directories created by archive extraction,
# npm, pip, and collectstatic.
echo "Applying production release permissions..."
sudo chgrp -R sana "$RELEASE_DIR"
sudo chmod -R g+rX "$RELEASE_DIR"
sudo chmod 2750 "$RELEASE_DIR"

validate_release_access
validate_systemd_release_start
validate_systemd_gps_start
install_production_backend_unit

echo "Installing the Production GPS systemd unit..."
sudo install -o root -g root -m 0644 \
    "$RELEASE_DIR/deploy/systemd/sana-gps.service" \
    "/etc/systemd/system/$GPS_SERVICE"
sudo systemctl daemon-reload

echo "Activating release..."
sudo rm -f "$APP_ROOT/current.next"
sudo ln -s "$RELEASE_DIR" "$APP_ROOT/current.next"
sudo mv -Tf "$APP_ROOT/current.next" "$CURRENT_LINK"
SWITCHED=1

echo "Restarting production backend..."
sudo systemctl restart "$SERVICE"
sudo systemctl is-active --quiet "$SERVICE" || fail "Production backend service is not active."

echo "Restarting Production GPS worker..."
sudo systemctl restart "$GPS_SERVICE"
sudo systemctl is-active --quiet "$GPS_SERVICE" ||
    fail "Production GPS worker service is not active."
sudo systemctl enable "$GPS_SERVICE" >/dev/null

echo "Waiting for backend on port $PRODUCTION_PORT..."

BACKEND_READY=0

for attempt in {1..30}; do
    if curl --fail --silent --max-time 5 \
        -H "Host: $DOMAIN" \
        -H "X-Forwarded-Proto: https" \
        "http://127.0.0.1:$PRODUCTION_PORT/admin/login/" \
        -o /dev/null 2>/dev/null; then

        BACKEND_READY=1
        echo "Backend is ready (attempt $attempt)."
        break
    fi

    sleep 1
done

[[ "$BACKEND_READY" -eq 1 ]] ||
    fail "Backend did not become ready within 30 seconds."

if grep -q '^NESHAN_MAP_MATCHING_API_KEY_B64=' /etc/sana-gps.env; then
    echo "Neshan map matching credentials are configured."
else
    echo "Neshan map matching is disabled until its optional API key is configured."
fi

echo "Checking frontend through local HTTPS..."
curl --insecure --fail --silent --show-error --max-time 15 \
    --resolve "$DOMAIN:443:127.0.0.1" \
    "https://$DOMAIN/" \
    -o /dev/null || fail "Frontend health check failed."

if [[ -n "$GPS_ENV_BACKUP" ]]; then
    sudo rm -f "$GPS_ENV_BACKUP"
    GPS_ENV_BACKUP=""
fi
if [[ -n "$BACKEND_UNIT_BACKUP" ]]; then
    sudo rm -f "$BACKEND_UNIT_BACKUP"
    BACKEND_UNIT_BACKUP=""
fi
BACKEND_UNIT_TOUCHED=0
BACKEND_UNIT_EXISTED=0
GPS_ENV_TOUCHED=0
GPS_ENV_EXISTED=0
SWITCHED=0
RELEASE_CREATED=0

echo "Deployment successful."

echo "Pruning old releases (keeping three)..."
mapfile -t RELEASE_NAMES < <(
    sudo find "$RELEASES_DIR" -mindepth 1 -maxdepth 1 -type d \
        -printf '%f\n' | sort -r
)

COUNT=0
CURRENT_NAME="$(basename "$(readlink -f "$CURRENT_LINK")")"
PREVIOUS_NAME="$(basename "$PREVIOUS_TARGET")"

for NAME in "${RELEASE_NAMES[@]}"; do
    if [[ "$NAME" == "$CURRENT_NAME" || "$NAME" == "$PREVIOUS_NAME" ]]; then
        COUNT=$((COUNT + 1))
        continue
    fi

    if [[ "$COUNT" -lt 3 ]]; then
        COUNT=$((COUNT + 1))
        continue
    fi

    TARGET="$RELEASES_DIR/$NAME"
    case "$TARGET" in
        "$RELEASES_DIR"/20*) sudo rm -rf -- "$TARGET" || echo "WARNING: Could not remove $TARGET" ;;
        *) echo "WARNING: Skipping unexpected release path: $TARGET" ;;
    esac
done

echo
echo "Release: $RELEASE_ID"
echo "Commit:  $COMMIT"
echo "Current: $(readlink -f "$CURRENT_LINK")"
