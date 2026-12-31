import json
import logging
import uuid
from calendar import monthrange
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ObjectDoesNotExist
from django.db import DatabaseError
from django.contrib.auth.views import redirect_to_login
from django.db import transaction
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, DateTimeField, Prefetch, Q, Sum
from django.db.models.functions import Coalesce
from django.http import HttpResponse, HttpResponseBadRequest, HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from students.models import Student
from myteacher.models import StaffAccount

from .forms import SMSComposeForm
from .access import user_can_access_sms
from .models import SMSCampaign, SMSRecipient
from .services import (
    process_webhook_event,
    render_personalized_message,
    resolve_recipients,
    sms_message_metrics,
    verify_webhook_token,
)
from .provider import (
    SMSGatewayError,
    check_balance as check_gateway_balance,
    refresh_campaign_status as refresh_gateway_campaign_status,
    refresh_recipient_report,
    submit_httpsms_recipient,
    submit_recipient,
)


logger = logging.getLogger(__name__)

SMS_COST_PER_SEGMENT = Decimal('0.35')


def _recipient_previews(recipients):
    return [
        {
            'recipient': recipient,
            **sms_message_metrics(recipient.message),
        }
        for recipient in recipients
    ]


@login_required
def personal_sms_history(request):
    student = getattr(request.user, 'student_profile', None)
    is_student_account = False
    is_school_staff = False
    if student:
        recipients = SMSRecipient.objects.filter(
            recipient_type='guardian',
            students=student,
        )
        is_student_account = True
        role = 'Student'
        dashboard_url = reverse('student_profile', args=(student.student_id,))
    else:
        staff_account = StaffAccount.objects.filter(
            user_id=request.user.pk,
        ).select_related('staff').first()
        if staff_account:
            recipients = SMSRecipient.objects.filter(
                recipient_type='office_staff',
                office_staff_record=staff_account.staff,
            )
            is_school_staff = True
            role = 'Staff'
            dashboard_url = reverse('myteacher:staff_dashboard')
        else:
            teacher = getattr(request.user, 'teacher', None)
            if not teacher:
                return HttpResponseForbidden("An active student, teacher, or staff profile is required.")
            recipients = SMSRecipient.objects.filter(
                recipient_type='teacher',
                teacher=teacher,
            )
            role = 'Teacher'
            dashboard_url = reverse('myteacher:dashboard')

    recipients = recipients.filter(
        status__in=('submitted', 'accepted', 'sent', 'delivered', 'failed', 'expired', 'unknown'),
    ).exclude(
        campaign__status='draft',
    ).select_related(
        'campaign',
    ).annotate(
        history_at=Coalesce(
            'sent_at',
            'submitted_at',
            'created_at',
            output_field=DateTimeField(),
        ),
    ).order_by('-history_at', '-pk')
    page_obj = Paginator(recipients, 20).get_page(request.GET.get('page'))

    return render(request, 'sms_management/personal_history.html', {
        'page_obj': page_obj,
        'role': role,
        'dashboard_url': dashboard_url,
        'is_student_account': is_student_account,
        'is_school_staff': is_school_staff,
        'is_personal_sms_history': True,
    })


def sms_admin_required(view_func):
    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), settings.LOGIN_URL)
        if not request.user.is_active:
            raise PermissionDenied
        teacher = None
        try:
            teacher = request.user.teacher
        except ObjectDoesNotExist:
            pass
        if not user_can_access_sms(request.user, teacher):
            raise PermissionDenied
        return view_func(request, *args, **kwargs)
    return wrapped


