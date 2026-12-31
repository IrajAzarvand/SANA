"""
Django settings for sana_core project.
"""

from pathlib import Path
from datetime import timedelta
from decouple import config

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent


# Keep development diagnostics enabled by default; deployment explicitly sets
# DEBUG=False in the protected production environment file.
DEBUG = config('DEBUG', default=True, cast=bool)

# Never fall back to a source-controlled signing key. Each environment must
# provide its own stable, randomly generated key.
SECRET_KEY = config('SECRET_KEY')

ALLOWED_HOSTS = config('ALLOWED_HOSTS', default='localhost,127.0.0.1,192.168.1.132', cast=lambda v: [s.strip() for s in v.split(',')])


# Application definition

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.gis',  # برای PostGIS
    'django.contrib.postgres',  # PostgreSQL exclusion constraints and range operators

    # Third party
    'rest_framework',
    'rest_framework_simplejwt',
    'corsheaders',
    'django_filters',
    'drf_spectacular',

    # Local apps
    'accounts',
    'organizations',
    'fleet',
    'dashboard',
    'ops_monitoring.apps.OpsMonitoringConfig',
    'django_jalali',
]

MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',  # باید اول باشه
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'sana_core.middleware.APIErrorResponseMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'sana_core.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'sana_core.wsgi.application'


# Database
# https://docs.djangoproject.com/en/5.0/ref/settings/#databases

DATABASES = {
    # One PostgreSQL login is used by the SANA backend and GPS data queries.
    # Application-level tenant/role permissions are enforced in Django, not here.
    'default': {
        'ENGINE': 'django.contrib.gis.db.backends.postgis',
        'NAME': config('DB_NAME', default='sana_db'),
        'USER': config('DB_USER', default='sana_user'),
        # No built-in database password: provide it through the environment.
        'PASSWORD': config('DB_PASSWORD'),
        'HOST': config('DB_HOST', default='localhost'),
        'PORT': config('DB_PORT', default='5432'),
    },
}


# Custom User Model
# Traccar is the authoritative source for raw/current GPS positions.
TRACCAR_API_URL = config('TRACCAR_API_URL', default='http://127.0.0.1:8082/api')
TRACCAR_API_USERNAME = config('TRACCAR_API_USERNAME', default='')
TRACCAR_API_PASSWORD = config('TRACCAR_API_PASSWORD', default='')
# Must match Traccar's report.maxPositions setting (50,000 by default in 6.16).
TRACCAR_REPORT_MAX_POSITIONS = config('TRACCAR_REPORT_MAX_POSITIONS', default=50000, cast=int)
if TRACCAR_REPORT_MAX_POSITIONS <= 0:
    raise ValueError('TRACCAR_REPORT_MAX_POSITIONS must be a positive integer')

AUTH_USER_MODEL = 'accounts.User'


# Password validation
# https://docs.djangoproject.com/en/5.0/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]


# Internationalization
# https://docs.djangoproject.com/en/5.0/topics/i18n/

LANGUAGE_CODE = 'fa-ir'
TIME_ZONE = 'Asia/Tehran'
USE_I18N = True
USE_TZ = True


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/5.0/howto/static-files/

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'


# Default primary key field type
# https://docs.djangoproject.com/en/5.0/ref/settings/#default-auto-field

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'


# REST Framework
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'accounts.authentication.ContractAwareJWTAuthentication',
    ),
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticated',
    ),
    'DEFAULT_FILTER_BACKENDS': (
        'django_filters.rest_framework.DjangoFilterBackend',
        'rest_framework.filters.SearchFilter',
        'rest_framework.filters.OrderingFilter',
    ),
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 20,
    'DEFAULT_THROTTLE_RATES': {
        'auth_login': '10/min',
        'auth_refresh': '60/min',
        'password_change': '5/min',
        'device_list': '30/min',
        'personal_alert_preferences': '30/min',
        'personal_alerts': '30/min',
        'panel_notifications': '30/min',
        'personal_report_history': '240/min',
        'personal_map_activity': '30/min',
        'personal_map_positions': '20/min',
        'personal_map_routes': '20/min',
        'dashboard_stats': '30/min',
    },
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
    'EXCEPTION_HANDLER': 'sana_core.exceptions.api_exception_handler',
}


# Simple JWT
SIMPLE_JWT = {
    'TOKEN_REFRESH_SERIALIZER': 'accounts.serializers.ContractAwareTokenRefreshSerializer',
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=15),
    'REFRESH_TOKEN_LIFETIME': timedelta(hours=12),
    'ROTATE_REFRESH_TOKENS': True,
    'BLACKLIST_AFTER_ROTATION': False,
    'AUTH_HEADER_TYPES': ('Bearer',),
}


# CORS
CORS_ALLOWED_ORIGINS = config(
    'CORS_ALLOWED_ORIGINS',
    default='http://localhost:5173,http://192.168.1.132:5173',
    cast=lambda v: [s.strip() for s in v.split(',') if s.strip()]
)
CORS_ALLOW_CREDENTIALS = True

# Reverse proxy and production security.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

CSRF_TRUSTED_ORIGINS = config(
    'CSRF_TRUSTED_ORIGINS',
    default='',
    cast=lambda v: [s.strip() for s in v.split(',') if s.strip()]
)

