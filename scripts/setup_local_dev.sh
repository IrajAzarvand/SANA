#!/usr/bin/env bash
# SANA local development bootstrap. Never use this script on a production host.
# It is intentionally independent from deploy_sana.sh and reset_sana_db.sh.

set -Eeuo pipefail
IFS=$'\n\t'

PYTHON_VERSION="3.12.16"
PYTHON_SHA256="b5796915dc45ff745cfb4e990a7e7c93d6f546328a102ce31448d69ebc37575c"
PYTHON_PREFIX="/opt/python/$PYTHON_VERSION"
DB_NAME="sana_db"
DB_USER="sana_user"
DB_PASSWORD="sana_password_123"

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
BACKEND="$ROOT/sana-backend"
GPS="$ROOT/sana-gps"
PANEL="$ROOT/sana-panel"
TRACCAR_ROOT="${TRACCAR_ROOT:-$(cd -- "$ROOT/.." && pwd)/traccar}"

die() { echo "ERROR: $*" >&2; exit 1; }
step() {
    echo
    echo "============================================================"
    echo "▶ $*"
    echo "============================================================"
}

[[ "$EUID" -ne 0 ]] || die "با کاربر عادی اجرا کن؛ اسکریپت در صورت نیاز sudo می‌زند."
[[ -f "$BACKEND/manage.py" ]] || die "sana-backend/manage.py پیدا نشد."
[[ -f "$BACKEND/requirements-production.lock" ]] || die "requirements-production.lock پیدا نشد."
[[ -f "$GPS/requirements.txt" && -f "$GPS/sql/0000_roles.sql" && -f "$GPS/sql/0001_traccar_authoritative_schema.sql" ]] || die "فایل‌های لازم GPS پیدا نشدند."
[[ -f "$PANEL/package-lock.json" ]] || die "sana-panel/package-lock.json پیدا نشد."
command -v sudo >/dev/null 2>&1 || die "sudo نصب نیست."

if [[ -r /etc/os-release ]]; then
    . /etc/os-release
    [[ "$ID" == "ubuntu" || "${ID_LIKE:-}" == *debian* ]] || die "فقط Ubuntu/Debian پشتیبانی می‌شود."
else
    die "تشخیص سیستم‌عامل ممکن نیست."
fi

echo "SANA local development setup"
echo "Project: $ROOT"
echo "Local database: $DB_NAME"
echo "Traccar source: $TRACCAR_ROOT"
echo
echo "هشدار: دیتابیس محلی '$DB_NAME' حذف و از نو ساخته می‌شود."
echo "این اسکریپت به هیچ آدرس یا سرویس Production متصل نمی‌شود."
read -r -p "برای ادامه دقیقاً عبارت RESET LOCAL SANA را وارد کن: " CONFIRM
[[ "$CONFIRM" == "RESET LOCAL SANA" ]] || die "تأیید نشد؛ تغییری اعمال نشد."

step "نصب وابستگی‌های سیستم‌عامل، PostgreSQL/PostGIS و Java 21"
sudo -v
sudo apt-get update
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y \
    build-essential curl ca-certificates wget \
    libssl-dev zlib1g-dev libbz2-dev libreadline-dev libsqlite3-dev \
    libffi-dev liblzma-dev tk-dev libncurses-dev libgdbm-dev libnss3-dev \
    libpq-dev uuid-dev xz-utils \
    libgdal-dev libgeos-dev libproj-dev gdal-bin \
    postgresql postgresql-contrib postgis \
    openjdk-21-jdk
PG_MAJOR="$(pg_config --version | awk '{print $2}' | cut -d. -f1)"
[[ "$PG_MAJOR" =~ ^[0-9]+$ ]] || die "تشخیص نسخه PostgreSQL ناموفق بود."
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y \
    "postgresql-$PG_MAJOR-postgis-3" "postgresql-$PG_MAJOR-postgis-3-scripts"