@sms_admin_required
def dashboard(request):
    if request.method == 'POST':
        form = SMSComposeForm(request.POST)
        if form.is_valid():
            recipients, excluded_count, duplicate_count, excluded_records = resolve_recipients(
                audience=form.cleaned_data['audience'],
                classes=form.cleaned_data.get('classes', ()),
                students=form.cleaned_data.get('selected_students', ()),
                teachers=form.cleaned_data.get('selected_teachers', ()),
                office_staff=form.cleaned_data.get('selected_office_staff', ()),
                test_number=form.cleaned_data.get('test_number', ''),
                test_name=form.cleaned_data.get('test_name', ''),
                old_student_year=form.cleaned_data.get('old_student_year', ''),
                include_excluded=True,
            )
            if not recipients:
                form.add_error(None, 'No valid phone numbers were found. Check the selected records and their mobile numbers.')
            else:
                campaign = _create_draft_campaign(
                    request,
                    form.cleaned_data,
                    recipients,
                    excluded_count,
                )
                gateway_type = form.cleaned_data.get('gateway', 'bulksmsbd')
                return render(
                    request,
                    'sms_management/confirm_send.html',
                    {
                        'campaign': campaign,
                        'recipients': campaign.recipients.all(),
                        'recipient_previews': _recipient_previews(
                            campaign.recipients.all()
                        ),
                        'excluded_count': campaign.excluded_count,
                        'excluded_records': excluded_records,
                        'duplicate_count': duplicate_count,
                    },
                )
    else:
        form = SMSComposeForm()

    recipient_type = request.GET.get('recipient_type', 'all')
    recipient_types = {'all', 'guardian', 'teacher', 'office_staff'}
    if recipient_type not in recipient_types:
        recipient_type = 'all'
    recipient_queryset = SMSRecipient.objects.all()
    campaigns_queryset = SMSCampaign.objects.annotate(
        pending_recipient_count=Count(
            'recipients',
            filter=Q(recipients__status='pending'),
        ),
    )
    if recipient_type != 'all':
        recipient_queryset = recipient_queryset.filter(recipient_type=recipient_type)
        campaigns_queryset = campaigns_queryset.filter(
            recipients__recipient_type=recipient_type,
        ).distinct()
    campaigns = campaigns_queryset.prefetch_related(
        Prefetch('recipients', queryset=recipient_queryset, to_attr='visible_recipients')
    )[:30]
    history_counts = {
        row['recipient_type']: row['total']
        for row in SMSRecipient.objects.values('recipient_type').annotate(total=Count('id'))
    }
    test_delivered = SMSCampaign.gateway_has_successful_test_sms('bulksmsbd') or SMSCampaign.gateway_has_successful_test_sms('httpsms')
    campaign_stats = SMSCampaign.objects.aggregate(
        total=Count('id'),
        recipients=Sum('recipient_count'),
    )
    recipient_stats = SMSRecipient.objects.aggregate(
        submitted=Count('id', filter=Q(status__in=('submitted', 'accepted'))),
        sent=Count('id', filter=Q(status__in=('sent', 'delivered'))),
        failed=Count('id', filter=Q(status='failed')),
        delivered=Count('id', filter=Q(status='delivered')),
        needs_attention=Count('id', filter=Q(status__in=('failed', 'expired', 'unknown', 'submitting'))),
    )
    return render(request, 'sms_management/dashboard.html', {
        'form': form,
        'departure_status_choices': [
            choice for choice in Student.DEPARTURE_STATUS_CHOICES
            if choice[0] != 'active'
        ],
        'selected_student_ids': request.POST.getlist('selected_students') if request.method == 'POST' else [],
        'student_selection_submitted': request.method == 'POST',
        'campaigns': campaigns,
        'recipient_type_filter': recipient_type,
        'history_counts': history_counts,
        'visible_history_count': (
            SMSRecipient.objects.count()
            if recipient_type == 'all'
            else history_counts.get(recipient_type, 0)
        ),
        'test_delivered': test_delivered,
        'campaign_stats': campaign_stats,
        'recipient_stats': recipient_stats,
        'api_configured': bool(
            (
                getattr(settings, 'BULKSMSBD_API_KEY', '')
                and getattr(settings, 'BULKSMSBD_SENDER_ID', '')
            )
            or (
                getattr(settings, 'HTTPSMS_API_KEY', '')
                and (
                    getattr(settings, 'HTTPSMS_PHONE_NUMBER', '')
                    or getattr(settings, 'HTTPSMS_FROM_NUMBER', '')
                )
            )
        ),
        'bulksmsbd_configured': bool(
            getattr(settings, 'BULKSMSBD_API_KEY', '')
            and getattr(settings, 'BULKSMSBD_SENDER_ID', '')
        ),
        'httpsms_configured': bool(
            getattr(settings, 'HTTPSMS_API_KEY', '')
            and (
                getattr(settings, 'HTTPSMS_PHONE_NUMBER', '')
                or getattr(settings, 'HTTPSMS_FROM_NUMBER', '')
            )
        ),
    })