# Development remains convenient when DEBUG=True. Production deployment
# explicitly sets all three flags to True in /etc/sana-backend.env.
SECURE_SSL_REDIRECT = config('SECURE_SSL_REDIRECT', default=not DEBUG, cast=bool)
SESSION_COOKIE_SECURE = config('SESSION_COOKIE_SECURE', default=not DEBUG, cast=bool)
CSRF_COOKIE_SECURE = config('CSRF_COOKIE_SECURE', default=not DEBUG, cast=bool)

# HSTS is enabled for one year by the production deployment script. Keep
# includeSubDomains and preload disabled until every subdomain is HTTPS-ready.
SECURE_HSTS_SECONDS = config('SECURE_HSTS_SECONDS', default=0, cast=int)
SECURE_HSTS_INCLUDE_SUBDOMAINS = config(
    'SECURE_HSTS_INCLUDE_SUBDOMAINS', default=False, cast=bool
)
SECURE_HSTS_PRELOAD = config(
    'SECURE_HSTS_PRELOAD', default=False, cast=bool
)

SECURE_CONTENT_TYPE_NOSNIFF = True


# drf-spectacular
SPECTACULAR_SETTINGS = {
    'TITLE': 'SANA API',
    'DESCRIPTION': (
        'رابط برنامه‌نویسی سامانه سانا برای احراز هویت، کاربران، سازمان‌ها و شعب، '
        'قراردادها و پرداخت‌ها، ناوگان و دستگاه‌ها، داشبورد و گزارش‌های GPS.\n\n'
        'بیشتر مسیرهای API نیازمند احراز هویت هستند و مسیرهای چرخه توکن قواعد اختصاصی خود را دارند. '
        'درخواست‌های احراز هویت‌شده با JWT باید از هدر Authorization با قالب Bearer استفاده کنند. '
        'اعتبار توکن علاوه بر امضای JWT به وضعیت حساب و نشست سمت سرور وابسته است. '
        'دسترسی هر کاربر نیز بر اساس نقش و محدوده سازمانی او کنترل می‌شود.'
    ),
    'VERSION': '1.0.0',
    'SERVE_INCLUDE_SCHEMA': False,
    # Keep the interactive API explorer useful without retaining bearer tokens.
    'SWAGGER_UI_SETTINGS': {
        'deepLinking': True,
        'displayRequestDuration': True,
        'filter': True,
        'docExpansion': 'list',
        'persistAuthorization': False,
        'tryItOutEnabled': True,
    },
    # Strip the common /api prefix only when deriving operation tags.
    'SCHEMA_PATH_PREFIX': r'/api',
    'TAGS': [
        {'name': 'auth', 'description': 'ورود، تمدید و اعتبارسنجی توکن و خروج از نشست'},
        {'name': 'users', 'description': 'مدیریت کاربران، پروفایل و وضعیت بایگانی'},
        {'name': 'organizations', 'description': 'مدیریت سازمان‌ها و اطلاعات شرکت'},
        {'name': 'branches', 'description': 'مدیریت شعب و ارتباط آن‌ها با سازمان'},
        {'name': 'subscriptions', 'description': 'قراردادها، تمدید و عملیات چرخه عمر قرارداد'},
        {'name': 'subscription-devices', 'description': 'تخصیص و خروج دستگاه از قرارداد'},
        {'name': 'subscription-payments', 'description': 'پرداخت‌ها و تخصیص مبالغ به بدهی قرارداد'},
        {'name': 'vehicle-types', 'description': 'انواع وسیله نقلیه و مدیریت بایگانی آن‌ها'},
        {'name': 'vehicles', 'description': 'اطلاعات وسایل نقلیه و مالکیت قانونی'},
        {'name': 'device-models', 'description': 'مدل‌ها و مشخصات فنی دستگاه‌های ردیاب'},
        {'name': 'devices', 'description': 'دستگاه‌ها، وضعیت، دسترسی و داده‌های دریافتی از Traccar'},
        {'name': 'drivers', 'description': 'اطلاعات رانندگان'},
        {'name': 'device-lifecycle-events', 'description': 'رویدادهای چرخه عمر دستگاه'},
        {'name': 'device-replacement-relations', 'description': 'ارتباط جایگزینی دستگاه‌ها'},
        {'name': 'device-operations', 'description': 'عملیات ثبت‌شده روی دستگاه‌ها'},
        {'name': 'device-ownership-history', 'description': 'تاریخچه مالکیت دستگاه'},
        {'name': 'device-customer-access-history', 'description': 'تاریخچه دسترسی مشتری به دستگاه'},
        {'name': 'driver-vehicle-assignments', 'description': 'تخصیص راننده به وسیله نقلیه'},
        {'name': 'dashboard', 'description': 'آمار و اطلاعات داشبورد متناسب با نقش کاربر'},
        {'name': 'site-settings', 'description': 'تنظیمات قابل مدیریت سامانه'},
        {'name': 'gps-monitor', 'description': 'پایش عملیاتی و جریان گزارش‌های زنده؛ ویژه مدیر سایت'},
    ],
}
