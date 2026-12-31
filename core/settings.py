"""
Django settings for core project.
"""

import ipaddress
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / '.env')

SECRET_KEY = os.environ.get('SECRET_KEY', '')
DEBUG = os.environ.get('DJANGO_DEBUG', 'false').lower() in ('true', '1', 'yes')
if not SECRET_KEY:
    raise ImproperlyConfigured('Set SECRET_KEY in the deployment environment.')

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get(
        'DJANGO_ALLOWED_HOSTS',
        'localhost,127.0.0.1,knuhighschool.pythonanywhere.com',
    ).split(',')
    if host.strip()
]
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get(
        'CSRF_TRUSTED_ORIGINS',
        'https://knuhighschool.pythonanywhere.com',
    ).split(',')
    if origin.strip()
]

LOGIN_URL = 'login'
LOGIN_REDIRECT_URL = 'myteacher:dashboard'

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.sites',
    'django.contrib.sitemaps',
    'axes',

    'main_app',
    'myteacher',
    'students',
    'sms_management',
]

# সরাসরি ডিফল্ট মানসহ কনফিগারেশন যুক্ত করা হলো
HTTPSMS_API_KEY = os.environ.get('HTTPSMS_API_KEY', '')
HTTPSMS_PHONE_NUMBER = os.environ.get(
    'HTTPSMS_PHONE_NUMBER',
    os.environ.get('HTTPSMS_FROM_NUMBER', '+8801845613283'),
)
HTTPSMS_FROM_NUMBER = HTTPSMS_PHONE_NUMBER
HTTPSMS_WEBHOOK_SIGNING_KEY = os.environ.get('HTTPSMS_WEBHOOK_SIGNING_KEY', '')

BULKSMSBD_API_KEY = os.environ.get('BULKSMSBD_API_KEY', '')
BULKSMSBD_SENDER_ID = os.environ.get('BULKSMSBD_SENDER_ID', '')

# Legacy credentials are kept only for historical SMS.NET.BD reports.
SMS_GATEWAY_API_KEY = os.environ.get('SMS_GATEWAY_API_KEY', '')
SMS_GATEWAY_SENDER_ID = os.environ.get('SMS_GATEWAY_SENDER_ID', '')
SMS_GATEWAY_CONTENT_ID = os.environ.get('SMS_GATEWAY_CONTENT_ID', '')

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {
        'sms_console': {
            'class': 'logging.StreamHandler',
        },
    },
    'loggers': {
        'sms_management': {
            'handlers': ['sms_console'],
            'level': os.environ.get('SMS_LOG_LEVEL', 'INFO'),
            'propagate': False,
        },
    },
}

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',

    'main_app.middleware.VisitorTrackingMiddleware',

    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'myteacher.middleware.StaffPortalMiddleware',
    'axes.middleware.AxesMiddleware',
    'main_app.middleware.ManualIPBlockingMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'main_app.middleware.AuthCacheControlMiddleware',
]

AUTHENTICATION_BACKENDS = [
    'axes.backends.AxesStandaloneBackend',
    'django.contrib.auth.backends.ModelBackend',
]
AXES_FAILURE_LIMIT = 5
AXES_COOLOFF_TIME = 1
AXES_LOCKOUT_PARAMETERS = ['ip_address', 'username']
AXES_RESET_ON_SUCCESS = True
AXES_CLIENT_IP_CALLABLE = 'main_app.security.get_client_ip'

CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'school-website-visitor-stats',
        'TIMEOUT': 60,
        'OPTIONS': {'MAX_ENTRIES': 100},
    },
    'visitor_location': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'school-website-visitor-locations',
        'TIMEOUT': 30 * 24 * 60 * 60,
        'OPTIONS': {'MAX_ENTRIES': 10000},
    },
}

try:
    TRUSTED_PROXY_NETWORKS = tuple(
        ipaddress.ip_network(value.strip(), strict=False)
        for value in os.environ.get('TRUSTED_PROXY_IPS', '').split(',')
        if value.strip()
    )
except ValueError as exc:
    raise ImproperlyConfigured('TRUSTED_PROXY_IPS must contain valid IP addresses or CIDRs.') from exc

GEOIP_CITY_DB = os.environ.get('GEOIP_CITY_DB', '')
GEOIP_ISP_DB = os.environ.get('GEOIP_ISP_DB', '')
VISITOR_LOCATION_CACHE_ALIAS = 'visitor_location'

ROOT_URLCONF = 'core.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [os.path.join(BASE_DIR, 'templates')],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.template.context_processors.csrf',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'django.template.context_processors.media',

                'main_app.context_processors.ticker_context',
                'main_app.context_processors.site_status_context',

                'main_app.context_processors.visitor_counts',
                'main_app.context_processors.visitor_dashboard',
            ],
        },
    },
]

WSGI_APPLICATION = 'core.wsgi.application'

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': BASE_DIR / 'db.sqlite3',
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'
    },
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Asia/Dhaka'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATIC_ROOT = os.path.join(BASE_DIR, 'staticfiles')
STATICFILES_DIRS = [
    os.path.join(BASE_DIR, 'static')
]

STORAGES = {
    'default': {
        'BACKEND': 'django.core.files.storage.FileSystemStorage',
    },
    'staticfiles': {
        'BACKEND': 'whitenoise.storage.CompressedStaticFilesStorage',
    },
}

MEDIA_URL = '/media/'
MEDIA_ROOT = os.path.join(BASE_DIR, 'media')
PRIVATE_MEDIA_ROOT = os.path.join(BASE_DIR, 'private_media')

EMAIL_BACKEND = os.environ.get('EMAIL_BACKEND', 'django.core.mail.backends.smtp.EmailBackend')
EMAIL_HOST = os.environ.get('EMAIL_HOST', 'smtp.gmail.com')
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', '587'))
EMAIL_USE_TLS = os.environ.get('EMAIL_USE_TLS', 'true').lower() in ('true', '1', 'yes')
EMAIL_USE_SSL = os.environ.get('EMAIL_USE_SSL', 'false').lower() in ('true', '1', 'yes')
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', 'imtiazsarderjoy@gmail.com')
EMAIL_HOST_PASSWORD = os.environ.get(
    'EMAIL_HOST_PASSWORD',
    os.environ.get('GMAIL_APP_PASSWORD', ''),
)
EMAIL_TIMEOUT = int(os.environ.get('EMAIL_TIMEOUT', '15'))
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', EMAIL_HOST_USER)

SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = 'DENY'
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'
SECURE_SSL_REDIRECT = os.environ.get(
    'SECURE_SSL_REDIRECT',
    'false' if DEBUG else 'true',
).lower() in ('true', '1', 'yes')
SECURE_HSTS_SECONDS = int(
    os.environ.get('SECURE_HSTS_SECONDS', '0' if DEBUG else '31536000')
)
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False
SECURE_REFERRER_POLICY = 'same-origin'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

SITE_ID = 1