@sms_admin_required
def sms_cost_report(request):
    today = timezone.localdate()
    period = request.GET.get('period', 'monthly')
    gateway_scope = request.GET.get('gateway_scope', 'bulk')
    bulk_rate_value = request.GET.get(
        'bulk_rate',
        request.GET.get('rate', str(SMS_COST_PER_SEGMENT)),
    )
    sim_rate_value = request.GET.get('sim_rate', '')
    date_value = request.GET.get('date', today.isoformat())
    month_value = request.GET.get('month', today.strftime('%Y-%m'))
    year_value = request.GET.get('year', str(today.year))
    start_date_value = request.GET.get('start_date', today.replace(day=1).isoformat())
    end_date_value = request.GET.get('end_date', today.isoformat())
    report_error = ''
    start_date = None
    end_date = None
    bulk_rate = SMS_COST_PER_SEGMENT
    sim_rate = Decimal('0.00')

    try:
        if period == 'daily':
            start_date = end_date = date.fromisoformat(date_value)
        elif period == 'monthly':
            month_start = datetime.strptime(month_value, '%Y-%m').date()
            start_date = month_start.replace(day=1)
            end_date = month_start.replace(day=monthrange(month_start.year, month_start.month)[1])
        elif period == 'yearly':
            year = int(year_value)
            if year < 1 or year >= 9999:
                raise ValueError
            start_date = date(year, 1, 1)
            end_date = date(year, 12, 31)
        elif period == 'range':
            start_date = date.fromisoformat(start_date_value)
            end_date = date.fromisoformat(end_date_value)
            if end_date < start_date or end_date == date.max:
                raise ValueError
        else:
            raise ValueError
    except (TypeError, ValueError):
        report_error = 'সঠিক report period এবং date নির্বাচন করুন।'

    if gateway_scope not in {'bulk', 'sim', 'both'}:
        report_error = report_error or 'সঠিক SMS gateway নির্বাচন করুন।'

    def parse_rate(value, fallback, required):
        if not value.strip():
            return (None, 'rate required') if required else (fallback, '')
        try:
            rate = Decimal(value)
            if (
                not rate.is_finite()
                or rate < 0
                or rate > Decimal('9999.99')
                or rate != rate.quantize(Decimal('0.01'))
            ):
                raise InvalidOperation
        except (InvalidOperation, TypeError, ValueError):
            return None, 'invalid rate'
        return rate, ''

    if gateway_scope in {'bulk', 'both'}:
        bulk_rate, bulk_rate_error = parse_rate(
            bulk_rate_value,
            SMS_COST_PER_SEGMENT,
            True,
        )
    else:
        bulk_rate, bulk_rate_error = SMS_COST_PER_SEGMENT, ''
    if gateway_scope in {'sim', 'both'}:
        sim_rate, sim_rate_error = parse_rate(
            sim_rate_value,
            Decimal('0.00'),
            True,
        )
    else:
        sim_rate, sim_rate_error = Decimal('0.00'), ''
    if bulk_rate_error or sim_rate_error:
        if not report_error:
            report_error = (
                'BulkSMSBD-এর প্রতি SMS খরচ সঠিকভাবে লিখুন।'
                if bulk_rate_error
                else 'Android SIM-এর প্রতি SMS খরচ লিখুন।'
            )
        bulk_rate = bulk_rate or SMS_COST_PER_SEGMENT
        sim_rate = sim_rate or Decimal('0.00')

    billable_recipient_count = 0
    sms_segment_count = 0
    estimated_cost = Decimal('0.00')
    channel_segment_totals = {'bulk': 0, 'sim': 0}
    channel_gateways = {
        'bulk': ('bulksmsbd', 'sms_net_bd'),
        'sim': ('httpsms',),
        'both': ('bulksmsbd', 'sms_net_bd', 'httpsms'),
    }
    channel_rates = {'bulk': bulk_rate, 'sim': sim_rate}
    daily_totals = {}
    section_totals = {}
    section_people = {}
    person_totals = {}
    unique_people = set()
    if not report_error:
        local_timezone = timezone.get_current_timezone()
        start_at = timezone.make_aware(
            datetime.combine(start_date, time.min),
            local_timezone,
        )
        end_at = timezone.make_aware(
            datetime.combine(end_date + timedelta(days=1), time.min),
            local_timezone,
        )
        billable_recipients = SMSRecipient.objects.filter(
            campaign__gateway__in=channel_gateways[gateway_scope],
        ).filter(
            Q(submitted_at__isnull=False)
            | Q(status__in=('submitted', 'accepted', 'sent', 'delivered')),
        ).annotate(
            charge_at=Coalesce(
                'submitted_at',
                'campaign__submitted_at',
                'sent_at',
                'campaign__completed_at',
                'created_at',
                output_field=DateTimeField(),
            ),
        ).filter(
            charge_at__gte=start_at,
            charge_at__lt=end_at,
        ).order_by('charge_at').values_list(
            'charge_at',
            'message',
            'campaign__audience',
            'campaign__gateway',
            'recipient_name',
            'phone_number',
        )
        audience_labels = dict(SMSCampaign.AUDIENCE_CHOICES)

        for charge_at, message, audience, campaign_gateway, recipient_name, phone_number in billable_recipients.iterator(chunk_size=1000):
            charge_date = timezone.localtime(charge_at).date()
            segments = sms_message_metrics(message)['segments']
            channel = 'sim' if campaign_gateway == 'httpsms' else 'bulk'
            channel_label = 'Android SIM (httpSMS)' if channel == 'sim' else 'BulkSMSBD'
            amount = channel_rates[channel] * segments
            day_total = daily_totals.setdefault(charge_date, {
                'recipient_count': 0,
                'sms_segments': 0,
                'cost': Decimal('0.00'),
            })
            day_total['recipient_count'] += 1
            day_total['sms_segments'] += segments
            day_total['cost'] += amount

            section_label = audience_labels.get(audience, audience)
            section_key = (channel, audience)
            section_total = section_totals.setdefault(section_key, {
                'channel': channel,
                'channel_label': channel_label,
                'label': section_label,
                'message_count': 0,
                'sms_segments': 0,
                'cost': Decimal('0.00'),
            })
            section_total['message_count'] += 1
            section_total['sms_segments'] += segments
            section_total['cost'] += amount
            section_people.setdefault(section_key, set()).add(phone_number)
            unique_people.add(phone_number)

            person_key = (channel, audience, phone_number)
            person_total = person_totals.setdefault(person_key, {
                'channel': channel,
                'channel_label': channel_label,
                'section': section_label,
                'recipient_name': recipient_name,
                'phone_last_four': phone_number[-4:],
                'message_count': 0,
                'sms_segments': 0,
                'cost': Decimal('0.00'),
            })
            person_total['message_count'] += 1
            person_total['sms_segments'] += segments
            person_total['cost'] += amount

            billable_recipient_count += 1
            sms_segment_count += segments
            channel_segment_totals[channel] += segments
            estimated_cost += amount

    daily_rows = [
        {'date': charge_date, **totals}
        for charge_date, totals in sorted(daily_totals.items())
    ]
    section_rows = []
    for audience, totals in sorted(
        section_totals.items(),
        key=lambda item: (item[1]['channel_label'].casefold(), item[1]['label'].casefold()),
    ):
        people_count = len(section_people[audience])
        section_rows.append({
            **totals,
            'people_count': people_count,
            'average_sms_per_person': (
                (Decimal(totals['sms_segments']) / people_count).quantize(Decimal('0.01'))
                if people_count else Decimal('0.00')
            ),
            'average_cost_per_person': (
                (totals['cost'] / people_count).quantize(
                    Decimal('0.01'),
                    rounding=ROUND_HALF_UP,
                )
                if people_count else Decimal('0.00')
            ),
        })
    person_rows = sorted(
        person_totals.values(),
        key=lambda row: (
            row['channel_label'].casefold(),
            row['section'].casefold(),
            row['recipient_name'].casefold(),
            row['phone_last_four'],
        ),
    )
    report_context = {
        'period': period,
        'gateway_scope': gateway_scope,
        'bulk_rate_value': bulk_rate_value,
        'sim_rate_value': sim_rate_value,
        'bulk_rate': bulk_rate,
        'sim_rate': sim_rate,
        'bulk_sms_segment_count': channel_segment_totals['bulk'],
        'sim_sms_segment_count': channel_segment_totals['sim'],
        'date_value': date_value,
        'month_value': month_value,
        'year_value': year_value,
        'start_date_value': start_date_value,
        'end_date_value': end_date_value,
        'report_error': report_error,
        'start_date': start_date,
        'end_date': end_date,
        'daily_rows': daily_rows,
        'section_rows': section_rows,
        'person_rows': person_rows,
        'unique_people_count': len(unique_people),
        'billable_recipient_count': billable_recipient_count,
        'sms_segment_count': sms_segment_count,
        'sms_cost_per_segment': bulk_rate,
        'estimated_cost': estimated_cost.quantize(Decimal('0.01')),
    }
    return render(
        request,
        'sms_management/cost_report.html',
        report_context,
        status=400 if report_error else 200,
    )


