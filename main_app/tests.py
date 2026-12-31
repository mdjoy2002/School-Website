import hashlib
import ipaddress
import os
import re
import tempfile
from datetime import timedelta
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.conf import settings
from django.core import signing
from django.core.cache import cache, caches
from django.core import mail
from django.db import connection
from django.core.files.uploadedfile import SimpleUploadedFile
from django.shortcuts import render
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from PIL import Image

from core.compression import compress_image_field
from main_app.admin import LeadershipProfileForm
from main_app.models import (
    AdmissionApplication,
    AdmissionApplySettings,
    AdmissionSequence,
    BlockedIP,
    ContactMessage,
    CommitteeMember,
    DailyVisitor,
    EntryPopupImage,
    ExamRoutine,
    GalleryCategory,
    GalleryImage,
    LeadershipProfile,
    Notice,
    AdmissionInfo,
    ResultData,
    StudentCornerData,
    VisitorProfile,
)
from main_app.security import get_client_ip
from main_app.templatetags.visitor_admin import visitor_admin_model_order
from main_app.visitor_info import get_ip_location, parse_user_agent
from myteacher.models import Teacher as PortalTeacher
from students.models import Student
from django.utils import timezone


def home(request):
    return render(request, 'index.html')


class VisitorTrackingTests(TestCase):
    def setUp(self):
        cache.clear()
        caches['visitor_location'].clear()

    def test_homepage_renders_slider_notice_and_leadership_in_order(self):
        response = self.client.get(reverse('home'))
        content = response.content.decode()

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'home-quick-tiles')
        self.assertLess(
            content.index('<div id="homepageSlider"'),
            content.index('id="notice-section"'),
        )
        self.assertLess(
            content.index('id="notice-section"'),
            content.index('বিদ্যালয় নেতৃত্ব'),
        )
        self.assertContains(response, 'home-slider-bar')
        self.assertContains(response, 'home-slider-arrow-prev')
        self.assertContains(response, 'home-slider-arrow-next')
        self.assertContains(response, 'homepageSliderCurrent')
        self.assertNotContains(response, 'home-slider-dashes')
        self.assertContains(response, 'about-slider-indicators')
        self.assertContains(response, 'aboutSliderTotal')
        self.assertContains(response, "aboutSlider.addEventListener('slid.bs.carousel'")
        self.assertContains(response, reverse('admission_application_form'), html=False)
        self.assertContains(response, reverse('admission_status_lookup'), html=False)
        self.assertContains(response, reverse('result_category', args=['internal']), html=False)
        self.assertContains(response, reverse('corner_detail', args=['class-routine']), html=False)
        self.assertContains(response, '01306117407')
        self.assertContains(response, '© ২০২৭')
        self.assertContains(response, 'css/home-redesign.css')
        self.assertContains(response, 'css/public-site-theme.css')
        self.assertContains(response, 'js/public-nav-active.js')

    def test_homepage_header_includes_government_logo(self):
        response = self.client.get(reverse('home'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'govt')
        self.assertContains(response, 'header-govt-logo')

    def test_contact_page_phone_numbers_are_clickable(self):
        response = self.client.get(reverse('contact'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'href="tel:+8801306117407"')
        self.assertContains(response, 'href="tel:+8801714939122"')

    def test_counts_visitors_for_dashboard_periods(self):
        first_response = self.client.get(reverse('home'))

        self.assertEqual(first_response.status_code, 200)
        self.assertContains(first_response, 'footer-school-map')
        self.assertContains(first_response, 'বিদ্যালয়ের অবস্থান')
        self.assertContains(first_response, 'href="tel:+8801306117407"')
        self.assertContains(first_response, 'href="tel:+8801714939122"')
        self.assertContains(first_response, '01714939122')
        self.assertEqual(first_response.context['visitor_counts'], {
            'today': 1,
            'yesterday': 0,
            'month': 1,
            'year': 1,
            'total': 1,
            'online': 1,
        })
        self.assertContains(first_response, 'Users Today')
        self.assertContains(first_response, "Who's Online")
        self.assertEqual(VisitorProfile.objects.count(), 1)
        self.assertEqual(DailyVisitor.objects.count(), 1)

        repeated_response = self.client.get(reverse('home'))

        self.assertEqual(repeated_response.context['visitor_counts'], {
            'today': 1,
            'yesterday': 0,
            'month': 1,
            'year': 1,
            'total': 1,
            'online': 1,
        })
        self.assertEqual(DailyVisitor.objects.count(), 1)

        returning_browser = Client()
        returning_browser.cookies['visitor_uuid'] = self.client.cookies['visitor_uuid'].value
        returning_response = returning_browser.get(reverse('home'))

        self.assertEqual(returning_response.context['visitor_counts'], {
            'today': 1,
            'yesterday': 0,
            'month': 1,
            'year': 1,
            'total': 1,
            'online': 1,
        })

        second_client = Client()
        second_response = second_client.get(
            reverse('home'),
            REMOTE_ADDR='127.0.0.2',
        )

        self.assertEqual(second_response.context['visitor_counts'], {
            'today': 2,
            'yesterday': 0,
            'month': 2,
            'year': 2,
            'total': 2,
            'online': 2,
        })

    def test_every_dynamic_request_increments_the_same_daily_ip_record(self):
        first_response = self.client.get(reverse('home'), REMOTE_ADDR='192.0.2.10')
        profile = VisitorProfile.objects.get()
        last_visit = profile.last_visit

        with CaptureQueriesContext(connection) as captured_queries:
            self.client.get(reverse('home'), REMOTE_ADDR='192.0.2.10')
        profile.refresh_from_db()
        visitor_queries = [
            query for query in captured_queries
            if 'visitorprofile' in query['sql'].lower() or 'dailyvisitor' in query['sql'].lower()
        ]
        visitor_updates = [
            query for query in visitor_queries
            if 'UPDATE' in query['sql'].upper()
        ]

        second_browser = Client()
        second_browser.get(reverse('home'), REMOTE_ADDR='192.0.2.10')

        self.assertEqual(len(visitor_updates), 1)
        self.assertEqual(profile.last_visit, last_visit)
        self.assertEqual(DailyVisitor.objects.filter(ip_address='192.0.2.10').count(), 1)
        self.assertEqual(
            DailyVisitor.objects.get(ip_address='192.0.2.10').request_count,
            3,
        )
        self.assertEqual(VisitorProfile.objects.count(), 2)

    def test_heartbeat_keeps_open_page_online_without_inflating_hit_count(self):
        response = self.client.get(reverse('home'), REMOTE_ADDR='192.0.2.20')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse('visitor_heartbeat'))
        daily_visit = DailyVisitor.objects.get(ip_address='192.0.2.20')
        DailyVisitor.objects.filter(pk=daily_visit.pk).update(
            last_request_at=timezone.now() - timedelta(minutes=3),
        )
        stale_timestamp = DailyVisitor.objects.get(pk=daily_visit.pk).last_request_at

        heartbeat = self.client.get(
            reverse('visitor_heartbeat'),
            REMOTE_ADDR='192.0.2.20',
        )

        daily_visit.refresh_from_db()
        self.assertEqual(heartbeat.status_code, 204)
        self.assertGreater(daily_visit.last_request_at, stale_timestamp)
        self.assertEqual(daily_visit.request_count, 1)

    def test_existing_daily_ip_row_with_legacy_session_key_is_reused(self):
        profile = VisitorProfile.objects.create(
            visitor_uuid='legacy-visitor',
            ip_address='192.0.2.11',
        )
        DailyVisitor.objects.create(
            date=timezone.localdate(),
            ip_address='192.0.2.11',
            session_key='legacy-session',
            visitor_profile=profile,
        )

        response = self.client.get(reverse('home'), REMOTE_ADDR='192.0.2.11')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            DailyVisitor.objects.filter(
                date=timezone.localdate(),
                ip_address='192.0.2.11',
            ).count(),
            1,
        )
        self.assertEqual(
            DailyVisitor.objects.get(
                date=timezone.localdate(),
                ip_address='192.0.2.11',
            ).request_count,
            2,
        )

    def test_static_and_invalid_ip_requests_are_not_recorded(self):
        self.client.get('/static/css/responsive.css')
        self.client.get(reverse('home'), REMOTE_ADDR='not-an-ip')

        self.assertEqual(VisitorProfile.objects.count(), 0)
        self.assertEqual(DailyVisitor.objects.count(), 0)

    def test_client_ip_uses_forwarded_ip_only_for_trusted_proxies(self):
        factory = RequestFactory()
        with override_settings(
            TRUSTED_PROXY_NETWORKS=(ipaddress.ip_network('10.0.0.0/8'),),
        ):
            forwarded_request = factory.get(
                '/',
                REMOTE_ADDR='10.0.0.2',
                HTTP_X_FORWARDED_FOR='192.0.2.44, 10.0.0.3',
                HTTP_X_FORWARDED_PROTO='https',
            )
            cloudflare_request = factory.get(
                '/',
                REMOTE_ADDR='10.0.0.2',
                HTTP_CF_CONNECTING_IP='198.51.100.46',
                HTTP_X_FORWARDED_FOR='198.51.100.99',
            )
            self.assertEqual(get_client_ip(forwarded_request), '192.0.2.44')
            self.assertEqual(get_client_ip(cloudflare_request), '198.51.100.46')
        direct_request = factory.get(
            '/',
            REMOTE_ADDR='192.0.2.45',
            HTTP_X_FORWARDED_FOR='198.51.100.99',
        )

        self.assertEqual(get_client_ip(direct_request), '192.0.2.45')

    def test_daily_visitor_saves_device_details_and_query_free_page_path(self):
        response = self.client.get(
            '/?email=private@example.com',
            REMOTE_ADDR='192.0.2.46',
            HTTP_USER_AGENT=(
                'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                'AppleWebKit/537.36 (KHTML, like Gecko) '
                'Chrome/120.0.0.0 Safari/537.36'
            ),
        )

        visit = DailyVisitor.objects.get(ip_address='192.0.2.46')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(visit.device_type, 'desktop')
        self.assertEqual(visit.browser, 'Chrome')
        self.assertEqual(visit.browser_version, '120.0.0')
        self.assertEqual(visit.operating_system, 'Windows')
        self.assertEqual(visit.page_url, '/')
        self.assertNotIn('private@example.com', visit.page_url)

    def test_old_tracking_cookie_refreshes_missing_daily_device_details(self):
        ip_address = '192.0.2.47'
        visitor_uuid = '123e4567-e89b-12d3-a456-426614174000'
        profile = VisitorProfile.objects.create(
            visitor_uuid=visitor_uuid,
            ip_address=ip_address,
        )
        visit = DailyVisitor.objects.create(
            date=timezone.localdate(),
            ip_address=ip_address,
            session_key='',
            visitor_profile=profile,
        )
        self.client.cookies['visitor_uuid'] = visitor_uuid
        self.client.cookies['visitor_tracking'] = signing.dumps(
            {
                'date': timezone.localdate().isoformat(),
                'ip_digest': hashlib.sha256(ip_address.encode('ascii')).hexdigest(),
                'visitor_uuid': visitor_uuid,
            },
            salt='visitor-tracking',
        )

        response = self.client.get(
            '/',
            REMOTE_ADDR=ip_address,
            HTTP_USER_AGENT=(
                'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                'AppleWebKit/537.36 (KHTML, like Gecko) '
                'Chrome/120.0.0.0 Safari/537.36'
            ),
        )

        visit.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(visit.device_type, 'desktop')
        self.assertEqual(visit.browser, 'Chrome')
        self.assertEqual(visit.operating_system, 'Windows')
        self.assertEqual(visit.request_count, 2)

    def test_geoip_result_is_cached_and_private_addresses_are_not_looked_up(self):
        location_cache = caches['visitor_location']
        with self.subTest('cache results for repeated public IP lookups'):
            with patch(
                'main_app.visitor_info._lookup_geoip',
                return_value={
                    'country': 'Bangladesh',
                    'region': 'Dhaka',
                    'city': 'Dhaka',
                    'isp': 'Example ISP',
                },
            ) as lookup:
                first = get_ip_location('8.8.8.8')
                second = get_ip_location('8.8.8.8')

        self.assertEqual(first, second)
        self.assertEqual(first['country'], 'Bangladesh')
        lookup.assert_called_once_with('8.8.8.8')

        location_cache.clear()

        with patch('main_app.visitor_info._lookup_geoip') as lookup:
            private_location = get_ip_location('10.0.0.1')

        self.assertEqual(private_location, {
            'country': '',
            'region': '',
            'city': '',
            'isp': '',
        })
        lookup.assert_not_called()

    def test_user_agent_parser_identifies_mobile_safari_and_ios(self):
        details = parse_user_agent(
            'Mozilla/5.0 (iPhone; CPU iPhone OS 16_6 like Mac OS X) '
            'AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 '
            'Mobile/15E148 Safari/604.1'
        )

        self.assertEqual(details['device_type'], 'mobile')
        self.assertEqual(details['browser'], 'Safari')
        self.assertEqual(details['operating_system'], 'iOS')

    def test_replaces_invalid_visitor_cookie(self):
        self.client.cookies['visitor_uuid'] = 'not-a-uuid'

        response = self.client.get(reverse('home'))

        replacement_uuid = response.cookies['visitor_uuid'].value
        self.assertNotEqual(replacement_uuid, 'not-a-uuid')
        self.assertEqual(VisitorProfile.objects.get().visitor_uuid, replacement_uuid)

    def test_admin_requests_are_not_counted(self):
        response = self.client.get('/knu2026/')

        self.assertEqual(response.status_code, 302)
        self.assertEqual(VisitorProfile.objects.count(), 0)

    def test_authorized_admin_dashboard_shows_tracked_counts_and_blocked_status(self):
        user = get_user_model().objects.create_superuser(
            'visitor_admin',
            'visitor-admin@example.com',
            'secret123',
        )
        first_profile = VisitorProfile.objects.create(
            visitor_uuid='visitor-one',
            ip_address='192.0.2.10',
        )
        second_profile = VisitorProfile.objects.create(
            visitor_uuid='visitor-two',
            ip_address='192.0.2.11',
        )
        stale_profile = VisitorProfile.objects.create(
            visitor_uuid='visitor-stale',
            ip_address='192.0.2.12',
        )
        today = timezone.localdate()
        DailyVisitor.objects.create(
            date=today,
            ip_address='192.0.2.10',
            session_key='',
            visitor_profile=first_profile,
        )
        DailyVisitor.objects.create(
            date=today - timedelta(days=1),
            ip_address='192.0.2.10',
            session_key='',
            visitor_profile=first_profile,
        )
        DailyVisitor.objects.create(
            date=today,
            ip_address='192.0.2.11',
            session_key='',
            visitor_profile=second_profile,
        )
        DailyVisitor.objects.create(
            date=today - timedelta(days=400),
            ip_address='192.0.2.12',
            session_key='',
            last_request_at=timezone.now() - timedelta(minutes=6),
            visitor_profile=stale_profile,
        )
        BlockedIP.objects.create(ip_address='192.0.2.11', reason='Review only')
        self.client.force_login(user)

        response = self.client.get(reverse('admin:index'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Visitor Statistics')
        self.assertContains(response, 'Users Today')
        self.assertContains(response, 'Users Yesterday')
        self.assertContains(response, 'This Month')
        self.assertContains(response, 'This Year')
        self.assertContains(response, 'Total Users')
        self.assertContains(response, "Who's Online")
        self.assertContains(response, 'Online Visitor IPs')
        self.assertContains(response, '192.0.2.10')
        self.assertContains(response, '192.0.2.11')
        self.assertContains(response, 'Blocked')
        self.assertEqual(response.context['visitor_dashboard']['today'], 2)
        self.assertEqual(response.context['visitor_dashboard']['yesterday'], 1)
        self.assertEqual(response.context['visitor_dashboard']['month'], 3)
        self.assertEqual(response.context['visitor_dashboard']['year'], 3)
        self.assertEqual(response.context['visitor_dashboard']['total'], 3)
        self.assertEqual(response.context['visitor_dashboard']['online'], 2)
        self.assertEqual(
            set(response.context['visitor_dashboard']['online_ips']),
            {'192.0.2.10', '192.0.2.11'},
        )
        self.assertEqual(response.context['visitor_dashboard']['blocked_ips'], 1)
        self.assertEqual(
            next(
                row['hits'] for row in response.context['visitor_dashboard']['recent_activity']
                if row['ip_address'] == '192.0.2.10'
            ),
            2,
        )

    def test_admin_dashboard_hides_ip_data_from_staff_without_visitor_permissions(self):
        user = get_user_model().objects.create_user(
            'limited_staff',
            'limited@example.com',
            'secret123',
            is_staff=True,
        )
        self.client.force_login(user)

        response = self.client.get(reverse('admin:index'))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Visitor Statistics')

    def test_visitor_admin_list_is_consolidated_and_ordered_before_blocked_ips(self):
        user = get_user_model().objects.create_superuser(
            'visitor_list_admin',
            'visitor-list-admin@example.com',
            'secret123',
        )
        self.client.force_login(user)

        response = self.client.get(reverse('admin:index'))
        content = response.content.decode()

        self.assertEqual(response.status_code, 200)
        self.assertIn('model-dailyvisitor', content)
        self.assertIn('model-blockedip', content)
        self.assertLess(
            content.index('model-dailyvisitor'),
            content.index('model-blockedip'),
        )
        self.assertNotIn('model-visitorprofile', content)

    def test_daily_visitor_admin_lists_searches_filters_and_opens_read_only_details(self):
        user = get_user_model().objects.create_superuser(
            'visitor_detail_admin',
            'visitor-detail-admin@example.com',
            'secret123',
        )
        profile = VisitorProfile.objects.create(
            visitor_uuid='visitor-detail',
            ip_address='8.8.8.8',
        )
        visit = DailyVisitor.objects.create(
            date=timezone.localdate(),
            ip_address='8.8.8.8',
            session_key='',
            visitor_profile=profile,
            country='Bangladesh',
            region='Dhaka',
            city='Dhaka',
            isp='Example ISP',
            device_type='mobile',
            browser='Chrome',
            browser_version='120.0',
            operating_system='Android',
            operating_system_version='14',
            page_url='/contact/',
        )
        self.client.force_login(user)
        changelist_url = reverse('admin:main_app_dailyvisitor_changelist')

        listing = self.client.get(changelist_url, {'q': '8.8.8.8'})
        filtered = self.client.get(changelist_url, {
            'country__exact': 'Bangladesh',
            'city__exact': 'Dhaka',
            'device_type__exact': 'mobile',
            'browser__exact': 'Chrome',
            'operating_system__exact': 'Android',
        })
        detail_url = reverse('admin:main_app_dailyvisitor_change', args=[visit.pk])
        detail = self.client.get(detail_url)
        edit_attempt = self.client.post(detail_url, {'country': 'Changed'})

        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.context['cl'].result_list[0].pk, visit.pk)
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(filtered.context['cl'].result_list[0].pk, visit.pk)
        self.assertEqual(detail.status_code, 200)
        self.assertContains(detail, 'Bangladesh')
        self.assertContains(detail, 'Dhaka')
        self.assertContains(detail, 'Example ISP')
        self.assertContains(detail, 'Chrome')
        self.assertContains(detail, 'Android')
        self.assertContains(detail, '/contact/')
        self.assertNotContains(detail, 'name="country"')
        self.assertEqual(edit_attempt.status_code, 403)

    def test_admission_admin_models_are_adjacent_in_main_app_menu(self):
        app_list = [{
            'app_label': 'main_app',
            'models': [
                {'object_name': 'AdmissionApplySettings', 'name': 'Admission apply'},
                {'object_name': 'ContactMessage', 'name': 'Contact messages'},
                {'object_name': 'AdmissionApplication', 'name': 'ভর্তি আবেদনসমূহ'},
                {'object_name': 'BlockedIP', 'name': 'Blocked IPs'},
                {'object_name': 'DailyVisitor', 'name': 'Daily visitors'},
            ],
        }]

        ordered_models = visitor_admin_model_order(app_list)[0]['models']
        ordered_names = [model['object_name'] for model in ordered_models]

        self.assertEqual(
            ordered_names,
            [
                'DailyVisitor',
                'BlockedIP',
                'AdmissionApplication',
                'AdmissionApplySettings',
                'ContactMessage',
            ],
        )

    def test_blocked_ip_is_denied_public_access_but_can_reach_admin_login(self):
        BlockedIP.objects.create(ip_address='192.0.2.12')

        response = self.client.get(reverse('home'), REMOTE_ADDR='192.0.2.12')
        admin_login = self.client.get(
            reverse('admin:login'),
            REMOTE_ADDR='192.0.2.12',
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(admin_login.status_code, 200)

    def test_login_is_locked_after_repeated_bad_passwords(self):
        user = get_user_model().objects.create_user(
            'axes_user',
            'axes@example.com',
            'correct-secret',
        )
        login_url = reverse('login')
        for _ in range(5):
            self.client.post(
                login_url,
                {'username': user.username, 'password': 'wrong-password'},
                REMOTE_ADDR='192.0.2.20',
            )

        locked_response = self.client.post(
            login_url,
            {'username': user.username, 'password': 'correct-secret'},
            REMOTE_ADDR='192.0.2.20',
        )

        self.assertEqual(locked_response.status_code, 429)


class LoginPageNavigationTests(TestCase):
    def test_teacher_login_has_a_link_back_to_the_website(self):
        response = self.client.get(reverse('login'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'href="{reverse("home")}"')
        self.assertContains(response, 'Back to Website')


class PublicFormProtectionTests(TestCase):
    def test_public_forms_use_honeypot_field_that_avoids_website_autofill(self):
        AdmissionApplySettings.objects.create(is_active=True, in_school_enabled=True)

        admission_response = self.client.get(reverse('admission_application_form'))
        contact_response = self.client.get(reverse('contact'))

        for response in (admission_response, contact_response):
            self.assertContains(response, 'name="form_reference"')
            self.assertNotContains(response, 'name="website"')
            self.assertContains(response, 'autocomplete="new-password" readonly')

    def test_contact_honeypot_submission_is_rejected(self):
        response = self.client.post(
            reverse('contact'),
            {
                'name': 'Bot',
                'phone': '01234567890',
                'subject': 'Spam',
                'message': 'Automated message',
                'form_reference': 'https://spam.example',
            },
            REMOTE_ADDR='192.0.2.30',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(ContactMessage.objects.exists())
        self.assertEqual(
            DailyVisitor.objects.get(ip_address='192.0.2.30').request_count,
            1,
        )

    def test_contact_submissions_are_rate_limited_per_ip(self):
        payload = {
            'name': 'Parent',
            'phone': '01712345678',
            'subject': 'Admission question',
            'message': 'Please contact me.',
        }
        for _ in range(5):
            response = self.client.post(
                reverse('contact'),
                payload,
                REMOTE_ADDR='192.0.2.31',
            )
            self.assertEqual(response.status_code, 302)

        limited_response = self.client.post(
            reverse('contact'),
            payload,
            REMOTE_ADDR='192.0.2.31',
        )

        self.assertEqual(limited_response.status_code, 429)
        self.assertEqual(ContactMessage.objects.count(), 5)


class CompressionTests(SimpleTestCase):
    def test_compress_image_field_does_not_fail_on_uploaded_image(self):
        image = Image.new('RGB', (20, 20), color='red')
        buffer = BytesIO()
        image.save(buffer, format='JPEG')

        uploaded_file = SimpleUploadedFile(
            'test.jpg',
            buffer.getvalue(),
            content_type='image/jpeg'
        )

        compress_image_field(uploaded_file)

        self.assertTrue(uploaded_file.name)


class AdmissionApplicationTests(TestCase):
    def test_application_email_field_is_optional(self):
        AdmissionApplySettings.objects.create(is_active=True, in_school_enabled=True)

        response = self.client.get(reverse('admission_application_form'))
        email_input = re.search(
            r'<input[^>]*name="email"[^>]*>',
            response.content.decode(),
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'আবেদনকারীর ইমেইল (ঐচ্ছিক)')
        self.assertIsNotNone(email_input)
        self.assertNotRegex(email_input.group(0), r'\brequired\b')

    def test_application_print_page_renders_without_an_application_session(self):
        response = self.client.get(reverse('admission_application_print'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'ভর্তি আবেদন ফরম')
        self.assertContains(response, 'পিতা (বাংলা)')
        self.assertContains(response, 'Khondokar Naser Uddin High School')
        self.assertContains(response, 'Website Developed by:')
        self.assertContains(response, 'href="https://www.facebook.com/mdimtiaz.joy.50"')

    def test_application_print_page_has_clickable_phone_and_developer_links(self):
        response = self.client.get(reverse('admission_application_print'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'href="tel:+8801714939122"')
        self.assertContains(response, 'href="https://www.facebook.com/mdimtiaz.joy.50"')

    def test_admission_application_is_closed_by_default(self):
        response = self.client.get(reverse('admission_application_form'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'বর্তমানে অনলাইন ভর্তি আবেদন গ্রহণ বন্ধ আছে')
        self.assertNotContains(response, 'ফরম জমা দিন')

    def test_admission_honeypot_submission_is_rejected(self):
        AdmissionApplySettings.objects.create(
            is_active=True,
            in_school_enabled=True,
        )

        for field_name in ('form_reference', 'website'):
            with self.subTest(field_name=field_name):
                response = self.client.post(
                    reverse('admission_application_form'),
                    {field_name: 'https://spam.example'},
                    REMOTE_ADDR='192.0.2.32',
                )
                self.assertEqual(response.status_code, 400)

        self.assertFalse(AdmissionApplication.objects.exists())

    def test_admission_form_submission_rate_limit(self):
        AdmissionApplySettings.objects.create(
            is_active=True,
            in_school_enabled=True,
        )
        for _ in range(5):
            response = self.client.post(
                reverse('admission_application_form'),
                {},
                REMOTE_ADDR='192.0.2.33',
            )
            self.assertEqual(response.status_code, 200)

        limited_response = self.client.post(
            reverse('admission_application_form'),
            {},
            REMOTE_ADDR='192.0.2.33',
        )

        self.assertEqual(limited_response.status_code, 429)
        self.assertFalse(AdmissionApplication.objects.exists())

    def test_admin_can_configure_and_activate_admission(self):
        user = get_user_model().objects.create_superuser(
            'settings_admin',
            'settings@example.com',
            'secret123',
        )
        self.client.force_login(user)
        settings_url = reverse('admin:main_app_admissionapplysettings_add')
        response = self.client.post(
            settings_url,
            {
                'is_active': 'on',
                'fee_class_6': '250.00',
                'fee_class_7': '200.00',
                'fee_class_8': '200.00',
                'fee_class_9': '300.00',
                'fee_class_10': '300.00',
                'fee_charge_items': 'আবেদন ফরম ফি\nঅনলাইন পেমেন্ট চার্জ',
                'documents_class_6': 'জন্মনিবন্ধন সনদ\nমার্কশিট',
                'documents_class_7': 'জন্মনিবন্ধন সনদ\nবার্ষিক পরীক্ষার ফলাফল',
                'bkash_enabled': 'on',
                'bkash_number': '01700000000',
                'nagad_enabled': 'on',
                'nagad_number': '01800000000',
                'in_school_enabled': 'on',
                'payment_instructions': 'পেমেন্টের পর রেফারেন্স দিন',
                'ticker_text': '২০২৭ শিক্ষাবর্ষে ভর্তি চলছে',
            },
        )

        self.assertEqual(response.status_code, 302)
        settings = AdmissionApplySettings.objects.get()
        self.assertTrue(settings.is_active)
        self.assertEqual(settings.fee_class_6, 250)
        self.assertEqual(settings.fee_charge_list(), ['আবেদন ফরম ফি', 'অনলাইন পেমেন্ট চার্জ'])
        self.assertEqual(settings.documents_for_class('ষষ্ঠ'), ['জন্মনিবন্ধন সনদ', 'মার্কশিট'])
        self.assertEqual(settings.documents_for_class('সপ্তম'), ['জন্মনিবন্ধন সনদ', 'বার্ষিক পরীক্ষার ফলাফল'])
        self.assertEqual(settings.bkash_number, '01700000000')
        self.assertEqual(settings.nagad_number, '01800000000')
        form_response = self.client.get(reverse('admission_application_form'))
        self.assertContains(form_response, 'id="admissionClass"')
        self.assertContains(form_response, '250.00')
        self.assertContains(form_response, 'আবেদন ফরম ফি')
        self.assertContains(form_response, 'অনলাইন পেমেন্ট চার্জ')
        self.assertNotContains(form_response, 'স্কুল অফিসের ব্যবহারের জন্য')
        self.assertEqual(
            self.client.get(reverse('admin:main_app_admissionapplysettings_changelist')).status_code,
            200,
        )

        response = self.client.post(
            reverse('admin:main_app_admissionapplysettings_change', args=[settings.pk]),
            {
                'fee_class_6': '250.00',
                'fee_class_7': '200.00',
                'fee_class_8': '200.00',
                'fee_class_9': '300.00',
                'fee_class_10': '300.00',
                'fee_charge_items': 'আবেদন ফরম ফি\nঅনলাইন পেমেন্ট চার্জ',
                'documents_class_6': 'জন্মনিবন্ধন সনদ\nমার্কশিট',
                'documents_class_7': 'জন্মনিবন্ধন সনদ\nবার্ষিক পরীক্ষার ফলাফল',
                'bkash_enabled': 'on',
                'bkash_number': '01700000000',
                'nagad_enabled': 'on',
                'nagad_number': '01800000000',
                'in_school_enabled': 'on',
                'payment_instructions': 'পেমেন্টের পর রেফারেন্স দিন',
                'ticker_text': '২০২৭ শিক্ষাবর্ষে ভর্তি চলছে',
            },
        )
        self.assertEqual(response.status_code, 302)
        settings.refresh_from_db()
        self.assertFalse(settings.is_active)

    def test_student_form_shows_configured_documents_for_selected_class(self):
        AdmissionApplySettings.objects.create(
            is_active=True,
            documents_class_6='জন্মনিবন্ধন সনদ\nমার্কশিট',
            documents_class_7='জন্মনিবন্ধন সনদ\nবার্ষিক পরীক্ষার ফলাফল',
        )

        response = self.client.get(reverse('admission_application_form'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'class-documents-data')
        self.assertContains(response, "checkbox.name = 'submitted_documents'")
        self.assertContains(response, 'খন্দকার নাসের উদ্দীন মাধ্যমিক বিদ্যালয়')
        self.assertContains(response, 'Khondokar Naser Uddin High School')
        self.assertContains(response, 'হাজী ফয়েজ উদ্দীন ক্রস রোড')
        self.assertContains(response, 'বিদ্যালয় কোডঃ ৩৫৭৪')
        self.assertContains(response, 'EIIN: 117407')
        self.assertContains(response, 'প্রধান শিক্ষকের স্বাক্ষর')
        self.assertContains(response, 'শিক্ষাই জাতির মেরুদন্ড')
        self.assertNotContains(response, '৮. অন্যান্য তথ্য')
        self.assertEqual(
            response.context['document_options'],
            {
                'ষষ্ঠ': ['জন্মনিবন্ধন সনদ', 'মার্কশিট'],
                'সপ্তম': ['জন্মনিবন্ধন সনদ', 'বার্ষিক পরীক্ষার ফলাফল'],
                'অষ্টম': [],
                'নবম': [],
                'দশম': [],
            },
        )

    def test_active_admission_is_shown_in_navigation_and_news_ticker(self):
        AdmissionApplySettings.objects.create(
            is_active=True,
            ticker_text='২০২৭ শিক্ষাবর্ষে ভর্তি চলছে',
        )

        response = self.client.get(reverse('home'))

        self.assertContains(response, '২০২৭ শিক্ষাবর্ষে ভর্তি চলছে')
        self.assertContains(response, 'এডমিশন')
        self.assertContains(response, reverse('admission_application_form'))
        self.assertContains(response, reverse('admission_status_lookup'))
        application_form = self.client.get(reverse('admission_application_form'))
        self.assertContains(application_form, reverse('home'))
        self.assertContains(application_form, 'হোম পেজে ফিরে যান')
        self.assertContains(application_form, reverse('admission_status_lookup'))
        self.assertContains(application_form, 'আবেদনের বর্তমান অবস্থা')

        AdmissionApplySettings.objects.update(is_active=False)
        inactive_response = self.client.get(reverse('home'))
        self.assertNotContains(inactive_response, '২০২৭ শিক্ষাবর্ষে ভর্তি চলছে')
        self.assertNotContains(inactive_response, 'এডমিশন')

    def test_online_payment_requires_reference_and_disabled_methods_are_rejected(self):
        AdmissionApplySettings.objects.create(
            is_active=True,
            fee_class_6='250.00',
            bkash_enabled=True,
            nagad_enabled=False,
            in_school_enabled=True,
        )
        application_data = {
            'student_name_bn': 'পরীক্ষার্থী',
            'student_name_en': 'Test Student',
            'date_of_birth': '2012-01-02',
            'birth_reg_no': '1234567890',
            'gender': 'ছেলে',
            'nationality': 'বাংলাদেশি',
            'email': 'applicant@example.com',
            'admission_class': 'ষষ্ঠ',
            'academic_year': '2027',
            'guardian_mobile': '০১৭১৪৯৩৯১২২',
        }

        response = self.client.post(
            reverse('admission_application_form'),
            {**application_data, 'payment_method': 'bkash'},
        )
        self.assertContains(response, 'Transaction ID / রেফারেন্স নম্বর দিন')
        self.assertFalse(AdmissionApplication.objects.exists())

        response = self.client.post(
            reverse('admission_application_form'),
            {
                **application_data,
                'payment_method': 'nagad',
                'payment_reference': 'TEST-123',
            },
        )
        self.assertContains(response, 'চালু থাকা একটি বৈধ পেমেন্ট মাধ্যম')
        self.assertFalse(AdmissionApplication.objects.exists())

    def test_student_photo_over_300_kb_is_rejected(self):
        AdmissionApplySettings.objects.create(is_active=True, in_school_enabled=True)
        response = self.client.post(
            reverse('admission_application_form'),
            data={
                'student_name_bn': 'পরীক্ষার্থী',
                'student_name_en': 'Test Student',
                'date_of_birth': '2012-01-02',
                'birth_reg_no': '1234567890',
                'gender': 'ছেলে',
                'nationality': 'বাংলাদেশি',
                'father_name_bn': 'আব্দুল করিম',
                'father_name_en': 'Abdul Karim',
                'mother_name_bn': 'রহিমা খাতুন',
                'mother_name_en': 'Rahima Khatun',
                'father_occupation': 'Teacher',
                'father_mobile': '01714939122',
                'father_nid': '1234567890123',
                'mother_occupation': 'Homemaker',
                'mother_mobile': '01714939123',
                'mother_nid': '1234567890124',
                'guardian_name': 'Abdul Karim',
                'guardian_relation': 'Father',
                'parent_nid': '1234567890123',
                'emergency_contact': '01714939124',
                'email': 'applicant@example.com',
                'admission_class': 'ষষ্ঠ',
                'academic_year': '2027',
                'payment_method': 'in_school',
                'student_photo': SimpleUploadedFile(
                    'student.jpg',
                    b'x' * (300 * 1024 + 1),
                    content_type='image/jpeg',
                ),
            },
        )

        self.assertContains(response, 'ছবির আকার ৩০০ KB-এর মধ্যে হতে হবে')
        self.assertFalse(AdmissionApplication.objects.exists())

    def test_applications_get_sequential_class_and_year_rolls(self):
        AdmissionApplySettings.objects.create(is_active=True, in_school_enabled=True)
        with tempfile.TemporaryDirectory() as media_root, override_settings(
            MEDIA_ROOT=media_root,
            EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
        ):
            for index in range(2):
                image_buffer = BytesIO()
                Image.new('RGB', (24, 32), color='white').save(image_buffer, format='JPEG')
                response = self.client.post(
                    reverse('admission_application_form'),
                    data={
                        'student_name_bn': f'পরীক্ষার্থী {index}',
                        'student_name_en': f'Test Student {index}',
                        'date_of_birth': '2012-01-02',
                        'birth_reg_no': f'123456789{index}',
                        'gender': 'ছেলে',
                        'nationality': 'বাংলাদেশি',
                        'father_name_bn': 'আব্দুল করিম',
                        'father_name_en': 'Abdul Karim',
                        'mother_name_bn': 'রহিমা খাতুন',
                        'mother_name_en': 'Rahima Khatun',
                        'father_occupation': 'Teacher',
                        'father_mobile': '01714939122',
                        'father_nid': '1234567890123',
                        'mother_occupation': 'Homemaker',
                        'mother_mobile': '01714939123',
                        'mother_nid': '1234567890124',
                        'guardian_name': 'Abdul Karim',
                        'guardian_relation': 'Father',
                        'parent_nid': '1234567890123',
                        'emergency_contact': '01714939124',
                        'email': f'applicant{index}@example.com' if index == 0 else '',
                        'guardian_mobile': '01714939122',
                        'admission_class': 'ষষ্ঠ',
                        'academic_year': '2027',
                        'payment_method': 'in_school',
                        'student_photo': SimpleUploadedFile(
                            f'student-{index}.jpg',
                            image_buffer.getvalue(),
                            content_type='image/jpeg',
                        ),
                    },
                )
                self.assertRedirects(response, reverse('admission_application_print'))

            applications = list(
                AdmissionApplication.objects.order_by('class_roll_number')
            )
            self.assertEqual(
                [application.application_id for application in applications],
                [
                    'KNU-2706-001',
                    'KNU-2706-002',
                ],
            )
            self.assertEqual(
                [application.class_roll_number for application in applications],
                [1, 2],
            )
            self.assertEqual(
                [application.email for application in applications],
                ['applicant0@example.com', ''],
            )
            self.assertEqual(len(mail.outbox), 1)
            sequence = AdmissionSequence.objects.get(admission_class='ষষ্ঠ', academic_year=2027)
            self.assertEqual(sequence.next_application_number, 3)
            self.assertEqual(sequence.next_roll_number, 3)

    def test_submission_is_saved_as_pdf_and_visible_in_admin(self):
        AdmissionApplySettings.objects.create(
            is_active=True,
            fee_class_6='250.00',
            fee_charge_items='আবেদন ফরম ফি\nঅনলাইন পেমেন্ট চার্জ',
            documents_class_6='জন্মনিবন্ধন সনদ\nমার্কশিট\nছাড়পত্র (TC)',
            bkash_enabled=True,
            nagad_enabled=False,
            in_school_enabled=True,
        )
        user = get_user_model().objects.create_superuser(
            'admission_admin',
            'admission@example.com',
            'secret123',
        )
        image_buffer = BytesIO()
        Image.new('RGB', (48, 64), color='white').save(image_buffer, format='JPEG')
        uploaded_photo = SimpleUploadedFile(
            'student.jpg',
            image_buffer.getvalue(),
            content_type='image/jpeg',
        )

        with tempfile.TemporaryDirectory() as media_root, override_settings(
            MEDIA_ROOT=media_root,
            EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
        ):
            response = self.client.post(
                reverse('admission_application_form'),
                data={
                    'student_name_bn': 'পরীক্ষার্থী',
                    'student_name_en': 'Test Student',
                    'date_of_birth': '2012-01-02',
                    'birth_reg_no': '1234567890',
                    'gender': 'ছেলে',
                    'nationality': 'বাংলাদেশি',
                    'father_name_bn': 'আব্দুল করিম',
                    'father_name_en': 'Abdul Karim',
                    'mother_name_bn': 'রহিমা খাতুন',
                    'mother_name_en': 'Rahima Khatun',
                    'father_occupation': 'Teacher',
                    'father_mobile': '01714939122',
                    'father_nid': '1234567890123',
                    'mother_occupation': 'Homemaker',
                    'mother_mobile': '01714939123',
                    'mother_nid': '1234567890124',
                    'guardian_name': 'Abdul Karim',
                    'guardian_relation': 'Father',
                    'parent_nid': '1234567890123',
                    'emergency_contact': '01714939124',
                    'guardian_mobile': '০১৭১৪৯৩৯১২২',
                    'email': 'applicant@example.com',
                    'admission_class': 'ষষ্ঠ',
                    'academic_year': '2027',
                    'submitted_documents': ['জন্মনিবন্ধন সনদ', 'মার্কশিট', 'অন্য একটি অগ্রহণযোগ্য কাগজ'],
                    'payment_method': 'bkash',
                    'payment_reference': 'TXN-123456',
                    'admission_id': 'UNTRUSTED',
                    'student_photo': uploaded_photo,
                },
            )
            self.assertRedirects(response, reverse('admission_application_print'))

            application = AdmissionApplication.objects.get()
            self.addCleanup(application.student_photo.delete, save=False)
            self.addCleanup(application.pdf_file.delete, save=False)
            self.assertEqual(application.get_payment_status_display(), 'Pending')
            self.assertEqual(application.application_data['student_name_bn'], 'পরীক্ষার্থী')
            self.assertEqual(application.application_data['attached_documents'], ['জন্মনিবন্ধন সনদ', 'মার্কশিট'])
            self.assertEqual(application.application_data['payment_method'], 'bkash')
            self.assertEqual(application.application_data['application_fee'], '250.00')
            self.assertEqual(
                application.application_data['fee_charge_items'],
                ['আবেদন ফরম ফি', 'অনলাইন পেমেন্ট চার্জ'],
            )
            self.assertEqual(application.application_fee, 250)
            self.assertEqual(application.application_id, 'KNU-2706-001')
            self.assertEqual(application.class_roll_number, 1)
            self.assertIsNone(application.assigned_roll)
            self.assertEqual(len(mail.outbox), 1)
            self.assertEqual(mail.outbox[0].to, ['applicant@example.com'])
            self.assertEqual(mail.outbox[0].from_email, settings.DEFAULT_FROM_EMAIL)
            self.assertIn(application.application_id, mail.outbox[0].body)
            self.assertIn('শিক্ষার্থীর নাম: পরীক্ষার্থী / TEST STUDENT', mail.outbox[0].body)
            self.assertIn('পিতার নাম: আব্দুল করিম / ABDUL KARIM', mail.outbox[0].body)
            self.assertIn('মাতার নাম: রহিমা খাতুন / RAHIMA KHATUN', mail.outbox[0].body)
            self.assertIn('আবেদিত শ্রেণি: ষষ্ঠ — শিক্ষাবর্ষ: 2027', mail.outbox[0].body)
            self.assertEqual(application.application_data['payment_reference'], 'TXN-123456')
            self.assertEqual(application.application_data['father_name_bn'], 'আব্দুল করিম')
            self.assertEqual(application.application_data['father_name_en'], 'ABDUL KARIM')
            self.assertEqual(application.application_data['mother_name_bn'], 'রহিমা খাতুন')
            self.assertEqual(application.application_data['mother_name_en'], 'RAHIMA KHATUN')
            self.assertNotIn('admission_id', application.application_data)
            with application.pdf_file.open('rb') as pdf:
                pdf_content = pdf.read()
            self.assertTrue(pdf_content.startswith(b'%PDF-'))
            self.assertIn(b'/ExtGState', pdf_content)
            self.assertEqual(len(re.findall(rb'/Type\s*/Page\b', pdf_content)), 2)
            self.assertIn(b'Kalpurush', pdf_content)
            media_boxes = re.findall(rb'/MediaBox\s*\[([^\]]+)\]', pdf_content)
            self.assertTrue(media_boxes)
            for media_box in media_boxes:
                self.assertRegex(
                    media_box.decode('ascii'),
                    r'\s*0\s+0\s+595\.2756\s+841\.8898\s*',
                )
            print_view = self.client.get(reverse('admission_application_print'))
            self.assertContains(print_view, reverse('admission_application_student_photo'))
            self.assertContains(print_view, 'Pending')
            self.assertContains(print_view, 'onclick="window.print()"')
            self.assertContains(print_view, 'প্রিন্ট / PDF হিসেবে সংরক্ষণ')
            self.assertContains(print_view, 'পিতা (বাংলা)')
            self.assertContains(print_view, 'ABDUL KARIM')
            self.assertContains(print_view, 'রহিমা খাতুন')
            self.assertContains(print_view, application.application_id)
            self.assertContains(print_view, 'আবেদন ও পেমেন্টের বিবরণ')
            self.assertContains(print_view, 'মোট প্রদেয় আবেদন ফি')
            self.assertContains(print_view, 'অন্তর্ভুক্ত চার্জ')
            self.assertContains(print_view, 'অনলাইন পেমেন্ট চার্জ')
            self.assertContains(print_view, 'জন্মনিবন্ধন সনদ')
            self.assertContains(print_view, 'Khondokar Naser Uddin High School')
            self.assertContains(print_view, 'হাজী ফয়েজ উদ্দীন ক্রস রোড')
            self.assertContains(print_view, 'মোবাঃ ০১৩০৯১১৭৪০৭, ০১৭১৪৯৩৯১২২')
            self.assertContains(print_view, 'বিদ্যালয় কোডঃ ৩৫৭৪')
            self.assertContains(print_view, 'EIIN: 117407')
            self.assertContains(print_view, '.admission-sheet::before')
            self.assertContains(print_view, '.slip::before')
            self.assertContains(print_view, 'প্রধান শিক্ষকের স্বাক্ষর')
            self.assertContains(print_view, 'শিক্ষাই জাতির মেরুদন্ড')
            self.assertNotContains(print_view, '৮. অন্যান্য তথ্য')
            self.assertNotContains(print_view, 'স্কুল অফিসের ব্যবহারের জন্য')
            application.application_data.pop('fee_charge_items')
            application.save(update_fields=['application_data'])
            legacy_print_view = self.client.get(reverse('admission_application_print'))
            self.assertContains(legacy_print_view, 'অন্তর্ভুক্ত চার্জ')
            self.assertContains(legacy_print_view, 'অনলাইন পেমেন্ট চার্জ')
            printable_application = self.client.get(reverse('admission_application_download_pdf'))
            self.assertEqual(printable_application.status_code, 200)
            self.assertEqual(printable_application['Content-Type'], 'text/html; charset=utf-8')
            self.assertContains(printable_application, 'প্রিন্ট / PDF হিসেবে সংরক্ষণ')
            self.assertEqual(Client().get(reverse('admission_application_download_pdf')).status_code, 404)

            self.client.force_login(user)
            listing = self.client.get(reverse('admin:main_app_admissionapplication_changelist'))
            detail = self.client.get(
                reverse('admin:main_app_admissionapplication_change', args=[application.pk])
            )
            photo = self.client.get(
                reverse('admin:main_app_admissionapplication_student_photo', args=[application.pk])
            )
            photo_content = b''.join(photo.streaming_content)
            photo.close()

            self.assertEqual(listing.status_code, 200)
            self.assertContains(listing, 'পরীক্ষার্থী')
            self.assertEqual(detail.status_code, 200)
            self.assertContains(detail, 'জন্মনিবন্ধন সনদ')
            self.assertContains(detail, 'name="payment_status"')
            self.assertContains(detail, 'name="approver_name"')
            original_pdf_name = application.pdf_file.name
            updated = self.client.post(
                reverse('admin:main_app_admissionapplication_change', args=[application.pk]),
                {
                    'status': 'APPROVED',
                    'payment_status': 'PAID',
                    'assigned_class': 'ষষ্ঠ',
                    'assigned_section': 'ক',
                    'assigned_roll': '15',
                    'approver_name': 'প্রধান শিক্ষক',
                    'admission_confirmed_at': '2027-01-15',
                    'office_comment': 'ভর্তি অনুমোদিত',
                },
                follow=True,
            )
            self.assertEqual(updated.status_code, 200)
            application.refresh_from_db()
            self.assertEqual(application.status, 'APPROVED')
            self.assertEqual(application.payment_status, 'PAID')
            self.assertIn('ভর্তি অনুমোদিত', application.application_data['office_comment'])
            approved_student = Student.objects.get(registration_number=application.application_id)
            self.assertEqual(approved_student.current_class, '6')
            self.assertEqual(approved_student.class_roll, 15)
            self.assertTrue(approved_student.user)
            approved_print = self.client.get(reverse('admission_application_print'))
            self.assertContains(approved_print, 'স্কুল অফিসের ব্যবহারের জন্য')
            self.assertContains(approved_print, 'ভর্তি অনুমোদিত')
            self.assertTrue(application.pdf_file.name.rsplit('/', 1)[-1].startswith('admission-application-v16-'))
            self.assertNotEqual(application.pdf_file.name, original_pdf_name)
            download = self.client.get(
                reverse('admin:main_app_admissionapplication_download_pdf', args=[application.pk])
            )
            downloaded_pdf = b''.join(download.streaming_content)
            download.close()
            self.assertEqual(download.status_code, 200)
            self.assertEqual(download['Content-Type'], 'application/pdf')
            self.assertIn('test-student-class-6-2027.pdf', download['Content-Disposition'])
            self.assertTrue(downloaded_pdf.startswith(b'%PDF-'))
            page_count = len(re.findall(rb'/Type\s*/Page\b', downloaded_pdf))
            self.assertGreaterEqual(page_count, 2)
            self.assertEqual(photo['Content-Type'], 'image/jpeg')
            self.assertTrue(photo_content)

            application.pdf_file.delete(save=True)
            application.pdf_file.save(
                'admission-application-old-layout.pdf',
                SimpleUploadedFile(
                    'admission-application-old-layout.pdf',
                    b'%PDF-obsolete',
                    content_type='application/pdf',
                ),
                save=True,
            )
            upgraded = self.client.get(
                reverse('admin:main_app_admissionapplication_download_pdf', args=[application.pk])
            )
            upgraded_pdf = b''.join(upgraded.streaming_content)
            upgraded.close()
            application.refresh_from_db()
            self.assertTrue(upgraded_pdf.startswith(b'%PDF-'))
            self.assertTrue(application.pdf_file.name.rsplit('/', 1)[-1].startswith('admission-application-v16-'))

            application.pdf_file.delete(save=True)
            application.student_photo.delete(save=True)
            missing_photo = self.client.get(
                reverse('admin:main_app_admissionapplication_student_photo', args=[application.pk])
            )
            self.assertEqual(missing_photo.status_code, 404)
            regenerated = self.client.get(
                reverse('admin:main_app_admissionapplication_download_pdf', args=[application.pk])
            )
            regenerated_pdf = b''.join(regenerated.streaming_content)
            regenerated.close()
            application.refresh_from_db()
            self.assertEqual(regenerated.status_code, 200)
            self.assertTrue(regenerated_pdf.startswith(b'%PDF-'))
            self.assertTrue(application.pdf_file.storage.exists(application.pdf_file.name))

            status_response = self.client.post(
                reverse('admission_status_lookup'),
                {'application_id': application.application_id, 'email': application.email},
            )
            self.assertContains(status_response, application.application_id)
            self.assertContains(status_response, 'ভর্তি অনুমোদিত')
            self.assertContains(status_response, 'result-grid')
            self.assertContains(status_response, 'আবেদনের বর্তমান অবস্থা')
            self.assertContains(status_response, reverse('admission_status_pdf'))
            self.assertContains(status_response, 'Save as PDF')
            mobile_status_response = self.client.post(
                reverse('admission_status_lookup'),
                {'search_value': '01714939122'},
            )
            self.assertContains(mobile_status_response, application.application_id)
            printable_status = self.client.get(reverse('admission_status_pdf'))
            self.assertEqual(printable_status.status_code, 200)
            self.assertEqual(printable_status['Content-Type'], 'text/html; charset=utf-8')
            self.assertContains(printable_status, 'প্রিন্ট / PDF হিসেবে সংরক্ষণ')
            self.assertContains(printable_status, application.application_id)
            status_pdf_download = self.client.get(
                reverse('admission_status_pdf'),
                {'download': '1'},
            )
            self.assertEqual(status_pdf_download['Content-Type'], 'text/html; charset=utf-8')
            self.assertContains(status_pdf_download, 'প্রিন্ট / PDF হিসেবে সংরক্ষণ')
            private_status_response = self.client.post(
                reverse('admission_status_lookup'),
                {'application_id': application.application_id, 'email': 'wrong@example.com'},
            )
            self.assertContains(private_status_response, 'আবেদন পাওয়া যায়নি')
            self.assertNotContains(private_status_response, 'ভর্তি অনুমোদিত')
            self.assertEqual(self.client.get(reverse('admission_status_pdf')).status_code, 404)


class MediaServingTests(SimpleTestCase):
    def test_media_files_are_served_from_media_root(self):
        media_root = os.path.join(os.getcwd(), 'media')
        media_path = os.path.join(media_root, 'gallery', 'photos')
        os.makedirs(media_path, exist_ok=True)
        image_path = os.path.join(media_path, 'example.jpg')
        with open(image_path, 'wb') as fh:
            fh.write(b'fake-image-data')

        try:
            response = self.client.get('/media/gallery/photos/example.jpg')
        finally:
            if os.path.exists(image_path):
                try:
                    os.remove(image_path)
                except PermissionError:
                    pass

        self.assertEqual(response.status_code, 200)
        self.assertEqual(b''.join(response.streaming_content), b'fake-image-data')


class GalleryAdminTests(TestCase):
    def test_admin_can_save_gallery_category_with_uploaded_images(self):
        user = get_user_model().objects.create_superuser('gallery_admin', 'gallery@example.com', 'secret123')
        self.client.force_login(user)

        cover_image = BytesIO()
        Image.new('RGB', (20, 20), color='green').save(cover_image, format='JPEG')
        cover_image.seek(0)

        inline_image = BytesIO()
        Image.new('RGB', (20, 20), color='red').save(inline_image, format='JPEG')
        inline_image.seek(0)

        response = self.client.post(
            reverse('admin:main_app_gallerycategory_add'),
            data={'name': 'Summer Fair'},
            files={
                'cover_image': SimpleUploadedFile('cover.jpg', cover_image.getvalue(), content_type='image/jpeg'),
                'gallery_images': SimpleUploadedFile('gallery-1.jpg', inline_image.getvalue(), content_type='image/jpeg'),
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)
        category = GalleryCategory.objects.filter(name='Summer Fair').first()
        self.assertIsNotNone(category)
        self.assertTrue(GalleryImage.objects.filter(category=category).exists())


class CommitteePageTests(TestCase):
    def test_committee_page_shows_fixed_categories_and_member_details(self):
        CommitteeMember.objects.create(
            category='PRESIDENT',
            name='কমিটির সভাপতি',
            designation='সভাপতি',
            phone='01700000000',
            about='সভাপতি সম্পর্কে তথ্য',
        )

        response = self.client.get(reverse('committee_page'))

        self.assertEqual(response.status_code, 200)
        for _, category_name in CommitteeMember.CATEGORY_CHOICES:
            self.assertContains(response, category_name)
        self.assertContains(response, 'কমিটির সভাপতি')
        self.assertContains(response, '01700000000')
        self.assertContains(response, 'সভাপতি সম্পর্কে তথ্য')

    def test_committee_members_have_a_separate_admin_entry(self):
        user = get_user_model().objects.create_superuser('committee_admin', 'committee@example.com', 'secret123')
        self.client.force_login(user)

        response = self.client.get(reverse('admin:main_app_committeemember_add'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="category"')
        self.assertContains(response, 'name="name"')
        self.assertContains(response, 'name="designation"')
        self.assertContains(response, 'name="phone"')
        self.assertContains(response, 'name="about"')
        self.assertContains(response, 'name="image"')
        for _, category_name in CommitteeMember.CATEGORY_CHOICES:
            self.assertContains(response, category_name)

    def test_admin_can_upload_committee_member_photo_and_details(self):
        user = get_user_model().objects.create_superuser('committee_uploader', 'uploader@example.com', 'secret123')
        self.client.force_login(user)
        image_buffer = BytesIO()
        Image.new('RGB', (20, 20), color='blue').save(image_buffer, format='JPEG')
        uploaded_image = SimpleUploadedFile('member.jpg', image_buffer.getvalue(), content_type='image/jpeg')

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                response = self.client.post(
                    reverse('admin:main_app_committeemember_add'),
                    data={
                        'category': 'PRESIDENT',
                        'name': 'আপলোড করা সদস্য',
                        'designation': 'সভাপতি',
                        'phone': '01800000000',
                        'about': 'কমিটির সদস্যের পরিচিতি',
                        'order': '0',
                        'image': uploaded_image,
                    },
                    follow=True,
                )

                self.assertEqual(response.status_code, 200)
                member = CommitteeMember.objects.get(name='আপলোড করা সদস্য')
                self.assertEqual(member.phone, '01800000000')
                self.assertEqual(member.about, 'কমিটির সদস্যের পরিচিতি')
                self.assertTrue(member.image.storage.exists(member.image.name))


class LeadershipProfileFormTests(TestCase):
    def test_designation_defaults_from_profile_type_but_allows_override(self):
        image_buffer = BytesIO()
        Image.new('RGB', (20, 20), color='purple').save(image_buffer, format='JPEG')
        upload = SimpleUploadedFile('leader.jpg', image_buffer.getvalue(), content_type='image/jpeg')

        form = LeadershipProfileForm(
            data={
                'profile_type': 'HEADMASTER',
                'name': 'প্রধান শিক্ষক',
                'designation': '',
                'caption': 'শুভেচ্ছা',
            },
            files={'image': upload},
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['designation'], 'প্রধান শিক্ষক')

        override_form = LeadershipProfileForm(
            data={
                'profile_type': 'PRESIDENT',
                'name': 'সভাপতি',
                'designation': 'ব্যক্তিগত পদবি',
                'caption': 'সদয়',
            },
            files={'image': upload},
        )

        self.assertTrue(override_form.is_valid(), override_form.errors)
        self.assertEqual(override_form.cleaned_data['designation'], 'ব্যক্তিগত পদবি')


class NoticeLinkTests(TestCase):
    def setUp(self):
        media_directory = tempfile.TemporaryDirectory()
        self.addCleanup(media_directory.cleanup)
        media_settings = override_settings(MEDIA_ROOT=media_directory.name)
        media_settings.enable()
        self.addCleanup(media_settings.disable)

    def create_notice(self, **kwargs):
        title = kwargs.pop('title', 'গুরুত্বপূর্ণ নোটিশ')
        kwargs.setdefault('show_on_ticker', True)
        return Notice.objects.create(
            title=title,
            description='নোটিশের বিস্তারিত',
            file=SimpleUploadedFile('notice.pdf', b'%PDF-1.4 test notice'),
            **kwargs,
        )

    def test_ticker_notice_title_links_to_its_detail_page(self):
        notice = self.create_notice()

        response = self.client.get(reverse('all_notices'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            f'href="{reverse("notice_detail", args=[notice.pk])}">{notice.title}</a>',
        )
        self.assertContains(response, 'top: var(--news-ticker-sticky-top, 0px);')
        self.assertContains(response, 'ticker.style.setProperty')

    def test_notice_detail_shows_download_link_and_file(self):
        notice = self.create_notice()

        response = self.client.get(reverse('notice_detail', args=[notice.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, notice.title)
        self.assertContains(response, notice.description)
        self.assertContains(
            response,
            f'href="{reverse("notice_download", args=[notice.pk])}"',
        )
        self.assertContains(
            response,
            f'src="{reverse("notice_preview", args=[notice.pk])}"',
        )
        self.assertContains(response, 'css/public-site-theme.css')
        self.assertContains(response, 'js/public-nav-active.js')

    def test_notice_download_returns_file_as_attachment(self):
        notice = self.create_notice()

        response = self.client.get(reverse('notice_download', args=[notice.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertIn('attachment', response['Content-Disposition'])
        self.assertIn('notice.pdf', response['Content-Disposition'])
        downloaded_content = b''.join(response.streaming_content)
        response.close()
        self.assertEqual(downloaded_content, b'%PDF-1.4 test notice')

    def test_uploaded_public_pdfs_download_as_attachments(self):
        routine = ExamRoutine.objects.create(
            title='Class 10 Routine',
            target_class='10',
            pdf_file=SimpleUploadedFile('routine.pdf', b'%PDF-1.4 routine'),
        )
        corner = StudentCornerData.objects.create(
            title='Student Syllabus',
            category='SYLLABUS',
            pdf_file=SimpleUploadedFile('syllabus.pdf', b'%PDF-1.4 syllabus'),
        )
        admission = AdmissionInfo.objects.create(
            title='Admission Form',
            category='form',
            pdf_file=SimpleUploadedFile('admission.pdf', b'%PDF-1.4 admission'),
        )
        result = ResultData.objects.create(
            title='SSC Result',
            category='public',
            file=SimpleUploadedFile('result.pdf', b'%PDF-1.4 result'),
        )

        cases = (
            ('exam_routine_download', routine.pk, 'routine.pdf', b'%PDF-1.4 routine'),
            ('student_corner_pdf_download', corner.pk, 'syllabus.pdf', b'%PDF-1.4 syllabus'),
            ('admission_pdf_download', admission.pk, 'admission.pdf', b'%PDF-1.4 admission'),
            ('result_pdf_download', result.pk, 'result.pdf', b'%PDF-1.4 result'),
        )

        for url_name, object_id, filename, content in cases:
            with self.subTest(url_name=url_name):
                response = self.client.get(reverse(url_name, args=[object_id]))
                self.assertEqual(response.status_code, 200)
                self.assertIn('attachment', response['Content-Disposition'])
                self.assertIn(filename, response['Content-Disposition'])
                self.assertEqual(response['Accept-Ranges'], 'bytes')
                self.assertEqual(response['Cache-Control'], 'public, max-age=86400')
                self.assertGreater(int(response['Content-Length']), 0)
                content_downloaded = b''.join(response.streaming_content)
                response.close()
                self.assertEqual(content_downloaded, content)

    def test_inactive_notice_is_not_publicly_accessible(self):
        notice = self.create_notice(is_active=False)

        response = self.client.get(reverse('notice_detail', args=[notice.pk]))

        self.assertEqual(response.status_code, 404)

    def test_admin_can_select_new_notice_flag(self):
        user = get_user_model().objects.create_superuser('notice_admin', 'notice@example.com', 'secret123')
        self.client.force_login(user)

        response = self.client.get(reverse('admin:main_app_notice_add'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="is_new"')
        self.assertContains(response, 'নতুন নোটিশ?')

    def test_homepage_shows_new_badge_for_marked_dashboard_notices(self):
        self.create_notice(title='নতুন নোটিশ', show_on_dashboard=True, is_new=True, show_on_ticker=False)
        self.create_notice(title='সাধারণ নোটিশ', show_on_dashboard=True, is_new=False, show_on_ticker=False)
        self.create_notice(title='বোর্ডে দেখাবে না', show_on_dashboard=False, is_new=True, show_on_ticker=False)

        response = self.client.get(reverse('home'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'নতুন নোটিশ')
        self.assertContains(response, 'সাধারণ নোটিশ')
        self.assertNotContains(response, 'বোর্ডে দেখাবে না')
        self.assertEqual(response.content.decode().count('NEW</span>'), 1)

    def test_homepage_slider_uses_translucent_highlight_caption_style(self):
        response = self.client.get(reverse('home'))

        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn('.gallery-overlay-title', content)
        self.assertIn('width: fit-content', content)
        self.assertIn('transform: translateX(-50%)', content)
        self.assertIn('.slider-caption-accent', content)
        self.assertIn('renderCaptionText', content)

    def test_homepage_clock_uses_twelve_hour_time_with_period(self):
        response = self.client.get(reverse('home'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "now.getHours() % 12 || 12")
        self.assertContains(response, "now.getHours() < 12 ? 'AM' : 'PM'")
        self.assertContains(response, "${hours}:${minutes}:${seconds} ${period}")

    def test_homepage_keeps_notice_board_compact_without_blank_space(self):
        for number in range(10):
            self.create_notice(
                title=f'বোর্ড নোটিশ {number + 1}',
                show_on_dashboard=True,
                show_on_ticker=False,
            )

        response = self.client.get(reverse('home'))
        content = response.content.decode()

        self.assertEqual(response.status_code, 200)
        self.assertNotIn('notice-rows-viewport is-scrolling', content)
        self.assertLessEqual(content.count('class="notice-row notice-row-plain"'), 7)
        self.assertIn('.notice-table thead th:nth-child(2) { text-align: center; }', content)

    def test_seven_homepage_items_fit_without_scrolling(self):
        for number in range(7):
            self.create_notice(
                title=f'বোর্ড নোটিশ {number + 1}',
                show_on_dashboard=True,
                show_on_ticker=False,
            )

        response = self.client.get(reverse('home'))
        content = response.content.decode()

        self.assertEqual(response.status_code, 200)
        self.assertNotIn('notice-rows-viewport is-scrolling', content)
        self.assertLessEqual(content.count('class="notice-row notice-row-plain"'), 7)


class WebsiteAdminPanelTests(TestCase):
    def setUp(self):
        media_directory = tempfile.TemporaryDirectory()
        self.addCleanup(media_directory.cleanup)
        media_settings = override_settings(MEDIA_ROOT=media_directory.name)
        media_settings.enable()
        self.addCleanup(media_settings.disable)

    def login_to_panel(self, user):
        self.client.force_login(user)
        session = self.client.session
        session['website_admin_authenticated'] = True
        session.save()

    def create_staff_with_notice_add_permission(self):
        user = get_user_model().objects.create_user(
            username='content-editor',
            password='secret123',
            is_staff=True,
        )
        permission = Permission.objects.get(
            content_type__app_label='main_app',
            codename='add_notice',
        )
        user.user_permissions.add(permission)
        return user

    def create_portal_teacher_user(self, username='teacher-access'):
        user = get_user_model().objects.create_user(
            username=username,
            password='secret123',
            first_name='Portal',
            last_name='Teacher',
        )
        PortalTeacher.objects.create(
            user=user,
            teacher_id=f'T-{username}',
            teacher_name='Portal Teacher',
            designation='Assistant Teacher',
            mobile='01700000000',
            email=f'{username}@example.com',
            teacher_img='teachers/access-test.png',
            assigned_class='8',
        )
        return user

    def make_panel_image_upload(self, name, color='green'):
        image_buffer = BytesIO()
        Image.new('RGB', (40, 30), color=color).save(image_buffer, format='JPEG')
        return SimpleUploadedFile(name, image_buffer.getvalue(), content_type='image/jpeg')

    def test_homepage_admin_panel_link_opens_staff_dashboard(self):
        user = self.create_staff_with_notice_add_permission()
        self.client.force_login(user)

        homepage = self.client.get(reverse('home'))
        login_page = self.client.get(reverse('website_admin_login'))
        panel_response = self.client.get(reverse('website_admin_panel'))

        self.assertContains(homepage, reverse('website_admin_login'))
        self.assertEqual(login_page.status_code, 200)
        self.assertContains(login_page, 'Admin login')
        self.assertRedirects(
            panel_response,
            f'{reverse("website_admin_login")}?next={reverse("website_admin_panel")}',
            fetch_redirect_response=False,
        )

        response = self.client.post(reverse('website_admin_login'), {
            'username': 'content-editor',
            'password': 'secret123',
        })
        self.assertRedirects(response, reverse('website_admin_panel'), fetch_redirect_response=False)
        panel = self.client.get(reverse('website_admin_panel'))
        self.assertEqual(panel.status_code, 200)
        self.assertContains(panel, 'নোটিশ আপলোড')
        self.assertContains(panel, 'id="ap-menu-toggle"')
        self.assertContains(panel, 'class="ap-footer"')
        self.assertContains(panel, f'action="{reverse("website_admin_logout")}"')
        self.assertContains(panel, 'Add new')
        self.assertNotContains(panel, reverse(
            'website_admin_model_add',
            kwargs={'app_label': 'main_app', 'model_name': 'admissionapplysettings'},
        ))

    def test_custom_admin_logout_requires_post_and_ends_the_session(self):
        user = self.create_staff_with_notice_add_permission()
        self.login_to_panel(user)
        logout_url = reverse('website_admin_logout')

        dashboard = self.client.get(reverse('website_admin_panel'))
        self.assertContains(dashboard, 'Logout')

        get_response = self.client.get(logout_url)
        self.assertEqual(get_response.status_code, 405)
        self.assertIn('_auth_user_id', self.client.session)

        post_response = self.client.post(logout_url)

        self.assertRedirects(post_response, reverse('website_admin_login'))
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_dashboard_lists_allowed_content_and_student_add_models(self):
        manager = get_user_model().objects.create_superuser(
            'upload-scope-admin',
            'upload-scope@example.com',
            'secret123',
        )
        self.login_to_panel(manager)

        response = self.client.get(reverse('website_admin_panel'))

        self.assertEqual(response.status_code, 200)
        actual_model_names = {
            model['model_name']
            for section in response.context['sections']
            for model in section['models']
        }
        self.assertSetEqual(actual_model_names, {
            'notice',
            'slider',
            'entrypopupimage',
            'gallerycategory',
            'examroutine',
            'studentcornerdata',
            'admissioninfo',
            'resultdata',
            'student',
        })
        self.assertContains(response, 'PDF আপলোড')
        self.assertNotContains(response, 'গ্যালারি ছবিসমূহ')
        self.assertNotContains(response, 'Ticker news')
        self.assertNotContains(response, 'বিদ্যালয় পরিচিতি')

    def test_custom_panel_blocks_non_upload_model_routes(self):
        manager = get_user_model().objects.create_superuser(
            'upload-route-admin',
            'upload-route@example.com',
            'secret123',
        )
        self.login_to_panel(manager)

        response = self.client.get(reverse(
            'website_admin_model_add',
            kwargs={'app_label': 'main_app', 'model_name': 'schoolinfo'},
        ))

        self.assertEqual(response.status_code, 404)

    def test_anonymous_user_is_sent_to_custom_admin_login(self):
        response = self.client.get(reverse('website_admin_panel'))

        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('website_admin_login'), response['Location'])

    def test_custom_admin_login_uses_existing_teacher_credentials(self):
        user = self.create_portal_teacher_user('assigned-admin')
        user.is_staff = True
        user.save(update_fields=['is_staff'])
        user.user_permissions.add(Permission.objects.get(
            content_type__app_label='main_app',
            codename='add_notice',
        ))

        login_page = self.client.get(reverse('website_admin_login'))
        self.assertEqual(login_page.status_code, 200)
        self.assertContains(login_page, 'Admin login')
        self.assertNotContains(login_page, 'Teacher portal-এর একই username ও password')
        self.assertNotContains(login_page, 'superuser-কে model permission দিতে বলুন')
        self.assertNotContains(login_page, 'Teacher Login Portal')

        response = self.client.post(reverse('website_admin_login'), {
            'username': 'assigned-admin',
            'password': 'secret123',
        })

        self.assertRedirects(response, reverse('website_admin_panel'), fetch_redirect_response=False)
        panel = self.client.get(reverse('website_admin_panel'))
        self.assertEqual(panel.status_code, 200)
        self.assertContains(panel, 'নোটিশ আপলোড')

    def test_teacher_without_upload_permission_cannot_sign_in_to_panel(self):
        self.create_portal_teacher_user('unassigned-admin')

        response = self.client.post(reverse('website_admin_login'), {
            'username': 'unassigned-admin',
            'password': 'secret123',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'এই account-এ কোনো upload permission দেওয়া হয়নি')
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_staff_without_upload_permissions_cannot_sign_in_to_panel(self):
        get_user_model().objects.create_user(
            username='limited-staff',
            password='secret123',
            is_staff=True,
        )

        response = self.client.post(reverse('website_admin_login'), {
            'username': 'limited-staff',
            'password': 'secret123',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'এই account-এ কোনো upload permission দেওয়া হয়নি')
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_revoking_upload_permissions_ends_existing_panel_access(self):
        user = self.create_staff_with_notice_add_permission()
        self.client.post(reverse('website_admin_login'), {
            'username': user.username,
            'password': 'secret123',
        })
        self.assertIn('website_admin_authenticated', self.client.session)

        user.user_permissions.clear()
        response = self.client.get(reverse('website_admin_panel'))

        self.assertRedirects(
            response,
            f'{reverse("website_admin_login")}?permission=missing',
            fetch_redirect_response=False,
        )
        self.assertNotIn('website_admin_authenticated', self.client.session)
        login_page = self.client.get(response['Location'])
        self.assertContains(login_page, 'এই account-এ কোনো upload permission দেওয়া হয়নি')

    def test_only_superuser_can_open_upload_permission_admin(self):
        user = self.create_staff_with_notice_add_permission()
        self.login_to_panel(user)

        response = self.client.get(reverse('admin_upload_permission_list'))

        self.assertEqual(response.status_code, 403)
        admin_index = self.client.get(reverse('admin:index'))
        self.assertNotContains(admin_index, reverse('admin_upload_permission_list'))
        dashboard = self.client.get(reverse('website_admin_panel'))
        self.assertNotContains(dashboard, reverse('admin_upload_permission_list'))

        manager = get_user_model().objects.create_superuser(
            'upload-permission-sidebar-admin',
            'upload-permission-sidebar@example.com',
            'secret123',
        )
        self.login_to_panel(manager)
        admin_index = self.client.get(reverse('admin:index'))
        self.assertContains(admin_index, 'Filter navigation items')
        self.assertTrue(admin_index.context['user'].is_superuser)
        self.assertContains(admin_index, 'Upload permission')
        self.assertContains(admin_index, reverse('admin_upload_permission_list'))

    def test_superuser_can_assign_and_revoke_model_permissions_for_teacher(self):
        target_user = self.create_portal_teacher_user()
        unrelated_permission = Permission.objects.get(
            content_type__app_label='main_app',
            codename='change_schoolinfo',
        )
        direct_delete_permission = Permission.objects.get(
            content_type__app_label='main_app',
            codename='delete_notice',
        )
        target_user.user_permissions.add(unrelated_permission)
        target_user.user_permissions.add(direct_delete_permission)
        manager = get_user_model().objects.create_superuser(
            'access-manager',
            'access-manager@example.com',
            'secret123',
        )
        self.login_to_panel(manager)
        access_url = reverse('admin_upload_permission_edit', args=(target_user.pk,))

        staff_list = self.client.get(reverse('admin_upload_permission_list'))
        self.assertEqual(staff_list.status_code, 200)
        self.assertContains(staff_list, 'Portal Teacher')
        self.assertContains(staff_list, 'Set permissions')
        self.assertContains(staff_list, reverse('admin_upload_permission_edit', args=(target_user.pk,)))

        response = self.client.get(access_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Portal Teacher')
        self.assertContains(response, 'নোটিশ বোর্ড')
        self.assertTrue(response.context['sections'])
        self.assertContains(response, 'PDF আপলোড')
        school_permission = Permission.objects.get(
            content_type__app_label='main_app',
            codename='change_schoolinfo',
        )
        self.assertNotContains(response, f'name="permissions" value="{school_permission.pk}"')
        self.assertNotContains(response, 'মুছে ফেলতে পারবে')

        save_response = self.client.post(access_url, {
            'permissions': [
                Permission.objects.get(
                    content_type__app_label='main_app',
                    codename='view_notice',
                ).pk,
                Permission.objects.get(
                    content_type__app_label='main_app',
                    codename='add_notice',
                ).pk,
            ],
        })
        self.assertEqual(save_response.status_code, 302)
        target_user = get_user_model().objects.get(pk=target_user.pk)
        self.assertTrue(target_user.is_staff)
        self.assertTrue(target_user.has_perm('main_app.view_notice'))
        self.assertTrue(target_user.has_perm('main_app.add_notice'))
        self.assertFalse(target_user.has_perm('main_app.delete_notice'))
        self.assertTrue(target_user.has_perm('main_app.change_schoolinfo'))
        self.assertTrue(target_user.user_permissions.filter(pk=unrelated_permission.pk).exists())
        self.assertFalse(target_user.has_perm('main_app.change_notice'))

        revoke_response = self.client.post(access_url, {'permissions': []})
        self.assertEqual(revoke_response.status_code, 302)
        target_user = get_user_model().objects.get(pk=target_user.pk)
        self.assertFalse(target_user.has_perm('main_app.view_notice'))
        self.assertFalse(target_user.has_perm('main_app.add_notice'))
        self.assertTrue(target_user.has_perm('main_app.change_schoolinfo'))
        self.assertTrue(target_user.is_staff)
        self.assertTrue(target_user.user_permissions.filter(pk=unrelated_permission.pk).exists())

    def test_headmaster_can_assign_admission_permissions_to_teacher(self):
        target_user = self.create_portal_teacher_user('admission-permission-teacher')
        manager = get_user_model().objects.create_superuser(
            'admission-manager',
            'admission-manager@example.com',
            'secret123',
        )
        self.login_to_panel(manager)
        access_url = reverse('admin_upload_permission_edit', args=(target_user.pk,))

        permission_page = self.client.get(access_url)
        admission_row = next(
            row
            for section in permission_page.context['sections']
            for row in section['models']
            if row['model_name'] == 'admissionapplication'
        )
        permissions_by_action = {
            permission['action']: permission
            for permission in admission_row['permissions']
        }
        view_permission = Permission.objects.get(
            content_type__app_label='main_app',
            codename='view_admissionapplication',
        )
        change_permission = Permission.objects.get(
            content_type__app_label='main_app',
            codename='change_admissionapplication',
        )
        save_response = self.client.post(access_url, {
            'permissions': [view_permission.pk, change_permission.pk],
        })
        self.assertEqual(save_response.status_code, 302)
        target_user.refresh_from_db()
        self.assertTrue(target_user.has_perm('main_app.view_admissionapplication'))
        self.assertTrue(target_user.has_perm('main_app.change_admissionapplication'))
        dashboard = self.client.get(reverse('website_admin_panel'))
        self.assertContains(dashboard, 'ভর্তি আবেদনসমূহ দেখুন')
        self.assertContains(dashboard, 'ভর্তি ব্যবস্থাপনা')

    def test_headmaster_dashboard_shows_admission_card_without_extra_permission(self):
        headmaster = self.create_portal_teacher_user('headmaster-dashboard')
        headmaster.teacher.designation = 'Headmaster'
        headmaster.teacher.save(update_fields=['designation'])
        headmaster.is_staff = True
        headmaster.save(update_fields=['is_staff'])
        self.login_to_panel(headmaster)

        dashboard = self.client.get(reverse('website_admin_panel'))
        self.assertContains(dashboard, 'ভর্তি আবেদনসমূহ')
        self.assertContains(dashboard, 'সব আবেদন দেখুন')
        admission_list = self.client.get(
            reverse('website_admin_model_list', args=('main_app', 'admissionapplication'))
        )
        self.assertEqual(admission_list.status_code, 200)

    def test_staff_can_add_students_only_when_django_permission_is_assigned(self):
        target_user = self.create_portal_teacher_user('student-add-permission-teacher')
        manager = get_user_model().objects.create_superuser(
            'student-add-permission-manager',
            'student-add-permission-manager@example.com',
            'secret123',
        )
        self.login_to_panel(manager)
        access_url = reverse('admin_upload_permission_edit', args=(target_user.pk,))
        student_add_permission = Permission.objects.get(
            content_type__app_label='students',
            codename='add_student',
        )

        permission_page = self.client.get(access_url)

        self.assertEqual(permission_page.status_code, 200)
        student_section = next(
            section for section in permission_page.context['sections']
            if section['label'] == 'শিক্ষার্থী যোগ'
        )
        student_permission_row = student_section['models'][0]
        self.assertEqual(student_permission_row['label'], 'শিক্ষার্থী যোগ')
        permissions_by_action = {
            permission['action']: permission
            for permission in student_permission_row['permissions']
        }
        self.assertTrue(permissions_by_action['add']['enabled'])
        self.assertFalse(permissions_by_action['view']['enabled'])
        self.assertFalse(permissions_by_action['change']['enabled'])

        save_response = self.client.post(access_url, {
            'permissions': [student_add_permission.pk],
        })
        self.assertEqual(save_response.status_code, 302)
        target_user = get_user_model().objects.get(pk=target_user.pk)
        self.assertTrue(target_user.has_perm('students.add_student'))
        self.assertFalse(target_user.has_perm('students.view_student'))
        self.assertFalse(target_user.has_perm('students.change_student'))
        self.assertFalse(target_user.has_perm('students.delete_student'))

        self.login_to_panel(target_user)
        dashboard = self.client.get(reverse('website_admin_panel'))
        self.assertEqual(dashboard.status_code, 200)
        student_models = [
            model
            for section in dashboard.context['sections']
            for model in section['models']
            if model['model_name'] == 'student'
        ]
        self.assertEqual(len(student_models), 1)
        self.assertTrue(student_models[0]['can_add'])
        self.assertFalse(student_models[0]['can_view'])
        self.assertFalse(student_models[0]['can_change'])
        self.assertContains(dashboard, 'শিক্ষার্থী যোগ করুন')
        list_url = reverse(
            'website_admin_model_list',
            kwargs={'app_label': 'students', 'model_name': 'student'},
        )
        self.assertNotContains(dashboard, f'href="{list_url}"')

        add_url = reverse(
            'website_admin_model_add',
            kwargs={'app_label': 'students', 'model_name': 'student'},
        )
        add_page = self.client.get(add_url)
        self.assertEqual(add_page.status_code, 200)
        self.assertContains(add_page, 'name="full_name"')
        self.assertContains(add_page, 'name="new_password"')

        create_response = self.client.post(add_url, {
            'photo': self.make_panel_image_upload('panel-student.jpg'),
            'full_name': 'Panel Student',
            'father_name': 'Student Father',
            'mother_name': 'Student Mother',
            'student_id': '',
            'gender': 'Male',
            'date_of_birth': '2010-03-04',
            'blood_group': '',
            'current_class': '6',
            'class_roll': '15',
            'old_student_year': '',
            'shift': 'Day',
            'mobile_num': '01700000000',
            'group': '',
            'religion': 'Islam',
            'user': '',
            'generated_password': '',
            'login_enabled': 'on',
            'new_password': '12345678',
        })
        self.assertRedirects(create_response, reverse('website_admin_panel'))
        student = Student.objects.get(full_name='Panel Student')
        self.assertEqual(len(student.student_id), 7)
        self.assertTrue(student.user.check_password('12345678'))

        self.assertEqual(self.client.get(list_url).status_code, 404)
        self.assertEqual(self.client.get(reverse(
            'website_admin_model_change',
            kwargs={
                'app_label': 'students',
                'model_name': 'student',
                'object_id': student.pk,
            },
        )).status_code, 404)
        self.assertEqual(self.client.get(reverse(
            'website_admin_model_delete',
            kwargs={
                'app_label': 'students',
                'model_name': 'student',
                'object_id': student.pk,
            },
        )).status_code, 404)

    def test_gallery_category_permission_includes_gallery_image_management(self):
        target_user = self.create_portal_teacher_user('gallery-permission-teacher')
        manager = get_user_model().objects.create_superuser(
            'gallery-permission-manager',
            'gallery-permission-manager@example.com',
            'secret123',
        )
        self.login_to_panel(manager)
        access_url = reverse('admin_upload_permission_edit', args=(target_user.pk,))
        category_add_permission = Permission.objects.get(
            content_type__app_label='main_app',
            codename='add_gallerycategory',
        )
        category_change_permission = Permission.objects.get(
            content_type__app_label='main_app',
            codename='change_gallerycategory',
        )
        permission_page = self.client.get(access_url)

        self.assertEqual(permission_page.status_code, 200)
        self.assertContains(permission_page, 'গ্যালারি ইভেন্ট/ফোল্ডার (ছবিসহ)')
        permission_labels = [
            model['label']
            for section in permission_page.context['sections']
            for model in section['models']
        ]
        self.assertNotIn('গ্যালারি ছবিসমূহ', permission_labels)
        save_response = self.client.post(access_url, {
            'permissions': [category_add_permission.pk],
        })
        self.assertEqual(save_response.status_code, 302)
        target_user = get_user_model().objects.get(pk=target_user.pk)
        self.assertTrue(target_user.has_perm('main_app.add_gallerycategory'))
        self.assertTrue(target_user.has_perm('main_app.add_galleryimage'))
        self.assertFalse(target_user.has_perm('main_app.change_galleryimage'))

        save_response = self.client.post(access_url, {
            'permissions': [
                category_add_permission.pk,
                category_change_permission.pk,
            ],
        })
        self.assertEqual(save_response.status_code, 302)
        target_user = get_user_model().objects.get(pk=target_user.pk)
        self.assertTrue(target_user.has_perm('main_app.change_gallerycategory'))
        self.assertTrue(target_user.has_perm('main_app.change_galleryimage'))

        self.login_to_panel(target_user)
        dashboard = self.client.get(reverse('website_admin_panel'))
        self.assertEqual(dashboard.status_code, 200)
        self.assertEqual(
            [model['model_name'] for section in dashboard.context['sections'] for model in section['models']],
            ['gallerycategory'],
        )
        category_add_page = self.client.get(reverse(
            'website_admin_model_add',
            kwargs={'app_label': 'main_app', 'model_name': 'gallerycategory'},
        ))
        self.assertEqual(category_add_page.status_code, 200)
        self.assertContains(category_add_page, 'name="images-TOTAL_FORMS"')

    def test_group_granted_permissions_are_marked_and_preserved(self):
        target_user = self.create_portal_teacher_user('group-teacher')
        permission = Permission.objects.get(
            content_type__app_label='main_app',
            codename='view_notice',
        )
        group = Group.objects.create(name='Notice Viewers')
        group.permissions.add(permission)
        group.permissions.add(Permission.objects.get(
            content_type__app_label='main_app',
            codename='delete_notice',
        ))
        target_user.groups.add(group)
        manager = get_user_model().objects.create_superuser(
            'group-access-manager',
            'group-manager@example.com',
            'secret123',
        )
        self.login_to_panel(manager)
        access_url = reverse('admin_upload_permission_edit', args=(target_user.pk,))

        response = self.client.get(access_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Group permission')
        self.assertTrue(response.context['has_inherited_delete_permissions'])
        self.assertNotContains(response, 'মুছে ফেলতে পারবে')

        save_response = self.client.post(access_url, {'permissions': []})

        self.assertEqual(save_response.status_code, 302)
        target_user.refresh_from_db()
        self.assertTrue(target_user.has_perm('main_app.view_notice'))
        self.assertTrue(target_user.has_perm('main_app.delete_notice'))
        self.assertTrue(target_user.is_staff)

    def test_notice_uploaded_through_custom_panel_is_published_on_homepage(self):
        user = self.create_staff_with_notice_add_permission()
        self.login_to_panel(user)
        add_url = reverse(
            'website_admin_model_add',
            kwargs={'app_label': 'main_app', 'model_name': 'notice'},
        )

        response = self.client.post(add_url, {
            'title': 'Custom Panel Notice',
            'description': 'Uploaded using the custom staff panel.',
            'file': SimpleUploadedFile(
                'custom-panel-notice.pdf',
                b'%PDF-1.4 custom panel notice',
                content_type='application/pdf',
            ),
            'show_on_dashboard': 'on',
            'show_on_ticker': 'on',
            'is_new': 'on',
            'is_active': 'on',
        })

        self.assertEqual(response.status_code, 302)
        self.assertTrue(Notice.objects.filter(title='Custom Panel Notice', show_on_dashboard=True).exists())
        homepage = self.client.get(reverse('home'))
        self.assertContains(homepage, 'Custom Panel Notice')

    def test_superuser_can_list_edit_and_delete_notice(self):
        user = get_user_model().objects.create_superuser(
            'custom-panel-admin',
            'panel-admin@example.com',
            'secret123',
        )
        self.login_to_panel(user)
        notice = Notice.objects.create(
            title='Original Panel Notice',
            description='Original description',
            file=SimpleUploadedFile('original.pdf', b'%PDF-1.4 original'),
            show_on_dashboard=True,
        )
        model_params = {'app_label': 'main_app', 'model_name': 'notice'}

        list_response = self.client.get(reverse('website_admin_model_list', kwargs=model_params))
        self.assertEqual(list_response.status_code, 200)
        self.assertContains(list_response, 'Original Panel Notice')

        edit_url = reverse(
            'website_admin_model_change',
            kwargs={**model_params, 'object_id': notice.pk},
        )
        edit_response = self.client.get(edit_url)
        self.assertEqual(edit_response.status_code, 200)
        self.assertContains(edit_response, 'Original Panel Notice')

        update_response = self.client.post(edit_url, {
            'title': 'Updated Panel Notice',
            'description': 'Updated description',
            'show_on_dashboard': 'on',
            'show_on_ticker': 'on',
            'is_new': 'on',
            'is_active': 'on',
        })
        self.assertEqual(update_response.status_code, 302)
        notice.refresh_from_db()
        self.assertEqual(notice.title, 'Updated Panel Notice')

        delete_url = reverse(
            'website_admin_model_delete',
            kwargs={**model_params, 'object_id': notice.pk},
        )
        self.assertEqual(self.client.get(delete_url).status_code, 200)
        delete_response = self.client.post(delete_url)
        self.assertEqual(delete_response.status_code, 302)
        self.assertFalse(Notice.objects.filter(pk=notice.pk).exists())

    def test_gallery_category_form_includes_registered_admin_inline(self):
        user = get_user_model().objects.create_superuser(
            'gallery-panel-admin',
            'gallery-panel@example.com',
            'secret123',
        )
        self.login_to_panel(user)
        add_url = reverse(
            'website_admin_model_add',
            kwargs={'app_label': 'main_app', 'model_name': 'gallerycategory'},
        )

        response = self.client.get(add_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="images-TOTAL_FORMS"')
        self.assertContains(response, 'name="cover_image"')
        self.assertContains(response, 'এই ইভেন্ট/ফোল্ডারের ছবি')
        self.assertNotContains(response, 'গ্যালারি ছবিসমূহ')
        self.assertContains(response, 'Add another')
        self.assertContains(response, '__prefix__')

    def test_gallery_panel_can_upload_more_than_the_initial_inline_rows(self):
        manager = get_user_model().objects.create_superuser(
            'gallery-upload-admin',
            'gallery-upload@example.com',
            'secret123',
        )
        self.login_to_panel(manager)
        add_url = reverse(
            'website_admin_model_add',
            kwargs={'app_label': 'main_app', 'model_name': 'gallerycategory'},
        )
        add_page = self.client.get(add_url)
        inline_formset = add_page.context['inline_formsets'][0]
        data = {
            'name': 'Extended Gallery',
            'cover_image': self.make_panel_image_upload('cover.jpg'),
            'images-TOTAL_FORMS': '6',
            'images-INITIAL_FORMS': '0',
            'images-MIN_NUM_FORMS': '0',
            'images-MAX_NUM_FORMS': '1000',
        }
        for index in range(6):
            inline_form = inline_formset['empty_form']
            for hidden in inline_form.hidden_fields():
                data[hidden.html_name.replace('__prefix__', str(index))] = hidden.value() or ''
            data[f'images-{index}-caption'] = f'Photo {index + 1}'
            data[f'images-{index}-image'] = self.make_panel_image_upload(
                f'gallery-{index + 1}.jpg',
                color='red',
            )

        response = self.client.post(add_url, data)

        self.assertEqual(response.status_code, 302)
        category = GalleryCategory.objects.get(name='Extended Gallery')
        self.assertEqual(category.images.count(), 6)

    def test_welcome_slider_panel_shows_admin_readonly_preview_and_current_file(self):
        manager = get_user_model().objects.create_superuser(
            'welcome-upload-admin',
            'welcome-upload@example.com',
            'secret123',
        )
        self.login_to_panel(manager)
        image = EntryPopupImage.objects.create(
            title='Welcome preview',
            image=self.make_panel_image_upload('welcome-preview.jpg'),
        )
        change_url = reverse(
            'website_admin_model_change',
            kwargs={
                'app_label': 'main_app',
                'model_name': 'entrypopupimage',
                'object_id': image.pk,
            },
        )

        response = self.client.get(change_url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '<img')
        self.assertContains(response, 'Currently:')
        self.assertContains(response, 'welcome-preview.jpg')

    def test_staff_notice_permission_does_not_grant_slider_access(self):
        user = self.create_staff_with_notice_add_permission()
        self.login_to_panel(user)
        slider_add_url = reverse(
            'website_admin_model_add',
            kwargs={'app_label': 'main_app', 'model_name': 'slider'},
        )

        response = self.client.get(slider_add_url)

        self.assertEqual(response.status_code, 403)


class WelcomeSliderTests(TestCase):
    def setUp(self):
        media_directory = tempfile.TemporaryDirectory()
        self.addCleanup(media_directory.cleanup)
        media_settings = override_settings(MEDIA_ROOT=media_directory.name)
        media_settings.enable()
        self.addCleanup(media_settings.disable)

    def make_image(self, name='welcome.jpg', color='purple'):
        image_buffer = BytesIO()
        Image.new('RGB', (40, 30), color=color).save(image_buffer, format='JPEG')
        return SimpleUploadedFile(name, image_buffer.getvalue(), content_type='image/jpeg')

    def test_homepage_only_includes_active_images_in_display_order(self):
        later = EntryPopupImage.objects.create(
            title='দ্বিতীয় ঘোষণা',
            image=self.make_image('second.jpg'),
            order=2,
        )
        inactive = EntryPopupImage.objects.create(
            title='নিষ্ক্রিয় ঘোষণা',
            image=self.make_image('inactive.jpg'),
            is_active=False,
            order=0,
        )
        first = EntryPopupImage.objects.create(
            title='প্রথম ঘোষণা',
            image=self.make_image('first.jpg'),
            order=1,
        )

        response = self.client.get(reverse('home'))
        content = response.content.decode()

        self.assertEqual(response.status_code, 200)
        self.assertLess(content.index(first.image.url), content.index(later.image.url))
        self.assertIn(first.image.url, content)
        self.assertIn(later.image.url, content)
        self.assertNotIn(inactive.image.url, content)
        self.assertIn('.welcome-slider__panel', content)
        self.assertIn("const sessionKey = 'knuWelcomeSliderShown';", content)
        self.assertNotIn('welcome-slider.css', content)
        self.assertNotIn('welcome-slider.js', content)

    def test_homepage_does_not_render_popup_without_active_images(self):
        EntryPopupImage.objects.create(
            title='নিষ্ক্রিয় ঘোষণা',
            image=self.make_image(),
            is_active=False,
        )

        response = self.client.get(reverse('home'))

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'id="welcomeSlider"')

    def test_homepage_stays_available_when_an_uploaded_file_is_missing(self):
        image = EntryPopupImage.objects.create(image=self.make_image())
        image.image.storage.delete(image.image.name)

        response = self.client.get(reverse('home'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="welcomeSlider"')
        self.assertContains(response, image.image.url)

    def test_admin_has_a_separate_welcome_slider_and_image_preview(self):
        image = EntryPopupImage.objects.create(
            title='প্রবেশ বিজ্ঞপ্তি',
            image=self.make_image('notice.jpg'),
        )
        user = get_user_model().objects.create_superuser(
            'welcome_admin',
            'welcome@example.com',
            'secret123',
        )
        self.client.force_login(user)

        response = self.client.get(reverse('admin:main_app_entrypopupimage_changelist'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Welcome Slider')
        self.assertContains(response, image.image.url)
        self.assertContains(response, 'notice.jpg')

    def test_admin_rejects_invalid_image_upload(self):
        user = get_user_model().objects.create_superuser(
            'welcome_upload_admin',
            'welcome-upload@example.com',
            'secret123',
        )
        self.client.force_login(user)

        response = self.client.post(
            reverse('admin:main_app_entrypopupimage_add'),
            data={
                'title': 'ভুল ফাইল',
                'is_active': 'on',
                'order': '0',
                'image': SimpleUploadedFile(
                    'not-an-image.jpg',
                    b'invalid image data',
                    content_type='image/jpeg',
                ),
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(EntryPopupImage.objects.filter(title='ভুল ফাইল').exists())
        self.assertContains(response, 'Upload a valid image')