step "نصب Python $PYTHON_VERSION در /opt (بدون تغییر Python سیستم)"
PYTHON_BIN="$PYTHON_PREFIX/bin/python3.12"
if [[ ! -x "$PYTHON_BIN" ]] || ! "$PYTHON_BIN" -c 'import ssl, sqlite3, venv' >/dev/null 2>&1; then
    BUILD_DIR="$(mktemp -d)"
    trap 'rm -rf -- "$BUILD_DIR"' EXIT
    ARCHIVE="$BUILD_DIR/Python-$PYTHON_VERSION.tgz"
    curl --fail --location --retry 3 \
        "https://www.python.org/ftp/python/$PYTHON_VERSION/Python-$PYTHON_VERSION.tgz" \
        --output "$ARCHIVE"
    echo "$PYTHON_SHA256  $ARCHIVE" | sha256sum --check --status || die "SHA256 فایل Python معتبر نیست."
    tar -xzf "$ARCHIVE" -C "$BUILD_DIR"
    (
        cd "$BUILD_DIR/Python-$PYTHON_VERSION"
        ./configure --prefix="$PYTHON_PREFIX" --with-ensurepip=install
        JOBS="$(nproc)"
        (( JOBS > 4 )) && JOBS=4
        make -j"$JOBS"
        sudo make altinstall
    )
fi
"$PYTHON_BIN" -c 'import ssl, sqlite3, venv; print("Python:", __import__("sys").version.split()[0]); print("OpenSSL:", ssl.OPENSSL_VERSION)'
"$PYTHON_BIN" -m pip --version

step "بررسی Node.js"
NODE_MAJOR="0"
if command -v node >/dev/null 2>&1; then
    NODE_MAJOR="$(node -p 'process.versions.node.split(".")[0]')"
fi
if [[ "$NODE_MAJOR" != "22" ]]; then
    echo "Node.js 22.x پیدا نشد؛ نصب نسخه 22 از مخزن رسمی NodeSource..."
    curl --fail --location --retry 3 https://deb.nodesource.com/setup_22.x | sudo -E bash -
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -y nodejs
fi
command -v npm >/dev/null 2>&1 || die "npm پس از نصب Node.js در دسترس نیست."
NODE_MAJOR="$(node -p 'process.versions.node.split(".")[0]')"
[[ "$NODE_MAJOR" == "22" ]] || die "نصب Node.js 22.x موفق نبود؛ نسخه فعلی: $(node --version)"
echo "Node: $(node --version) | npm: $(npm --version)"

step "راه‌اندازی PostgreSQL محلی و ایجاد نقش sana_user"
sudo systemctl enable --now postgresql
pg_isready -h 127.0.0.1 -p 5432 >/dev/null || die "PostgreSQL روی 127.0.0.1:5432 آماده نیست."

sudo -u postgres psql -X -v ON_ERROR_STOP=1 -d postgres <<SQL
DO \$role\$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$DB_USER') THEN
        CREATE ROLE $DB_USER LOGIN NOSUPERUSER CREATEDB NOCREATEROLE INHERIT;
    END IF;
END
\$role\$;
ALTER ROLE $DB_USER WITH LOGIN NOSUPERUSER CREATEDB NOCREATEROLE INHERIT PASSWORD '$DB_PASSWORD';
SQL

sudo -u postgres psql -X -v ON_ERROR_STOP=1 -d postgres <<SQL
SELECT pg_terminate_backend(pid)
FROM pg_stat_activity
WHERE datname = '$DB_NAME' AND pid <> pg_backend_pid();
DROP DATABASE IF EXISTS $DB_NAME;
CREATE DATABASE $DB_NAME OWNER $DB_USER;
SQL
PGPASSWORD="$DB_PASSWORD" psql -X -h 127.0.0.1 -p 5432 -U "$DB_USER" -d "$DB_NAME" \
    -v ON_ERROR_STOP=1 -c "SELECT current_database(), current_user;" >/dev/null