@sms_admin_required
def review_pending_campaign(request, campaign_id):
    campaign = get_object_or_404(
        SMSCampaign,
        pk=campaign_id,
        created_by=request.user,
        status='draft',
    )
    recipients = campaign.recipients.filter(
        status='pending',
        api_request_id='',
        provider_message_id__isnull=True,
    )
    if not recipients.exists():
        messages.info(request, 'এই campaign-এ পুনরায় পাঠানোর মতো কোনো pending SMS নেই।')
        return redirect('sms_management:dashboard')
    return render(
        request,
        'sms_management/confirm_send.html',
        {
            'campaign': campaign,
            'recipients': recipients,
            'recipient_previews': _recipient_previews(recipients),
            'excluded_count': campaign.excluded_count,
            'duplicate_count': 0,
            'is_reviewing_pending': True,
        },
    )


@sms_admin_required
@require_POST
def delete_sent_recipient(request, campaign_id, recipient_id):
    recipient = get_object_or_404(
        SMSRecipient,
        pk=recipient_id,
        campaign_id=campaign_id,
    )
    recipient_type = request.POST.get('recipient_type', 'all')
    if recipient_type not in {'all', 'guardian', 'teacher', 'office_staff'}:
        recipient_type = 'all'
    campaign = recipient.campaign
    with transaction.atomic():
        recipient.delete()
        campaign.recipient_count = campaign.recipients.count()
        campaign.save(update_fields=('recipient_count',))
    messages.success(request, 'SMS history record was deleted.')
    return redirect(
        f'{reverse("sms_management:dashboard")}?recipient_type={recipient_type}'
    )


