import ipaddress
import logging
from datetime import timedelta

from django.conf import settings
from django.db.models import F
from django.utils import timezone


logger = logging.getLogger(__name__)


def get_client_ip(request):
    if request is None:
        return None

    try:
        peer = ipaddress.ip_address(request.META.get('REMOTE_ADDR', ''))
    except (TypeError, ValueError):
        return None

    trusted_proxies = getattr(settings, 'TRUSTED_PROXY_NETWORKS', ())
    if not any(peer in network for network in trusted_proxies):
        return str(peer)

    cloudflare_ip = request.META.get('HTTP_CF_CONNECTING_IP', '').strip()
    if cloudflare_ip:
        try:
            return str(ipaddress.ip_address(cloudflare_ip))
        except ValueError:
            pass

    forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR', '')
    forwarded_addresses = []
    for candidate in forwarded_for.split(','):
        try:
            forwarded_addresses.append(ipaddress.ip_address(candidate.strip()))
        except ValueError:
            continue

    for candidate in reversed(forwarded_addresses):
        if not any(peer in network for network in trusted_proxies):
            break
        peer = candidate
    return str(peer)


def form_submission_allowed(request, form_type, limit=5, window=timedelta(minutes=10)):
    ip_address = get_client_ip(request)
    if not ip_address:
        logger.warning('Form submission rate limit skipped because client IP is unavailable.')
        return None

    from .models import DailyVisitor

    fields = {
        'admission': ('admission_submission_count', 'admission_submission_window'),
        'contact': ('contact_submission_count', 'contact_submission_window'),
    }
    if form_type not in fields:
        raise ValueError(f'Unsupported public form type: {form_type}')

    count_field, window_field = fields[form_type]
    today = timezone.localdate()
    throttle = DailyVisitor.objects.filter(
        date=today,
        ip_address=ip_address,
    ).values(count_field, window_field).first()
    if throttle is None:
        logger.warning('Form submission rate limit has no daily visitor record.')
        return None

    now = timezone.now()
    window_started = throttle[window_field]
    if window_started is None or now - window_started >= window:
        return DailyVisitor.objects.filter(
            date=today,
            ip_address=ip_address,
        ).update(**{count_field: 1, window_field: now}) == 1

    if throttle[count_field] >= limit:
        return False

    return DailyVisitor.objects.filter(
        date=today,
        ip_address=ip_address,
        **{f'{count_field}__lt': limit},
    ).update(**{count_field: F(count_field) + 1}) == 1


def is_spam_honeypot_filled(request):
    return any(
        request.POST.get(field_name, '').strip()
        for field_name in ('form_reference', 'website')
    )
