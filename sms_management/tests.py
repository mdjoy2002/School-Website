import base64
import hashlib
import hmac
import json
import time
from datetime import timedelta
from decimal import Decimal
from unittest.mock import Mock, patch

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import DatabaseError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from requests.exceptions import Timeout

from main_app.models import Teacher as SchoolStaffRecord
from myteacher.models import StaffAccount, Teacher
from students.models import Student

from .forms import SMSComposeForm
from .models import SMSAccessSettings, SMSCampaign, SMSRecipient, SMSWebhookEvent
from .services import (
    HTTPSMS_SEND_URL,
    SMS_SIGNATURE,
    TEACHER_SCHOOL_NAME,
    _render_message,
    normalize_phone_number,
    process_webhook_event,
    render_personalized_message,
    resolve_recipients,
    send_sms,
    sms_message_metrics,
    verify_webhook_token,
)
from .provider import (
    API_ERROR_MESSAGES,
    BALANCE_URL,
    BULKSMSBD_SEND_URL,
    REPORT_URL,
    SEND_URL,
    SMSGatewayError,
    check_balance,
    error_message,
    refresh_recipient_report,
    send_sms_via_httpsms,
    submit_bulksmsbd_recipient,
    submit_httpsms_recipient,
    submit_recipient,
)


class PersonalSMSHistoryTests(TestCase):
    def create_campaign(self, title, audience, status='sent'):
        return SMSCampaign.objects.create(
            audience=audience,
            title=title,
            content='Campaign content',
            status=status,
        )

    def create_recipient(self, campaign, recipient_type, name, phone, message, **links):
        return SMSRecipient.objects.create(
            campaign=campaign,
            recipient_type=recipient_type,
            recipient_name=name,
            phone_number=phone,
            message=message,
            status='delivered',
            sent_at=timezone.now(),
            **links,
        )

    def create_student(self, student_id, full_name, roll):
        return Student.objects.create(
            photo='',
            full_name=full_name,
            father_name='Father',
            mother_name='Mother',
            student_id=student_id,
            gender='Male',
            current_class='6',
            class_roll=roll,
            shift='Day',
            mobile_num=f'017000000{roll:02d}',
            religion='Islam',
        )

    def create_teacher(self, username, teacher_id, designation):
        user = get_user_model().objects.create_user(
            username=username,
            password='test-password',
        )
        teacher = Teacher.objects.create(
            user=user,
            teacher_id=teacher_id,
            teacher_name=username,
            designation=designation,
            mobile='01700000100',
            email=f'{username}@example.com',
            teacher_img='',
            assigned_class='6',
        )
        return user, teacher

    def test_student_history_only_includes_linked_non_draft_guardian_messages(self):
        student = self.create_student('HST0001', 'History Student', 1)
        other_student = self.create_student('HST0002', 'Other Student', 2)

        campaign = self.create_campaign('Student campaign', 'selected_guardians')
        own_recipient = self.create_recipient(
            campaign,
            'guardian',
            'History Student',
            '01700000001',
            'Your exam is tomorrow.',
        )
        own_recipient.students.add(student)

        other_recipient = self.create_recipient(
            campaign,
            'guardian',
            'Other Student',
            '01700000002',
            'Private message for another student.',
        )
        other_recipient.students.add(other_student)

        draft_campaign = self.create_campaign(
            'Draft campaign',
            'selected_guardians',
            status='draft',
        )
        draft_recipient = self.create_recipient(
            draft_campaign,
            'guardian',
            'History Student',
            '01700000003',
            'This draft must not appear.',
        )
        draft_recipient.students.add(student)

        sending_campaign = self.create_campaign(
            'Sending campaign',
            'selected_guardians',
            status='sending',
        )
        pending_recipient = self.create_recipient(
            sending_campaign,
            'guardian',
            'History Student',
            '01700000004',
            'This message has not been submitted yet.',
        )
        pending_recipient.students.add(student)
        pending_recipient.status = 'pending'
        pending_recipient.sent_at = None
        pending_recipient.save(update_fields=('status', 'sent_at'))

        self.client.force_login(student.user)
        response = self.client.get(reverse('sms_management:personal_history'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Your exam is tomorrow.')
        self.assertNotContains(response, 'Private message for another student.')
        self.assertNotContains(response, 'This draft must not appear.')
        self.assertNotContains(response, 'This message has not been submitted yet.')
        self.assertContains(response, 'Delivered (provider confirmed)')
        self.assertContains(response, 'Student Portal')
        self.assertContains(response, 'Administrator Contact')
        self.assertContains(response, f'action="{reverse("student_logout")}"')
        self.assertNotContains(response, 'Student Corner')
        local_sent_at = timezone.localtime(own_recipient.sent_at)
        self.assertContains(response, local_sent_at.strftime('%d %b %Y'))
        self.assertContains(response, local_sent_at.strftime('%I:%M %p'))

    def test_headmaster_history_only_includes_messages_linked_to_headmaster(self):
        headmaster_user, headmaster = self.create_teacher(
            'history-headmaster',
            'T-HISTORY-HM',
            'Headmaster',
        )
        _, other_teacher = self.create_teacher(
            'history-teacher',
            'T-HISTORY-OTHER',
            'Assistant Teacher',
        )
        campaign = self.create_campaign('Teacher campaign', 'selected_teachers')
        self.create_recipient(
            campaign,
            'teacher',
            'Headmaster',
            '01700000100',
            'Meeting at 10 AM.',
            teacher=headmaster,
        )
        self.create_recipient(
            campaign,
            'teacher',
            'Other teacher',
            '01700000101',
            'Private teacher message.',
            teacher=other_teacher,
        )

        self.client.force_login(headmaster_user)
        response = self.client.get(reverse('sms_management:personal_history'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Meeting at 10 AM.')
        self.assertNotContains(response, 'Private teacher message.')
        self.assertContains(response, 'MyTeacher Portal')
        self.assertContains(response, 'Administrator Contact')

    def test_staff_history_only_includes_messages_linked_to_their_staff_record(self):
        staff_user = get_user_model().objects.create_user(
            username='history-staff',
            password='test-password',
        )
        staff = SchoolStaffRecord.objects.create(
            teacher_type='STAFF',
            name='History Staff',
            designation='Office Assistant',
            image='',
            phone='01700000200',
        )
        StaffAccount.objects.create(staff=staff, user=staff_user)

        other_staff = SchoolStaffRecord.objects.create(
            teacher_type='STAFF',
            name='Other Staff',
            designation='Cleaner',
            image='',
            phone='01700000201',
        )
        campaign = self.create_campaign('Staff campaign', 'selected_office_staff')
        self.create_recipient(
            campaign,
            'office_staff',
            'History Staff',
            '01700000200',
            'Staff shift starts at 8 AM.',
            office_staff_record=staff,
        )
        self.create_recipient(
            campaign,
            'office_staff',
            'Other Staff',
            '01700000201',
            'Private staff message.',
            office_staff_record=other_staff,
        )

        self.client.force_login(staff_user)
        response = self.client.get(reverse('sms_management:personal_history'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Staff shift starts at 8 AM.')
        self.assertNotContains(response, 'Private staff message.')
        self.assertContains(response, 'Staff Dashboard')
        self.assertContains(response, 'Administrator Contact')

    def test_user_without_a_linked_school_profile_is_forbidden(self):
        user = get_user_model().objects.create_user(
            username='history-unlinked',
            password='test-password',
        )
        self.client.force_login(user)

        response = self.client.get(reverse('sms_management:personal_history'))

        self.assertEqual(response.status_code, 403)

    def test_student_with_no_sms_history_sees_an_empty_state(self):
        student = self.create_student('HST0003', 'No History Student', 3)
        self.client.force_login(student.user)

        response = self.client.get(reverse('sms_management:personal_history'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'No SMS history yet')

    def test_sms_history_is_paginated(self):
        student = self.create_student('HST0004', 'Paged History Student', 4)
        campaign = self.create_campaign('Paged campaign', 'selected_guardians')
        for index in range(21):
            recipient = self.create_recipient(
                campaign,
                'guardian',
                student.full_name,
                f'0170000{index:04d}',
                f'History message {index}.',
            )
            recipient.students.add(student)

        self.client.force_login(student.user)
        first_page = self.client.get(reverse('sms_management:personal_history'))
        second_page = self.client.get(
            reverse('sms_management:personal_history'),
            {'page': 2},
        )

        self.assertEqual(first_page.status_code, 200)
        self.assertContains(first_page, 'Page 1 of 2')
        self.assertContains(first_page, 'History message 20.')
        self.assertNotContains(first_page, 'History message 0.')
        self.assertContains(second_page, 'History message 0.')


@override_settings(HTTPSMS_FROM_NUMBER='')
class SMSManagementTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='sms-admin',
            password='test-password',
            is_staff=True,
        )
        permission = Permission.objects.get(codename='access_sms_dashboard')
        self.user.user_permissions.add(permission)
        self.student = Student.objects.create(
            photo='',
            full_name='Rahim Ahmed',
            father_name='Kamal Ahmed',
            mother_name='Asha Ahmed',
            student_id='T100001',
            current_class='6',
            class_roll=1,
            mobile_num='01700000001',
        )

    def test_bulk_smsbd_cost_report_counts_segments_at_fixed_rate(self):
        today = timezone.localdate()
        today_sent_at = timezone.now()
        yesterday_sent_at = today_sent_at - timedelta(days=1)
        bulk_campaign = SMSCampaign.objects.create(
            gateway='bulksmsbd',
            audience='all_guardians',
            title='BulkSMSBD cost report',
            content='Test',
        )
        SMSRecipient.objects.create(
            campaign=bulk_campaign,
            recipient_type='test',
            recipient_name='Today recipient',
            phone_number='+8801700000011',
            message='Hello',
            status='submitted',
            submitted_at=today_sent_at,
        )
        teacher_campaign = SMSCampaign.objects.create(
            gateway='bulksmsbd',
            audience='all_teachers',
            title='Teacher notice',
            content='Test',
        )
        SMSRecipient.objects.create(
            campaign=teacher_campaign,
            recipient_type='test',
            recipient_name='Yesterday recipient',
            phone_number='+8801700000012',
            message='ক' * 71,
            status='delivered',
            submitted_at=yesterday_sent_at,
        )
        SMSRecipient.objects.create(
            campaign=bulk_campaign,
            recipient_type='test',
            recipient_name='Failed recipient',
            phone_number='+8801700000013',
            message='Failed',
            status='failed',
        )
        other_gateway_campaign = SMSCampaign.objects.create(
            gateway='httpsms',
            audience='test',
            title='httpSMS campaign',
            content='Test',
        )
        SMSRecipient.objects.create(
            campaign=other_gateway_campaign,
            recipient_type='test',
            recipient_name='httpSMS recipient',
            phone_number='+8801700000014',
            message='Not BulkSMSBD',
            status='submitted',
            submitted_at=today_sent_at,
        )

        self.client.force_login(self.user)
        default_response = self.client.get(reverse('sms_management:cost_report'))
        self.assertEqual(default_response.status_code, 200)
        self.assertEqual(default_response.context['period'], 'monthly')
        self.assertEqual(default_response.context['gateway_scope'], 'bulk')
        self.assertContains(default_response, '<option value="bulk" selected>BulkSMSBD</option>')
        self.assertNotContains(default_response, '<th>মাধ্যম</th>')
        self.assertNotContains(default_response, 'জনপ্রতি পাঠানো বার্তা (গড়)')
        self.assertContains(default_response, 'জনপ্রতি SMS ইউনিট (গড়)')
        self.assertContains(default_response, 'মোট মেসেজ')

        daily_response = self.client.get(
            reverse('sms_management:cost_report'),
            {'period': 'daily', 'date': today.isoformat()},
        )
        self.assertEqual(daily_response.status_code, 200)
        self.assertEqual(daily_response.context['billable_recipient_count'], 1)
        self.assertEqual(daily_response.context['sms_segment_count'], 1)
        self.assertEqual(daily_response.context['estimated_cost'], Decimal('0.35'))

        sim_response = self.client.get(
            reverse('sms_management:cost_report'),
            {
                'period': 'daily',
                'date': today.isoformat(),
                'gateway_scope': 'sim',
                'sim_rate': '0.20',
            },
        )
        self.assertEqual(sim_response.status_code, 200)
        self.assertEqual(sim_response.context['billable_recipient_count'], 1)
        self.assertEqual(sim_response.context['sim_sms_segment_count'], 1)
        self.assertEqual(sim_response.context['estimated_cost'], Decimal('0.20'))
        self.assertEqual(sim_response.context['section_rows'][0]['channel'], 'sim')
        self.assertNotContains(sim_response, '<th>মাধ্যম</th>')

        combined_response = self.client.get(
            reverse('sms_management:cost_report'),
            {
                'period': 'daily',
                'date': today.isoformat(),
                'gateway_scope': 'both',
                'bulk_rate': '0.35',
                'sim_rate': '0.20',
            },
        )
        self.assertEqual(combined_response.status_code, 200)
        self.assertEqual(combined_response.context['billable_recipient_count'], 2)
        self.assertEqual(combined_response.context['sms_segment_count'], 2)
        self.assertEqual(combined_response.context['estimated_cost'], Decimal('0.55'))
        self.assertEqual(
            {row['channel'] for row in combined_response.context['section_rows']},
            {'bulk', 'sim'},
        )
        self.assertContains(combined_response, '<th>মাধ্যম</th>')

        yesterday = today - timedelta(days=1)
        for period_params, expected_segments in (
            (
                {'period': 'monthly', 'month': today.strftime('%Y-%m')},
                1 + 2 * (yesterday.month == today.month),
            ),
            (
                {'period': 'yearly', 'year': str(today.year)},
                1 + 2 * (yesterday.year == today.year),
            ),
        ):
            response = self.client.get(
                reverse('sms_management:cost_report'),
                period_params,
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.context['sms_segment_count'], expected_segments)
            self.assertEqual(
                response.context['estimated_cost'],
                Decimal('0.35') * expected_segments,
            )

        range_response = self.client.get(
            reverse('sms_management:cost_report'),
            {
                'period': 'range',
                'start_date': yesterday.isoformat(),
                'end_date': today.isoformat(),
            },
        )
        self.assertEqual(range_response.status_code, 200)
        self.assertEqual(range_response.context['billable_recipient_count'], 2)
        self.assertEqual(range_response.context['sms_segment_count'], 3)
        self.assertEqual(range_response.context['estimated_cost'], Decimal('1.05'))
        self.assertEqual(range_response.context['unique_people_count'], 2)
        self.assertEqual(len(range_response.context['section_rows']), 2)
        section_by_name = {
            row['label']: row
            for row in range_response.context['section_rows']
        }
        audience_labels = dict(SMSCampaign.AUDIENCE_CHOICES)
        self.assertEqual(
            section_by_name[audience_labels['all_guardians']]['sms_segments'],
            1,
        )
        self.assertEqual(
            section_by_name[audience_labels['all_teachers']]['sms_segments'],
            2,
        )
        self.assertEqual(
            sum(row['people_count'] for row in range_response.context['section_rows']),
            2,
        )
        self.assertEqual(
            sum(row['message_count'] for row in range_response.context['section_rows']),
            2,
        )
        self.assertEqual(len(range_response.context['person_rows']), 2)
        person_by_name = {
            row['recipient_name']: row
            for row in range_response.context['person_rows']
        }
        self.assertEqual(person_by_name['Today recipient']['sms_segments'], 1)
        self.assertEqual(person_by_name['Today recipient']['cost'], Decimal('0.35'))
        self.assertEqual(person_by_name['Yesterday recipient']['sms_segments'], 2)
        self.assertEqual(person_by_name['Yesterday recipient']['cost'], Decimal('0.70'))
        self.assertContains(range_response, 'A4-এ Print করুন')
        self.assertContains(range_response, '@page{size:A4 portrait')
        self.assertContains(range_response, '৳1.05')

        custom_rate_response = self.client.get(
            reverse('sms_management:cost_report'),
            {
                'period': 'daily',
                'date': today.isoformat(),
                'rate': '0.50',
            },
        )
        self.assertEqual(custom_rate_response.status_code, 200)
        self.assertEqual(custom_rate_response.context['sms_cost_per_segment'], Decimal('0.50'))
        self.assertEqual(custom_rate_response.context['estimated_cost'], Decimal('0.50'))
        self.assertContains(custom_rate_response, 'name="bulk_rate"')
        self.assertContains(custom_rate_response, 'value="0.50"')

        dashboard_response = self.client.get(reverse('sms_management:dashboard'))
        self.assertContains(
            dashboard_response,
            reverse('sms_management:cost_report'),
        )

    def test_bulk_smsbd_cost_report_rejects_reversed_date_range(self):
        self.client.force_login(self.user)

        response = self.client.get(
            reverse('sms_management:cost_report'),
            {
                'period': 'range',
                'start_date': '2026-12-31',
                'end_date': '2026-12-30',
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertContains(response, 'সঠিক report period এবং date নির্বাচন করুন।', status_code=400)

    def test_cost_report_includes_previous_paid_sms_net_bd_history(self):
        submitted_at = timezone.now()
        legacy_campaign = SMSCampaign.objects.create(
            gateway='sms_net_bd',
            audience='all_guardians',
            title='Legacy paid campaign',
            content='Earlier message',
            status='accepted',
            submitted_at=submitted_at,
        )
        SMSRecipient.objects.create(
            campaign=legacy_campaign,
            recipient_type='guardian',
            recipient_name='Legacy guardian',
            phone_number='+8801700000021',
            message='Earlier message',
            status='accepted',
        )
        self.client.force_login(self.user)

        response = self.client.get(
            reverse('sms_management:cost_report'),
            {'period': 'daily', 'date': timezone.localdate().isoformat()},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['billable_recipient_count'], 1)
        self.assertEqual(response.context['sms_segment_count'], 1)
        self.assertEqual(response.context['estimated_cost'], Decimal('0.35'))
        self.assertEqual(response.context['section_rows'][0]['channel_label'], 'BulkSMSBD')
        self.assertNotContains(response, 'SMS.NET.BD')

    def test_bulk_smsbd_cost_report_rejects_invalid_manual_rate(self):
        self.client.force_login(self.user)

        response = self.client.get(
            reverse('sms_management:cost_report'),
            {'period': 'daily', 'date': timezone.localdate().isoformat(), 'bulk_rate': '-0.10'},
        )

        self.assertEqual(response.status_code, 400)
        self.assertContains(response, 'BulkSMSBD-এর প্রতি SMS খরচ সঠিকভাবে লিখুন।', status_code=400)

    def test_cost_report_requires_sim_rate_when_sim_gateway_is_selected(self):
        self.client.force_login(self.user)

        response = self.client.get(
            reverse('sms_management:cost_report'),
            {'period': 'daily', 'date': timezone.localdate().isoformat(), 'gateway_scope': 'sim'},
        )

        self.assertEqual(response.status_code, 400)
        self.assertContains(response, 'Android SIM-এর প্রতি SMS খরচ লিখুন।', status_code=400)

    def test_normalizes_bangladesh_local_number_to_e164(self):
        self.assertEqual(normalize_phone_number('01700-000001'), '+8801700000001')

    def test_normalizes_bangla_digits_and_rejects_non_bangladesh_numbers(self):
        self.assertEqual(normalize_phone_number('০১৭০০০০০০০১'), '+8801700000001')
        with self.assertRaises(ValueError):
            normalize_phone_number('+14155550123')
        with self.assertRaises(ValueError):
            normalize_phone_number('01000000000')

    def test_old_student_audience_can_target_all_old_students(self):
        old_student = Student.objects.create(
            photo='',
            full_name='Former Student 2026',
            father_name='Old Father',
            mother_name='Old Mother',
            student_id='T100021',
            current_class='10',
            class_roll=21,
            mobile_num='01700000021',
            old_student_year=2026,
        )
        recipients, excluded, duplicates = resolve_recipients('old_students_all')
        old_recipient_ids = {
            student_id
            for recipient in recipients
            for student_id in recipient['student_ids']
        }
        self.assertIn(old_student.pk, old_recipient_ids)
        self.assertNotIn(self.student.pk, old_recipient_ids)
        self.assertEqual(excluded, 0)
        self.assertEqual(duplicates, 0)

    def test_old_student_audience_can_target_only_selected_year(self):
        old_2026 = Student.objects.create(
            photo='',
            full_name='Old 2026',
            father_name='Father 2026',
            mother_name='Mother 2026',
            student_id='T100022',
            current_class='10',
            class_roll=22,
            mobile_num='01700000022',
            old_student_year=2026,
        )
        old_2025 = Student.objects.create(
            photo='',
            full_name='Old 2025',
            father_name='Father 2025',
            mother_name='Mother 2025',
            student_id='T100023',
            current_class='10',
            class_roll=23,
            mobile_num='01700000023',
            old_student_year=2025,
        )

        recipients, excluded, duplicates = resolve_recipients(
            'old_students_year',
            old_student_year='2026',
        )
        recipient_ids = {
            student_id
            for recipient in recipients
            for student_id in recipient['student_ids']
        }
        self.assertIn(old_2026.pk, recipient_ids)
        self.assertNotIn(old_2025.pk, recipient_ids)
        self.assertNotIn(self.student.pk, recipient_ids)
        self.assertEqual(excluded, 0)
        self.assertEqual(duplicates, 0)

    def test_old_student_year_dropdown_uses_old_student_year_value(self):
        Student.objects.create(
            photo='',
            full_name='Old Student 2026',
            father_name='Father',
            mother_name='Mother',
            student_id='T100024',
            current_class='10',
            class_roll=24,
            mobile_num='01700000024',
            old_student_year=2026,
        )

        form = SMSComposeForm()
        choices = dict(form.fields['old_student_year'].choices)

        self.assertIn('2026', choices)
        self.assertEqual(choices['2026'], '2026 সালের পুরাতন শিক্ষার্থী')

    def test_departure_audience_sends_sms_only_to_selected_departed_students(self):
        departed_student = Student.objects.create(
            photo='',
            full_name='Former Student',
            father_name='Former Father',
            mother_name='Former Mother',
            student_id='T100025',
            current_class='6',
            class_roll=25,
            mobile_num='01700000025',
            departure_status='family_relocation',
        )
        left_school_student = Student.objects.create(
            photo='',
            full_name='Left School Student',
            father_name='Left Father',
            mother_name='Left Mother',
            student_id='T100027',
            current_class='7',
            class_roll=27,
            mobile_num='01700000027',
            departure_status='left_school',
        )

        recipients, excluded, duplicates = resolve_recipients(
            'departure_students',
            students=[departed_student],
        )
        recipient_student_ids = {
            student_id
            for recipient in recipients
            for student_id in recipient['student_ids']
        }
        self.assertEqual(len(recipients), 1)
        self.assertEqual(recipient_student_ids, {departed_student.pk})
        self.assertEqual(excluded, 0)
        self.assertEqual(duplicates, 0)

        current_recipients, _, _ = resolve_recipients('all_guardians')
        current_student_ids = {
            student_id
            for recipient in current_recipients
            for student_id in recipient['student_ids']
        }
        self.assertIn(self.student.pk, current_student_ids)
        self.assertNotIn(departed_student.pk, current_student_ids)
        self.assertNotIn(left_school_student.pk, current_student_ids)

        self.client.force_login(self.user)
        response = self.client.post(
            reverse('sms_management:dashboard'),
            {
                'gateway': 'bulksmsbd',
                'audience': 'departure_students',
                'title': 'Departure list notice',
                'message': 'স্কুলের একটি গুরুত্বপূর্ণ বার্তা।',
                'selected_students': [str(left_school_student.pk)],
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, left_school_student.full_name)
        self.assertNotContains(response, departed_student.full_name)
        self.assertNotContains(response, self.student.full_name)
        campaign = SMSCampaign.objects.get(title='Departure list notice')
        campaign_student_ids = {
            student.pk
            for recipient in campaign.recipients.all()
            for student in recipient.students.all()
        }
        self.assertEqual(
            campaign_student_ids,
            {left_school_student.pk},
        )

    def test_departure_list_picker_returns_only_departed_students(self):
        transferred_student = Student.objects.create(
            photo='',
            full_name='Transferred Student',
            father_name='Transferred Father',
            mother_name='Transferred Mother',
            student_id='T100028',
            current_class='7',
            class_roll=28,
            mobile_num='01700000028',
            departure_status='transferred',
        )
        departed_student = Student.objects.create(
            photo='',
            full_name='Former Student',
            father_name='Former Father',
            mother_name='Former Mother',
            student_id='T100029',
            current_class='7',
            class_roll=29,
            mobile_num='01700000029',
            departure_status='deceased',
        )
        self.client.force_login(self.user)

        dashboard_response = self.client.get(reverse('sms_management:dashboard'))
        self.assertEqual(dashboard_response.status_code, 200)
        self.assertContains(dashboard_response, 'id="departure-status-filter"')
        self.assertContains(dashboard_response, 'value="family_relocation"')
        self.assertContains(dashboard_response, 'value="deceased"')

        response = self.client.get(
            reverse('sms_management:students_for_class'),
            {'departure_list': '1'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [student['id'] for student in response.json()['students']],
            [transferred_student.pk, departed_student.pk],
        )

        filtered_response = self.client.get(
            reverse('sms_management:students_for_class'),
            {'departure_list': '1', 'departure_status': 'deceased'},
        )
        self.assertEqual(filtered_response.status_code, 200)
        self.assertEqual(
            [student['id'] for student in filtered_response.json()['students']],
            [departed_student.pk],
        )

        invalid_response = self.client.get(
            reverse('sms_management:students_for_class'),
            {'departure_list': '1', 'departure_status': 'active'},
        )
        self.assertEqual(invalid_response.status_code, 400)

    def test_departure_audience_requires_selection_from_departure_list(self):
        form = SMSComposeForm(data={
            'gateway': 'bulksmsbd',
            'audience': 'departure_students',
            'title': 'Departure notice',
            'message': 'Notice',
            'selected_students': [str(self.student.pk)],
        })

        self.assertFalse(form.is_valid())
        self.assertIn('selected_students', form.errors)

    def test_selected_current_guardians_cannot_include_departed_students(self):
        departed_student = Student.objects.create(
            photo='',
            full_name='Former Student',
            father_name='Former Father',
            mother_name='Former Mother',
            student_id='T100026',
            current_class='6',
            class_roll=26,
            mobile_num='01700000026',
            departure_status='deceased',
        )

        form = SMSComposeForm(data={
            'gateway': 'bulksmsbd',
            'audience': 'selected_guardians',
            'message': 'Notice',
            'selected_class': '6',
            'selected_students': [str(departed_student.pk)],
        })

        self.assertFalse(form.is_valid())
        self.assertIn('selected_students', form.errors)

    def test_class_guardians_are_deduplicated_by_phone(self):
        Student.objects.create(
            photo='',
            full_name='Karim Ahmed',
            father_name='Kamal Ahmed',
            mother_name='Asha Ahmed',
            student_id='T100002',
            current_class='6',
            class_roll=2,
            mobile_num='01700000001',
        )

        recipients, excluded, duplicates = resolve_recipients(
            'class_guardians',
            classes=['6'],
        )

        self.assertEqual(len(recipients), 1)
        self.assertEqual(recipients[0]['student_names'], ['Rahim Ahmed', 'Karim Ahmed'])
        self.assertEqual(excluded, 0)
        self.assertEqual(duplicates, 1)

    def test_class_guardians_can_target_only_checked_students(self):
        second_student = Student.objects.create(
            photo='',
            full_name='Karim Ahmed',
            father_name='Salim Ahmed',
            mother_name='Asha Ahmed',
            student_id='T100002',
            current_class='6',
            class_roll=2,
            mobile_num='01700000002',
        )

        recipients, excluded, duplicates = resolve_recipients(
            'class_guardians',
            classes=['6'],
            students=[self.student],
        )

        self.assertEqual(len(recipients), 1)
        self.assertEqual(recipients[0]['student_ids'], [self.student.pk])
        self.assertNotIn(second_student.pk, recipients[0]['student_ids'])
        self.assertEqual(excluded, 0)
        self.assertEqual(duplicates, 0)

    def test_selected_students_exclusion_details_include_name_roll_and_reason(self):
        missing_phone = Student.objects.create(
            photo='',
            full_name='No Phone Student',
            father_name='Abdul',
            mother_name='Amina',
            student_id='T100003',
            current_class='6',
            class_roll=3,
            mobile_num='',
        )
        invalid_phone = Student.objects.create(
            photo='',
            full_name='Invalid Phone Student',
            father_name='Karim',
            mother_name='Fatema',
            student_id='T100004',
            current_class='6',
            class_roll=4,
            mobile_num='abc',
        )

        recipients, excluded, duplicates, excluded_records = resolve_recipients(
            'selected_guardians',
            students=[missing_phone, invalid_phone],
            include_excluded=True,
        )

        self.assertEqual(recipients, [])
        self.assertEqual(excluded, 2)
        self.assertEqual(duplicates, 0)
        self.assertEqual(excluded_records[0]['name'], 'NO PHONE STUDENT')
        self.assertEqual(excluded_records[0]['roll'], 3)
        self.assertEqual(excluded_records[0]['reason'], 'নম্বর নেই')
        self.assertEqual(excluded_records[1]['name'], 'INVALID PHONE STUDENT')
        self.assertEqual(excluded_records[1]['roll'], 4)
        self.assertEqual(excluded_records[1]['reason'], 'ভুল নম্বর')

    def test_class_guardians_form_requires_students_from_selected_classes(self):
        valid_form = SMSComposeForm(data={
            'gateway': 'bulksmsbd',
            'audience': 'class_guardians',
            'title': 'Class notice',
            'message': 'Tomorrow is a holiday.',
            'classes': ['6'],
            'selected_students': [str(self.student.pk)],
        })
        self.assertTrue(valid_form.is_valid(), valid_form.errors)

        outside_class = Student.objects.create(
            photo='',
            full_name='Karim Ahmed',
            father_name='Salim Ahmed',
            mother_name='Asha Ahmed',
            student_id='T100002',
            current_class='7',
            class_roll=1,
            mobile_num='01700000002',
        )
        form = SMSComposeForm(data={
            'gateway': 'bulksmsbd',
            'audience': 'class_guardians',
            'title': 'Class notice',
            'message': 'Tomorrow is a holiday.',
            'classes': ['6'],
            'selected_students': [str(outside_class.pk)],
        })

        self.assertFalse(form.is_valid())
        self.assertIn('selected_students', form.errors)

    def test_selected_class_campaign_previews_only_checked_students(self):
        self.client.force_login(self.user)

        response = self.client.post(
            reverse('sms_management:dashboard'),
            {
                'gateway': 'bulksmsbd',
                'audience': 'class_guardians',
                'title': 'Class notice',
                'message': 'আগামীকাল ছুটি।',
                'classes': ['6'],
                'selected_students': [str(self.student.pk)],
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Unicode')
        self.assertContains(response, 'SMS segment')
        campaign = SMSCampaign.objects.get(title='Class notice')
        self.assertEqual(
            list(campaign.recipients.values_list('students__pk', flat=True)),
            [self.student.pk],
        )

    def test_sms_metrics_estimate_gsm_extension_and_unicode_segments(self):
        self.assertEqual(
            sms_message_metrics('a' * 161),
            {'encoding': 'GSM-7', 'units': 161, 'segments': 2},
        )
        self.assertEqual(
            sms_message_metrics('^' * 81),
            {'encoding': 'GSM-7', 'units': 162, 'segments': 2},
        )
        self.assertEqual(
            sms_message_metrics('এ' * 71),
            {'encoding': 'Unicode', 'units': 71, 'segments': 2},
        )

    def test_personalized_templates_use_recipient_names_and_neutral_teacher_salutation(self):
        guardian_message = render_personalized_message(
            'guardian',
            'আগামীকাল ছুটি।',
            student_names=['রহিম', 'করিম'],
        )
        teacher_message = render_personalized_message(
            'teacher',
            'আগামীকাল সভা।',
            recipient_name='শিক্ষক',
        )
        staff_message = render_personalized_message(
            'office_staff',
            'আগামীকাল সভা।',
            recipient_name='কর্মচারী',
        )

        self.assertEqual(
            guardian_message,
            f'{TEACHER_SCHOOL_NAME}\n'
            'প্রিয় অভিভাবক, রহিম, করিম-এর জন্য: আগামীকাল ছুটি।\n'
            f'{SMS_SIGNATURE}',
        )
        self.assertEqual(
            teacher_message,
            f'{TEACHER_SCHOOL_NAME}\n'
            'শ্রদ্ধেয় শিক্ষক, আগামীকাল সভা।\n'
            f'{SMS_SIGNATURE}',
        )
        self.assertNotIn('স্যার/ম্যাডাম', teacher_message)
        self.assertEqual(
            staff_message,
            f'{TEACHER_SCHOOL_NAME}\n'
            'প্রিয় কর্মচারী, আগামীকাল সভা।\n'
            f'{SMS_SIGNATURE}',
        )

    def test_everyone_deduplicates_by_guardian_teacher_staff_priority(self):
        second_student = Student.objects.create(
            photo='',
            full_name='Karim Ahmed',
            father_name='Kamal Ahmed',
            mother_name='Asha Ahmed',
            student_id='T100002',
            current_class='6',
            class_roll=2,
            mobile_num='01700000001',
        )
        guardian_collision_teacher = Teacher.objects.create(
            user=get_user_model().objects.create_user(username='sms-overlap-teacher'),
            teacher_id='T-OVERLAP',
            teacher_name='Guardian overlap teacher',
            designation='Assistant Teacher',
            mobile='01700000001',
            email='overlap-teacher@example.com',
            teacher_img='',
        )
        unique_teacher = Teacher.objects.create(
            user=get_user_model().objects.create_user(username='sms-unique-teacher'),
            teacher_id='T-UNIQUE',
            teacher_name='Unique teacher',
            designation='Assistant Teacher',
            mobile='01700000003',
            email='unique-teacher@example.com',
            teacher_img='',
        )
        SchoolStaffRecord.objects.create(
            teacher_type='STAFF',
            name='Teacher overlap staff',
            image='',
            phone='01700000003',
        )
        unique_staff = SchoolStaffRecord.objects.create(
            teacher_type='STAFF',
            name='Unique staff',
            image='',
            phone='01700000004',
        )

        recipients, excluded, duplicates = resolve_recipients('everyone')
        by_phone = {recipient['phone_number']: recipient for recipient in recipients}

        self.assertEqual(excluded, 0)
        self.assertEqual(duplicates, 3)
        self.assertEqual(set(by_phone), {
            '+8801700000001',
            '+8801700000003',
            '+8801700000004',
        })
        self.assertEqual(by_phone['+8801700000001']['recipient_type'], 'guardian')
        self.assertEqual(
            by_phone['+8801700000001']['student_names'],
            [self.student.full_name, second_student.full_name],
        )
        self.assertEqual(by_phone['+8801700000003']['recipient_type'], 'teacher')
        self.assertEqual(by_phone['+8801700000003']['teacher_id'], unique_teacher.pk)
        self.assertNotEqual(
            by_phone['+8801700000003']['teacher_id'],
            guardian_collision_teacher.pk,
        )
        self.assertEqual(by_phone['+8801700000004']['recipient_type'], 'office_staff')
        self.assertEqual(by_phone['+8801700000004']['office_staff_id'], unique_staff.pk)

    def test_everyone_draft_previews_each_personalized_message(self):
        teacher = Teacher.objects.create(
            user=get_user_model().objects.create_user(username='sms-preview-teacher'),
            teacher_id='T-PREVIEW',
            teacher_name='Preview teacher',
            designation='Assistant Teacher',
            mobile='01700000002',
            email='preview-teacher@example.com',
            teacher_img='',
        )
        staff = SchoolStaffRecord.objects.create(
            teacher_type='STAFF',
            name='Preview staff',
            image='',
            phone='01700000003',
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse('sms_management:dashboard'),
            {
                'gateway': 'bulksmsbd',
                'audience': 'everyone',
                'title': 'Everyone notice',
                'message': 'আগামীকাল সভা।',
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.student.full_name)
        self.assertContains(response, teacher.teacher_name)
        self.assertContains(response, staff.name)
        self.assertContains(response, 'প্রিয় অভিভাবক')
        self.assertContains(response, 'শ্রদ্ধেয় Preview teacher')
        self.assertContains(response, 'প্রিয় Preview staff')
        campaign = SMSCampaign.objects.get(title='Everyone notice')
        self.assertEqual(campaign.recipient_count, 3)
        self.assertEqual(campaign.recipients.filter(status='pending').count(), 3)
        self.assertEqual(
            campaign.recipients.get(recipient_type='office_staff').office_staff_record_id,
            staff.pk,
        )

    def test_selected_office_staff_only_creates_individual_recipient_previews(self):
        selected_staff = SchoolStaffRecord.objects.create(
            teacher_type='STAFF',
            name='Selected staff',
            image='',
            phone='01700000005',
        )
        other_staff = SchoolStaffRecord.objects.create(
            teacher_type='STAFF',
            name='Other staff',
            image='',
            phone='01700000006',
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse('sms_management:dashboard'),
            {
                'gateway': 'bulksmsbd',
                'audience': 'selected_office_staff',
                'title': 'Staff notice',
                'message': 'আগামীকাল সভা।',
                'selected_office_staff': [str(selected_staff.pk)],
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, selected_staff.name)
        self.assertNotContains(response, other_staff.name)
        self.assertContains(response, f'প্রিয় {selected_staff.name},')
        campaign = SMSCampaign.objects.get(title='Staff notice')
        recipients = list(campaign.recipients.all())
        self.assertEqual(len(recipients), 1)
        self.assertEqual(recipients[0].office_staff_record_id, selected_staff.pk)
        self.assertEqual(recipients[0].phone_number, '+8801700000005')

    def test_office_staff_picker_excludes_teacher_directory_records(self):
        SchoolStaffRecord.objects.create(
            teacher_type='TEACHER',
            name='Not an office staff member',
            image='',
            phone='01700000007',
        )
        office_staff = SchoolStaffRecord.objects.create(
            teacher_type='STAFF',
            name='Office Assistant',
            image='',
            phone='01700000008',
        )

        form = SMSComposeForm()

        self.assertEqual(
            list(form.fields['selected_office_staff'].queryset),
            [SchoolStaffRecord.objects.get(pk=office_staff.pk)],
        )

    def test_selected_office_staff_requires_an_explicit_selection(self):
        form = SMSComposeForm(data={
            'gateway': 'bulksmsbd',
            'audience': 'selected_office_staff',
            'title': 'Staff notice',
            'message': 'আগামীকাল সভা।',
        })

        self.assertFalse(form.is_valid())
        self.assertIn('selected_office_staff', form.errors)

    def test_selected_teacher_is_presented_as_individually_selectable_checkbox(self):
        teacher_user = get_user_model().objects.create_user(
            username='individual-sms-teacher',
            password='test-password',
        )
        teacher = Teacher.objects.create(
            user=teacher_user,
            teacher_id='T-INDIVIDUAL',
            teacher_name='Individual teacher',
            designation='Assistant Teacher',
            mobile='01800000008',
            email='individual-sms-teacher@example.com',
            teacher_img='',
        )
        form = SMSComposeForm()

        self.assertIsInstance(
            form.fields['selected_teachers'].widget,
            forms.CheckboxSelectMultiple,
        )
        rendered_options = str(form['selected_teachers'])
        self.assertIn('type="checkbox"', rendered_options)
        self.assertIn(f'value="{teacher.pk}"', rendered_options)
        self.assertIn(teacher.teacher_name, rendered_options)

    def test_single_selected_teacher_creates_only_that_teacher_sms(self):
        selected_user = get_user_model().objects.create_user(username='sms-selected-teacher')
        other_user = get_user_model().objects.create_user(username='sms-unselected-teacher')
        selected_teacher = Teacher.objects.create(
            user=selected_user,
            teacher_id='T-SELECTED',
            teacher_name='Selected teacher',
            designation='Assistant Teacher',
            mobile='01800000009',
            email='sms-selected@example.com',
            teacher_img='',
        )
        other_teacher = Teacher.objects.create(
            user=other_user,
            teacher_id='T-UNSELECTED',
            teacher_name='Unselected teacher',
            designation='Assistant Teacher',
            mobile='01800000010',
            email='sms-unselected@example.com',
            teacher_img='',
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse('sms_management:dashboard'),
            {
                'gateway': 'bulksmsbd',
                'audience': 'selected_teachers',
                'title': 'Individual teacher notice',
                'message': 'আগামীকাল সভা।',
                'selected_teachers': [str(selected_teacher.pk)],
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, selected_teacher.teacher_name)
        self.assertNotContains(response, other_teacher.teacher_name)
        recipients = list(SMSRecipient.objects.all())
        self.assertEqual(len(recipients), 1)
        self.assertEqual(recipients[0].teacher_id, selected_teacher.pk)
        self.assertEqual(recipients[0].phone_number, '+8801800000009')

    def test_campaign_links_every_student_for_a_deduplicated_guardian(self):
        second_student = Student.objects.create(
            photo='',
            full_name='Karim Ahmed',
            father_name='Kamal Ahmed',
            mother_name='Asha Ahmed',
            student_id='T100002',
            current_class='6',
            class_roll=2,
            mobile_num='01700000001',
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse('sms_management:dashboard'),
            {
                'gateway': 'bulksmsbd',
                'audience': 'selected_guardians',
                'title': 'Class notice',
                'message': 'আগামীকাল ছুটি।',
                'selected_class': '6',
                'selected_students': [str(self.student.pk), str(second_student.pk)],
            },
        )

        self.assertEqual(response.status_code, 200)
        recipient = SMSRecipient.objects.get()
        self.assertEqual(recipient.students.count(), 2)
        self.assertEqual(recipient.campaign.recipient_count, 1)

    def test_test_audience_uses_only_manual_number(self):
        recipients, _, _ = resolve_recipients(
            'test',
            test_number='01700000009',
            test_name='করিম',
        )

        self.assertEqual(len(recipients), 1)
        self.assertEqual(recipients[0]['phone_number'], '+8801700000009')
        self.assertEqual(recipients[0]['recipient_type'], 'test')
        self.assertEqual(recipients[0]['recipient_name'], 'করিম')

    def test_outgoing_message_includes_school_name_and_bangla_content(self):
        message = _render_message('আগামীকাল ছুটি।', 'করিম', ['রহিম'])

        self.assertEqual(
            message,
            f'{TEACHER_SCHOOL_NAME}\n'
            'শ্রদ্ধেয় করিম, আগামীকাল ছুটি।\n'
            f'{SMS_SIGNATURE}',
        )

    def test_class_student_list_returns_student_name_and_photo(self):
        self.student.photo = 'students/rahim.jpg'
        self.student.save(update_fields=['photo'])
        self.client.force_login(self.user)

        response = self.client.get(
            reverse('sms_management:students_for_class'),
            {'class_level': '6'},
        )

        self.assertEqual(response.status_code, 200)
        student_data = response.json()['students']
        self.assertEqual(len(student_data), 1)
        self.assertEqual(student_data[0]['name'], self.student.full_name)
        self.assertTrue(student_data[0]['photo_url'].endswith(self.student.photo.name))

    def test_class_student_list_rejects_invalid_class(self):
        self.client.force_login(self.user)

        response = self.client.get(
            reverse('sms_management:students_for_class'),
            {'class_level': '11'},
        )

        self.assertEqual(response.status_code, 400)

    def test_old_student_year_list_returns_only_selected_year_students(self):
        old_2026 = Student.objects.create(
            photo='',
            full_name='Old Student 2026',
            father_name='Father',
            mother_name='Mother',
            student_id='OLD62026',
            current_class='10',
            class_roll=26,
            mobile_num='01700000026',
            old_student_year=2026,
        )
        Student.objects.create(
            photo='',
            full_name='Old Student 2025',
            father_name='Father',
            mother_name='Mother',
            student_id='OLD62025',
            current_class='10',
            class_roll=25,
            mobile_num='01700000025',
            old_student_year=2025,
        )
        self.client.force_login(self.user)

        response = self.client.get(
            reverse('sms_management:students_for_class'),
            {'old_student_year': '2026'},
        )

        self.assertEqual(response.status_code, 200)
        student_data = response.json()['students']
        self.assertEqual(
            [student['id'] for student in student_data],
            [old_2026.pk],
        )

    def test_selected_guardian_must_match_selected_class(self):
        form = SMSComposeForm(data={
            'gateway': 'bulksmsbd',
            'audience': 'selected_guardians',
            'message': 'আগামীকাল ছুটি।',
            'selected_class': '7',
            'selected_students': [str(self.student.pk)],
        })

        self.assertFalse(form.is_valid())
        self.assertIn('selected_students', form.errors)

    def test_dashboard_requires_sms_permission(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('sms_management:dashboard'))
        self.assertEqual(response.status_code, 200)

        other_staff = get_user_model().objects.create_user(
            username='other-staff',
            password='test-password',
            is_staff=True,
        )
        self.client.force_login(other_staff)
        self.assertEqual(self.client.get(reverse('sms_management:dashboard')).status_code, 403)

    def test_recipient_options_are_rendered_below_message_fields(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('sms_management:dashboard'))
        html = response.content.decode()

        audience_position = html.index('id="field-audience"')
        title_position = html.index('id="field-title"')
        message_position = html.index('id="field-message"')
        self.assertLess(audience_position, title_position)
        self.assertLess(title_position, message_position)
        for field_id in (
            'id="field-classes"',
            'id="field-selected_class"',
            'id="student-picker"',
            'id="field-selected_teachers"',
            'id="field-selected_office_staff"',
            'id="field-test_number"',
            'id="field-departure_picker"',
        ):
            with self.subTest(field_id=field_id):
                position = html.index(field_id)
                self.assertGreater(position, message_position)
        toggle_listener = html.index(
            "audienceField.addEventListener('change', updateAudienceFields);",
        )
        student_picker_setup = html.index('const classesList =')
        self.assertLess(toggle_listener, student_picker_setup)
        self.assertIn("test_name: ['test']", html)
        self.assertIn("test_number: ['test']", html)
        self.assertIn('select-all-departure-students', html)

    def test_student_picker_endpoint_includes_phone_photo_and_roll(self):
        self.client.force_login(self.user)

        response = self.client.get(
            reverse('sms_management:students_for_class'),
            {'class_level': '6'},
        )

        self.assertEqual(response.status_code, 200)
        student = response.json()['students'][0]
        self.assertEqual(student['name'], self.student.full_name)
        self.assertEqual(student['roll'], self.student.class_roll)
        self.assertEqual(student['phone'], self.student.mobile_num)
        self.assertIn('photo_url', student)

    def test_admin_can_grant_sms_access_to_selected_teachers_only(self):
        selected_user = get_user_model().objects.create_user(
            username='selected-sms-access',
            password='test-password',
        )
        selected_teacher = Teacher.objects.create(
            user=selected_user,
            teacher_id='T-SELECTED-SMS-ACCESS',
            teacher_name='Selected SMS teacher',
            designation='Assistant Teacher',
            mobile='01800000007',
            email='selected-sms-access@example.com',
            teacher_img='teachers/selected-sms-access.png',
        )
        unselected_user = get_user_model().objects.create_user(
            username='unselected-sms-access',
            password='test-password',
        )
        Teacher.objects.create(
            user=unselected_user,
            teacher_id='T-UNSELECTED-SMS-ACCESS',
            teacher_name='Unselected SMS teacher',
            designation='Assistant Teacher',
            mobile='01800000011',
            email='unselected-sms-access@example.com',
            teacher_img='teachers/unselected-sms-access.png',
        )
        superuser = get_user_model().objects.create_superuser(
            username='sms-setting-admin',
            email='sms-setting-admin@example.com',
            password='test-password',
        )
        self.client.force_login(superuser)

        change_url = reverse(
            'admin:sms_management_smsaccesssettings_change',
            args=(1,),
        )
        settings_response = self.client.get(change_url)
        self.assertEqual(settings_response.status_code, 200)
        self.assertContains(settings_response, 'SMS Management ব্যবহারের অনুমতিপ্রাপ্ত শিক্ষক')
        self.assertContains(settings_response, selected_teacher.teacher_name)

        saved = self.client.post(
            change_url,
            {
                'authorized_teachers': [str(selected_teacher.pk)],
                '_save': 'Save',
            },
        )
        self.assertTrue(
            SMSAccessSettings.objects.get(pk=1).authorized_teachers.filter(
                pk=selected_teacher.pk,
            ).exists()
        )
        self.assertEqual(saved.status_code, 302)

        self.client.force_login(selected_user)
        self.assertEqual(
            self.client.get(reverse('sms_management:dashboard')).status_code,
            200,
        )
        self.assertContains(
            self.client.get(reverse('sms_management:dashboard')),
            reverse('myteacher:dashboard'),
        )
        self.assertContains(
            self.client.get(reverse('myteacher:dashboard')),
            reverse('sms_management:dashboard'),
        )

        self.client.force_login(unselected_user)
        self.assertEqual(
            self.client.get(reverse('sms_management:dashboard')).status_code,
            403,
        )
        self.assertNotContains(
            self.client.get(reverse('myteacher:dashboard')),
            reverse('sms_management:dashboard'),
        )

    def test_sms_access_setting_is_visible_only_to_superusers_in_admin(self):
        superuser = get_user_model().objects.create_superuser(
            username='sms-setting-view-admin',
            email='sms-setting-view-admin@example.com',
            password='test-password',
        )
        self.client.force_login(superuser)
        response = self.client.get(
            reverse('admin:sms_management_smsaccesssettings_changelist')
        )
        self.assertEqual(response.status_code, 200)

        self.client.force_login(self.user)
        response = self.client.get(
            reverse('admin:sms_management_smsaccesssettings_changelist')
        )
        self.assertEqual(response.status_code, 403)

    def test_draft_campaign_can_be_reopened_to_review_only_unsent_pending_recipients(self):
        campaign = SMSCampaign.objects.create(
            created_by=self.user,
            audience='all_guardians',
            title='Pending notice',
            content='আগামীকাল ছুটি।',
            recipient_count=1,
        )
        recipient = SMSRecipient.objects.create(
            campaign=campaign,
            recipient_type='guardian',
            recipient_name='Guardian',
            phone_number='+8801700000011',
            message='Guardian notice',
        )
        self.client.force_login(self.user)

        with patch('sms_management.provider.requests.post') as post:
            response = self.client.get(
                reverse('sms_management:review_pending_campaign', args=(campaign.pk,))
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Pending SMS পুনরায় যাচাই করুন')
        self.assertContains(response, recipient.message)
        post.assert_not_called()

    def test_pending_review_excludes_any_recipient_with_a_provider_identifier(self):
        campaign = SMSCampaign.objects.create(
            created_by=self.user,
            audience='all_guardians',
            title='Uncertain notice',
            content='Notice',
            recipient_count=1,
        )
        SMSRecipient.objects.create(
            campaign=campaign,
            recipient_type='guardian',
            recipient_name='Guardian',
            phone_number='+8801700000012',
            message='Notice',
            api_request_id='provider-request-123',
        )
        self.client.force_login(self.user)

        response = self.client.get(
            reverse('sms_management:review_pending_campaign', args=(campaign.pk,))
        )

        self.assertEqual(response.status_code, 302)

    def test_sms_history_recipient_can_be_deleted_with_post_and_campaign_count_is_updated(self):
        campaign = SMSCampaign.objects.create(
            created_by=self.user,
            audience='all_guardians',
            title='Sent notice',
            content='Notice',
            status='sent',
            recipient_count=1,
        )
        recipient = SMSRecipient.objects.create(
            campaign=campaign,
            recipient_type='guardian',
            recipient_name='Guardian',
            phone_number='+8801700000013',
            message='Notice',
            status='sent',
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                'sms_management:delete_sent_recipient',
                args=(campaign.pk, recipient.pk),
            ),
            {'recipient_type': 'guardian'},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, f"{reverse('sms_management:dashboard')}?recipient_type=guardian")
        self.assertFalse(SMSRecipient.objects.filter(pk=recipient.pk).exists())
        campaign.refresh_from_db()
        self.assertEqual(campaign.recipient_count, 0)

    def test_authorized_sms_admin_can_delete_history_created_by_another_user(self):
        campaign_owner = get_user_model().objects.create_user(
            username='sms-campaign-owner',
            password='test-password',
        )
        campaign = SMSCampaign.objects.create(
            created_by=campaign_owner,
            audience='all_guardians',
            title='Other admin sent notice',
            content='Notice',
            recipient_count=1,
        )
        recipient = SMSRecipient.objects.create(
            campaign=campaign,
            recipient_type='guardian',
            recipient_name='Guardian',
            phone_number='+8801700000017',
            message='Notice',
            status='delivered',
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                'sms_management:delete_sent_recipient',
                args=(campaign.pk, recipient.pk),
            ),
        )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(SMSRecipient.objects.filter(pk=recipient.pk).exists())

    def test_submitted_sms_history_can_be_deleted_without_a_resend_action(self):
        campaign = SMSCampaign.objects.create(
            created_by=self.user,
            audience='all_guardians',
            title='Submitted notice',
            content='Notice',
            recipient_count=1,
        )
        recipient = SMSRecipient.objects.create(
            campaign=campaign,
            recipient_type='guardian',
            recipient_name='Guardian',
            phone_number='+8801700000014',
            message='Notice',
            status='submitted',
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse(
                'sms_management:delete_sent_recipient',
                args=(campaign.pk, recipient.pk),
            ),
        )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(SMSRecipient.objects.filter(pk=recipient.pk).exists())

    def test_history_category_navigation_filters_recipient_rows(self):
        guardian_campaign = SMSCampaign.objects.create(
            created_by=self.user,
            audience='all_guardians',
            title='Guardian history',
            content='Guardian content',
        )
        SMSRecipient.objects.create(
            campaign=guardian_campaign,
            recipient_type='guardian',
            recipient_name='Guardian visible',
            phone_number='+8801700000015',
            message='Guardian message',
        )
        teacher_campaign = SMSCampaign.objects.create(
            created_by=self.user,
            audience='all_teachers',
            title='Teacher history',
            content='Teacher content',
        )
        SMSRecipient.objects.create(
            campaign=teacher_campaign,
            recipient_type='teacher',
            recipient_name='Teacher hidden',
            phone_number='+8801700000016',
            message='Teacher message',
        )
        self.client.force_login(self.user)

        response = self.client.get(
            reverse('sms_management:dashboard'),
            {'recipient_type': 'guardian'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Guardian visible')
        self.assertNotContains(response, 'Teacher hidden')

    def test_test_sms_form_shows_personalized_confirmation_preview(self):
        self.client.force_login(self.user)

        response = self.client.post(
            reverse('sms_management:dashboard'),
            {
                'gateway': 'bulksmsbd',
                'audience': 'test',
                'title': 'Test SMS',
                'message': 'Hello {name}',
                'test_number': '01800000000',
                'test_name': 'করিম',
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'শ্রদ্ধেয় করিম, Hello করিম')
        self.assertContains(response, '+8801800000000')

    def test_test_sms_requires_a_separate_name(self):
        self.client.force_login(self.user)

        response = self.client.post(
            reverse('sms_management:dashboard'),
            {
                'gateway': 'bulksmsbd',
                'audience': 'test',
                'title': 'Test SMS',
                'message': 'আগামীকাল সভা।',
                'test_number': '01800000000',
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'পরীক্ষামূলক SMS-এর নাম লিখুন।')
        self.assertFalse(SMSCampaign.objects.filter(title='Test SMS').exists())

    def test_headmaster_can_open_sms_dashboard_from_their_dashboard(self):
        headmaster_user = get_user_model().objects.create_user(
            username='headmaster',
            password='test-password',
        )
        Teacher.objects.create(
            user=headmaster_user,
            teacher_id='HM-TEST',
            teacher_name='Test Headmaster',
            designation='Headmaster',
            mobile='01800000000',
            email='headmaster-test@example.com',
            teacher_img='teachers/test-headmaster.png',
            assigned_class='6',
        )
        self.client.force_login(headmaster_user)

        dashboard_response = self.client.get(reverse('myteacher:dashboard'))
        sms_response = self.client.get(reverse('sms_management:dashboard'))

        self.assertEqual(dashboard_response.status_code, 200)
        self.assertContains(dashboard_response, reverse('sms_management:dashboard'))
        self.assertEqual(sms_response.status_code, 200)
        self.assertContains(sms_response, 'MyTeacher Portal')
        self.assertContains(sms_response, 'Administrator Contact')
        self.assertContains(sms_response, 'নিজের Teacher Dashboard-এ ফিরুন')
        self.assertContains(sms_response, 'teacher-back-link')
        self.assertContains(
            sms_response,
            f'href="{reverse("myteacher:dashboard")}"',
        )

    def test_non_staff_user_cannot_access_dashboard_even_with_permission(self):
        non_staff = get_user_model().objects.create_user(
            username='non-staff',
            password='test-password',
        )
        permission = Permission.objects.get(codename='access_sms_dashboard')
        non_staff.user_permissions.add(permission)
        self.client.force_login(non_staff)
        self.assertEqual(self.client.get(reverse('sms_management:dashboard')).status_code, 403)

    @override_settings(HTTPSMS_API_KEY='test-key', HTTPSMS_FROM_NUMBER='+8801700000000')
    @patch('sms_management.services.requests.post')
    def test_http_sms_request_uses_documented_endpoint_and_payload(self, post):
        campaign = SMSCampaign.objects.create(
            created_by=self.user,
            audience='test',
            content='Hello {name}',
        )
        recipient = SMSRecipient.objects.create(
            campaign=campaign,
            recipient_type='test',
            recipient_name='Test recipient',
            phone_number='+8801700000009',
            message='Hello Test recipient',
        )
        response = Mock()
        response.ok = True
        response.status_code = 200
        response.json.return_value = {
            'status': 'success',
            'data': {'id': 'provider-id'},
        }
        post.return_value = response

        send_sms(recipient)

        args, kwargs = post.call_args
        self.assertEqual(args[0], HTTPSMS_SEND_URL)
        self.assertEqual(kwargs['headers']['x-api-key'], 'test-key')
        self.assertEqual(kwargs['json']['from'], '+8801700000000')
        self.assertEqual(kwargs['json']['to'], '+8801700000009')
        self.assertEqual(kwargs['json']['content'], 'Hello Test recipient')
        self.assertEqual(recipient.status, 'accepted')
        self.assertEqual(recipient.provider_message_id, 'provider-id')

    def test_webhook_delivery_updates_recipient_status(self):
        campaign = SMSCampaign.objects.create(
            created_by=self.user,
            audience='test',
            content='Test',
            status='accepted',
        )
        recipient = SMSRecipient.objects.create(
            campaign=campaign,
            recipient_type='test',
            recipient_name='Test recipient',
            phone_number='+8801700000009',
            message='Test',
            request_id='10ad7c22-242f-4fa2-b244-1cd6b60d0ad3',
            provider_message_id='provider-id',
            status='accepted',
        )

        self.assertTrue(process_webhook_event({
            'id': 'event-delivery-1',
            'type': 'message.phone.delivered',
            'data': {
                'id': 'provider-id',
                'contact': '+8801700000009',
                'owner': '+8801700000000',
                'content': 'Test',
            },
        }))
        recipient.refresh_from_db()
        campaign.refresh_from_db()
        self.assertEqual(recipient.status, 'delivered')
        self.assertEqual(campaign.status, 'delivered')

    def _create_webhook_recipient(self, provider_message_id='provider-webhook-id'):
        campaign = SMSCampaign.objects.create(
            created_by=self.user,
            audience='test',
            content='Test',
            status='accepted',
        )
        recipient = SMSRecipient.objects.create(
            campaign=campaign,
            recipient_type='test',
            recipient_name='Test recipient',
            phone_number='+8801700000009',
            message='Test',
            provider_message_id=provider_message_id,
            status='accepted',
        )
        return campaign, recipient

    def _signed_webhook_post(self, payload, event_type=None, signing_key='webhook-test-key'):
        token = _make_jwt(signing_key)
        return self.client.post(
            reverse('httpsms_webhook'),
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {token}',
            HTTP_X_EVENT_TYPE=event_type or payload.get('type', ''),
        )

    @override_settings(HTTPSMS_WEBHOOK_SIGNING_KEY='webhook-test-key')
    def test_root_webhook_url_updates_all_supported_event_statuses(self):
        cases = (
            ('message.phone.sent', 'sent', {'id': 'provider-sent-id'}),
            ('message.phone.delivered', 'delivered', {'id': 'provider-delivered-id'}),
            ('message.send.failed', 'failed', {'id': 'provider-failed-id'}),
            ('message.send.expired', 'expired', {'message_id': 'provider-expired-id'}),
        )
        for index, (event_type, expected_status, message_id_field) in enumerate(cases):
            with self.subTest(event_type=event_type):
                provider_message_id = next(iter(message_id_field.values()))
                _, recipient = self._create_webhook_recipient(provider_message_id)
                payload = {
                    'id': f'cloud-event-{index}',
                    'type': event_type,
                    'data': {
                        **message_id_field,
                        'contact': '+8801700000009',
                        'owner': '+8801700000000',
                        'content': 'Test SMS',
                    },
                }

                response = self._signed_webhook_post(payload)

                self.assertEqual(response.status_code, 200)
                recipient.refresh_from_db()
                self.assertEqual(recipient.status, expected_status)

        self.assertEqual(SMSWebhookEvent.objects.count(), 4)

    @override_settings(HTTPSMS_WEBHOOK_SIGNING_KEY='webhook-test-key')
    def test_duplicate_webhook_event_is_not_processed_twice(self):
        _, recipient = self._create_webhook_recipient()
        payload = {
            'id': 'duplicate-event-id',
            'type': 'message.phone.delivered',
            'data': {
                'id': 'provider-webhook-id',
                'contact': '+8801700000009',
                'owner': '+8801700000000',
                'content': 'Test SMS',
            },
        }

        first = self._signed_webhook_post(payload)
        second = self._signed_webhook_post(payload)

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()['result'], 'duplicate')
        self.assertEqual(SMSWebhookEvent.objects.filter(event_id='duplicate-event-id').count(), 1)
        recipient.refresh_from_db()
        self.assertEqual(recipient.status, 'delivered')

    def test_request_id_can_correlate_event_before_api_response_saves_message_id(self):
        campaign = SMSCampaign.objects.create(
            created_by=self.user,
            audience='test',
            content='Test',
            status='sending',
        )
        recipient = SMSRecipient.objects.create(
            campaign=campaign,
            recipient_type='test',
            recipient_name='Test recipient',
            phone_number='+8801700000009',
            message='Test',
            request_id='10ad7c22-242f-4fa2-b244-1cd6b60d0ad3',
            status='pending',
        )
        event = {
            'id': 'early-webhook-event',
            'type': 'message.phone.delivered',
            'data': {
                'id': 'provider-id-from-webhook',
                'request_id': '10ad7c22-242f-4fa2-b244-1cd6b60d0ad3',
                'contact': '+8801700000009',
                'owner': '+8801700000000',
                'content': 'Test SMS',
            },
        }

        self.assertEqual(process_webhook_event(event), 'processed')
        recipient.refresh_from_db()
        self.assertEqual(recipient.provider_message_id, 'provider-id-from-webhook')
        self.assertEqual(recipient.status, 'delivered')

    @override_settings(HTTPSMS_WEBHOOK_SIGNING_KEY='webhook-test-key')
    def test_invalid_signature_is_rejected(self):
        payload = {
            'id': 'invalid-signature-event',
            'type': 'message.phone.sent',
            'data': {
                'id': 'provider-id',
                'contact': '+8801700000009',
                'owner': '+8801700000000',
            },
        }
        response = self._signed_webhook_post(payload, signing_key='wrong-signing-key')

        self.assertEqual(response.status_code, 403)
        self.assertEqual(SMSWebhookEvent.objects.count(), 0)

    @override_settings(HTTPSMS_WEBHOOK_SIGNING_KEY='webhook-test-key')
    def test_invalid_json_is_rejected(self):
        response = self.client.post(
            reverse('httpsms_webhook'),
            data='{not-json',
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {_make_jwt("webhook-test-key")}',
            HTTP_X_EVENT_TYPE='message.phone.sent',
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(SMSWebhookEvent.objects.count(), 0)

    @override_settings(HTTPSMS_WEBHOOK_SIGNING_KEY='webhook-test-key')
    def test_missing_required_fields_are_rejected(self):
        payload = {
            'id': 'missing-fields-event',
            'type': 'message.phone.sent',
            'data': {'contact': '+8801700000009', 'owner': '+8801700000000'},
        }
        response = self._signed_webhook_post(payload)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(SMSWebhookEvent.objects.count(), 0)

    @override_settings(HTTPSMS_WEBHOOK_SIGNING_KEY='webhook-test-key')
    def test_unknown_message_id_is_recorded_without_updating_another_recipient(self):
        _, recipient = self._create_webhook_recipient()
        payload = {
            'id': 'unknown-message-event',
            'type': 'message.phone.delivered',
            'data': {
                'id': 'not-a-known-provider-id',
                'contact': '+8801700000009',
                'owner': '+8801700000000',
                'content': 'Test SMS',
            },
        }

        response = self._signed_webhook_post(payload)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['result'], 'unmatched')
        self.assertEqual(
            SMSWebhookEvent.objects.get(event_id='unknown-message-event').processing_status,
            'unmatched',
        )
        recipient.refresh_from_db()
        self.assertEqual(recipient.status, 'accepted')

    @override_settings(HTTPSMS_WEBHOOK_SIGNING_KEY='webhook-test-key')
    def test_message_id_with_wrong_recipient_number_does_not_update_recipient(self):
        _, recipient = self._create_webhook_recipient()
        payload = {
            'id': 'wrong-recipient-event',
            'type': 'message.phone.delivered',
            'data': {
                'id': 'provider-webhook-id',
                'contact': '+8801700000010',
                'owner': '+8801700000000',
                'content': 'Test SMS',
            },
        }

        response = self._signed_webhook_post(payload)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['result'], 'unmatched')
        recipient.refresh_from_db()
        self.assertEqual(recipient.status, 'accepted')

    @override_settings(HTTPSMS_WEBHOOK_SIGNING_KEY='webhook-test-key')
    @patch('sms_management.services.SMSWebhookEvent.objects.get_or_create')
    def test_database_error_returns_retryable_server_response(self, get_or_create):
        get_or_create.side_effect = DatabaseError('database unavailable')
        payload = {
            'id': 'database-error-event',
            'type': 'message.phone.delivered',
            'data': {
                'id': 'provider-id',
                'contact': '+8801700000009',
                'owner': '+8801700000000',
                'content': 'Test SMS',
            },
        }

        response = self._signed_webhook_post(payload)

        self.assertEqual(response.status_code, 503)

    @override_settings(HTTPSMS_WEBHOOK_SIGNING_KEY='webhook-test-key')
    def test_webhook_rejects_mismatched_event_type_header(self):
        payload = {
            'id': 'mismatched-event',
            'type': 'message.phone.sent',
            'data': {
                'id': 'provider-id',
                'contact': '+8801700000009',
                'owner': '+8801700000000',
            },
        }
        response = self._signed_webhook_post(payload, event_type='message.phone.failed')

        self.assertEqual(response.status_code, 400)

    def test_webhook_accepts_only_post_requests(self):
        self.assertEqual(self.client.get(reverse('httpsms_webhook')).status_code, 405)

    @override_settings(HTTPSMS_API_KEY='test-key', HTTPSMS_FROM_NUMBER='+8801700000000')
    @patch('sms_management.services.requests.post', side_effect=Timeout)
    def test_api_timeout_is_unknown_and_is_not_reported_as_delivered(self, post):
        campaign = SMSCampaign.objects.create(
            created_by=self.user,
            audience='test',
            content='Test',
        )
        recipient = SMSRecipient.objects.create(
            campaign=campaign,
            recipient_type='test',
            recipient_name='Test recipient',
            phone_number='+8801700000009',
            message='Test',
        )

        send_sms(recipient)

        recipient.refresh_from_db()
        self.assertEqual(recipient.status, 'unknown')
        self.assertIn('Do not retry automatically', recipient.error_message)
        post.assert_called_once()

    @override_settings(HTTPSMS_API_KEY='test-key', HTTPSMS_FROM_NUMBER='+8801700000000')
    def test_bulk_campaign_cannot_send_before_delivered_test(self):
        campaign = SMSCampaign.objects.create(
            created_by=self.user,
            audience='all_guardians',
            content='School notice',
            status='draft',
        )
        SMSRecipient.objects.create(
            campaign=campaign,
            recipient_type='guardian',
            recipient_name='Kamal Ahmed',
            phone_number='+8801700000001',
            message='School notice',
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse('sms_management:confirm_send', args=(campaign.pk,)),
            {'confirmation_token': str(campaign.confirmation_token)},
        )

        campaign.refresh_from_db()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(campaign.status, 'draft')

    def test_confirm_rejects_malformed_confirmation_token(self):
        campaign = SMSCampaign.objects.create(
            created_by=self.user,
            audience='test',
            content='Test',
        )
        self.client.force_login(self.user)

        response = self.client.post(
            reverse('sms_management:confirm_send', args=(campaign.pk,)),
            {'confirmation_token': 'not-a-uuid'},
        )

        self.assertEqual(response.status_code, 302)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, 'draft')

    @override_settings(HTTPSMS_WEBHOOK_SIGNING_KEY='test-signing-key')
    def test_webhook_rejects_missing_signature(self):
        response = self.client.post(
            reverse('sms_management:webhook'),
            data=json.dumps({'type': 'message.phone.delivered', 'data': {}}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 403)

    def test_webhook_token_verifies_hs256_signature(self):
        signing_key = 'test-signing-key'
        header = _encode_json({'alg': 'HS256', 'typ': 'JWT'})
        payload = _encode_json({'exp': int(time.time()) + 60})
        signing_input = f'{header}.{payload}'
        signature = hmac.new(
            signing_key.encode(),
            signing_input.encode(),
            hashlib.sha256,
        ).digest()
        token = f'{signing_input}.{_encode_bytes(signature)}'

        self.assertTrue(verify_webhook_token(f'Bearer {token}', signing_key))
        self.assertFalse(verify_webhook_token(f'Bearer {token}', 'wrong-key'))


def _encode_bytes(value):
    return base64.urlsafe_b64encode(value).decode().rstrip('=')


def _encode_json(value):
    return _encode_bytes(json.dumps(value, separators=(',', ':')).encode())


def _make_jwt(signing_key):
    header = _encode_json({'alg': 'HS256', 'typ': 'JWT'})
    payload = _encode_json({'exp': int(time.time()) + 60})
    signing_input = f'{header}.{payload}'
    signature = hmac.new(
        signing_key.encode(),
        signing_input.encode(),
        hashlib.sha256,
    ).digest()
    return f'{signing_input}.{_encode_bytes(signature)}'


@override_settings(
    SMS_GATEWAY_API_KEY='sms-gateway-test-key',
    SMS_GATEWAY_SENDER_ID='',
    SMS_GATEWAY_CONTENT_ID='approved-content-id',
)
class SMSNetProviderTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='sms-net-admin',
            password='test-password',
            is_staff=True,
        )
        self.user.user_permissions.add(
            Permission.objects.get(codename='access_sms_dashboard')
        )
        self.campaign = SMSCampaign.objects.create(
            created_by=self.user,
            gateway='sms_net_bd',
            audience='test',
            title='Administrator test',
            content='Test message',
            recipient_count=1,
        )
        self.recipient = SMSRecipient.objects.create(
            campaign=self.campaign,
            recipient_type='test',
            recipient_name='Test recipient',
            phone_number='+8801700000009',
            message='Test message',
        )

    @patch('sms_management.provider.requests.post')
    def test_submit_uses_form_data_and_records_provider_request_id(self, post):
        response = Mock(status_code=200, ok=True)
        response.json.return_value = {
            'error': 0,
            'msg': 'Request successfully submitted.',
            'data': {'request_id': 'request-123'},
        }
        post.return_value = response

        submit_recipient(self.recipient, self.campaign)

        args, kwargs = post.call_args
        self.assertEqual(args[0], SEND_URL)
        self.assertNotIn('sms-gateway-test-key', args[0])
        self.assertEqual(kwargs['data']['api_key'], 'sms-gateway-test-key')
        self.assertEqual(kwargs['data']['msg'], 'Test message')
        self.assertEqual(kwargs['data']['to'], '8801700000009')
        self.assertEqual(self.recipient.__class__.objects.get(pk=self.recipient.pk).status, 'submitted')
        self.recipient.refresh_from_db()
        self.assertEqual(self.recipient.api_request_id, 'request-123')
        self.assertEqual(self.recipient.api_error_code, 0)
        self.assertIsNotNone(self.recipient.submitted_at)

    @patch('sms_management.provider.requests.post')
    def test_scheduled_submission_uses_provider_schedule_and_content_id(self, post):
        self.campaign.scheduled_at = timezone.now() + timedelta(days=1)
        self.campaign.save(update_fields=('scheduled_at',))
        response = Mock(status_code=200, ok=True)
        response.json.return_value = {'error': 0, 'data': {'request_id': 'scheduled-123'}}
        post.return_value = response

        submit_recipient(self.recipient, self.campaign)

        sent_data = post.call_args.kwargs['data']
        self.assertEqual(
            sent_data['schedule'],
            timezone.localtime(self.campaign.scheduled_at).strftime('%Y-%m-%d %H:%M:%S'),
        )
        self.assertEqual(sent_data['content_id'], 'approved-content-id')

    def _set_recent_balance(self):
        session = self.client.session
        session['sms_gateway_balance'] = {
            'amount': '25.50',
            'checked_at': timezone.localtime().isoformat(timespec='minutes'),
        }
        session.save()

    @patch('sms_management.provider.requests.post')
    def test_legacy_paid_campaigns_are_no_longer_submitted(self, post):
        self.client.force_login(self.user)

        result = self.client.post(
            reverse('sms_management:confirm_send', args=(self.campaign.pk,)),
            {
                'confirmation_token': str(self.campaign.confirmation_token),
                'confirm_send': 'yes',
            },
        )

        self.assertEqual(result.status_code, 302)
        self.recipient.refresh_from_db()
        self.campaign.refresh_from_db()
        self.assertEqual(self.recipient.status, 'pending')
        self.assertEqual(self.campaign.status, 'draft')
        post.assert_not_called()

    @patch('sms_management.provider.requests.post')
    def test_confirmation_without_explicit_checkbox_never_calls_provider(self, post):
        self.client.force_login(self.user)
        self._set_recent_balance()

        self.client.post(
            reverse('sms_management:confirm_send', args=(self.campaign.pk,)),
            {'confirmation_token': str(self.campaign.confirmation_token)},
        )

        self.campaign.refresh_from_db()
        self.assertEqual(self.campaign.status, 'draft')
        post.assert_not_called()

    @patch('sms_management.provider.requests.post')
    def test_legacy_bulk_campaign_is_blocked(self, post):
        test_campaign = SMSCampaign.objects.create(
            created_by=self.user,
            gateway='sms_net_bd',
            audience='test',
            title='Prior test',
            content='Test',
            status='sent',
        )
        SMSRecipient.objects.create(
            campaign=test_campaign,
            recipient_type='test',
            recipient_name='Test recipient',
            phone_number='+8801700000010',
            message='Test',
            status='sent',
        )
        campaign = SMSCampaign.objects.create(
            created_by=self.user,
            gateway='sms_net_bd',
            audience='all_guardians',
            title='Bulk campaign',
            content='Notice',
            recipient_count=2,
        )
        for last_digit in ('1', '2'):
            SMSRecipient.objects.create(
                campaign=campaign,
                recipient_type='guardian',
                recipient_name='Guardian',
                phone_number=f'+880170000000{last_digit}',
                message='Notice',
            )
        self.client.force_login(self.user)
        self._set_recent_balance()

        self.client.post(
            reverse('sms_management:confirm_send', args=(campaign.pk,)),
            {
                'confirmation_token': str(campaign.confirmation_token),
                'confirm_send': 'yes',
            },
        )

        campaign.refresh_from_db()
        self.assertEqual(campaign.status, 'draft')
        post.assert_not_called()

    @patch('sms_management.provider.requests.post')
    def test_provider_error_421_explains_registered_number_restriction(self, post):
        response = Mock(status_code=200, ok=True)
        response.json.return_value = {'error': 421, 'msg': 'Recharge required.'}
        post.return_value = response

        submit_recipient(self.recipient, self.campaign)

        self.recipient.refresh_from_db()
        self.assertEqual(self.recipient.status, 'failed')
        self.assertEqual(self.recipient.api_error_code, 421)
        self.assertIn('registered with SMS.NET.BD', self.recipient.error_message)

    @patch('sms_management.provider.requests.post')
    def test_uncertain_submission_is_not_retried(self, post):
        post.side_effect = Timeout

        submit_recipient(self.recipient, self.campaign)
        submit_recipient(self.recipient, self.campaign)

        self.recipient.refresh_from_db()
        self.assertEqual(self.recipient.status, 'unknown')
        self.assertIn('do not retry automatically', self.recipient.error_message)
        post.assert_called_once()

    @patch('sms_management.provider.requests.post')
    def test_balance_posts_api_key_as_form_data_not_in_url(self, get):
        response = Mock(status_code=200, ok=True)
        response.json.return_value = {'error': 0, 'data': {'balance': '25.50'}}
        get.return_value = response

        balance = check_balance()

        args, kwargs = get.call_args
        self.assertEqual(args[0], BALANCE_URL)
        self.assertNotIn('sms-gateway-test-key', args[0])
        self.assertEqual(kwargs['data'], {'api_key': 'sms-gateway-test-key'})
        self.assertEqual(balance['amount'], '25.50')

    @patch('sms_management.provider.requests.post')
    def test_report_posts_api_key_as_form_data_not_in_url(self, get):
        self.recipient.api_request_id = 'request-123'
        self.recipient.status = 'submitted'
        self.recipient.save()
        response = Mock(status_code=200, ok=True)
        response.json.return_value = {
            'error': 0,
            'data': {'status': 'sent', 'charge': '2.50'},
        }
        get.return_value = response

        result = refresh_recipient_report(self.recipient)

        self.recipient.refresh_from_db()
        self.assertEqual(result, 'Provider report status: sent.')
        self.assertEqual(self.recipient.status, 'sent')
        self.assertEqual(str(self.recipient.sms_charge), '2.5000')
        self.assertEqual(get.call_args.args[0], f'{REPORT_URL}request-123/')
        self.assertEqual(get.call_args.kwargs['data'], {'api_key': 'sms-gateway-test-key'})

    @patch('sms_management.provider.requests.post')
    def test_successful_report_without_delivery_status_does_not_claim_sent(self, get):
        self.recipient.api_request_id = 'request-123'
        self.recipient.status = 'submitted'
        self.recipient.save()
        response = Mock(status_code=200, ok=True)
        response.json.return_value = {'error': 0, 'msg': 'Request found.'}
        get.return_value = response

        refresh_recipient_report(self.recipient)

        self.recipient.refresh_from_db()
        self.assertEqual(self.recipient.status, 'submitted')

    def test_provider_error_message_covers_documented_codes(self):
        self.assertEqual(set(API_ERROR_MESSAGES), {
            0, 400, 403, 404, 405, 409, 410, 411, 412, 413, 414, 415, 416, 417, 420, 421,
        })
        self.assertIn('first balance recharge', error_message(421))

    @override_settings(
        HTTPSMS_API_KEY='httpsms-test-key',
        HTTPSMS_PHONE_NUMBER='+8801700000000',
    )
    @patch('sms_management.provider.requests.post')
    def test_httpsms_send_uses_android_phone_and_api_key_header(self, post):
        response = Mock(status_code=200, ok=True)
        post.return_value = response

        result = send_sms_via_httpsms(
            '+8801700000009',
            'Test from phone SIM',
            request_id='request-httpsms-1',
        )

        self.assertIs(result, response)
        args, kwargs = post.call_args
        self.assertEqual(args[0], 'https://api.httpsms.com/v1/messages/send')
        self.assertEqual(kwargs['headers']['x-api-key'], 'httpsms-test-key')
        self.assertEqual(kwargs['json'], {
            'from': '+8801700000000',
            'to': '+8801700000009',
            'content': 'Test from phone SIM',
            'request_id': 'request-httpsms-1',
        })

    @override_settings(
        HTTPSMS_API_KEY='httpsms-test-key',
        HTTPSMS_PHONE_NUMBER='+8801700000000',
    )
    @patch('sms_management.provider.requests.post')
    def test_httpsms_campaign_marks_provider_acceptance_without_claiming_delivery(self, post):
        self.campaign.gateway = 'httpsms'
        self.campaign.save(update_fields=('gateway',))
        response = Mock(status_code=200, ok=True)
        response.json.return_value = {
            'status': 'success',
            'data': {'id': 'httpsms-message-1'},
        }
        post.return_value = response

        submit_httpsms_recipient(self.recipient)

        self.recipient.refresh_from_db()
        self.assertEqual(self.recipient.status, 'accepted')
        self.assertEqual(self.recipient.provider_message_id, 'httpsms-message-1')
        self.assertNotEqual(self.recipient.status, 'delivered')

    @override_settings(
        HTTPSMS_API_KEY='httpsms-test-key',
        HTTPSMS_PHONE_NUMBER='+8801700000000',
    )
    @patch('sms_management.provider.requests.post')
    def test_httpsms_timeout_is_unknown_and_will_not_be_retried(self, post):
        post.side_effect = Timeout

        submit_httpsms_recipient(self.recipient)
        submit_httpsms_recipient(self.recipient)

        self.recipient.refresh_from_db()
        self.assertEqual(self.recipient.status, 'unknown')
        self.assertIn('do not retry automatically', self.recipient.error_message)
        post.assert_called_once()

    @override_settings(
        HTTPSMS_API_KEY='httpsms-test-key',
        HTTPSMS_PHONE_NUMBER='+8801700000000',
    )
    def test_httpsms_gateway_campaign_confirm_sends_without_smsnet_balance_or_content_id(self):
        self.campaign.gateway = 'httpsms'
        self.campaign.save(update_fields=('gateway',))
        self.client.force_login(self.user)
        response = Mock(status_code=200, ok=True)
        response.json.return_value = {
            'status': 'success',
            'data': {'id': 'httpsms-confirmed-message'},
        }
        with patch('sms_management.provider.requests.post', return_value=response) as post:
            result = self.client.post(
                reverse('sms_management:confirm_send', args=(self.campaign.pk,)),
                {
                    'confirmation_token': str(self.campaign.confirmation_token),
                    'confirm_send': 'yes',
                },
            )

        self.assertEqual(result.status_code, 302)
        self.recipient.refresh_from_db()
        self.campaign.refresh_from_db()
        self.assertEqual(self.recipient.status, 'accepted')
        self.assertEqual(self.campaign.status, 'accepted')
        post.assert_called_once()

    @patch('sms_management.provider.requests.post')
    def test_balance_error_is_reported(self, get):
        response = Mock(status_code=200, ok=True)
        response.json.return_value = {'error': 417, 'msg': 'Low balance.'}
        get.return_value = response

        with self.assertRaises(SMSGatewayError) as error:
            check_balance()

        self.assertEqual(error.exception.error_code, 417)
        self.assertIn('insufficient balance', str(error.exception))

    @patch('sms_management.provider.requests.post')
    def test_provider_report_recipient_array_updates_matching_number(self, post):
        self.recipient.api_request_id = 'request-123'
        self.recipient.status = 'submitted'
        self.recipient.save()
        response = Mock(status_code=200, ok=True)
        response.json.return_value = {
            'error': 0,
            'msg': 'Success',
            'data': {
                'request_id': 123,
                'request_status': 'Complete',
                'request_charge': '0.0000',
                'recipients': [
                    {'number': '8801700000009', 'charge': '0.0000', 'status': 'Sent'},
                ],
            },
        }
        post.return_value = response

        result = refresh_recipient_report(self.recipient)

        self.recipient.refresh_from_db()
        self.assertEqual(result, 'Provider report status: sent.')
        self.assertEqual(self.recipient.status, 'sent')
        self.assertEqual(str(self.recipient.sms_charge), '0.0000')


@override_settings(
    BULKSMSBD_API_KEY='bulksmsbd-test-key',
    BULKSMSBD_SENDER_ID='KNUHS',
)
class BulkSMSBDProviderTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='bulksmsbd-admin',
            password='test-password',
            is_staff=True,
        )
        self.user.user_permissions.add(
            Permission.objects.get(codename='access_sms_dashboard')
        )
        self.campaign = SMSCampaign.objects.create(
            created_by=self.user,
            gateway='bulksmsbd',
            audience='test',
            title='Administrator test',
            content='বিদ্যালয় বন্ধ থাকবে।',
            recipient_count=1,
        )
        self.recipient = SMSRecipient.objects.create(
            campaign=self.campaign,
            recipient_type='test',
            recipient_name='Test recipient',
            phone_number='+8801700000009',
            message='বিদ্যালয় বন্ধ থাকবে।',
        )

    def test_gateway_form_hides_legacy_paid_provider(self):
        choices = dict(SMSComposeForm().fields['gateway'].choices)

        self.assertIn('bulksmsbd', choices)
        self.assertNotIn('sms_net_bd', choices)

    def test_bulk_sms_form_rejects_scheduling_until_provider_scheduling_is_supported(self):
        scheduled_at = timezone.localtime(
            timezone.now() + timedelta(days=1)
        ).strftime('%Y-%m-%dT%H:%M')
        form = SMSComposeForm(data={
            'gateway': 'bulksmsbd',
            'audience': 'test',
            'title': 'Scheduled test',
            'message': 'Test message',
            'test_number': '01800000000',
            'test_name': 'Test recipient',
            'scheduled_at': scheduled_at,
        })

        self.assertFalse(form.is_valid())
        self.assertIn('scheduled_at', form.errors)

    @patch('sms_management.provider.requests.post')
    def test_submit_posts_unicode_message_and_marks_provider_submission(self, post):
        response = Mock(status_code=200, ok=True)
        response.json.return_value = {
            'response_code': 202,
            'success_message': 'SMS Submitted Successfully',
            'error_message': '',
        }
        post.return_value = response

        submit_recipient(self.recipient, self.campaign)

        args, kwargs = post.call_args
        self.assertEqual(args[0], BULKSMSBD_SEND_URL)
        self.assertNotIn('bulksmsbd-test-key', args[0])
        self.assertEqual(kwargs['data'], {
            'api_key': 'bulksmsbd-test-key',
            'type': 'unicode',
            'number': '8801700000009',
            'senderid': 'KNUHS',
            'message': 'বিদ্যালয় বন্ধ থাকবে।',
        })
        self.recipient.refresh_from_db()
        self.assertEqual(self.recipient.status, 'submitted')
        self.assertEqual(self.recipient.api_error_code, 0)
        self.assertIsNotNone(self.recipient.submitted_at)

    @patch('sms_management.provider.requests.post')
    def test_provider_rejection_is_recorded_as_failed(self, post):
        response = Mock(status_code=200, ok=True)
        response.json.return_value = {
            'response_code': 1004,
            'error_message': 'Invalid API key',
        }
        post.return_value = response

        submit_recipient(self.recipient, self.campaign)

        self.recipient.refresh_from_db()
        self.assertEqual(self.recipient.status, 'failed')
        self.assertEqual(self.recipient.api_error_code, 1004)
        self.assertEqual(self.recipient.error_message, 'Invalid API key')

    @patch('sms_management.provider.requests.post')
    def test_timeout_is_unknown_and_will_not_be_retried(self, post):
        post.side_effect = Timeout

        submit_recipient(self.recipient, self.campaign)
        submit_recipient(self.recipient, self.campaign)

        self.recipient.refresh_from_db()
        self.assertEqual(self.recipient.status, 'unknown')
        self.assertIn('do not retry automatically', self.recipient.error_message)
        post.assert_called_once()

    @patch('sms_management.provider.requests.post')
    def test_bulk_campaign_can_follow_successfully_submitted_test_sms(self, post):
        test_campaign = SMSCampaign.objects.create(
            created_by=self.user,
            gateway='bulksmsbd',
            audience='test',
            title='Prior test',
            content='Test',
            status='submitted',
        )
        SMSRecipient.objects.create(
            campaign=test_campaign,
            recipient_type='test',
            recipient_name='Test recipient',
            phone_number='+8801700000010',
            message='Test',
            status='submitted',
        )
        campaign = SMSCampaign.objects.create(
            created_by=self.user,
            gateway='bulksmsbd',
            audience='all_guardians',
            title='Bulk campaign',
            content='Notice',
            recipient_count=2,
        )
        for last_digit in ('1', '2'):
            SMSRecipient.objects.create(
                campaign=campaign,
                recipient_type='guardian',
                recipient_name='Guardian',
                phone_number=f'+880170000000{last_digit}',
                message='Notice',
            )
        self.client.force_login(self.user)
        response = Mock(status_code=200, ok=True)
        response.json.return_value = {'response_code': 202}
        post.return_value = response

        result = self.client.post(
            reverse('sms_management:confirm_send', args=(campaign.pk,)),
            {
                'confirmation_token': str(campaign.confirmation_token),
                'confirm_send': 'yes',
            },
        )

        self.assertEqual(result.status_code, 302)
        campaign.refresh_from_db()
        self.assertEqual(campaign.status, 'submitted')
        self.assertEqual(post.call_count, 2)