@sms_admin_required
def students_for_class(request):
    class_level = request.GET.get('class_level', '')
    old_student_year = request.GET.get('old_student_year', '')
    departure_list = request.GET.get('departure_list', '')
    departure_status = request.GET.get('departure_status', '')

    if departure_list:
        departure_statuses = {
            value for value, _ in Student.DEPARTURE_STATUS_CHOICES
            if value != 'active'
        }
        if (
            departure_list != '1'
            or old_student_year
            or class_level
            or (departure_status and departure_status not in departure_statuses)
        ):
            return JsonResponse({'error': 'Departure-list selection is invalid.'}, status=400)
        students = Student.objects.exclude(
            departure_status='active',
        )
        if departure_status:
            students = students.filter(departure_status=departure_status)
        students = students.order_by('current_class', 'class_roll', 'full_name')
    elif old_student_year:
        if departure_status:
            return JsonResponse({'error': 'Departure-list selection is invalid.'}, status=400)
        try:
            old_student_year = int(old_student_year)
        except (TypeError, ValueError):
            return JsonResponse({'error': 'পুরাতন শিক্ষার্থীর সাল সঠিক নয়।'}, status=400)
        students = Student.objects.filter(
            old_student_year=old_student_year,
        ).order_by('full_name', 'class_roll')
    elif class_level not in dict(SMSComposeForm.base_fields['selected_class'].choices):
        if departure_status:
            return JsonResponse({'error': 'Departure-list selection is invalid.'}, status=400)
        return JsonResponse({'error': 'শ্রেণি নির্বাচনটি সঠিক নয়।'}, status=400)
    else:
        if departure_status:
            return JsonResponse({'error': 'Departure-list selection is invalid.'}, status=400)
        students = Student.objects.filter(
            current_class=class_level,
            old_student_year__isnull=True,
            departure_status='active',
        ).order_by('class_roll', 'full_name')
    student_data = []
    for student in students:
        try:
            photo_url = student.photo.url if student.photo else ''
        except ValueError:
            photo_url = ''
        student_data.append({
            'id': student.pk,
            'name': student.full_name,
            'class_level': student.current_class,
            'roll': student.class_roll,
            'guardian': student.father_name or student.mother_name,
            'phone': student.mobile_num or '',
            'photo_url': photo_url,
        })
    return JsonResponse({'students': student_data})


