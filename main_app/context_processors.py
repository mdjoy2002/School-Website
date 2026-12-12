# ফাইলের উপরে কোনো মডেল ইম্পোর্ট করবেন না

from django.core.cache import cache
from django.db.models import Max, Sum
from django.utils import timezone
from datetime import timedelta

ONLINE_VISITOR_TIMEOUT = timedelta(minutes=2)


def ticker_context(request):
    from .models import TickerNews, Notice, ExamRoutine, AdmissionApplySettings

    return {
        'database_tickers': TickerNews.objects.filter(is_active=True).order_by('-created_at'),
        'ticker_notices': Notice.objects.filter(is_active=True, show_on_ticker=True).order_by('-created_at'),
        'ticker_routines': ExamRoutine.objects.filter(show_on_ticker=True).order_by('-created_at'),
        'admission_apply_settings': AdmissionApplySettings.objects.filter(is_active=True).first(),
    }


def site_status_context(request):
    from .models import SchoolInfo

    school_info = SchoolInfo.objects.first()
    return {
        'site_last_updated': school_info.last_updated if school_info else None,
    }


def _visitor_statistics():
    from .models import DailyVisitor, VisitorProfile

    today = timezone.localdate()
    now = timezone.now()
    month_start = today.replace(day=1)
    year_start = today.replace(month=1, day=1)
    online_since = now - ONLINE_VISITOR_TIMEOUT

    return {
        'today': DailyVisitor.objects.filter(date=today).count(),
        'yesterday': DailyVisitor.objects.filter(
            date=today - timedelta(days=1),
        ).count(),
        'month': DailyVisitor.objects.filter(
            date__gte=month_start,
            date__lte=today,
        ).count(),
        'year': DailyVisitor.objects.filter(
            date__gte=year_start,
            date__lte=today,
        ).count(),
        'total': VisitorProfile.objects.count(),
        'online': DailyVisitor.objects.filter(
            last_request_at__gte=online_since,
        ).values('visitor_profile_id').distinct().count(),
    }


def _cached_visitor_statistics():
    today = timezone.localdate()
    cache_key = f'visitor-counts:{today.isoformat()}'
    counts = cache.get(cache_key)
    if counts is None:
        counts = _visitor_statistics()
        cache.set(cache_key, counts, timeout=60)
    return counts


def visitor_counts(request):
    counts = dict(_cached_visitor_statistics())
    counts['online'] = _online_visitor_count()
    return {'visitor_counts': counts}


def _online_visitor_count():
    from .models import DailyVisitor

    online_since = timezone.now() - ONLINE_VISITOR_TIMEOUT
    return DailyVisitor.objects.filter(
        last_request_at__gte=online_since,
    ).values('visitor_profile_id').distinct().count()


def visitor_dashboard(request):
    match = getattr(request, 'resolver_match', None)
    if not match or match.namespace != 'admin' or match.url_name != 'index':
        return {}
    if not (
        request.user.is_superuser
        or (
            request.user.has_perm('main_app.view_dailyvisitor')
            and request.user.has_perm('main_app.view_blockedip')
        )
    ):
        return {}

    from .models import BlockedIP, DailyVisitor

    online_since = timezone.now() - ONLINE_VISITOR_TIMEOUT
    online_profiles = set()
    online_ips = []
    seen_ips = set()
    online_rows = (
        DailyVisitor.objects.filter(last_request_at__gte=online_since)
        .order_by('-last_request_at')
        .values_list('visitor_profile_id', 'ip_address')
    )
    for profile_id, ip_address in online_rows:
        online_profiles.add(profile_id)
        if ip_address not in seen_ips:
            online_ips.append(ip_address)
            seen_ips.add(ip_address)

    stats = {
        **_cached_visitor_statistics(),
        'blocked_ips': BlockedIP.objects.count(),
        'online': len(online_profiles),
    }
    recent_activity = list(
        DailyVisitor.objects.values('ip_address')
        .annotate(hits=Sum('request_count'), last_seen=Max('last_request_at'))
        .order_by('-last_seen')[:10]
    )
    blocked_addresses = set(
        BlockedIP.objects.filter(
            ip_address__in=[row['ip_address'] for row in recent_activity]
        ).values_list('ip_address', flat=True)
    )
    for row in recent_activity:
        row['is_blocked'] = row['ip_address'] in blocked_addresses

    return {
        'visitor_dashboard': {
            **stats,
            'online_ips': online_ips,
            'recent_activity': recent_activity,
        },
    }
