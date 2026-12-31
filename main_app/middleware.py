import hashlib
import logging
import uuid

from django.conf import settings
from django.core.cache import cache
from django.core import signing
from django.db.models import F
from django.core.signing import BadSignature, SignatureExpired
from django.http import HttpResponseForbidden
from django.utils import timezone

from .models import BlockedIP, DailyVisitor, VisitorProfile
from .security import get_client_ip
from .visitor_info import get_ip_location, parse_user_agent


logger = logging.getLogger(__name__)


class VisitorTrackingMiddleware:
    COOKIE_NAME = 'visitor_uuid'
    COOKIE_MAX_AGE = 10 * 365 * 24 * 60 * 60  # 10 years
    COOKIE_SAMESITE = 'Lax'
    COOKIE_HTTPONLY = True
    TRACKING_COOKIE_NAME = 'visitor_tracking'
    TRACKING_COOKIE_MAX_AGE = 24 * 60 * 60
    TRACKING_TOKEN_VERSION = 2
    IGNORED_SUFFIXES = (
        '.css', '.js', '.map', '.png', '.jpg', '.jpeg', '.gif', '.webp',
        '.svg', '.ico', '.woff', '.woff2', '.ttf', '.otf', '.eot',
        '.pdf', '.json', '.xml', '.txt',
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.process_request(request)
        if response is not None:
            return response

        response = self.get_response(request)

        visitor_uuid = getattr(request, '_visitor_uuid', None)
        if visitor_uuid:
            response.set_cookie(
                self.COOKIE_NAME,
                visitor_uuid,
                max_age=self.COOKIE_MAX_AGE,
                samesite=self.COOKIE_SAMESITE,
                httponly=self.COOKIE_HTTPONLY,
                secure=request.is_secure(),
            )
        tracking_token = getattr(request, '_visitor_tracking_token', None)
        if tracking_token:
            response.set_cookie(
                self.TRACKING_COOKIE_NAME,
                tracking_token,
                max_age=self.TRACKING_COOKIE_MAX_AGE,
                samesite=self.COOKIE_SAMESITE,
                httponly=self.COOKIE_HTTPONLY,
                secure=request.is_secure(),
            )
        return response

    def process_request(self, request):
        if request.method not in ('GET', 'POST'):
            return None

        path = request.path.lower()
        if path == '/visitor-heartbeat/':
            return None
        if (
            path.startswith(settings.STATIC_URL)
            or path.startswith(settings.MEDIA_URL)
            or path.startswith(('/admin/', '/knu2026/', '/admin-panel/'))
            or path.startswith('/sms/')
            or path.endswith(self.IGNORED_SUFFIXES)
            or path in ('/favicon.ico', '/robots.txt', '/sitemap.xml', '/manifest.json')
        ):
            return None

        ip_address = get_client_ip(request)
        if not ip_address:
            return None

        try:
            visitor_uuid = str(uuid.UUID(request.COOKIES.get(self.COOKIE_NAME, '')))
        except ValueError:
            visitor_uuid = str(uuid.uuid4())
            request._visitor_uuid = visitor_uuid

        today = timezone.localdate()
        now = timezone.now()
        try:
            tracked = signing.loads(
                request.COOKIES.get(self.TRACKING_COOKIE_NAME, ''),
                salt='visitor-tracking',
                max_age=self.TRACKING_COOKIE_MAX_AGE,
            )
        except (BadSignature, SignatureExpired, TypeError):
            tracked = {}
        ip_digest = hashlib.sha256(ip_address.encode('ascii')).hexdigest()
        if (
            tracked.get('date') == today.isoformat()
            and tracked.get('ip_digest') == ip_digest
            and tracked.get('visitor_uuid') == visitor_uuid
            and tracked.get('version') == self.TRACKING_TOKEN_VERSION
        ):
            updated = DailyVisitor.objects.filter(
                date=today,
                ip_address=ip_address,
            ).update(
                request_count=F('request_count') + 1,
                last_request_at=now,
                page_url=request.path[:500],
            )
            if updated:
                return None

        profile, created = VisitorProfile.objects.get_or_create(
            visitor_uuid=visitor_uuid,
            defaults={'ip_address': ip_address},
        )
        visitor_details = {
            **get_ip_location(ip_address),
            **parse_user_agent(request.META.get('HTTP_USER_AGENT', '')),
            'page_url': request.path[:500],
        }

        if not created and (
            profile.ip_address != ip_address
            or timezone.localtime(profile.last_visit).date() != today
        ):
            VisitorProfile.objects.filter(pk=profile.pk).update(
                ip_address=ip_address,
                last_visit=now,
            )

        _, daily_created = DailyVisitor.objects.get_or_create(
            date=today,
            ip_address=ip_address,
            defaults={
                'session_key': '',
                'visitor_profile': profile,
                'request_count': 1,
                **visitor_details,
            },
        )
        if not daily_created:
            DailyVisitor.objects.filter(date=today, ip_address=ip_address).update(
                request_count=F('request_count') + 1,
                last_request_at=now,
                **visitor_details,
            )
        if created or daily_created:
            cache.delete(f'visitor-counts:{today.isoformat()}')

        request.visitor_profile = profile
        request._visitor_tracking_token = signing.dumps(
            {
                'date': today.isoformat(),
                'ip_digest': ip_digest,
                'visitor_uuid': visitor_uuid,
                'version': self.TRACKING_TOKEN_VERSION,
            },
            salt='visitor-tracking',
        )
        return None


class ManualIPBlockingMiddleware:
    EXEMPT_PREFIXES = (
        '/knu2026/',
        '/admin-panel/',
        '/accounts/login/',
        '/students/login/',
        '/students/logout/',
        '/myteacher/logout/',
        '/sms/',
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path.lower()
        if (
            path.startswith(self.EXEMPT_PREFIXES)
            or path.startswith(settings.STATIC_URL)
            or path.startswith(settings.MEDIA_URL)
        ):
            return self.get_response(request)

        ip_address = get_client_ip(request)
        if not ip_address:
            logger.warning('IP blocking skipped because client IP is unavailable.')
            return self.get_response(request)

        if BlockedIP.objects.filter(ip_address=ip_address).exists():
            return HttpResponseForbidden('এই IP ঠিকানা থেকে সাইটে প্রবেশ বন্ধ করা হয়েছে।')

        return self.get_response(request)


class AuthCacheControlMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        path = request.path.lower()
        is_auth_page = (
            request.user.is_authenticated
            or 'logout' in path
            or '/login/' in path
            or '/student-login/' in path
            or path.startswith('/myteacher/')
            or path.startswith('/student/')
            or path.startswith('/students/')
            or path.startswith('/admin-panel/')
        )
        if is_auth_page:
            response['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
            response['Pragma'] = 'no-cache'
            response['Expires'] = '0'
        return response