def _create_draft_campaign(request, form_data, recipient_data, excluded_count):
    gateway_val = form_data.get('gateway', 'bulksmsbd')
    with transaction.atomic():
        campaign = SMSCampaign.objects.create(
            created_by=request.user,
            gateway=gateway_val,
            audience=form_data['audience'],
            title=form_data['title'],
            content=form_data['message'],
            scheduled_at=form_data.get('scheduled_at'),
            recipient_count=len(recipient_data),
            excluded_count=excluded_count,
        )
        for item in recipient_data:
            recipient = SMSRecipient.objects.create(
                campaign=campaign,
                recipient_type=item['recipient_type'],
                recipient_name=item['recipient_name'],
                phone_number=item['phone_number'],
                student_names=item['student_names'],
                message=render_personalized_message(
                    item['recipient_type'],
                    form_data['message'],
                    recipient_name=item['recipient_name'],
                    student_names=item['student_names'],
                ),
            )
            if item['student_ids']:
                recipient.students.set(item['student_ids'])
            if item['teacher_id']:
                recipient.teacher_id = item['teacher_id']
                recipient.save(update_fields=('teacher',))
            if item['office_staff_id']:
                recipient.office_staff_record_id = item['office_staff_id']
                recipient.save(update_fields=('office_staff_record',))
    return campaign