step "آماده‌سازی قالب PostGIS برای دیتابیس‌های تست Django"
sudo -u postgres psql -X -v ON_ERROR_STOP=1 -d postgres <<'SQL'
SELECT pg_terminate_backend(pid)
FROM pg_stat_activity
WHERE datname = 'sana_test_template' AND pid <> pg_backend_pid();
SQL
sudo -u postgres dropdb --if-exists sana_test_template
sudo -u postgres createdb --template=template0 --owner=postgres sana_test_template
sudo -u postgres psql -X -v ON_ERROR_STOP=1 -d sana_test_template \
    -c "CREATE EXTENSION IF NOT EXISTS postgis;"
sudo -u postgres psql -X -v ON_ERROR_STOP=1 -d postgres \
    -c "ALTER DATABASE sana_test_template IS_TEMPLATE true; GRANT CONNECT ON DATABASE sana_test_template TO $DB_USER;"

step "ساخت یا ترمیم محیط‌های مجازی Python"
prepare_venv() {
    local venv_dir="$1"
    if [[ -x "$venv_dir/bin/python" ]] &&
       "$venv_dir/bin/python" -c 'import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 12) else 1)' >/dev/null 2>&1; then
        echo "Keeping compatible venv: $venv_dir"
    else
        if [[ -e "$venv_dir" ]]; then
            local backup="$venv_dir.backup.$(date +%Y%m%d%H%M%S)"
            mv -- "$venv_dir" "$backup"
            echo "Old venv preserved at: $backup"
        fi
        "$PYTHON_BIN" -m venv "$venv_dir"
    fi
    "$venv_dir/bin/python" -m pip install --upgrade pip
}
prepare_venv "$BACKEND/venv"
"$BACKEND/venv/bin/python" -m pip install -r "$BACKEND/requirements-production.lock"
"$BACKEND/venv/bin/python" -m pip check
prepare_venv "$GPS/venv"
"$GPS/venv/bin/python" -m pip install -r "$GPS/requirements.txt"
"$GPS/venv/bin/python" -m pip check

step "ساخت فایل‌های محیطی محلی (حفظ سایر کلیدهای موجود)"
"$PYTHON_BIN" - "$BACKEND/.env" "$GPS/.env" "$PANEL/.env.development" "$DB_NAME" "$DB_USER" "$DB_PASSWORD" <<'PY'
from pathlib import Path
import secrets
import sys

backend_path, gps_path, panel_path, db_name, db_user, db_password = sys.argv[1:]
backend, gps, panel = Path(backend_path), Path(gps_path), Path(panel_path)

def read_env(path):
    result = {}
    if path.exists():
        for line in path.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep:
                result[key.strip()] = value.strip().strip('"').strip("'")
    return result

def update_env(path, values):
    lines = path.read_text().splitlines() if path.exists() else []
    keys = set(values)
    kept = [line for line in lines if line.partition("=")[0].strip() not in keys]
    if kept and kept[-1].strip():
        kept.append("")
    kept.extend(f"{key}={value}" for key, value in values.items())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(kept).rstrip() + "\n")
    path.chmod(0o600)

backend_existing = read_env(backend)

# Never copy Traccar credentials from an existing environment file: it may
# contain production credentials. Local Traccar credentials can be configured
# after the local Traccar server is provisioned.
update_env(backend, {
    "SECRET_KEY": secrets.token_urlsafe(64),
    "DEBUG": "True",
    "ALLOWED_HOSTS": "localhost,127.0.0.1",
    "DB_NAME": db_name, "DB_USER": db_user, "DB_PASSWORD": db_password,
    "DB_HOST": "127.0.0.1", "DB_PORT": "5432",
    "CORS_ALLOWED_ORIGINS": "http://localhost:5173,http://127.0.0.1:5173",
    "TRACCAR_API_URL": "http://127.0.0.1:8082/api",
    "TRACCAR_API_USERNAME": "",
    "TRACCAR_API_PASSWORD": "",
    "SECURE_SSL_REDIRECT": "False",
    "SESSION_COOKIE_SECURE": "False",
    "CSRF_COOKIE_SECURE": "False",
})
update_env(gps, {
    "NESHAN_MAP_MATCHING_API_KEY": "",
    "SANA_GPS_DB_HOST": "127.0.0.1",
    "SANA_GPS_DB_PORT": "5432",
    "SANA_GPS_DB_NAME": db_name,
    "SANA_GPS_DB_USER": db_user,
    "SANA_GPS_DB_PASSWORD": db_password,
    "SANA_GPS_TRACCAR_API_URL": "http://127.0.0.1:8082/api",
    "SANA_GPS_TRACCAR_API_USERNAME": "",
    "SANA_GPS_TRACCAR_API_PASSWORD": "",
})
update_env(panel, {"VITE_API_URL": "http://127.0.0.1:8000/api"})
print("Local env files updated; production secrets and Traccar credentials were not reused.")
PY

