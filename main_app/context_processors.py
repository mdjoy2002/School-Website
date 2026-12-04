# ফাইলের উপরে কোনো মডেল ইম্পোর্ট করবেন না

from django.core.cache import cache
from django.db.models import Max, Sum
from django.utils import timezone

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


def visitor_counts(request):
    from .models import DailyVisitor, VisitorProfile

    today = timezone.localdate()
    cache_key = f'visitor-counts:{today.isoformat()}'
    counts = cache.get(cache_key)
    if counts is None:
        counts = {
            'today': DailyVisitor.objects.filter(date=today).count(),
            'total': VisitorProfile.objects.count(),
            'new': VisitorProfile.objects.filter(first_visit__date=today).count(),
        }
        cache.set(cache_key, counts, timeout=60)

    return {'visitor_counts': counts}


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

    today = timezone.localdate()
    stats = {
        'total_visits': DailyVisitor.objects.aggregate(total=Sum('request_count'))['total'] or 0,
        'unique_ips': DailyVisitor.objects.values('ip_address').distinct().count(),
        'today_visitors': DailyVisitor.objects.filter(date=today).count(),
        'blocked_ips': BlockedIP.objects.count(),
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
            'recent_activity': recent_activity,
        },
    }