@sms_admin_required
@require_POST
def confirm_send(request, campaign_id):
    try:
        confirmation_token = uuid.UUID(request.POST.get('confirmation_token', ''))
    except (ValueError, AttributeError):
        messages.error(request, 'Invalid campaign confirmation. Please review the campaign again.')
        return redirect('sms_management:dashboard')

    campaign = get_object_or_404(
        SMSCampaign,
        pk=campaign_id,
        created_by=request.user,
        status='draft',
        confirmation_token=confirmation_token,
    )
    if campaign.gateway == 'sms_net_bd':
        messages.error(
            request,
            'SMS.NET.BD is no longer available for sending. Create a new campaign with BulkSMSBD or httpSMS.',
        )
        return redirect('sms_management:dashboard')
    if request.POST.get('confirm_send') != 'yes':
        messages.error(request, 'Please explicitly confirm the recipient list and message before sending.')
        return redirect('sms_management:dashboard')

    # আপডেট করা চেক: মডেলে তৈরি করা হেল্পার মেথড ব্যবহার করে যাচাই করা হচ্ছে
    if campaign.audience != 'test' and not SMSCampaign.gateway_has_successful_test_sms(campaign.gateway):
        messages.error(
            request,
            'Bulk SMS is locked until a test SMS is successfully submitted or accepted on the selected gateway.',
        )
        return redirect('sms_management:dashboard')

    if campaign.gateway == 'bulksmsbd' and not (
        getattr(settings, 'BULKSMSBD_API_KEY', '')
        and getattr(settings, 'BULKSMSBD_SENDER_ID', '')
    ):
        messages.error(
            request,
            'BULKSMSBD_API_KEY and BULKSMSBD_SENDER_ID must be configured in the server environment.',
        )
        return redirect('sms_management:dashboard')
    
    if campaign.gateway == 'httpsms' and not (
        getattr(settings, 'HTTPSMS_API_KEY', '')
        and (
            getattr(settings, 'HTTPSMS_PHONE_NUMBER', '')
            or getattr(settings, 'HTTPSMS_FROM_NUMBER', '')
        )
    ):
        messages.error(
            request,
            'HTTPSMS_API_KEY and HTTPSMS_PHONE_NUMBER must be configured on the server.',
        )
        return redirect('sms_management:dashboard')

    with transaction.atomic():
        started = SMSCampaign.objects.filter(
            pk=campaign.pk,
            status='draft',
            confirmation_token=confirmation_token,
        ).update(status='sending', submitted_at=timezone.now())
        if not started:
            messages.error(request, 'This campaign has already been confirmed or is no longer available.')
            return redirect('sms_management:dashboard')

    campaign.refresh_from_db()
    try:
        for recipient in campaign.recipients.filter(
            status='pending',
            api_request_id='',
            provider_message_id__isnull=True,
        ).order_by('pk'):
            if campaign.gateway == 'httpsms':
                submit_httpsms_recipient(recipient)
            else:
                submit_recipient(recipient, campaign)
    except SMSGatewayError as exc:
        campaign.status = 'failed'
        campaign.completed_at = timezone.now()
        campaign.save(update_fields=('status', 'completed_at'))
        logger.error('SMS gateway configuration error for campaign=%s: %s', campaign.pk, exc)
        messages.error(request, str(exc))
        return redirect('sms_management:dashboard')

    refresh_gateway_campaign_status(campaign)
    submitted_count = campaign.recipients.filter(
        status__in=('submitted', 'accepted', 'sent', 'delivered'),
    ).count()
    failed_count = campaign.recipients.filter(status='failed').count()
    unknown_count = campaign.recipients.filter(status='unknown').count()

    if unknown_count:
        messages.warning(
            request,
            f'{submitted_count} SMS request(s) were submitted, {failed_count} failed, and '
            f'{unknown_count} have an unknown outcome. Do not retry unknown requests automatically.',
        )
    elif failed_count:
        messages.warning(
            request,
            f'{submitted_count} SMS request(s) were submitted and {failed_count} failed. '
            'A submitted request is not a delivery confirmation.',
        )
    else:
        if campaign.gateway == 'httpsms':
            messages.success(
                request,
                f'{submitted_count} SMS request(s) were accepted by httpSMS. '
                'Delivery status may update through the configured httpSMS webhook.',
            )
        else:
            messages.success(
                request,
                f'{submitted_count} SMS request(s) were submitted to BulkSMSBD. '
                'Submission is not a delivery confirmation.',
            )
    return redirect('sms_management:dashboard')