step "ایجاد schema پایه، Migrationهای Django و schema نهایی GPS"
sudo -u postgres psql -X -v ON_ERROR_STOP=1 -d "$DB_NAME" < "$GPS/sql/0000_roles.sql"
(
    cd "$BACKEND"
    # python-decouple reads the local .env from this directory.
    ./venv/bin/python manage.py migrate --noinput
    ./venv/bin/python manage.py check
    ./venv/bin/python manage.py makemigrations --check --dry-run
)
sudo -u postgres psql -X -v ON_ERROR_STOP=1 -d "$DB_NAME" < "$GPS/sql/0001_traccar_authoritative_schema.sql"
PGPASSWORD="$DB_PASSWORD" psql -X -h 127.0.0.1 -U "$DB_USER" -d "$DB_NAME" -v ON_ERROR_STOP=1 <<'SQL'
SELECT postgis_full_version();
SELECT
    to_regclass('gps.map_matched_position') AS map_matched_position,
    to_regclass('gps.map_matching_watchers') AS map_matching_watchers,
    to_regclass('gps.current_state') AS legacy_current_state;
SQL

step "نصب وابستگی‌های پنل و بررسی Build"
(
    cd "$PANEL"
    npm ci
    npm run build
)

step "ساخت Traccar 6.16.0 از سورس محلی، اگر موجود باشد"
if [[ -d "$TRACCAR_ROOT" && -x "$TRACCAR_ROOT/gradlew" ]]; then
    if [[ -f "$TRACCAR_ROOT/build.gradle" ]] && grep -qs '6.16.0' "$TRACCAR_ROOT/build.gradle"; then
        (
            cd "$TRACCAR_ROOT"
            export JAVA_HOME="/usr/lib/jvm/java-21-openjdk-amd64"
            export PATH="$JAVA_HOME/bin:$PATH"
            ./gradlew build
        )
        echo "Traccar build completed; no system service was installed or started."
    else
        echo "WARNING: version 6.16.0 was not confirmed in Traccar build files; build skipped."
    fi
else
    echo "WARNING: Traccar source not found at $TRACCAR_ROOT; build skipped."
fi

step "ساخت مدیر سایت (اختیاری)"
read -r -p "الان حساب مدیر Django ساخته شود؟ [y/N]: " CREATE_ADMIN
if [[ "$CREATE_ADMIN" =~ ^[Yy]$ ]]; then
    (
        cd "$BACKEND"
        ./venv/bin/python manage.py createsuperuser
    )
fi

echo
echo "============================================================"
echo "✅ آماده‌سازی پایه محیط توسعه SANA تمام شد."
echo "Backend: cd \"$BACKEND\" && ./venv/bin/python manage.py runserver 127.0.0.1:8000"
echo "GPS: cd \"$GPS\" && set -a && . ./.env && set +a && ./venv/bin/python -m app.main"
echo "Panel: cd \"$PANEL\" && npm run dev -- --host 127.0.0.1"
echo "Database: $DB_NAME @ 127.0.0.1:5432"
echo "Django tests: cd \"$BACKEND\" && ./venv/bin/python manage.py test --settings=sana_core.test_settings"
echo "No systemd application services were created, stopped, or restarted."
echo "The two production scripts were not modified."
echo "Development DB password is intentionally fixed in this local-only script; never use it in production."
echo "============================================================"