@sms_admin_required
@require_POST
def check_balance(request):
    request.session.pop('sms_gateway_balance', None)
    try:
        request.session['sms_gateway_balance'] = check_gateway_balance()
    except SMSGatewayError as exc:
        logger.warning('SMS.NET.BD balance check failed: %s', exc)
        messages.error(request, str(exc))
    else:
        balance = request.session['sms_gateway_balance']
        messages.success(
            request,
            f"SMS.NET.BD account balance: {balance['amount']} (checked {balance['checked_at']}).",
        )
    return redirect('sms_management:dashboard')


@sms_admin_required
@require_POST
def refresh_report(request, campaign_id, recipient_id):
    recipient = get_object_or_404(
        SMSRecipient,
        pk=recipient_id,
        campaign_id=campaign_id,
    )
    try:
        report_message = refresh_recipient_report(recipient)
    except SMSGatewayError as exc:
        logger.warning(
            'SMS.NET.BD report check failed for campaign=%s recipient=%s: %s',
            campaign_id,
            recipient_id,
            exc,
        )
        messages.error(request, str(exc))
    else:
        refresh_gateway_campaign_status(recipient.campaign)
        messages.info(request, report_message)
    return redirect('sms_management:dashboard')


@csrf_exempt
@require_POST
def webhook(request):
    signing_key = getattr(settings, 'HTTPSMS_WEBHOOK_SIGNING_KEY', '')
    if not verify_webhook_token(request.headers.get('Authorization', ''), signing_key):
        logger.warning('Rejected httpSMS webhook with invalid authorization')
        return HttpResponseForbidden(
            json.dumps({'status': 'error', 'message': 'Invalid webhook authorization.'}),
            content_type='application/json',
        )

    if len(request.body) > 65536:
        return HttpResponse(
            json.dumps({'status': 'error', 'message': 'Payload too large.'}),
            status=413,
            content_type='application/json',
        )
    try:
        event = json.loads(request.body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return HttpResponseBadRequest(
            json.dumps({'status': 'error', 'message': 'Invalid JSON.'}),
            content_type='application/json',
        )

    if not isinstance(event, dict):
        return HttpResponseBadRequest(
            json.dumps({'status': 'error', 'message': 'Invalid event.'}),
            content_type='application/json',
        )

    header_event_type = request.headers.get('X-Event-Type', '')
    if (
        not isinstance(event.get('id'), str)
        or not event['id'].strip()
        or len(event['id']) > 100
        or not isinstance(event.get('type'), str)
        or not event['type'].strip()
        or not isinstance(event.get('data'), dict)
        or not header_event_type
        or header_event_type != event['type']
    ):
        return HttpResponseBadRequest(
            json.dumps({'status': 'error', 'message': 'Missing or inconsistent event fields.'}),
            content_type='application/json',
        )

    if event['type'] in {
        'message.phone.sent',
        'message.phone.delivered',
        'message.send.failed',
        'message.send.expired',
    }:
        data = event['data']
        message_id = data.get('id') or data.get('message_id')
        if not all(
            isinstance(value, str) and value.strip()
            for value in (message_id, data.get('contact'), data.get('owner'))
        ) or len(message_id) > 100:
            return HttpResponseBadRequest(
                json.dumps({'status': 'error', 'message': 'Missing required message fields.'}),
                content_type='application/json',
            )

    try:
        result = process_webhook_event(event)
    except ValueError:
        return HttpResponseBadRequest(
            json.dumps({'status': 'error', 'message': 'Invalid webhook payload.'}),
            content_type='application/json',
        )
    except DatabaseError:
        logger.error('Database error while processing signed httpSMS webhook')
        return HttpResponse(
            json.dumps({'status': 'error', 'message': 'Temporary processing failure.'}),
            status=503,
            content_type='application/json',
        )

    return HttpResponse(
        json.dumps({'status': 'success', 'result': result}),
        status=200,
        content_type='application/json',
    )