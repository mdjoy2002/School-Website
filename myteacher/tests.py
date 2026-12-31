from io import BytesIO
import PyPDF2
from decimal import Decimal
from types import SimpleNamespace
import datetime
import tempfile
from urllib.parse import urlsplit
from unittest.mock import patch

from django.contrib.messages.storage.fallback import FallbackStorage
from django.contrib.auth.models import AnonymousUser
from django.contrib.staticfiles import finders
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.signing import TimestampSigner
from django.template.loader import render_to_string
from django.test import RequestFactory, TestCase, override_settings
from django.contrib.auth import get_user_model
from django.urls import reverse
from PIL import Image

from django.contrib import admin

from main_app.models import Notice, SchoolPad, Teacher as SchoolStaffRecord
from main_app.admin import StaffAdminForm
from myteacher.admin import (
    ClassTeacherAccessAdmin,
    ExamRoutineAdminForm,
    StaffAccountAdminForm,
    SubjectAdmin,
    SubjectAdminForm,
    TeacherAdmin,
)
from myteacher.models import (
    ExamRoutine,
    Mark,
    StaffAccount,
    Subject,
    Teacher,
    TeacherClassAssignment,
    TeacherSubjectAssignment,
    Testimonial,
)
from myteacher.views import (
    _get_annual_result_positions,
    _result_ranking_key,
    _result_card_verification_url,
    get_student_result_summary,
    mark_entry_view,
    pisa,
    render_to_pdf,
)
from students.models import (
    ManualASRBatch,
    ManualASRStudent,
    Student,
    StudentPromotionHistory,
    StudentResultPublication,
)


class StaffPortalTests(TestCase):
    @staticmethod
    def staff_image_upload():
        image_buffer = BytesIO()
        Image.new('RGB', (1, 1), color='white').save(image_buffer, format='PNG')
        image_buffer.seek(0)
        return SimpleUploadedFile(
            'staff.png',
            image_buffer.read(),
            content_type='image/png',
        )

    def test_staff_forms_only_offer_staff_designations(self):
        expected_designations = {
            'Office Assistant',
            'Office Staff',
            'Clerk',
            'Accountant',
            'Night Guard',
            'Security Guard',
            'Cleaner',
            'Aya',
            'Peon',
            'Library Assistant',
            'Lab Assistant',
            'Cook',
            'Other Staff',
        }
        for form in (StaffAccountAdminForm(), StaffAdminForm()):
            designations = {
                value for value, _ in form.fields['designation'].choices
            }
            labels = {
                label for value, label in form.fields['designation'].choices if value
            }
            self.assertEqual(designations - {''}, expected_designations)
            self.assertEqual(labels, expected_designations)
            with self.assertRaises(ValidationError):
                form.fields['designation'].clean('Headmaster')
            with self.assertRaises(ValidationError):
                form.fields['designation'].clean('Assistant Teacher')

    def test_staff_login_redirects_to_limited_dashboard(self):
        staff = SchoolStaffRecord.objects.create(
            teacher_type='STAFF',
            name='Night Guard',
            designation='Night Guard',
            image='',
            phone='01700000020',
            permanent_address='Night Guard permanent address',
            current_address='Night Guard present address',
            blood_group='A+',
            date_of_birth=datetime.date(1985, 1, 2),
            father_name_bangla='পিতার নাম',
            father_name_english='Staff Father',
            mother_name_bangla='মাতার নাম',
            mother_name_english='Staff Mother',
        )
        user = get_user_model().objects.create_user(
            username='night-guard',
            password='Strong-Staff-Password-83!',
        )
        StaffAccount.objects.create(staff=staff, user=user)

        response = self.client.post(reverse('login'), {
            'username': 'night-guard',
            'password': 'Strong-Staff-Password-83!',
        }, follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Welcome, Night Guard')
        self.assertContains(response, 'Login username')
        self.assertContains(response, 'View / Print My Details')
        self.assertContains(response, reverse('sms_management:personal_history'))
        self.assertNotContains(response, 'Student Corner')
        self.assertRedirects(response, reverse('myteacher:staff_dashboard'))

        profile_response = self.client.get(reverse('myteacher:staff_profile'))
        self.assertEqual(profile_response.status_code, 200)
        self.assertContains(profile_response, 'Night Guard permanent address')
        self.assertContains(profile_response, 'Night Guard present address')
        self.assertContains(profile_response, 'A+')
        self.assertContains(profile_response, '02 Jan 1985')
        self.assertContains(profile_response, 'Staff Father')
        self.assertContains(profile_response, 'Staff Mother')
        self.assertContains(profile_response, 'Print / Save as PDF')

        response = self.client.get(reverse('myteacher:student_list_report'))
        self.assertRedirects(response, reverse('myteacher:staff_dashboard'))

    def test_myteacher_admin_adds_staff_details_for_existing_user(self):
        admin_user = get_user_model().objects.create_superuser(
            username='staff-admin',
            email='staff-admin@example.com',
            password='Admin-Password-83!',
        )
        staff_user = get_user_model().objects.create_user(
            username='office-assistant',
            password='Strong-Staff-Password-83!',
        )
        get_user_model().objects.create_user(
            username='off117407',
            password='Existing-Password-83!',
        )
        self.client.force_login(admin_user)

        response = self.client.post(reverse('admin:myteacher_staffaccount_add'), {
            'user': str(staff_user.pk),
            'name': 'Office Assistant',
            'designation': 'Office Assistant',
            'image': self.staff_image_upload(),
            'phone': '01700000021',
            'email': 'office@example.com',
            'permanent_address': 'Office Assistant permanent address',
            'current_address': 'Office Assistant present address',
            'blood_group': 'B+',
            'date_of_birth': '1990-04-05',
            'father_name_bangla': 'পিতার নাম',
            'father_name_english': 'Office Father',
            'mother_name_bangla': 'মাতার নাম',
            'mother_name_english': 'Office Mother',
            'order': '0',
        })

        self.assertEqual(response.status_code, 200, response.content.decode())
        credentials = response.context['credentials']
        self.assertEqual(credentials['username'], 'off1174072')
        self.assertEqual(len(credentials['password']), 16)
        self.assertTrue(credentials['password'].isalnum())
        self.assertIn('no-store', response['Cache-Control'])
        staff = SchoolStaffRecord.objects.get(name='Office Assistant')
        account = StaffAccount.objects.get(staff=staff)
        self.assertEqual(account.user, staff_user)
        self.assertEqual(account.user.get_username(), 'off1174072')
        self.assertTrue(account.user.check_password(credentials['password']))
        self.assertFalse(account.user.check_password('Strong-Staff-Password-83!'))
        self.assertEqual(staff.email, 'office@example.com')
        self.assertEqual(staff.permanent_address, 'Office Assistant permanent address')
        self.assertEqual(staff.current_address, 'Office Assistant present address')
        self.assertEqual(staff.blood_group, 'B+')
        self.assertEqual(staff.date_of_birth, datetime.date(1990, 4, 5))
        self.assertEqual(staff.father_name_english, 'Office Father')
        self.assertEqual(staff.mother_name_english, 'Office Mother')
        self.assertFalse(account.user.is_staff)

        response = self.client.get(reverse('myteacher:staff_management'))
        self.assertContains(response, 'Office Assistant')
        self.assertContains(
            response,
            f'href="{reverse("admin:myteacher_staffaccount_add")}"',
        )

        self.client.logout()
        response = self.client.post(reverse('login'), {
            'username': 'off1174072',
            'password': credentials['password'],
        }, follow=True)
        self.assertContains(response, 'Welcome, Office Assistant')

    def test_new_myteacher_staff_profile_requires_a_login_user(self):
        admin_user = get_user_model().objects.create_superuser(
            username='staff-admin-no-login',
            email='staff-admin-no-login@example.com',
            password='Admin-Password-83!',
        )
        self.client.force_login(admin_user)

        response = self.client.post(reverse('admin:myteacher_staffaccount_add'), {
            'name': 'School Cleaner',
            'designation': 'Cleaner',
            'image': self.staff_image_upload(),
            'phone': '01700000022',
            'email': '',
            'order': '0',
        })

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['adminform'].form.errors['user'])
        self.assertFalse(SchoolStaffRecord.objects.filter(name='School Cleaner').exists())


class TeacherProfilePageTests(TestCase):
    def test_profile_uses_shared_portal_layout_and_handles_missing_photo(self):
        user = get_user_model().objects.create_user(
            username='profile-teacher',
            password='test-password',
        )
        teacher = Teacher.objects.create(
            user=user,
            teacher_id='PROFILE-1',
            teacher_name='Profile Teacher',
            designation='Assistant Teacher',
            mobile='01700000000',
            email='profile-teacher@example.com',
            teacher_img='',
            assigned_class='6',
            teacher_name_bangla='শিক্ষকের নাম',
            subject='Bangla',
            permanent_address='Permanent address',
            current_address='Present address',
            blood_group='A+',
            date_of_birth=datetime.date(1980, 1, 2),
            father_name_bangla='পিতার নাম',
            father_name_english='Father Name',
            mother_name_bangla='মাতার নাম',
            mother_name_english='Mother Name',
        )
        self.client.force_login(user)

        response = self.client.get(reverse('myteacher:profile'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'MyTeacher Portal')
        self.assertContains(response, 'Teacher Profile')
        self.assertContains(response, 'Profile Teacher')
        self.assertContains(response, 'profile-teacher@example.com')
        self.assertContains(response, 'teacher-profile-photo-fallback')
        self.assertContains(response, 'teacher-profile-print-photo-fallback')
        self.assertContains(response, 'শিক্ষকের নাম')
        self.assertContains(response, 'Bangla')
        self.assertContains(response, 'Permanent address')
        self.assertContains(response, 'Present address')
        self.assertContains(response, 'A+')
        self.assertContains(response, '02 Jan 1980')
        self.assertContains(response, 'পিতার নাম')
        self.assertContains(response, 'Father Name')
        self.assertContains(response, 'মাতার নাম')
        self.assertContains(response, 'Mother Name')
        self.assertContains(response, 'Index Number')
        self.assertNotContains(response, 'Teacher ID')
        self.assertContains(response, 'Print / Download A4 PDF')
        self.assertContains(response, '@page { size: A4 portrait; margin: 8mm; }')
        self.assertContains(response, '<table class="teacher-profile-table">')
        self.assertEqual(response.content.decode().count('<table'), 1)
        self.assertContains(response, '/static/images/logo.png')
        self.assertContains(response, 'sign-cropped.png')
        self.assertNotContains(response, 'Assigned Class')
        self.assertNotContains(response, 'Class teacher')
        self.assertContains(response, 'Administrator Contact')
        self.assertEqual(response.content.decode().count('<footer'), 1)

    def test_profile_pdf_includes_the_logged_in_teachers_photo(self):
        user = get_user_model().objects.create_user(
            username='profile-photo-teacher',
            password='test-password',
        )
        Teacher.objects.create(
            user=user,
            teacher_id='PROFILE-PHOTO-1',
            teacher_name='Photo Profile Teacher',
            designation='Assistant Teacher',
            mobile='01700000000',
            email='profile-photo-teacher@example.com',
            teacher_img='teachers/profile-photo.png',
            assigned_class='6',
        )
        self.client.force_login(user)

        response = self.client.get(reverse('myteacher:profile'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            f'<img class="teacher-profile-print-photo" src="{teacher.teacher_img.url}" alt="Photo Profile Teacher profile photo">',
        )


class StudentListReportTemplateTests(TestCase):
    def test_report_includes_registration_and_blood_group_columns_and_values(self):
        student = SimpleNamespace(
            photo=SimpleNamespace(url='/media/students/report-test.jpg'),
            full_name='Report Student',
            student_id='1234567',
            registration_number='2024-123456',
            class_roll=5,
            current_class='8',
            father_name='Father Name',
            mother_name='Mother Name',
            get_group_display=lambda: 'General',
            get_blood_group_display=lambda: 'O+',
            gender='Male',
            religion='Islam',
            mobile_num='01700000000',
        )

        report = render_to_string('myteacher/student_list_report.html', {
            'logo_url': '/static/images/logo.png',
            'class_groups': [{'class_level': '8', 'students': [student]}],
            'generated_on': datetime.date(2026, 12, 7),
            'selected_class': '8',
            'selected_label': 'Class 8',
            'class_options': [{'value': '8', 'label': 'Class 8'}],
        })

        self.assertIn('Registration No.', report)
        self.assertIn('Blood Group', report)
        self.assertIn('size: A4 landscape;', report)
        self.assertIn('2024-123456', report)
        self.assertIn('O+', report)


class TeacherAdminPersonalDetailsTests(TestCase):
    @staticmethod
    def teacher_image_upload():
        image_buffer = BytesIO()
        Image.new('RGB', (1, 1), color='white').save(image_buffer, format='PNG')
        image_buffer.seek(0)
        return SimpleUploadedFile(
            'teacher.png',
            image_buffer.read(),
            content_type='image/png',
        )

    def setUp(self):
        self.admin_user = get_user_model().objects.create_superuser(
            username='teacher-details-admin',
            email='teacher-details-admin@example.com',
            password='test-password',
        )
        teacher_user = get_user_model().objects.create_user(
            username='teacher-details-user',
            password='test-password',
        )
        self.teacher = Teacher.objects.create(
            user=teacher_user,
            teacher_id='DETAILS-1',
            teacher_name='Teacher Details',
            teacher_name_bangla='শিক্ষকের নাম',
            designation='Assistant Teacher',
            mobile='01700000000',
            email='teacher-details@example.com',
            teacher_img='',
            assigned_class='6',
            subject='Bangla',
            permanent_address='Permanent address',
            current_address='Present address',
            blood_group='A+',
            date_of_birth=datetime.date(1980, 1, 2),
            father_name_bangla='পিতার নাম',
            father_name_english='Father Name',
            mother_name_bangla='মাতার নাম',
            mother_name_english='Mother Name',
        )
        self.client.force_login(self.admin_user)

    def test_teacher_add_and_edit_forms_include_manual_subject_and_personal_details(self):
        add_response = self.client.get(reverse('admin:myteacher_teacher_add'))

        self.assertEqual(add_response.status_code, 200)
        self.assertContains(add_response, 'class_assignments-TOTAL_FORMS')
        add_form = add_response.context['adminform'].form
        expected_labels = {
            'subject': 'Subject',
            'teacher_name_bangla': 'Teacher Name (Bangla)',
            'permanent_address': 'Permanent Address',
            'current_address': 'Present Address',
            'blood_group': 'Blood Group',
            'date_of_birth': 'Date of Birth',
            'father_name_bangla': "Father's Name (Bangla)",
            'father_name_english': "Father's Name (English)",
            'mother_name_bangla': "Mother's Name (Bangla)",
            'mother_name_english': "Mother's Name (English)",
        }
        for field_name, label in expected_labels.items():
            self.assertEqual(add_form.fields[field_name].label, label)
        self.assertEqual(add_form.fields['subject'].widget.input_type, 'text')

        edit_response = self.client.get(reverse(
            'admin:myteacher_teacher_change',
            args=(self.teacher.pk,),
        ))

        self.assertEqual(edit_response.status_code, 200)
        edit_form = edit_response.context['adminform'].form
        self.assertEqual(edit_form.initial['subject'], 'Bangla')
        self.assertEqual(edit_form.initial['teacher_name_bangla'], 'শিক্ষকের নাম')
        self.assertEqual(edit_form.initial['permanent_address'], 'Permanent address')
        self.assertEqual(edit_form.initial['father_name_english'], 'Father Name')

    def test_new_teacher_gets_name_based_username_and_temporary_password(self):
        user = get_user_model().objects.create_user(
            username='joy-temp',
            password='Manually-Set-Password-2026!',
        )
        get_user_model().objects.create_user(
            username='joy117407',
            password='Existing-Password-83!',
        )

        response = self.client.post(reverse('admin:myteacher_teacher_add'), {
            'user': str(user.pk),
            'teacher_id': 'AUTO-USERNAME-1',
            'teacher_name': 'Joy Teacher',
            'teacher_name_bangla': 'জয় শিক্ষক',
            'designation': 'Assistant Teacher',
            'mobile': '01700000001',
            'email': 'joy-teacher@example.com',
            'teacher_img': self.teacher_image_upload(),
            'assigned_class': '6',
            'subject': 'Bangla',
            'permanent_address': '',
            'current_address': '',
            'blood_group': '',
            'date_of_birth': '',
            'father_name_bangla': '',
            'father_name_english': '',
            'mother_name_bangla': '',
            'mother_name_english': '',
            'is_class_teacher': '',
            'class_teacher_of': '',
            'class_assignments-TOTAL_FORMS': '0',
            'class_assignments-INITIAL_FORMS': '0',
            'class_assignments-MIN_NUM_FORMS': '0',
            'class_assignments-MAX_NUM_FORMS': '5',
            '_save': 'Save',
        }, follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'joy1174072')
        self.assertContains(response, 'Temporary password')
        self.assertIn('no-store', response['Cache-Control'])
        teacher = Teacher.objects.get(teacher_id='AUTO-USERNAME-1')
        self.assertEqual(teacher.user.get_username(), 'joy1174072')
        credentials = response.context['credentials']
        self.assertEqual(credentials['username'], 'joy1174072')
        self.assertEqual(len(credentials['password']), 16)
        self.assertTrue(credentials['password'].isalnum())
        self.assertTrue(teacher.user.check_password(credentials['password']))
        self.assertFalse(teacher.user.check_password('Manually-Set-Password-2026!'))


class JSCCertificateTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            username='jsc-headmaster',
            password='test-password',
        )
        Teacher.objects.create(
            user=user,
            teacher_id='JSC-HM-1',
            teacher_name='JSC Headmaster',
            designation='Headmaster',
            mobile='01700000000',
            email='jsc-headmaster@example.com',
            teacher_img='teachers/headmaster.png',
            assigned_class='8',
        )
        self.client.force_login(user)
        self.student = self.create_student('JSC Student', 'JSC0001', '8', 1)
        self.subject = Subject.objects.create(
            subject_name='Mathematics',
            subject_code='M801',
            subject_type='1',
            religion='None',
            class_level='8',
            full_mark=Decimal('100.00'),
        )
        self.add_annual_mark(self.student)

    def create_student(self, name, student_id, class_level, roll):
        return Student.objects.create(
            photo='',
            full_name=name,
            father_name='Test Father',
            mother_name='Test Mother',
            student_id=student_id,
            gender='Male',
            date_of_birth='2010-01-01',
            current_class=class_level,
            class_roll=roll,
            shift='Day',
            mobile_num='01700000000',
            group=None,
            religion='Islam',
        )

    def add_annual_mark(self, student):
        Mark.objects.create(
            student=student,
            subject=self.subject,
            exam_type='Annual',
            exam_year=2025,
            objective_mark=Decimal('30.00'),
            subjective_mark=Decimal('40.00'),
            class_test_mark=Decimal('10.00'),
            practical_mark=Decimal('0.00'),
        )

    def test_dashboard_links_to_jsc_certificate_generator_for_headmaster(self):
        response = self.client.get(reverse('myteacher:dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'JSC / Class 8 Result Certificates')
        self.assertContains(response, reverse('myteacher:jsc_certificate'))
        self.assertContains(response, reverse('sms_management:personal_history'))

    def test_certificate_list_filters_to_class_eight_annual_results_for_selected_year(self):
        half_yearly_student = self.create_student('Half Yearly Student', 'JSC0002', '8', 2)
        class_seven_student = self.create_student('Class Seven Student', 'JSC0003', '7', 1)
        class_seven_subject = Subject.objects.create(
            subject_name='Mathematics',
            subject_code='M701',
            subject_type='1',
            religion='None',
            class_level='7',
            full_mark=Decimal('100.00'),
        )
        Mark.objects.create(
            student=half_yearly_student,
            subject=self.subject,
            exam_type='Half Yearly',
            exam_year=2025,
            objective_mark=Decimal('30.00'),
            subjective_mark=Decimal('40.00'),
            class_test_mark=Decimal('10.00'),
            practical_mark=Decimal('0.00'),
        )
        Mark.objects.create(
            student=class_seven_student,
            subject=class_seven_subject,
            exam_type='Annual',
            exam_year=2025,
            objective_mark=Decimal('30.00'),
            subjective_mark=Decimal('40.00'),
            class_test_mark=Decimal('10.00'),
            practical_mark=Decimal('0.00'),
        )

        response = self.client.get(reverse('myteacher:jsc_certificate'), {'exam_year': '2025'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context['students']), [self.student])
        self.assertContains(response, 'JSC0001')
        self.assertNotContains(response, 'Half Yearly Student')
        self.assertNotContains(response, 'Class Seven Student')

    def test_certificate_list_has_select_all_and_bulk_print_action(self):
        response = self.client.get(
            reverse('myteacher:jsc_certificate'),
            {'exam_year': '2025'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'jsc-select-all')
        self.assertContains(response, 'jsc-bulk-print')
        self.assertContains(response, 'student_ids')
        self.assertContains(response, reverse('myteacher:jsc_certificate_bulk_print'))

    def test_bulk_certificate_print_renders_selected_students_as_separate_sheets(self):
        second_student = self.create_student('JSC Student Two', 'JSC0002', '8', 2)
        Mark.objects.create(
            student=second_student,
            subject=self.subject,
            exam_type='Annual',
            exam_year=2025,
            objective_mark=Decimal('30.00'),
            subjective_mark=Decimal('40.00'),
            class_test_mark=Decimal('10.00'),
            practical_mark=Decimal('0.00'),
            is_final=True,
        )
        for student in (self.student, second_student):
            Mark.objects.filter(student=student, exam_type='Annual', exam_year=2025).update(is_final=True)

        response = self.client.get(
            reverse('myteacher:jsc_certificate_bulk_print'),
            {
                'exam_year': '2025',
                'student_ids': [str(self.student.pk), str(second_student.pk)],
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'JSC0001')
        self.assertContains(response, 'JSC0002')
        self.assertContains(response, 'jsc-bulk-sheet')
        self.assertContains(response, 'Print / Save All as PDF')
        self.assertContains(response, 'jsc-logo-transparent.png')
        self.assertContains(response, 'duly passed the')
        self.assertContains(response, 'MD. SALIM SARDER')
        self.assertContains(response, 'bulkBand')

    def test_certificate_shows_annual_result_and_print_controls(self):
        response = self.client.get(
            reverse('myteacher:jsc_certificate_print', args=[self.student.pk]),
            {'exam_year': '2025'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Junior School Certificate Examination')
        self.assertContains(response, 'JSC') 
        self.assertContains(response, 'Annual Examination')
        self.assertContains(response, 'G. P. A.')
        self.assertContains(response, 'class="jsc-gpa"')
        self.assertContains(response, '.jsc-para { font-size: 20.5px; font-style: italic; line-height: 1.95; margin-top: 4px; text-align: justify; }')
        self.assertContains(response, 'class="en">Khondokar Naser Uddin High School</div>')
        self.assertContains(response, 'class="jsc-class">Class <span class="jsc-script-name">Eight</span></div>')
        self.assertContains(response, 'class="fl jsc-script-name">Khondokar Naser Uddin High School</span>')
        self.assertContains(response, 'class="lb">bearing Roll</span>')
        self.assertContains(response, 'class="lb">No.</span>')
        self.assertContains(response, 'class="fl sm jsc-script-name"')
        self.assertEqual(response.content.decode().count('class="fl jsc-script-name"'), 5)
        self.assertContains(response, 'Print / Save as PDF')
        self.assertContains(response, '01/01/2010')
        self.assertNotContains(response, 'January 2010')
        self.assertContains(response, 'son of')
        self.assertContains(response, 'His date of birth is')
        self.assertContains(response, 'id="jscGpaInput"')
        self.assertContains(response, 'id="jscResultInput"')
        self.assertContains(response, 'id="jscPositionInput"')
        self.assertContains(response, 'id="jscIssueDateInput"')
        generated_date = response.context['generated_on'].strftime('%Y-%m-%d')
        self.assertContains(response, f'value="{generated_date}"')
        self.assertContains(response, 'id="jscIssueDateDisplay"')
        self.assertContains(response, 'Edits apply to this certificate only')

    def test_certificate_uses_gender_appropriate_words(self):
        url = reverse('myteacher:jsc_certificate_print', args=[self.student.pk])
        params = {'exam_year': '2025'}

        self.student.gender = 'Female'
        self.student.save(update_fields=['gender'])
        response = self.client.get(url, params)
        self.assertContains(response, 'daughter of')
        self.assertContains(response, 'Her date of birth is')
        self.assertNotContains(response, 'son of')

        self.student.gender = 'Other'
        self.student.save(update_fields=['gender'])
        response = self.client.get(url, params)
        self.assertContains(response, 'child of')
        self.assertContains(response, 'Their date of birth is')

    def test_certificate_is_unavailable_without_annual_marks(self):
        student_without_annual_result = self.create_student('No Result Student', 'JSC0004', '8', 3)

        response = self.client.get(
            reverse('myteacher:jsc_certificate_print', args=[student_without_annual_result.pk]),
            {'exam_year': '2025'},
        )

        self.assertEqual(response.status_code, 404)

    def test_failed_annual_student_can_generate_jsc_certificate(self):
        failed_student = self.create_student('Failed JSC Student', 'JSC0005', '8', 4)
        Mark.objects.create(
            student=failed_student,
            subject=self.subject,
            exam_type='Annual',
            exam_year=2025,
            objective_mark=Decimal('10.00'),
            subjective_mark=Decimal('10.00'),
            class_test_mark=Decimal('5.00'),
            practical_mark=Decimal('0.00'),
        )

        response = self.client.get(
            reverse('myteacher:jsc_certificate_print', args=[failed_student.pk]),
            {'exam_year': '2025'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'appeared in the')
        self.assertContains(response, 'Result : <b id="jscResultDisplay">Fail</b>')

    def test_promoted_student_can_use_previous_class_eight_annual_result(self):
        StudentPromotionHistory.objects.create(
            student=self.student,
            from_class='8',
            to_class='9',
            from_roll=7,
            to_roll=12,
        )
        self.student.current_class = '9'
        self.student.class_roll = 12
        self.student.save(update_fields=['current_class', 'class_roll'])

        response = self.client.get(
            reverse('myteacher:jsc_certificate_print', args=[self.student.pk]),
            {'exam_year': '2025'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'JSC0001')
        self.assertContains(response, 'id="jscRollDisplay">1</span>')
        self.assertContains(response, 'id="jscRollInput"')

    def test_non_headmaster_cannot_access_certificate_generator(self):
        self.client.logout()
        user = get_user_model().objects.create_user(
            username='jsc-teacher',
            password='test-password',
        )
        Teacher.objects.create(
            user=user,
            teacher_id='JSC-T-1',
            teacher_name='Regular Teacher',
            designation='Assistant Teacher',
            mobile='01700000001',
            email='regular-jsc-teacher@example.com',
            teacher_img='teachers/teacher.png',
            assigned_class='8',
        )
        self.client.force_login(user)

        response = self.client.get(reverse('myteacher:jsc_certificate'))

        self.assertEqual(response.status_code, 403)


class TeacherPortalFooterTests(TestCase):
    def test_shared_footer_has_admin_contact_and_facebook(self):
        request = RequestFactory().get('/')
        request.user = AnonymousUser()
        html = render_to_string('myteacher/base.html', {}, request=request)

        self.assertIn('tel:01736712955', html)
        self.assertIn('mailto:mdimtiazsarderjoy@gmail.com', html)
        self.assertIn('https://www.facebook.com/mdimtiaz.joy.50', html)
        self.assertIn('/static/images/logo.png', html)
        self.assertIn('alt="School logo"', html)

    def test_student_results_header_and_footer_include_help_and_contact(self):
        request = RequestFactory().get('/myteacher/student-results/')
        request.user = AnonymousUser()
        html = render_to_string('myteacher/student_results.html', {
            'allowed_classes': ['6'],
            'exam_choices': ['Annual'],
            'exam_years': [2026],
            'selected_class': '6',
            'selected_exam': 'Annual',
            'selected_year': 2026,
            'result_published': False,
            'is_head_teacher': False,
            'result_data': None,
            'class_summary': [],
            'class_students': Student.objects.none(),
            'search_query': '',
            'can_download': False,
            'publication': None,
        }, request=request)

        self.assertIn('QR code থেকে login ছাড়াই web preview', html)
        self.assertIn('class="rc-layout"', html)
        self.assertIn('class="rc-filter-column"', html)
        self.assertIn('class="rc-preview-column"', html)
        self.assertIn('id="teacherThemeToggle"', html)
        self.assertIn('rc-theme-toggle', html)
        self.assertIn('rc-result-scale-shell', html)
        self.assertIn('fitResultCardPreview', html)
        self.assertIn('__resultCardAfterPrintCleanup', html)
        self.assertIn('.print-collection .tc-sheet', html)
        self.assertIn('@media (max-width: 991.98px)', html)
        self.assertIn('@media (max-width: 575.98px)', html)
        self.assertIn('tel:01736712955', html)
        self.assertIn('mailto:mdimtiazsarderjoy@gmail.com', html)
        self.assertIn('Md Imtiaz Sarder Joy', html)


class StudentResultPDFTests(TestCase):
    def test_download_route_returns_the_shared_print_card_template(self):
        user = get_user_model().objects.create_superuser(
            username='result-card-admin',
            email='result-card-admin@example.com',
            password='test-password',
        )
        Teacher.objects.create(
            user=user,
            teacher_id='RESULT-CARD-ADMIN',
            teacher_name='Result Card Admin',
            designation='Headmaster',
            mobile='01700000000',
            email='result-card-admin@example.com',
            teacher_img='',
            assigned_class='6',
        )
        student = Student.objects.create(
            photo='',
            full_name='Print Preview Student',
            father_name='Test Father',
            mother_name='Test Mother',
            student_id='1234567',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='6',
            class_roll=1,
            shift='Day',
            mobile_num='01700000001',
            group=None,
            religion='Islam',
        )
        subject = Subject.objects.create(
            subject_name='Print Test Mathematics',
            subject_code='PTM',
            subject_type='1',
            religion='None',
            class_level='6',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        Mark.objects.create(
            student=student,
            subject=subject,
            exam_type='Annual',
            exam_year=2026,
            subjective_mark=Decimal('70.00'),
        )
        self.client.force_login(user)

        response = self.client.get(
            reverse('myteacher:student_result_pdf', args=[student.pk]),
            {'exam_type': 'Annual', 'exam_year': '2026'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'text/html; charset=utf-8')
        html = response.content.decode()
        self.assertIn('class="tc-sheet"', html)
        self.assertIn(student.full_name, html)
        self.assertNotIn('pdf-wrapper', html)
        self.assertIn('onclick="window.print()"', html)
        self.assertIn('প্রিন্ট / PDF হিসেবে সংরক্ষণ', html)
        self.assertIn('PDF Download', html)

        pdf_response = self.client.get(
            reverse('myteacher:student_result_pdf', args=[student.pk]),
            {'exam_type': 'Annual', 'exam_year': '2026', 'format': 'pdf'},
        )
        self.assertEqual(pdf_response.status_code, 200)
        self.assertEqual(pdf_response['Content-Type'], 'application/pdf')
        pdf_bytes = b''.join(pdf_response.streaming_content)
        self.assertGreater(len(pdf_bytes), 1000)
        self.assertTrue(pdf_bytes.startswith(b'%PDF'))

    def test_result_card_pdf_renders_without_invalid_table_row_heights(self):
        if pisa is None:
            self.skipTest('xhtml2pdf is not installed')

        result_data = {
            'student': SimpleNamespace(
                photo=None,
                full_name='Test Student',
                current_class='6',
                father_name='Test Father',
                mother_name='Test Mother',
                group='Science',
                class_roll=1,
                student_id='1234567',
                shift='Day',
            ),
            'marks': [{
                'subject_code': 'B101',
                'subject_name': 'Bangla 1st',
                'full_mark': Decimal('100.00'),
                'subjective_mark': Decimal('40.00'),
                'objective_mark': Decimal('30.00'),
                'practical_mark': Decimal('0.00'),
                'class_test_mark': Decimal('10.00'),
                'total_mark': Decimal('80.00'),
                'combined_total_mark': Decimal('80.00'),
                'gpa': '0.00',
                'combined_gpa': '0.00',
                'grade': 'F',
                'combined_grade': 'F',
                'group_rowspan': 1,
                'show_combined': True,
                'optional': False,
            }],
            'total_possible_marks': Decimal('100.00'),
            'total_marks': Decimal('80.00'),
            'overall_gpa': '0.00',
            'overall_grade': 'F',
            'result_status': 'Fail',
            'position_display': '1st',
            'highest_total_mark_in_class': Decimal('80.00'),
            'verification_url': 'https://example.test/myteacher/student-results/verify/signed-result/',
        }

        pdf = render_to_pdf('myteacher/student_result_pdf.html', {
            'results': [result_data],
            'selected_exam': 'Annual',
            'exam_year': '2026',
        })

        self.assertTrue(pdf)
        self.assertTrue(pdf.startswith(b'%PDF-'))


class StudentResultSummaryPDFTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_superuser(
            username='summary-admin',
            email='summary-admin@example.com',
            password='test-password',
        )
        Teacher.objects.create(
            user=user,
            teacher_id='SUMMARY-ADMIN',
            teacher_name='Summary Admin',
            designation='Headmaster',
            mobile='01700000000',
            email='summary-admin@example.com',
            teacher_img='',
            assigned_class='6',
        )
        self.client.force_login(user)
        self.class_six_student = self._create_student(
            'Summary Student Six', 'SUMMARY6', '6', 1,
        )
        self.class_seven_student = self._create_student(
            'Summary Student Seven', 'SUMMARY7', '7', 1,
        )
        self.class_ten_student = self._create_student(
            'Summary Student Ten', 'SUMMARY10', '10', 1,
        )
        self.class_five_student = self._create_student(
            'Summary Student Five', 'SUMMARY5', '5', 1,
        )

    def _create_student(self, name, student_id, class_level, roll):
        student = Student.objects.create(
            photo='',
            full_name=name,
            father_name=f'{name} Father',
            mother_name=f'{name} Mother',
            student_id=student_id,
            gender='Male',
            date_of_birth='2010-01-01',
            current_class=class_level,
            class_roll=roll,
            shift='Day',
            mobile_num='01700000000',
            group=None,
            religion='Islam',
        )
        subject = Subject.objects.create(
            subject_name='Mathematics',
            subject_code=f'M{class_level}01',
            subject_type='1',
            religion='None',
            class_level=class_level,
            full_mark=Decimal('100.00'),
        )
        Mark.objects.create(
            student=student,
            subject=subject,
            exam_type='Annual',
            exam_year=2026,
            objective_mark=Decimal('30.00'),
            subjective_mark=Decimal('40.00'),
            class_test_mark=Decimal('10.00'),
            practical_mark=Decimal('0.00'),
        )
        return student

    def test_headmaster_can_open_printable_class_and_all_class_reports(self):
        science = Subject.objects.create(
            subject_name='Science',
            subject_code='S601',
            subject_type='0',
            religion='None',
            class_level='6',
            full_mark=Decimal('100.00'),
        )
        Mark.objects.create(
            student=self.class_six_student,
            subject=science,
            exam_type='Annual',
            exam_year=2026,
            objective_mark=Decimal('30.00'),
            subjective_mark=Decimal('30.00'),
            class_test_mark=Decimal('10.00'),
            practical_mark=Decimal('0.00'),
        )
        page_response = self.client.get(
            reverse('myteacher:student_results'),
            {'class_level': '6', 'exam_type': 'Annual', 'exam_year': '2026'},
        )
        self.assertContains(page_response, 'এই ক্লাসের সারাংশ প্রিন্ট / PDF')
        self.assertContains(page_response, 'সব ক্লাসের সারাংশ প্রিন্ট / PDF')

        all_response = self.client.get(
            reverse('myteacher:student_results_summary_pdf'),
            {'scope': 'all', 'exam_type': 'Annual', 'exam_year': '2026'},
        )
        self.assertEqual(all_response.status_code, 200)
        self.assertEqual(all_response['Content-Type'], 'text/html; charset=utf-8')
        all_html = all_response.content.decode()
        self.assertIn('onclick="window.print()"', all_html)
        self.assertIn('প্রিন্ট / PDF হিসেবে সংরক্ষণ', all_html)
        self.assertIn(self.class_six_student.full_name, all_html)
        self.assertIn(self.class_seven_student.full_name, all_html)
        self.assertIn(self.class_ten_student.full_name, all_html)
        self.assertNotIn(self.class_five_student.full_name, all_html)
        self.assertIn(self.class_six_student.father_name, all_html)
        self.assertIn('<th class="subject-heading">Mathematics 1st</th>', all_html)
        self.assertIn('<th class="subject-heading">Science</th>', all_html)
        self.assertLess(
            all_html.index('<th class="summary-heading">Class</th>'),
            all_html.index('<th class="subject-heading">Mathematics 1st</th>'),
        )
        self.assertLess(
            all_html.index('<th class="subject-heading">Science</th>'),
            all_html.index('<th class="summary-heading">Total</th>'),
        )
        self.assertIn('<span class="component-mark-label">S</span><strong>40</strong>', all_html)
        self.assertIn('<span class="component-mark-label">O</span><strong>30</strong>', all_html)
        self.assertIn('<span class="component-mark-label">C</span><strong>10</strong>', all_html)
        self.assertNotIn(
            '<span class="component-mark"><span class="component-mark-label">P</span><strong>0</strong></span>',
            all_html,
        )
        self.assertIn('<strong class="subject-total">80</strong>', all_html)
        self.assertIn('summary-fraction-numerator', all_html)
        self.assertIn('summary-fraction-denominator', all_html)
        self.assertIn('<span class="subject-grade">A+</span>', all_html)
        self.assertIn('<strong class="subject-total">70</strong>', all_html)
        self.assertIn('<span class="subject-grade">A</span>', all_html)
        self.assertIn('class="summary-fraction-numerator"', all_html)
        self.assertIn('class="summary-fraction-denominator"', all_html)
        self.assertLess(
            all_html.index(self.class_six_student.full_name),
            all_html.index(self.class_seven_student.full_name),
        )
        self.assertLess(
            all_html.index(self.class_seven_student.full_name),
            all_html.index(self.class_ten_student.full_name),
        )
        self.assertIn('Student Result Summary', all_html)
        self.assertIn('<title>Class 6 to 10 Result Summary - Annual 2026</title>', all_html)
        self.assertIn('https://knuhighschool.pythonanywhere.com/', all_html)

        class_response = self.client.get(
            reverse('myteacher:student_results_summary_pdf'),
            {'class_level': '6', 'exam_type': 'Annual', 'exam_year': '2026'},
        )
        self.assertEqual(class_response.status_code, 200)
        class_html = class_response.content.decode()
        self.assertIn('<title>Class 6 Result Summary - Annual 2026</title>', class_html)
        self.assertIn(self.class_six_student.full_name, class_html)
        self.assertNotIn(self.class_seven_student.full_name, class_html)

    def test_summary_report_omits_students_with_zero_marks_in_every_subject(self):
        no_exam_student = self._create_student(
            'Did Not Sit Exam', 'NOEXAM6', '6', 2,
        )
        Mark.objects.filter(student=no_exam_student).update(
            objective_mark=Decimal('0.00'),
            subjective_mark=Decimal('0.00'),
            class_test_mark=Decimal('0.00'),
            practical_mark=Decimal('0.00'),
        )

        response = self.client.get(
            reverse('myteacher:student_results_summary_pdf'),
            {'class_level': '6', 'exam_type': 'Annual', 'exam_year': '2026'},
        )

        self.assertEqual(response.status_code, 200)
        report_html = response.content.decode()
        self.assertIn(self.class_six_student.full_name, report_html)
        self.assertNotIn(no_exam_student.full_name, report_html)

        result_cards_response = self.client.get(
            reverse('myteacher:student_results'),
            {'class_level': '6', 'exam_type': 'Annual', 'exam_year': '2026'},
        )
        self.assertEqual(result_cards_response.status_code, 200)
        self.assertNotIn(no_exam_student.pk, [
            student.pk for student in result_cards_response.context['class_students']
        ])
        self.assertNotIn(
            no_exam_student.full_name,
            result_cards_response.content.decode(),
        )

        card_pdf_response = self.client.get(
            reverse('myteacher:student_result_pdf', args=[no_exam_student.pk]),
            {'exam_type': 'Annual', 'exam_year': '2026'},
        )
        self.assertEqual(card_pdf_response.status_code, 404)
        verification_url = _result_card_verification_url(
            RequestFactory().get('/'),
            no_exam_student,
            'Annual',
            2026,
        )
        verification_response = self.client.get(urlsplit(verification_url).path)
        self.assertEqual(verification_response.status_code, 404)

    def test_summary_report_shows_components_for_each_combined_language_paper(self):
        bangla_first = Subject.objects.create(
            subject_name='Bangla',
            subject_code='B601',
            subject_type='1',
            religion='None',
            class_level='6',
            has_practical=True,
            full_mark=Decimal('100.00'),
        )
        bangla_second = Subject.objects.create(
            subject_name='Bangla',
            subject_code='B602',
            subject_type='2',
            religion='None',
            class_level='6',
            has_practical=True,
            full_mark=Decimal('100.00'),
        )
        Mark.objects.create(
            student=self.class_six_student,
            subject=bangla_first,
            exam_type='Annual',
            exam_year=2026,
            subjective_mark=Decimal('40.00'),
            objective_mark=Decimal('30.00'),
            practical_mark=Decimal('20.00'),
            class_test_mark=Decimal('10.00'),
        )
        Mark.objects.create(
            student=self.class_six_student,
            subject=bangla_second,
            exam_type='Annual',
            exam_year=2026,
            subjective_mark=Decimal('25.00'),
            objective_mark=Decimal('20.00'),
            practical_mark=Decimal('0.00'),
            class_test_mark=Decimal('5.00'),
        )

        response = self.client.get(
            reverse('myteacher:student_results_summary_pdf'),
            {'class_level': '6', 'exam_type': 'Annual', 'exam_year': '2026'},
        )

        self.assertEqual(response.status_code, 200)
        report_html = response.content.decode()
        self.assertIn('<th class="subject-heading">Bangla 1st</th>', report_html)
        self.assertIn('<th class="subject-heading">Bangla 2nd</th>', report_html)
        self.assertNotIn('<th class="subject-heading">Bangla</th>', report_html)
        self.assertIn('<span class="component-mark-label">S</span><strong>40</strong>', report_html)
        self.assertIn('<span class="component-mark-label">O</span><strong>30</strong>', report_html)
        self.assertIn('<span class="component-mark-label">P</span><strong>20</strong>', report_html)
        self.assertIn('<span class="component-mark-label">C</span><strong>10</strong>', report_html)
        self.assertIn('<span class="component-mark-label">S</span><strong>25</strong>', report_html)
        self.assertIn('<span class="component-mark-label">O</span><strong>20</strong>', report_html)
        self.assertNotIn(
            '<span class="component-mark"><span class="component-mark-label">P</span><strong>0</strong></span>',
            report_html,
        )
        self.assertIn('<span class="component-mark-label">C</span><strong>5</strong>', report_html)
        self.assertIn('<strong class="subject-total">100</strong>', report_html)
        self.assertIn('<strong class="subject-total">50</strong>', report_html)
        self.assertIn('class="combined-pair-grade"', report_html)
        self.assertIn('>A</div>', report_html)

    def test_summary_report_appends_manual_asr_results_without_position(self):
        batch = ManualASRBatch.objects.create(
            action='result',
            class_level='6',
            exam_type='Annual Exam',
            exam_name='Annual Exam',
            exam_year=2026,
        )
        batch.students.create(
            position=1,
            full_name='Manual Summary Student',
            student_id='MANUAL-SUMMARY-1',
            roll_no='90',
            result_snapshot={
                'has_marks_entered': True,
                'total_marks': '65.00',
                'total_possible_marks': '100.00',
                'percentage': '65.00',
                'overall_gpa': '3.50',
                'overall_grade': 'A-',
                'result_status': 'Pass',
                'marks': [{
                    'subject_name': 'ASR Mathematics',
                    'subjective_mark': '40.00',
                    'objective_mark': '25.00',
                    'practical_mark': '0.00',
                    'class_test_mark': '0.00',
                    'total_mark': '65.00',
                    'full_mark': '100.00',
                    'grade': 'A-',
                }],
            },
        )

        response = self.client.get(
            reverse('myteacher:student_results_summary_pdf'),
            {'class_level': '6', 'exam_type': 'Annual', 'exam_year': '2026'},
        )

        self.assertEqual(response.status_code, 200)
        report_html = response.content.decode()
        self.assertIn(self.class_six_student.full_name, report_html)
        self.assertIn('Manual Summary Student', report_html)
        self.assertIn('<span class="component-mark-label">S</span><strong>40</strong>', report_html)
        self.assertIn('<span class="component-mark-label">O</span><strong>25</strong>', report_html)
        self.assertNotIn(
            '<span class="component-mark"><span class="component-mark-label">P</span><strong>0</strong></span>',
            report_html,
        )
        self.assertNotIn(
            '<span class="component-mark"><span class="component-mark-label">C</span><strong>0</strong></span>',
            report_html,
        )
        self.assertLess(
            report_html.index(self.class_six_student.full_name),
            report_html.index('Manual Summary Student'),
        )
        manual_row_start = report_html.rfind(
            '<tr class="student-row">',
            0,
            report_html.index('Manual Summary Student'),
        )
        manual_row_end = report_html.index('</tr>', manual_row_start)
        self.assertRegex(
            report_html[manual_row_start:manual_row_end + len('</tr>')],
            r'<td class="numeric summary-value"><span class="summary-scale">\s*</span></td>\s*</tr>',
        )

    def test_class_teacher_cannot_download_other_or_all_class_reports(self):
        user = get_user_model().objects.create_user(
            username='class-teacher',
            email='class-teacher@example.com',
            password='test-password',
        )
        Teacher.objects.create(
            user=user,
            teacher_id='SUMMARY-CLASS-TEACHER',
            teacher_name='Class Teacher',
            designation='Teacher',
            mobile='01700000002',
            email='class-teacher@example.com',
            teacher_img='',
            assigned_class='6',
            is_class_teacher=True,
            class_teacher_of='6',
        )
        self.client.force_login(user)

        page_response = self.client.get(
            reverse('myteacher:student_results'),
            {'class_level': '6', 'exam_type': 'Annual', 'exam_year': '2026'},
        )
        self.assertContains(page_response, 'এই ক্লাসের সারাংশ প্রিন্ট / PDF')
        self.assertNotContains(page_response, 'সব ক্লাসের সারাংশ প্রিন্ট / PDF')

        all_response = self.client.get(
            reverse('myteacher:student_results_summary_pdf'),
            {'scope': 'all', 'exam_type': 'Annual', 'exam_year': '2026'},
        )
        other_class_response = self.client.get(
            reverse('myteacher:student_results_summary_pdf'),
            {'class_level': '7', 'exam_type': 'Annual', 'exam_year': '2026'},
        )
        self.assertEqual(all_response.status_code, 403)
        self.assertEqual(other_class_response.status_code, 403)

    def test_summary_print_page_keeps_landscape_layout_and_student_details(self):
        subject_mark = {
            'subject_name': 'Mathematics',
            'subjective_mark': Decimal('40.00'),
            'objective_mark': Decimal('30.00'),
            'practical_mark': Decimal('0.00'),
            'class_test_mark': Decimal('10.00'),
            'show_subjective_mark': True,
            'show_objective_mark': True,
            'show_practical_mark': False,
            'show_class_test_mark': True,
            'total_mark': Decimal('80.00'),
            'full_mark': Decimal('100.00'),
            'grade': 'A+',
        }
        result = {
            'student': self.class_six_student,
            'photo_available': False,
            'total_marks': Decimal('80.00'),
            'total_possible_marks': Decimal('100.00'),
            'percentage': Decimal('80.00'),
            'overall_gpa': '4.00',
            'overall_grade': 'A',
            'position_display': '1st',
            'marks': [subject_mark],
            'subject_columns': [subject_mark],
        }
        html = render_to_string('myteacher/student_results_summary_pdf.html', {
            'result_groups': [{
                'class_level': '6',
                'results': [result],
                'subjects': ['Mathematics'],
                'column_count': 11,
                'column_widths': ['9.091%'] * 11,
            }],
            'selected_exam': 'Annual',
            'selected_year': 2026,
            'all_classes': False,
        })

        self.assertIn('@page { size: A4 landscape; margin: 8mm 8mm 22mm; }', html)
        self.assertIn("font-family: 'Times New Roman', Times, 'Kalpurush', serif;", html)
        self.assertIn(".bangla-text { font-family: 'Kalpurush', serif; }", html)
        self.assertIn(".english-text { font-family: 'Times New Roman', Times, serif; }", html)
        self.assertIn('Khondokar Naser Uddin High School', html)
        self.assertIn('.result-table thead th {', html)
        self.assertIn('background: var(--tint);', html)
        self.assertIn('color: var(--green);', html)
        self.assertIn('border: 1.2px solid var(--rule-strong) !important;', html)
        self.assertIn('min-height: 7mm;', html)
        self.assertIn('.component-marks {', html)
        self.assertIn('.component-mark {', html)
        self.assertIn('.component-mark strong {', html)
        self.assertIn('.subject-grade {', html)
        self.assertIn('.summary-value {', html)
        self.assertIn('.failed-cell .subject-grade', html)
        self.assertIn('@media print', html)
        self.assertIn('.report-footer { bottom: -12mm; }', html)
        self.assertIn('Student Result Summary', html)
        self.assertIn(self.class_six_student.full_name, html)
        self.assertIn(self.class_six_student.father_name, html)
        self.assertIn('<th class="subject-heading">Mathematics</th>', html)
        self.assertIn('<span class="component-mark-label">S</span><strong>40</strong>', html)
        self.assertIn('<span class="component-mark-label">O</span><strong>30</strong>', html)
        self.assertNotIn(
            '<span class="component-mark"><span class="component-mark-label">P</span><strong>0</strong></span>',
            html,
        )
        self.assertIn('<span class="component-mark-label">C</span><strong>10</strong>', html)
        self.assertIn('<strong class="subject-total">80</strong>', html)
        self.assertIn('<span class="subject-grade">A+</span>', html)
        self.assertIn('Headmaster', html)
        self.assertIn('<span class="developer">Developed by <a', html)
        self.assertIn('Md. Imtiaz Sarder</a>', html)
        self.assertIn('https://knuhighschool.pythonanywhere.com/', html)
        self.assertIn('onclick="window.print()"', html)

    def test_summary_pdf_uses_requested_bilingual_fonts_and_school_name(self):
        html = render_to_string('myteacher/student_results_summary_pdf.html', {
            'result_groups': [{
                'class_level': '9',
                'results': [],
                'subjects': [],
                'column_count': 10,
                'column_widths': [],
            }],
            'selected_exam': 'Annual',
            'selected_year': 2026,
        })

        self.assertIn("font-family: 'Times New Roman', Times, 'Kalpurush', serif;", html)
        self.assertIn(".bangla-text { font-family: 'Kalpurush', serif; }", html)
        self.assertIn(".english-text { font-family: 'Times New Roman', Times, serif; }", html)
        self.assertIn('Khondokar Naser Uddin High School', html)
        self.assertNotIn('Khondokar Naser Uddin Secondary School', html)

    def test_failed_subject_and_overall_grade_are_marked_red(self):
        result = {
            'student': self.class_six_student,
            'photo_available': False,
            'total_marks': Decimal('20.00'),
            'total_possible_marks': Decimal('100.00'),
            'percentage': Decimal('20.00'),
            'overall_gpa': '0.00',
            'overall_grade': 'F',
            'position_display': '1st',
            'subject_columns': [{
                'subject_name': 'Mathematics',
                'total_mark': Decimal('20.00'),
                'full_mark': Decimal('100.00'),
                'grade': 'F',
            }],
        }
        html = render_to_string('myteacher/student_results_summary_pdf.html', {
            'result_groups': [{
                'class_level': '6',
                'results': [result],
                'subjects': ['Mathematics'],
                'column_count': 11,
                'column_widths': ['9.091%'] * 11,
            }],
            'selected_exam': 'Annual',
            'selected_year': 2026,
        })

        self.assertIn('<td class="subject-mark failed-cell">', html)
        self.assertIn(
            '<td class="grade summary-value failed-cell"><span class="summary-scale">F</span></td>',
            html,
        )

    def test_summary_renderer_embeds_student_photo(self):
        logo_path = finders.find('images/logo.png')
        with open(logo_path, 'rb') as image_file:
            image_content = image_file.read()

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                self.class_six_student.photo.save(
                    'summary-student.png',
                    SimpleUploadedFile(
                        'summary-student.png',
                        image_content,
                        content_type='image/png',
                    ),
                    save=True,
                )
                result = {
                    'student': self.class_six_student,
                    'photo_available': True,
                    'total_marks': Decimal('80.00'),
                    'total_possible_marks': Decimal('100.00'),
                    'percentage': Decimal('80.00'),
                    'overall_gpa': '4.00',
                    'overall_grade': 'A',
                    'position_display': '1st',
                }
                html = render_to_string('myteacher/student_results_summary_pdf.html', {
                    'result_groups': [{'class_level': '6', 'results': [result]}],
                    'selected_exam': 'Annual',
                    'selected_year': 2026,
                    'all_classes': False,
                })

                expected_photo_url = self.class_six_student.photo.url

        self.assertIn(expected_photo_url, html)

    def test_summary_print_page_keeps_student_order_and_class_page_breaks(self):
        students = [self.class_six_student]
        for roll in range(2, 12):
            students.append(self._create_student(
                f'Summary Class Six Student {roll}',
                f'SUMMARY6{roll:02d}',
                '6',
                roll,
            ))

        class_six_results = [{
            'student': student,
            'photo_available': False,
            'total_marks': Decimal('80.00'),
            'total_possible_marks': Decimal('100.00'),
            'percentage': Decimal('80.00'),
            'overall_gpa': '4.00',
            'overall_grade': 'A',
            'position_display': f'{student.class_roll}th',
        } for student in students]
        class_seven_results = [{
            'student': self.class_seven_student,
            'photo_available': False,
            'total_marks': Decimal('80.00'),
            'total_possible_marks': Decimal('100.00'),
            'percentage': Decimal('80.00'),
            'overall_gpa': '4.00',
            'overall_grade': 'A',
            'position_display': '1st',
        }]
        html = render_to_string('myteacher/student_results_summary_pdf.html', {
            'result_groups': [
                {'class_level': '6', 'results': class_six_results},
                {'class_level': '7', 'results': class_seven_results},
            ],
            'selected_exam': 'Annual',
            'selected_year': 2026,
            'all_classes': True,
            'school_info': SimpleNamespace(
                school_name_bangla='খন্দকার নাসের উদ্দিন মাধ্যমিক বিদ্যালয়',
                school_name_english='Khondokar Naser Uddin High School',
                address='বয়রা, খুলনা, বাংলাদেশ',
                phone_main='+৮৮০',
                phone_alt='',
                email='info@example.com',
                school_code='KNS-001',
            ),
        })

        self.assertIn('break-before: page', html)
        self.assertIn(students[-1].full_name, html)
        for student in students:
            self.assertIn(student.full_name, html)
        self.assertIn('.result-table thead { display: table-header-group; }', html)
        self.assertIn('.report-footer {\n            position: fixed;', html)
        self.assertIn('Khondokar Naser Uddin High School', html)
        self.assertNotIn('Religion:', html)
        self.assertIn('Group: None', html)
        self.assertNotIn('+৮৮০', html)
        self.assertNotIn('info@example.com', html)
        self.assertIn('SL', html)
        self.assertIn('School code: 3574', html)
        self.assertNotIn('KNS-001', html)
        self.assertIn('<span class="developer">Developed by <a', html)
        self.assertIn('Md. Imtiaz Sarder</a>', html)
        self.assertIn('Headmaster', html)
        self.assertLess(html.index(students[-1].full_name), html.index(self.class_seven_student.full_name))


class ResultCardVerificationTests(TestCase):
    def test_signed_result_page_and_plain_text_show_published_marks(self):
        student = Student.objects.create(
            photo='',
            full_name='QR Test Student',
            father_name='Test Father',
            mother_name='Test Mother',
            student_id='1234567',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='6',
            class_roll=1,
            shift='Day',
            mobile_num='01700000000',
            group=None,
            religion='Islam',
        )
        subject = Subject.objects.create(
            subject_name='Bangla 1st',
            subject_code='B101',
            subject_type='1',
            religion='None',
            class_level='6',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        Mark.objects.create(
            student=student,
            subject=subject,
            exam_type='Annual',
            exam_year=2026,
            objective_mark=Decimal('30.00'),
            subjective_mark=Decimal('40.00'),
            class_test_mark=Decimal('10.00'),
            practical_mark=Decimal('0.00'),
        )
        request = RequestFactory().get('/')
        url = _result_card_verification_url(request, student, 'Annual', '2026')
        path = urlsplit(url).path
        self.assertTrue(path.startswith('/published/student-result-online/'))

        unpublished_response = self.client.get(path)
        self.assertEqual(unpublished_response.status_code, 200)
        self.assertEqual(unpublished_response['Content-Type'], 'text/plain; charset=utf-8')
        self.assertContains(unpublished_response, 'SUBJECT-WISE RESULT')
        self.assertContains(
            unpublished_response,
            'This result has not been published by the school.',
        )

        publication = StudentResultPublication.objects.create(
            class_level='6',
            exam_type='Annual',
            exam_year=2026,
            is_published=True,
        )
        top_scorer = Student.objects.create(
            photo='',
            full_name='Top Score Student',
            father_name='Top Father',
            mother_name='Top Mother',
            student_id='7654321',
            gender='Male',
            date_of_birth='2008-02-02',
            current_class='6',
            class_roll=2,
            shift='Day',
            mobile_num='01700000001',
            group=None,
            religion='Islam',
        )
        Mark.objects.create(
            student=top_scorer,
            subject=subject,
            exam_type='Annual',
            exam_year=2026,
            objective_mark=Decimal('35.00'),
            subjective_mark=Decimal('45.00'),
            class_test_mark=Decimal('10.00'),
            practical_mark=Decimal('0.00'),
        )
        response = self.client.get(path)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'QR Test Student')
        self.assertContains(response, 'Student ID')
        self.assertContains(response, 'Annual')
        self.assertContains(response, 'Bangla 1st')
        self.assertContains(response, 'marks-table')
        self.assertContains(response, 'marks-mobile')
        self.assertContains(response, 'EIIN: 117407')
        self.assertContains(response, 'About this result')
        self.assertContains(response, 'Visit the school website')
        self.assertContains(response, 'Md Imtiaz Sarder Joy')
        self.assertContains(response, 'https://www.facebook.com/mdimtiaz.joy.50')
        self.assertContains(response, 'Highest total')
        self.assertContains(response, 'Top Score Student')
        self.assertContains(response, '90')
        self.assertNotContains(response, 'Show plain text here')
        self.assertNotContains(response, 'Bangla 1st 1st')
        self.assertContains(response, 'Open plain-text result')

        text_response = self.client.get(path, {'format': 'text'})
        self.assertEqual(text_response.status_code, 200)
        self.assertEqual(text_response['Content-Type'], 'text/plain; charset=utf-8')
        self.assertContains(text_response, 'SUBJECT-WISE RESULT')
        self.assertContains(text_response, 'Bangla 1st [B101]')
        self.assertContains(text_response, 'Total obtained:')
        self.assertContains(text_response, 'Highest scorer(s): Top Score Student (Roll 2)')
        self.assertContains(text_response, 'This result has been published by the school.')

        publication.is_published = False
        publication.save(update_fields=['is_published', 'updated_at'])
        unpublished_again = self.client.get(path)
        self.assertEqual(unpublished_again['Content-Type'], 'text/plain; charset=utf-8')
        self.assertContains(
            unpublished_again,
            'This result has not been published by the school.',
        )

        token = path.split('/')[-2]
        for legacy_path in (
            f'/myteacher/published/student-result-online/{token}/',
            f'/myteacher/student-results/verify/{token}/',
        ):
            legacy_response = self.client.get(legacy_path, {'format': 'text'})
            self.assertEqual(legacy_response.status_code, 302)
            self.assertEqual(urlsplit(legacy_response['Location']).path, path)
            self.assertEqual(urlsplit(legacy_response['Location']).query, 'format=text')


class DashboardWithoutTeacherProfileTests(TestCase):
    def test_superuser_without_teacher_profile_gets_admin_dashboard(self):
        user = get_user_model().objects.create_superuser(
            username='school-admin',
            email='admin@example.com',
            password='test-password',
        )
        self.client.force_login(user)

        response = self.client.get(reverse('myteacher:dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'School Administration')
        self.assertContains(response, reverse('sms_management:dashboard'))
        self.assertContains(response, 'Back to Website')
        self.assertContains(response, f'href="{reverse("home")}"')
        self.assertContains(response, 'class="pt-home-link"')
        self.assertContains(response, f'action="{reverse("myteacher:logout")}"')
        self.assertContains(response, 'Logout')
        self.assertContains(response, 'MyTeacher Portal')
        self.assertContains(response, 'Administrator Contact')
        self.assertContains(response, 'id="headerClock"')
        self.assertContains(response, '/static/images/logo.png')
        self.assertContains(response, 'Hazi Foyez Uddin Cross Road')
        self.assertNotContains(response, '<nav class="pt-nav"')
        self.assertEqual(response.content.decode().count('<footer'), 1)

    def test_teacher_portal_logout_requires_post_and_ends_the_session(self):
        user = get_user_model().objects.create_superuser(
            username='logout-school-admin',
            email='logout-admin@example.com',
            password='test-password',
        )
        self.client.force_login(user)
        logout_url = reverse('myteacher:logout')

        get_response = self.client.get(logout_url)
        self.assertEqual(get_response.status_code, 405)
        self.assertIn('_auth_user_id', self.client.session)

        post_response = self.client.post(logout_url)

        self.assertRedirects(post_response, reverse('login'))
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertIn('no-store', post_response['Cache-Control'])

    def test_regular_user_without_teacher_profile_is_forbidden(self):
        user = get_user_model().objects.create_user(
            username='student-user',
            password='test-password',
        )
        self.client.force_login(user)

        response = self.client.get(reverse('myteacher:dashboard'))

        self.assertEqual(response.status_code, 403)


class DashboardGreetingTests(TestCase):
    @patch('myteacher.views.timezone.localtime')
    def test_teacher_greeting_uses_local_time_and_sir_honorific(self, localtime):
        user = get_user_model().objects.create_user(
            username='greeting-teacher',
            password='test-password',
        )
        Teacher.objects.create(
            user=user,
            teacher_id='GREETING-1',
            teacher_name='Imtiaz',
            designation='Assistant Teacher',
            mobile='01700000000',
            email='greeting-teacher@example.com',
            teacher_img='teachers/greeting-teacher.jpg',
            assigned_class='6',
        )
        self.client.force_login(user)

        for hour, greeting in ((8, 'Good morning'), (13, 'Good afternoon'), (18, 'Good evening')):
            with self.subTest(hour=hour):
                localtime.return_value = datetime.datetime(2026, 11, 29, hour)
                response = self.client.get(reverse('myteacher:dashboard'))

                self.assertEqual(response.status_code, 200)
                self.assertContains(response, f'{greeting}, Imtiaz Sir')
                self.assertContains(response, 'Use your dashboard to manage assigned classes, routines, and student information all in one place.')
                self.assertContains(response, 'Every lesson you teach can spark curiosity, build confidence, and shape a brighter future.')
                self.assertContains(response, 'ID: GREETING-1')


class DashboardStudentFilterTests(TestCase):
    def test_headmaster_can_auto_filter_students_by_class_with_photos(self):
        user = get_user_model().objects.create_user(
            username='dashboard-headmaster',
            password='test-password',
        )
        Teacher.objects.create(
            user=user,
            teacher_id='DASH-HM-1',
            teacher_name='Dashboard Headmaster',
            designation='Headmaster',
            mobile='01700000000',
            email='dashboard-headmaster@example.com',
            teacher_img='teachers/dashboard-headmaster.jpg',
            assigned_class='6',
        )
        class_six_student = Student.objects.create(
            photo='students/dashboard-class-6.jpg',
            full_name='Class Six Student',
            father_name='Father',
            mother_name='Mother',
            student_id='DASH001',
            current_class='6',
            class_roll=1,
            shift='Day',
            mobile_num='01700000001',
        )
        class_seven_student = Student.objects.create(
            photo='students/dashboard-class-7.jpg',
            full_name='Class Seven Student',
            father_name='Father',
            mother_name='Mother',
            student_id='DASH002',
            current_class='7',
            class_roll=1,
            shift='Day',
            mobile_num='01700000002',
        )
        self.client.force_login(user)

        response = self.client.get(
            reverse('myteacher:dashboard'),
            {'student_class': '7'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['selected_student_class'], '7')
        self.assertEqual(
            list(response.context['class_students'].values_list('pk', flat=True)),
            [class_seven_student.pk],
        )
        self.assertContains(response, 'onchange="this.form.submit()"')
        self.assertContains(response, f'src="{class_seven_student.photo.url}"')
        self.assertContains(response, 'Class 7 Students')
        self.assertNotContains(response, class_six_student.full_name)
        self.assertContains(response, 'option value="7" selected')
        self.assertContains(response, 'td-profile-card')
        self.assertNotIn(
            '<div class="td-card td-profile-card h-100">',
            response.content.decode('utf-8'),
        )


class DashboardTeacherDirectoryTests(TestCase):
    def create_teacher(self, teacher_id, designation, name):
        user = get_user_model().objects.create_user(
            username=f'directory-{teacher_id.lower()}',
            password='test-password',
        )
        return Teacher.objects.create(
            user=user,
            teacher_id=teacher_id,
            teacher_name=name,
            teacher_name_bangla='শিক্ষকের বাংলা নাম',
            designation=designation,
            mobile='01700000000',
            email=f'{teacher_id.lower()}@example.com',
            teacher_img=f'teachers/{teacher_id.lower()}.png',
            assigned_class='6',
            subject='Bangla',
            permanent_address='Permanent address',
            current_address='Current address',
            blood_group='A+',
            date_of_birth=datetime.date(1980, 1, 2),
            father_name_bangla='পিতার নাম',
            father_name_english='Father Name',
            mother_name_bangla='মাতার নাম',
            mother_name_english='Mother Name',
        )

    def setUp(self):
        self.headmaster = self.create_teacher('DIR-HM', 'Headmaster', 'School Headmaster')
        self.teacher = self.create_teacher('DIR-T1', 'Assistant Teacher', 'Directory Teacher')
        self.assistant_headmaster = self.create_teacher(
            'DIR-AHM',
            'Assistant Headmaster',
            'Assistant Headmaster',
        )
        self.staff = SchoolStaffRecord.objects.create(
            teacher_type='STAFF',
            name='Directory Office Assistant',
            designation='Office Assistant',
            image='',
            phone='01700000009',
            email='directory-staff@example.com',
            permanent_address='Staff permanent address',
            current_address='Staff present address',
            blood_group='O+',
            date_of_birth=datetime.date(1990, 3, 4),
            father_name_bangla='কর্মচারীর পিতা',
            father_name_english='Staff Father',
            mother_name_bangla='কর্মচারীর মাতা',
            mother_name_english='Staff Mother',
        )

    def test_headmaster_dashboard_has_a_teacher_staff_details_option(self):
        self.client.force_login(self.headmaster.user)

        response = self.client.get(reverse('myteacher:dashboard'))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['is_headmaster'])
        self.assertContains(
            response,
            f'href="{reverse("myteacher:teacher_directory")}"',
        )
        self.assertContains(
            response,
            f'href="{reverse("myteacher:teacher_staff_usernames")}"',
        )
        self.assertContains(response, 'Teacher/Staff Details')
        self.assertContains(response, 'Teacher/Staff Usernames')
        self.assertNotContains(response, 'Staff Management')
        self.assertNotContains(
            response,
            reverse('myteacher:staff_management'),
        )
        self.assertNotContains(response, 'dir-t1@example.com')

    def test_teacher_profile_link_opens_own_personal_details(self):
        self.client.force_login(self.teacher.user)

        dashboard_response = self.client.get(reverse('myteacher:dashboard'))

        self.assertEqual(dashboard_response.status_code, 200)
        self.assertContains(dashboard_response, 'View Full Profile')
        self.assertContains(
            dashboard_response,
            reverse('sms_management:personal_history'),
        )
        self.assertContains(
            dashboard_response,
            f'href="{reverse("myteacher:profile")}"',
        )
        self.assertNotContains(dashboard_response, 'My Details')
        self.assertNotContains(dashboard_response, 'Teacher Details')
        self.assertNotContains(dashboard_response, 'dir-hm@example.com')

        details_response = self.client.get(reverse('myteacher:profile'))

        self.assertEqual(details_response.status_code, 200)
        self.assertContains(details_response, 'dir-t1@example.com')
        self.assertNotContains(details_response, 'dir-hm@example.com')
        self.assertNotContains(details_response, 'dir-ahm@example.com')

    def test_teacher_staff_details_page_shows_both_tables_in_order(self):
        self.client.force_login(self.headmaster.user)

        response = self.client.get(reverse('myteacher:teacher_directory'))

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        controls_start = html.index('<section class="teacher-directory-controls"')
        report_start = html.index('<section class="teacher-directory-report"')
        for action_label in (
            'Back to Dashboard',
            'Combined Details',
            'Teachers Only',
            'Staff Only',
            'Print / Save Current Details as PDF',
        ):
            with self.subTest(action_label=action_label):
                action_position = html.index(action_label)
                self.assertGreater(action_position, controls_start)
                self.assertLess(action_position, report_start)
        self.assertSetEqual(
            set(response.context['teacher_directory'].values_list('pk', flat=True)),
            {self.headmaster.pk, self.teacher.pk, self.assistant_headmaster.pk},
        )
        self.assertSetEqual(
            set(response.context['staff_directory'].values_list('pk', flat=True)),
            {self.staff.pk},
        )
        self.assertEqual(
            response.context['teacher_directory'].first().pk,
            self.headmaster.pk,
        )
        self.assertContains(response, 'Directory Teacher')
        self.assertContains(response, 'শিক্ষকের বাংলা নাম')
        self.assertContains(response, 'Subject')
        self.assertContains(response, 'Bangla')
        self.assertContains(response, 'Permanent address')
        self.assertContains(response, 'Current address')
        self.assertContains(response, 'A+')
        self.assertContains(response, '02 Jan 1980')
        self.assertContains(response, '01700000000')
        self.assertContains(response, 'dir-t1@example.com')
        self.assertContains(response, 'Index Number: DIR-T1')
        self.assertContains(response, 'পিতার নাম')
        self.assertContains(response, 'Father Name')
        self.assertContains(response, 'মাতার নাম')
        self.assertContains(response, 'Mother Name')
        self.assertContains(response, '@page { size: A4 landscape; margin: 7mm; }')
        self.assertContains(response, 'teacher-directory-table')
        self.assertContains(response, '/static/images/logo.png')
        self.assertContains(response, 'Hazi Foyez Uddin Cross Road, Boyra, GPO-9000, Khulna')
        self.assertContains(response, 'sign-cropped.png')
        self.assertContains(response, 'Print / Save Current Details as PDF')
        self.assertContains(response, 'onclick="window.print()"')
        self.assertContains(response, 'Directory Actions')
        self.assertContains(response, 'Directory Office Assistant')
        self.assertContains(response, 'Office Assistant')
        self.assertContains(response, 'Staff permanent address')
        self.assertContains(response, 'Staff present address')
        self.assertContains(response, 'Staff Father')
        self.assertContains(response, 'Staff Mother')
        self.assertEqual(response.content.decode().count('<table'), 2)
        self.assertLess(html.index('Teacher Details'), html.index('Staff Details'))
        self.assertNotContains(response, 'Assigned Class')
        self.assertNotContains(response, 'Class Teacher')

    def test_headmaster_can_print_teacher_and_staff_details_separately(self):
        self.client.force_login(self.headmaster.user)

        teacher_response = self.client.get(
            reverse('myteacher:teacher_directory'),
            {'scope': 'teachers'},
        )
        self.assertEqual(teacher_response.status_code, 200)
        self.assertContains(teacher_response, 'Directory Teacher')
        self.assertNotContains(teacher_response, 'Directory Office Assistant')
        self.assertEqual(teacher_response.content.decode().count('<table'), 1)

        staff_response = self.client.get(
            reverse('myteacher:teacher_directory'),
            {'scope': 'staff'},
        )
        self.assertEqual(staff_response.status_code, 200)
        self.assertContains(staff_response, 'Directory Office Assistant')
        self.assertNotContains(staff_response, 'Directory Teacher')
        self.assertEqual(staff_response.content.decode().count('<table'), 1)

    def test_headmaster_can_set_and_print_only_new_credentials(self):
        self.client.force_login(self.headmaster.user)
        staff_user = get_user_model().objects.create_user(
            username='old-staff-login',
            password='Original-Staff-Password-2026!',
        )
        StaffAccount.objects.create(staff=self.staff, user=staff_user)
        unlinked_staff = SchoolStaffRecord.objects.create(
            teacher_type='STAFF',
            name='Unlinked Cleaner',
            designation='Cleaner',
            image='',
            phone='01700000011',
            email='unlinked-cleaner@example.com',
            permanent_address='Cleaner permanent address',
            current_address='Cleaner present address',
            order=1,
        )

        get_response = self.client.get(reverse('myteacher:teacher_staff_usernames'))

        self.assertEqual(get_response.status_code, 200)
        self.assertContains(get_response, 'Teacher and Staff Login Credentials')
        self.assertContains(get_response, self.teacher.user.get_username())
        self.assertContains(get_response, 'old-staff-login')
        self.assertContains(get_response, 'No login account')
        self.assertContains(get_response, 'size: A4 portrait;')
        self.assertNotContains(get_response, 'test-password')
        self.assertNotContains(get_response, 'Original-Staff-Password-2026!')

        teacher_username = 'updated-directory-teacher'
        teacher_password = 'Teacher-Portal-Access-2026!'
        staff_username = 'updated-directory-staff'
        staff_password = 'Staff-Portal-Access-2026!'
        unlinked_username = 'new-cleaner-login'
        unlinked_password = 'Cleaner-Portal-Access-2026!'
        post_data = {
            f'teacher_{self.teacher.pk}_update': 'on',
            f'teacher_{self.teacher.pk}_username': teacher_username,
            f'teacher_{self.teacher.pk}_password': teacher_password,
            f'staff_{self.staff.pk}_update': 'on',
            f'staff_{self.staff.pk}_username': staff_username,
            f'staff_{self.staff.pk}_password': staff_password,
            f'staff_{unlinked_staff.pk}_update': 'on',
            f'staff_{unlinked_staff.pk}_username': unlinked_username,
            f'staff_{unlinked_staff.pk}_password': unlinked_password,
        }
        response = self.client.post(
            reverse('myteacher:teacher_staff_usernames'),
            post_data,
        )

        self.assertEqual(response.status_code, 200)
        for credential in (
            teacher_username,
            teacher_password,
            staff_username,
            staff_password,
            unlinked_username,
            unlinked_password,
        ):
            with self.subTest(credential=credential):
                self.assertContains(response, credential)
        self.assertContains(response, 'credentials-ready')
        self.assertIn('no-store', response['Cache-Control'])
        self.assertIn('no-cache', response['Cache-Control'])
        self.teacher.user.refresh_from_db()
        self.assertEqual(self.teacher.user.get_username(), teacher_username)
        self.assertTrue(self.teacher.user.check_password(teacher_password))
        self.assertFalse(self.teacher.user.check_password('test-password'))
        staff_user.refresh_from_db()
        self.assertEqual(staff_user.get_username(), staff_username)
        self.assertTrue(staff_user.check_password(staff_password))
        self.assertFalse(staff_user.check_password('Original-Staff-Password-2026!'))
        created_account = StaffAccount.objects.select_related('user').get(staff=unlinked_staff)
        self.assertEqual(created_account.user.get_username(), unlinked_username)
        self.assertTrue(created_account.user.check_password(unlinked_password))

    def test_bulk_credential_validation_prevents_partial_password_changes(self):
        self.client.force_login(self.headmaster.user)
        response = self.client.post(
            reverse('myteacher:teacher_staff_usernames'),
            {
                f'teacher_{self.teacher.pk}_update': 'on',
                f'teacher_{self.teacher.pk}_username': 'would-have-changed',
                f'teacher_{self.teacher.pk}_password': 'Teacher-Portal-Access-2026!',
                f'staff_{self.staff.pk}_update': 'on',
                f'staff_{self.staff.pk}_username': 'weak-password-user',
                f'staff_{self.staff.pk}_password': '123',
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Credentials were not changed')
        self.assertNotContains(response, 'Teacher-Portal-Access-2026!')
        self.teacher.user.refresh_from_db()
        self.assertEqual(self.teacher.user.get_username(), f'directory-{self.teacher.teacher_id.lower()}')
        self.assertTrue(self.teacher.user.check_password('test-password'))

    def test_assistant_headmaster_profile_is_private_and_directory_is_forbidden(self):
        self.client.force_login(self.assistant_headmaster.user)

        dashboard_response = self.client.get(reverse('myteacher:dashboard'))

        self.assertEqual(dashboard_response.status_code, 200)
        self.assertFalse(dashboard_response.context['is_headmaster'])
        self.assertContains(dashboard_response, 'View Full Profile')
        self.assertNotContains(dashboard_response, 'My Details')

        profile_response = self.client.get(reverse('myteacher:profile'))
        self.assertEqual(profile_response.status_code, 200)
        self.assertContains(profile_response, 'dir-ahm@example.com')
        self.assertNotContains(profile_response, 'dir-t1@example.com')

        details_response = self.client.get(reverse('myteacher:teacher_directory'))
        self.assertEqual(details_response.status_code, 403)
        credentials_response = self.client.get(
            reverse('myteacher:teacher_staff_usernames'),
        )
        self.assertEqual(credentials_response.status_code, 403)


class TestimonialSavedRecordsTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            username='testimonial-headmaster',
            password='test-password',
        )
        self.user = user
        Teacher.objects.create(
            user=user,
            teacher_id='TEST-HM-1',
            teacher_name='Headmaster',
            designation='Headmaster',
            mobile='01700000000',
            email='testimonial-headmaster@example.com',
            teacher_img='',
            assigned_class='10',
        )
        self.client.force_login(user)
        self.student = Student.objects.create(
            full_name='Testimonial Student',
            father_name='Student Father',
            mother_name='Student Mother',
            student_id='TEST101',
            current_class='10',
            class_roll=12,
            shift='Day',
            mobile_num='01700000000',
        )
        self.testimonial = Testimonial.objects.create(
            student=self.student,
            serial_number=21,
            generated_date=datetime.date(2025, 6, 1),
            name='Saved Testimonial Name',
            father_name='Saved Father',
            mother_name='Saved Mother',
            class_level='10',
            group='Science',
            roll='12',
            registration='REG-12',
            session='2024-2025',
            date_of_birth='01/01/2008',
            gender='Female',
            candidate_type='Regular',
        )

    def test_departure_list_has_a_styled_back_to_dashboard_link(self):
        response = self.client.get(reverse('myteacher:student_departures'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            f'href="{reverse("myteacher:dashboard")}"',
        )
        self.assertContains(response, 'class="dp-back-btn"')
        self.assertContains(response, 'Back to Dashboard')

    def test_departure_form_filters_students_by_class(self):
        class_six_student = Student.objects.create(
            full_name='Class Six Student',
            father_name='Student Father',
            mother_name='Student Mother',
            student_id='TEST006',
            current_class='6',
            class_roll=2,
            shift='Day',
            mobile_num='01700000002',
        )
        response = self.client.get(reverse('myteacher:student_departures'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="departure-class-filter"')
        self.assertContains(response, 'value="">All classes</option>')
        self.assertContains(response, 'id="departure-student-search"')
        self.assertContains(response, 'id="departure-student-suggestions"')
        self.assertContains(response, 'class="departure-student-suggestions"')
        self.assertNotContains(response, '<datalist')
        self.assertContains(response, 'id="departure-student-select"')
        self.assertContains(response, 'data-class="10"')
        self.assertContains(response, 'data-class="6"')
        self.assertContains(response, 'Class ও Student dropdown auto-select হবে।')
        self.assertContains(response, 'Departure list search (নাম / ID / roll)')
        self.assertContains(response, 'Student dropdown-এ প্রভাব ফেলবে না।')
        self.assertContains(response, self.student.full_name)
        self.assertContains(response, class_six_student.full_name)

    def test_departure_list_search_filters_departed_students_only(self):
        matching_departed_student = Student.objects.create(
            full_name='Searchable Departed Student',
            father_name='Student Father',
            mother_name='Student Mother',
            student_id='DEP1001',
            current_class='7',
            class_roll=2,
            shift='Day',
            mobile_num='01700000002',
            departure_status='transferred',
        )
        other_departed_student = Student.objects.create(
            full_name='Other Departed Student',
            father_name='Student Father',
            mother_name='Student Mother',
            student_id='DEP1002',
            current_class='8',
            class_roll=3,
            shift='Day',
            mobile_num='01700000003',
            departure_status='left_school',
        )

        response = self.client.get(
            reverse('myteacher:student_departures'),
            {'q': 'Searchable'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            list(response.context['departed_students']),
            [matching_departed_student],
        )
        self.assertIn(self.student, response.context['available_students'])
        self.assertContains(response, matching_departed_student.full_name)
        self.assertNotContains(response, other_departed_student.full_name)

    def test_saved_testimonials_are_listed_and_selecting_one_loads_saved_values(self):
        response = self.client.get(
            reverse('myteacher:testimonial'),
            {'student_id': self.student.pk},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Saved Testimonials')
        self.assertContains(response, f'value="{self.student.pk}" selected')
        self.assertContains(response, 'Saved Testimonial Name')
        self.assertContains(response, 'value="Saved Father"')
        self.assertContains(response, 'value="Saved Mother"')
        self.assertContains(response, reverse('myteacher:testimonial_blank', args=['current']))
        self.assertContains(response, reverse('myteacher:testimonial_blank', args=['ssc_passed']))

    def test_departed_student_testimonial_automatically_uses_past_tense(self):
        self.student.departure_status = 'transferred'
        self.student.save(update_fields=['departure_status'])

        response = self.client.get(
            reverse('myteacher:testimonial'),
            {'student_id': self.student.pk},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['values']['status'], 'current_past')
        self.assertContains(response, '<option value="current_past" selected>')

        response = self.client.post(
            reverse('myteacher:testimonial'),
            {
                'student_id': self.student.pk,
                'name': self.student.full_name,
                'father_name': self.student.father_name,
                'mother_name': self.student.mother_name,
                'class_level': self.student.current_class,
                'group': 'Science',
                'roll': str(self.student.class_roll),
                'registration': 'REG-12',
                'session': '2024-2025',
                'date_of_birth': '01/01/2008',
                'gender': 'Female',
                'status': 'current_present',
                'ssc_year': '',
                'ssc_board': '',
                'candidate_type': 'Regular',
                'gpa': '',
            },
        )

        self.assertEqual(response.status_code, 200)
        self.testimonial.refresh_from_db()
        self.assertEqual(self.testimonial.status, 'current_past')
        self.assertContains(response, 'was a student of Class')

    def test_departure_list_archives_student_without_removing_historical_result(self):
        subject = Subject.objects.create(
            subject_name='Mathematics',
            subject_code='M100',
            subject_type='1',
            class_level='10',
            full_mark=Decimal('100.00'),
        )
        Mark.objects.create(
            student=self.student,
            subject=subject,
            exam_type='Annual',
            exam_year=2025,
            objective_mark=Decimal('30.00'),
            subjective_mark=Decimal('40.00'),
            class_test_mark=Decimal('10.00'),
        )

        response = self.client.post(
            reverse('myteacher:student_departures'),
            {
                'student_id': self.student.pk,
                'departure_status': 'deceased',
                'departure_date': '2025-06-10',
            },
        )

        self.assertRedirects(response, reverse('myteacher:student_departures'))
        self.student.refresh_from_db()
        self.assertEqual(self.student.departure_status, 'deceased')
        self.assertEqual(self.student.departure_date, datetime.date(2025, 6, 10))
        self.assertEqual(Mark.objects.filter(student=self.student).count(), 1)

        roster_response = self.client.get(reverse('myteacher:student_list'))
        self.assertEqual(roster_response.status_code, 200)
        self.assertNotIn(self.student, roster_response.context['students'])

        result_response = self.client.get(
            reverse('myteacher:student_result_pdf', args=[self.student.pk]),
            {'exam_type': 'Annual', 'exam_year': '2025'},
        )
        self.assertEqual(result_response.status_code, 200)
        self.assertContains(result_response, self.student.full_name)

        departed_response = self.client.get(reverse('myteacher:student_departures'))
        self.assertContains(departed_response, self.student.full_name)

    def test_transferred_student_can_return_with_previous_class_and_roll(self):
        self.student.departure_status = 'transferred'
        self.student.departure_date = datetime.date(2025, 6, 10)
        self.student.save(update_fields=['departure_status', 'departure_date'])

        response = self.client.post(
            reverse('myteacher:student_departures'),
            {
                'action': 'restore_same_class',
                'student_id': self.student.pk,
            },
        )

        self.assertRedirects(response, reverse('myteacher:student_departures'))
        self.student.refresh_from_db()
        self.assertEqual(self.student.departure_status, 'active')
        self.assertEqual(self.student.current_class, '10')
        self.assertEqual(self.student.class_roll, 12)
        self.assertIsNone(self.student.departure_date)

    def test_transferred_student_returning_to_another_class_gets_last_roll(self):
        self.student.departure_status = 'transferred'
        self.student.save(update_fields=['departure_status'])
        Student.objects.create(
            full_name='Class Seven Roll Four',
            father_name='Father',
            mother_name='Mother',
            student_id='RET7001',
            current_class='7',
            class_roll=4,
            shift='Day',
            mobile_num='01700000000',
        )
        Student.objects.create(
            full_name='Class Seven Roll Eight',
            father_name='Father',
            mother_name='Mother',
            student_id='RET7002',
            current_class='7',
            class_roll=8,
            shift='Day',
            mobile_num='01700000000',
        )

        response = self.client.post(
            reverse('myteacher:student_departures'),
            {
                'action': 'restore_new_class',
                'student_id': self.student.pk,
                'target_class': '7',
            },
        )

        self.assertRedirects(response, reverse('myteacher:student_departures'))
        self.student.refresh_from_db()
        self.assertEqual(self.student.departure_status, 'active')
        self.assertEqual(self.student.current_class, '7')
        self.assertEqual(self.student.class_roll, 9)

    def test_same_class_return_is_blocked_if_previous_roll_is_taken(self):
        self.student.departure_status = 'transferred'
        self.student.save(update_fields=['departure_status'])
        Student.objects.create(
            full_name='Replacement at Previous Roll',
            father_name='Father',
            mother_name='Mother',
            student_id='RET1001',
            current_class='10',
            class_roll=12,
            shift='Day',
            mobile_num='01700000000',
        )

        response = self.client.post(
            reverse('myteacher:student_departures'),
            {
                'action': 'restore_same_class',
                'student_id': self.student.pk,
            },
        )

        self.assertEqual(response.status_code, 200)
        self.student.refresh_from_db()
        self.assertEqual(self.student.departure_status, 'transferred')
        self.assertContains(response, 'roll 12 ইতিমধ্যে ব্যবহৃত হচ্ছে')

    def test_family_relocation_is_a_valid_reason_and_can_be_reversed(self):
        response = self.client.post(
            reverse('myteacher:student_departures'),
            {
                'student_id': self.student.pk,
                'departure_status': 'family_relocation',
                'departure_date': '',
            },
        )

        self.assertRedirects(response, reverse('myteacher:student_departures'))
        self.student.refresh_from_db()
        self.assertEqual(self.student.departure_status, 'family_relocation')

        response = self.client.get(reverse('myteacher:student_departures'))
        self.assertContains(response, 'Family Relocation')
        self.assertContains(response, 'Keep Previous Class / Roll')

        response = self.client.post(
            reverse('myteacher:student_departures'),
            {
                'action': 'restore_same_class',
                'student_id': self.student.pk,
            },
        )

        self.assertRedirects(response, reverse('myteacher:student_departures'))
        self.student.refresh_from_db()
        self.assertEqual(self.student.departure_status, 'active')

    def test_left_school_is_a_separate_departure_status(self):
        response = self.client.post(
            reverse('myteacher:student_departures'),
            {
                'student_id': self.student.pk,
                'departure_status': 'left_school',
                'departure_date': '',
            },
        )

        self.assertRedirects(response, reverse('myteacher:student_departures'))
        self.student.refresh_from_db()
        self.assertEqual(self.student.departure_status, 'left_school')
        self.assertEqual(
            dict(Student.DEPARTURE_STATUS_CHOICES)['left_school'],
            'Left School',
        )

    def test_transfer_destination_is_optional_and_shown_in_departure_list(self):
        response = self.client.post(
            reverse('myteacher:student_departures'),
            {
                'student_id': self.student.pk,
                'departure_status': 'transferred',
                'departure_date': '',
                'departure_details': 'Nobinagar High School',
            },
        )

        self.assertRedirects(response, reverse('myteacher:student_departures'))
        self.student.refresh_from_db()
        self.assertEqual(self.student.departure_details, 'Nobinagar High School')

        response = self.client.get(reverse('myteacher:student_departures'))
        self.assertContains(response, 'Nobinagar High School')
        self.assertContains(response, 'Destination school (optional)')

    def test_departure_list_shows_photos_and_print_report_contains_selected_details(self):
        self.student.photo = 'students/departure-report-photo.jpg'
        self.student.registration_number = 'REG-12'
        self.student.gender = 'Female'
        self.student.date_of_birth = datetime.date(2008, 1, 1)
        self.student.blood_group = 'O+'
        self.student.shift = 'Morning'
        self.student.group = 'Science'
        self.student.departure_status = 'transferred'
        self.student.departure_date = datetime.date(2025, 6, 10)
        self.student.departure_details = 'Nobinagar High School'
        self.student.save(update_fields=[
            'photo',
            'registration_number',
            'gender',
            'date_of_birth',
            'blood_group',
            'shift',
            'group',
            'departure_status',
            'departure_date',
            'departure_details',
        ])
        other_student = Student.objects.create(
            full_name='Unselected Departed Student',
            father_name='Other Father',
            mother_name='Other Mother',
            student_id='TEST102',
            current_class='9',
            class_roll=20,
            shift='Day',
            mobile_num='01700000000',
            departure_status='left_school',
        )

        list_response = self.client.get(reverse('myteacher:student_departures'))
        self.assertEqual(list_response.status_code, 200)
        self.assertContains(list_response, 'src="/media/students/departure-report-photo.jpg"')
        self.assertContains(list_response, 'data-departure-select')
        self.assertContains(list_response, 'Print Selected A4 Report')
        for detail in (
            self.student.father_name,
            self.student.mother_name,
            self.student.registration_number,
            'Gender: Female',
            'Date of birth: 01 Jan 2008',
            'Blood group: O+',
            'Group: Science',
            'Shift: Morning',
            self.student.mobile_num,
        ):
            self.assertContains(list_response, detail)

        report_response = self.client.get(
            reverse('myteacher:student_departure_report'),
            {'student_ids': [str(self.student.pk)]},
        )

        self.assertEqual(report_response.status_code, 200)
        self.assertEqual(report_response.context['students'], [self.student])
        self.assertContains(report_response, self.student.full_name)
        self.assertContains(report_response, 'Nobinagar High School')
        self.assertContains(report_response, 'src="/media/students/departure-report-photo.jpg"')
        self.assertContains(report_response, '@page { size: A4 portrait;')
        self.assertContains(report_response, 'window.print()')
        self.assertNotContains(report_response, other_student.full_name)

    def test_saving_an_existing_testimonial_edits_instead_of_duplicating(self):
        response = self.client.post(
            reverse('myteacher:testimonial'),
            {
                'student_id': self.student.pk,
                'name': 'Edited Testimonial Name',
                'father_name': 'Edited Father',
                'mother_name': 'Edited Mother',
                'class_level': '10',
                'group': 'Science',
                'roll': '13',
                'registration': 'REG-13',
                'session': '2024-2025',
                'date_of_birth': '01/01/2008',
                'gender': 'Female',
                'status': 'current',
                'ssc_year': '',
                'ssc_board': '',
                'candidate_type': 'Regular',
                'gpa': '',
            },
        )

        self.assertEqual(response.status_code, 200)
        self.testimonial.refresh_from_db()
        self.assertEqual(Testimonial.objects.count(), 1)
        self.assertEqual(self.testimonial.name, 'Edited Testimonial Name')
        self.assertEqual(self.testimonial.serial_number, 21)
        self.assertContains(response, '&ldquo;I wish her every success in life.&rdquo;')
        self.assertNotContains(response, 'Student ID: <strong>')
        self.assertNotContains(response, 'Compared by')

    def test_blank_testimonial_print_pages_support_each_student_status(self):
        for status in ('current', 'current_present', 'current_past', 'ssc_passed'):
            with self.subTest(status=status):
                response = self.client.get(reverse(
                    'myteacher:testimonial_blank',
                    args=[status],
                ))

                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context['print_only'])
                self.assertTrue(response.context['blank_template'])
                self.assertEqual(response.context['blank_status'], status)
                self.assertContains(response, 'Print / Save PDF')
                self.assertNotContains(response, 'A Chrome or Edge browser is required')

        self.assertEqual(Testimonial.objects.count(), 1)

    def test_blank_testimonial_templates_have_status_specific_text_and_handwriting_lines(self):
        current_html = render_to_string('myteacher/testimonial.html', {
            'generated': True,
            'blank_template': True,
            'blank_status': 'current',
            'values': {},
        })
        ssc_html = render_to_string('myteacher/testimonial.html', {
            'generated': True,
            'blank_template': True,
            'blank_status': 'ssc_passed',
            'values': {},
        })
        current_past_html = render_to_string('myteacher/testimonial.html', {
            'generated': True,
            'blank_template': True,
            'blank_status': 'current_past',
            'values': {},
        })

        self.assertIn('is a student of Class', current_html)
        self.assertIn('is presently reading in this school', current_html)
        self.assertIn('was a student of Class', current_past_html)
        self.assertIn('read in this school', current_past_html)
        self.assertNotIn('passed the Secondary School Certificate', current_html)
        self.assertIn('passed the Secondary School Certificate', ssc_html)
        self.assertIn('class="handwrite-field field-name"', ssc_html)
        self.assertIn('class="handwrite-field field-date"', current_html)
        self.assertEqual(current_html.count('images/jsc-logo-transparent.png'), 2)

    def test_saved_testimonial_pdf_route_opens_browser_print_page(self):
        token = TimestampSigner().sign_object({
            'user_id': self.user.pk,
            'student_id': self.student.pk,
        })

        response = self.client.get(
            reverse('myteacher:testimonial_pdf'),
            {'token': token},
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['print_only'])
        self.assertContains(response, self.testimonial.name)
        self.assertContains(response, 'Print / Save PDF')
        self.assertNotContains(response, 'A Chrome or Edge browser is required')

    def test_non_headmaster_cannot_open_blank_testimonial_print_page(self):
        user = get_user_model().objects.create_user(
            username='regular-testimonial-user',
            password='test-password',
        )
        self.client.force_login(user)

        response = self.client.get(reverse(
            'myteacher:testimonial_blank',
            args=['current'],
        ))

        self.assertEqual(response.status_code, 403)


class ClassTeacherDepartureAccessTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='class-teacher-departures',
            password='test-password',
        )
        self.teacher = Teacher.objects.create(
            user=self.user,
            teacher_id='CT-DEP-1',
            teacher_name='Class Teacher',
            designation='Assistant Teacher',
            mobile='01700000111',
            email='class-teacher-departures@example.com',
            teacher_img='teachers/class-teacher.png',
            assigned_class='6',
            is_class_teacher=True,
            class_teacher_of='6',
        )
        self.own_student = self.create_student(
            'CTDEP001',
            'Assigned Class Student',
            '6',
            'active',
        )
        self.other_student = self.create_student(
            'CTDEP002',
            'Other Class Student',
            '7',
            'active',
        )
        self.own_departed_student = self.create_student(
            'CTDEP003',
            'Assigned Departed Student',
            '6',
            'transferred',
        )
        self.other_departed_student = self.create_student(
            'CTDEP004',
            'Other Departed Student',
            '7',
            'left_school',
        )
        self.client.force_login(self.user)

    @staticmethod
    def create_student(student_id, name, class_level, departure_status):
        return Student.objects.create(
            full_name=name,
            father_name='Student Father',
            mother_name='Student Mother',
            student_id=student_id,
            current_class=class_level,
            class_roll=1,
            shift='Day',
            mobile_num='01700000001',
            departure_status=departure_status,
        )

    def test_class_teacher_can_only_view_and_print_departures_for_assigned_class(self):
        self.assertTrue(self.teacher.can_manage_student_departures)
        response = self.client.get(reverse('myteacher:student_departures'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context['available_students']), [self.own_student])
        self.assertEqual(list(response.context['departed_students']), [self.own_departed_student])
        self.assertEqual(response.context['class_choices'], [('6', 'Class 6')])
        self.assertFalse(response.context['can_restore_departures'])
        self.assertContains(response, self.own_student.full_name)
        self.assertNotContains(response, self.other_student.full_name)
        self.assertContains(response, self.own_departed_student.full_name)
        self.assertNotContains(response, self.other_departed_student.full_name)
        self.assertNotContains(response, 'Keep Previous Class / Roll')

        dashboard_response = self.client.get(reverse('myteacher:dashboard'))
        self.assertTrue(dashboard_response.context['can_access_departure_management'])
        self.assertContains(
            dashboard_response,
            reverse('myteacher:student_departures'),
        )

        report_response = self.client.get(
            reverse('myteacher:student_departure_report'),
            {'student_ids': [str(self.own_departed_student.pk)]},
        )
        self.assertEqual(report_response.status_code, 200)
        self.assertContains(report_response, self.own_departed_student.full_name)
        self.assertNotContains(report_response, self.other_departed_student.full_name)

        unauthorized_report = self.client.get(
            reverse('myteacher:student_departure_report'),
            {'student_ids': [str(self.other_departed_student.pk)]},
        )
        self.assertEqual(unauthorized_report.status_code, 403)

    def test_class_teacher_can_add_own_student_but_cannot_add_or_restore_another_class(self):
        response = self.client.post(
            reverse('myteacher:student_departures'),
            {
                'student_id': self.own_student.pk,
                'departure_status': 'transferred',
            },
        )
        self.assertRedirects(response, reverse('myteacher:student_departures'))
        self.own_student.refresh_from_db()
        self.assertEqual(self.own_student.departure_status, 'transferred')

        unauthorized_add = self.client.post(
            reverse('myteacher:student_departures'),
            {
                'student_id': self.other_student.pk,
                'departure_status': 'transferred',
            },
        )
        self.assertEqual(unauthorized_add.status_code, 200)
        self.other_student.refresh_from_db()
        self.assertEqual(self.other_student.departure_status, 'active')

        unauthorized_restore = self.client.post(
            reverse('myteacher:student_departures'),
            {
                'action': 'restore_same_class',
                'student_id': self.own_departed_student.pk,
            },
        )
        self.assertEqual(unauthorized_restore.status_code, 403)
        self.own_departed_student.refresh_from_db()
        self.assertEqual(self.own_departed_student.departure_status, 'transferred')

    def test_departure_permission_can_be_revoked_from_class_teacher_assignment(self):
        self.teacher.can_manage_student_departures = False
        self.teacher.save(update_fields=['can_manage_student_departures'])

        response = self.client.get(reverse('myteacher:student_departures'))
        dashboard_response = self.client.get(reverse('myteacher:dashboard'))

        self.assertEqual(response.status_code, 403)
        self.assertFalse(dashboard_response.context['can_access_departure_management'])
        self.assertNotContains(dashboard_response, reverse('myteacher:student_departures'))

        teacher_admin_fieldsets = dict(TeacherAdmin.fieldsets)
        self.assertIn(
            'can_manage_student_departures',
            teacher_admin_fieldsets['Class Teacher Assignment']['fields'],
        )
        self.assertIn('can_manage_student_departures', ClassTeacherAccessAdmin.fields)


class IDCardTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            username='headmaster-id-card',
            password='test-password',
        )
        Teacher.objects.create(
            user=user,
            teacher_id='HM-ID-1',
            teacher_name='Headmaster',
            designation='Headmaster',
            mobile='01700000000',
            email='headmaster-id@example.com',
            teacher_img='',
            assigned_class='7',
        )
        self.client.force_login(user)

    def test_id_card_shows_two_sides_and_expiry_defaults_to_year_end(self):
        student = Student.objects.create(
            photo='students/card-photo.jpg',
            full_name='Card Test Student',
            father_name='Father Test',
            mother_name='Mother Test',
            student_id='7775364',
            date_of_birth=None,
            blood_group='',
            current_class='7',
            class_roll=21,
            shift='Day',
            mobile_num='01714939123',
            group='Science',
        )

        response = self.client.get(reverse('myteacher:id_cards'), {'class_level': '7'})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Back to Student Corner')
        self.assertContains(response, reverse('myteacher:student_corner'))
        self.assertContains(response, f'id="card-front-{student.pk}"')
        self.assertContains(response, f'id="card-back-{student.pk}"')
        self.assertContains(response, 'width: 210px; min-width: 210px; max-width: 210px;')
        self.assertContains(response, 'height: 332px; min-height: 332px; max-height: 332px;')
        self.assertContains(response, 'white-space: nowrap;')
        self.assertContains(response, '<span class="name-text">Card Test Student</span>')
        self.assertContains(response, 'Khondokar Naser Uddin<br>High School')
        self.assertContains(response, 'height: 54px; box-sizing: border-box; display: flex; align-items: center; gap: 4px;')
        self.assertContains(response, 'font-size: 10.5px; font-weight: 900; line-height: 1.05;')
        self.assertContains(response, 'font-size: 10pt; font-weight: 900; line-height: 1.08;')
        self.assertContains(response, 'font-size: var(--card-font-size, 7.2pt);')
        self.assertContains(response, '<option value="7.2pt" selected>Normal</option>')
        self.assertContains(response, 'width: 60px; min-width: 60px; font-weight: 800; white-space: nowrap;')
        self.assertContains(response, 'background: var(--label-badge-bg, var(--maroon));')
        self.assertContains(response, 'border-radius: 999px;')
        self.assertContains(response, 'top: 0; left: 0;')
        self.assertContains(response, 'width: 100%; height: 76px;')
        self.assertContains(response, 'border-radius: 0 0 50% 50% / 0 0 18% 18%;')
        self.assertContains(response, 'top: 58px; left: 0;')
        self.assertContains(response, 'width: 100%; height: 22px;')
        self.assertContains(response, 'border-radius: 0 0 50% 50% / 0 0 72% 72%;')
        self.assertContains(response, 'display: flex; justify-content: center; margin: -10px 0 1px;')
        self.assertContains(response, 'Blood Group')
        self.assertNotContains(response, 'A HOME OF QUALITY')
        self.assertContains(response, '--card-font: "Times New Roman", Times, serif;')
        self.assertContains(response, '-webkit-line-clamp: 2;')
        self.assertContains(response, 'font-size: 8.2pt; font-weight: 800; line-height: 1.15;')
        self.assertContains(response, 'width: 38px; height: auto; object-fit: contain;')
        self.assertContains(response, 'transform: translateY(-4px);')
        self.assertContains(response, 'src="/static/images/sign-cropped.png"')
        self.assertContains(response, "signature.style.transform = 'translateY(-4px)';")
        self.assertContains(response, 'scale: 8,')
        self.assertContains(response, 'card.classList.contains(\'id-card-front\')')
        self.assertContains(response, 'linear-gradient(12deg, ${primaryColor} 0 67%, ${sloganBg} 67% 73%, transparent 73%)')
        self.assertContains(response, 'font-size: 6.5pt; font-weight: 800;')
        self.assertContains(response, '.sig-text + .sig-text { margin-top: 1px; }')
        self.assertEqual(response.content.count(b'class="card-watermark"'), 1)
        self.assertContains(response, 'Card Test Student')
        self.assertContains(response, 'N/A')
        self.assertContains(response, 'Guardian Mobile')
        self.assertEqual(response.content.count(b'class="back-family-row parent-name-row"'), 2)
        self.assertContains(response, '.back-family-row.parent-name-row { height: 19px; overflow: hidden; }')
        self.assertContains(response, '01714939123')
        self.assertContains(response, 'knuhighschool1994@gmail.com')
        self.assertContains(response, f'data-student-name="{student.full_name}"')
        self.assertContains(response, f'data-student-father="{student.father_name}"')
        self.assertContains(response, f'data-student-mother="{student.mother_name}"')
        self.assertContains(response, f'data-student-class="{student.current_class}"')
        self.assertContains(response, 'School Phone: 01714939122&nbsp;|&nbsp;Email: knuhighschool1994@gmail.com')
        self.assertContains(response, 'qrcodejs/1.0.0/qrcode.min.js')
        self.assertContains(response, 'Website: https://knuhighschool.pythonanywhere.com/')
        self.assertContains(response, 'https://knuhighschool.pythonanywhere.com/')
        card_html = response.content.decode()
        qr_content_start = card_html.index('const qrContent = [')
        qr_content_end = card_html.index('].join', qr_content_start)
        qr_content = card_html[qr_content_start:qr_content_end]
        self.assertLess(qr_content.index('School: Khondokar Naser Uddin High School'), qr_content.index('Student:'))
        self.assertLess(qr_content.index('Student:'), qr_content.index('Father:'))
        self.assertLess(qr_content.index('Father:'), qr_content.index('Mother:'))
        self.assertLess(qr_content.index('Mother:'), qr_content.index('Class:'))
        self.assertLess(qr_content.index('Class:'), qr_content.index('Phone: 01714939122'))
        self.assertLess(qr_content.index('Phone: 01714939122'), qr_content.index('Website:'))
        self.assertLess(card_html.index('<div class="photo-area">'), card_html.index('<div class="id-card-label">'))
        self.assertLess(card_html.index('<div class="id-card-label">'), card_html.index('<span class="name-text">'))
        self.assertLess(card_html.index('<span class="name-text">'), card_html.index('<div class="student-id-text">'))
        self.assertLess(card_html.index('<div class="student-id-text">'), card_html.index('<div class="details-container">'))
        self.assertLess(card_html.index('<div class="header back-header">'), card_html.index('<div class="back-emblem">'))
        self.assertLess(card_html.index('<div class="back-emblem">'), card_html.index("Father's Name"))
        self.assertLess(card_html.index("Father's Name"), card_html.index('Valid Until:'))
        self.assertLess(card_html.index('Valid Until:'), card_html.index('If found, please return'))
        self.assertEqual(
            response.context['default_expiry_date'],
            datetime.date(datetime.date.today().year, 12, 31),
        )

    def test_front_header_uses_full_width_palette_and_overlapping_photo(self):
        Student.objects.create(
            full_name='Header Layout Student',
            father_name='Father',
            mother_name='Mother',
            student_id='HDR-1',
            date_of_birth=None,
            blood_group='',
            current_class='7',
            class_roll=1,
            shift='Day',
            mobile_num='',
            group='General',
        )
        response = self.client.get(reverse('myteacher:id_cards'), {'class_level': '7'})

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'width: 100%; height: 76px;')
        self.assertContains(response, 'background: linear-gradient(145deg, var(--card-header-bg1, var(--maroon-dark)), var(--card-header-bg2, var(--maroon)));')
        self.assertContains(response, 'border-radius: 0 0 50% 50% / 0 0 18% 18%;')
        self.assertContains(response, 'top: 58px; left: 0;')
        self.assertContains(response, 'border-radius: 0 0 50% 50% / 0 0 72% 72%;')
        self.assertContains(response, 'margin: -10px 0 1px;')
        self.assertContains(response, 'height: 56px; box-sizing: border-box; background: var(--card-header-bg1, var(--maroon));')
        self.assertContains(response, 'width: 36px; height: 36px; box-sizing: border-box; border-radius: 50%; padding: 2px;')
        self.assertContains(response, 'border-radius: 50%; object-fit: contain;')
        self.assertContains(response, 'display: flex; align-items: flex-start; margin-bottom: 1.5px;')
        card_html = response.content.decode()
        self.assertLess(card_html.index('Headmaster</div>'), card_html.index('MD. SALIM SARDER'))
        self.assertLess(card_html.index('MD. SALIM SARDER'), card_html.index('Mob: 01714939122'))


class StudentPromotionTests(TestCase):
    def test_manual_promotion_skips_classes_and_appends_after_last_roll(self):
        self.create_class_teacher('8')
        existing = self.create_student('PROM1001', '10', 30)
        student = self.create_student('PROM8001', '8', 5)

        response = self.client.post(
            reverse('myteacher:student_promotion'),
            {
                'selected_class': '8',
                'action': 'promote_manual',
                'promote_target_class': '10',
                'promote_student': [str(student.pk)],
            },
        )

        self.assertRedirects(
            response,
            f"{reverse('myteacher:student_promotion')}?selected_class=8",
        )
        student.refresh_from_db()
        existing.refresh_from_db()
        self.assertEqual(student.current_class, '10')
        self.assertEqual(student.class_roll, 31)
        self.assertEqual(existing.class_roll, 30)

    def test_manual_demotion_appends_after_last_destination_roll(self):
        self.create_class_teacher('10')
        existing = self.create_student('DEM7001', '7', 30)
        student = self.create_student('DEM1002', '10', 5)

        response = self.client.post(
            reverse('myteacher:student_promotion'),
            {
                'selected_class': '10',
                'action': 'demote',
                'demote_target_class': '7',
                'promote_student': [str(student.pk)],
            },
        )

        self.assertRedirects(
            response,
            f"{reverse('myteacher:student_promotion')}?selected_class=10",
        )
        student.refresh_from_db()
        existing.refresh_from_db()
        self.assertEqual(student.current_class, '7')
        self.assertEqual(student.class_roll, 31)
        self.assertEqual(existing.class_roll, 30)

    def test_promoted_student_result_card_keeps_original_exam_class(self):
        self.create_class_teacher('6')
        student = self.create_student('HIST6001', '6', 1)
        subject = Subject.objects.create(
            subject_name='Bangla',
            subject_type='1',
            religion='None',
            class_level='6',
            full_mark=Decimal('100.00'),
        )
        Mark.objects.create(
            student=student,
            subject=subject,
            exam_type='Annual',
            exam_year=2026,
            objective_mark=Decimal('40.00'),
            subjective_mark=Decimal('40.00'),
            class_test_mark=Decimal('20.00'),
            is_final=True,
        )

        student.current_class = '7'
        student.save(update_fields=['current_class'])

        summary = get_student_result_summary(student, 'Annual', 2026)
        self.assertEqual(summary['result_class'], '6')

        card = render_to_string(
            'myteacher/result_card_display.html',
            {'result_data': summary, 'selected_exam': 'Annual', 'selected_year': 2026},
        )
        self.assertIn('Class 6', card)

        StudentResultPublication.objects.create(
            class_level='6',
            exam_type='Annual',
            exam_year=2026,
            is_published=True,
        )
        response = self.client.get(
            reverse('myteacher:student_results'),
            {
                'class_level': '6',
                'exam_type': 'Annual',
                'exam_year': '2026',
                'student_id': str(student.pk),
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Class 6')
        self.assertNotContains(response, 'Class 7')

    def test_student_demotion_moves_to_previous_class(self):
        self.create_class_teacher('10')
        student = self.create_student('DEM1001', '10', 5)
        student.photo = 'students/dem1001.jpg'
        student.save(update_fields=['photo'])

        page_response = self.client.get(
            reverse('myteacher:student_promotion'),
            {'selected_class': '10'},
        )
        self.assertContains(page_response, 'promotion-photo')
        self.assertContains(page_response, 'students/dem1001.jpg')
        self.assertContains(page_response, 'select-all-students')

        response = self.client.post(
            reverse('myteacher:student_promotion'),
            {
                'selected_class': '10',
                'action': 'demote',
                'promote_student': [str(student.pk)],
            },
        )

        self.assertRedirects(
            response,
            f"{reverse('myteacher:student_promotion')}?selected_class=10",
        )
        student.refresh_from_db()
        self.assertEqual(student.current_class, '9')
        self.assertIsNone(student.old_student_year)
        self.assertEqual(student.class_roll, 1)

    def test_class_6_cannot_be_demoted(self):
        self.create_class_teacher('6')
        response = self.client.get(
            reverse('myteacher:student_promotion'),
            {'selected_class': '6'},
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'Demote Selected')

    def test_headmaster_dashboard_shows_promotion_option(self):
        user = get_user_model().objects.create_user(
            username='promotion-headmaster',
            password='test-password',
        )
        Teacher.objects.create(
            user=user,
            teacher_id='HM-PROMOTION',
            teacher_name='Headmaster',
            designation='Headmaster',
            mobile='01700000000',
            email='promotion-headmaster@example.com',
            teacher_img='teachers/promotion-headmaster.jpg',
            is_class_teacher=False,
        )
        self.client.force_login(user)

        response = self.client.get(reverse('myteacher:dashboard'))

        self.assertContains(response, 'Promote Students')
        self.assertContains(response, reverse('myteacher:student_promotion'))

    def create_class_teacher(self, class_level):
        user = get_user_model().objects.create_user(
            username=f'class-teacher-{class_level}',
            password='test-password',
        )
        Teacher.objects.create(
            user=user,
            teacher_id=f'CT-{class_level}',
            teacher_name='Class Teacher',
            designation='Assistant Teacher',
            mobile='01700000000',
            email=f'class-teacher-{class_level}@example.com',
            teacher_img='',
            assigned_class=class_level,
            is_class_teacher=True,
            class_teacher_of=class_level,
        )
        self.client.force_login(user)

    def create_student(self, student_id, class_level, class_roll=1, group=None):
        return Student.objects.create(
            full_name=f'Student {student_id}',
            father_name='Father',
            mother_name='Mother',
            student_id=student_id,
            current_class=class_level,
            class_roll=class_roll,
            shift='Day',
            mobile_num='01700000000',
            group=group,
        )

    def test_class_10_promotion_archives_student_by_year(self):
        self.create_class_teacher('10')
        student = self.create_student('OLD1001', '10')

        response = self.client.post(
            reverse('myteacher:student_promotion'),
            {'selected_class': '10', 'promote_student': [str(student.pk)]},
        )

        self.assertRedirects(
            response,
            f"{reverse('myteacher:student_promotion')}?selected_class=10",
        )
        student.refresh_from_db()
        self.assertEqual(student.current_class, '10')
        self.assertEqual(student.old_student_year, datetime.date.today().year)

        corner_response = self.client.get(reverse('myteacher:student_corner'))
        self.assertNotContains(corner_response, 'Old Student Details')
        self.assertNotContains(corner_response, student.full_name)
        self.assertEqual(
            self.client.get(reverse('myteacher:old_student_details')).status_code,
            403,
        )

        promotion_response = self.client.get(
            reverse('myteacher:student_promotion'),
            {'selected_class': '10'},
        )
        self.assertNotContains(promotion_response, student.full_name)

    def test_other_class_promotion_still_moves_student_to_next_class(self):
        self.create_class_teacher('9')
        student = self.create_student('PROM901', '9')

        response = self.client.post(
            reverse('myteacher:student_promotion'),
            {'selected_class': '9', 'promote_student': [str(student.pk)]},
        )

        self.assertRedirects(
            response,
            f"{reverse('myteacher:student_promotion')}?selected_class=9",
        )
        student.refresh_from_db()
        self.assertEqual(student.current_class, '10')
        self.assertIsNone(student.old_student_year)

    def test_annual_result_position_assigns_consecutive_rolls_per_group(self):
        self.create_class_teacher('9')
        arts_rank_two = self.create_student('A900002', '9', 2, 'Arts')
        arts_rank_three = self.create_student('A900003', '9', 3, 'Arts')
        arts_rank_one_not_selected = self.create_student('A900001', '9', 1, 'Arts')
        science_rank_one = self.create_student('S900001', '9', 1, 'Science')
        subject = Subject.objects.create(
            subject_name='Mathematics',
            subject_type='1',
            religion='None',
            class_level='9',
            full_mark=Decimal('100.00'),
        )
        for student, mark in (
            (arts_rank_one_not_selected, '99.00'),
            (arts_rank_two, '90.00'),
            (arts_rank_three, '60.00'),
            (science_rank_one, '80.00'),
        ):
            Mark.objects.create(
                student=student,
                subject=subject,
                exam_type='Annual',
                exam_year=2026,
                objective_mark=Decimal(mark),
            )

        list_response = self.client.get(
            reverse('myteacher:student_promotion'),
            {'selected_class': '9'},
        )
        self.assertEqual(list_response.status_code, 200)
        self.assertTrue(list_response.context['automatic_roll_assignment'])
        self.assertEqual(list_response.context['annual_exam_year'], 2026)
        self.assertContains(list_response, 'Annual Position')
        self.assertContains(list_response, 'Group')
        self.assertNotContains(list_response, 'name="roll_')
        positions = {
            student.student_id: student.annual_position
            for student in list_response.context['students']
        }
        self.assertEqual(positions, {
            'A900001': 1,
            'A900002': 2,
            'A900003': 3,
            'S900001': 1,
        })

        response = self.client.post(
            reverse('myteacher:student_promotion'),
            {
                'selected_class': '9',
                'promote_student': [
                    str(arts_rank_three.pk),
                    str(science_rank_one.pk),
                    str(arts_rank_two.pk),
                ],
            },
        )

        self.assertRedirects(
            response,
            f"{reverse('myteacher:student_promotion')}?selected_class=9",
        )
        arts_rank_two.refresh_from_db()
        arts_rank_three.refresh_from_db()
        science_rank_one.refresh_from_db()
        arts_rank_one_not_selected.refresh_from_db()
        self.assertEqual((arts_rank_two.current_class, arts_rank_two.class_roll), ('10', 1))
        self.assertEqual((arts_rank_three.current_class, arts_rank_three.class_roll), ('10', 2))
        self.assertEqual((science_rank_one.current_class, science_rank_one.class_roll), ('10', 1))
        self.assertEqual((arts_rank_one_not_selected.current_class, arts_rank_one_not_selected.class_roll), ('9', 1))


class OldStudentDetailsTests(TestCase):
    def create_teacher(self, designation, username):
        user = get_user_model().objects.create_user(
            username=username,
            password='test-password',
        )
        Teacher.objects.create(
            user=user,
            teacher_id=f'T-{username[-8:]}',
            teacher_name='Test Staff',
            designation=designation,
            mobile='01700000000',
            email=f'{username}@example.com',
            teacher_img='',
            assigned_class='10',
        )
        self.client.force_login(user)

    def test_headmaster_can_view_year_grouped_details_and_print_layout(self):
        self.create_teacher('Headmaster', 'old-student-headmaster')
        student = Student.objects.create(
            photo='students/archived-photo.jpg',
            full_name='Archived Student',
            father_name='Father Detail',
            mother_name='Mother Detail',
            student_id='OLD2025',
            gender='Female',
            date_of_birth=datetime.date(2010, 3, 5),
            blood_group='A+',
            current_class='10',
            class_roll=12,
            shift='Day',
            mobile_num='01712345678',
            group='Science',
            religion='Islam',
            old_student_year=2025,
        )

        response = self.client.get(reverse('myteacher:old_student_details'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, student.full_name)
        self.assertContains(response, student.father_name)
        self.assertContains(response, student.mother_name)
        self.assertContains(response, student.mobile_num)
        self.assertContains(response, '10 Pass Year: 2025')
        self.assertContains(response, 'src="/media/students/archived-photo.jpg"')
        self.assertContains(response, '@page { size: A4 landscape; margin: 9mm; }')
        self.assertContains(response, 'window.print()')
        self.assertContains(response, '.old-student-table th')
        self.assertContains(response, 'background: #14281f')
        self.assertContains(response, 'Print selection')
        self.assertContains(response, 'নির্দিষ্ট সাল')
        self.assertContains(response, 'সাল সীমা')
        self.assertContains(response, 'Print Selected')
        self.assertContains(response, '@page { size: A4 landscape')
        self.assertContains(response, 'table-layout: fixed')
        self.assertContains(response, 'window.addEventListener(\'beforeprint\'')
        self.assertEqual(response.context['available_years'], [2025])

        corner_response = self.client.get(reverse('myteacher:student_corner'))
        self.assertContains(corner_response, reverse('myteacher:old_student_details'))

    def test_headmaster_can_restore_old_student_to_target_class_and_append_roll(self):
        self.create_teacher('Headmaster', 'old-student-demotion')
        existing = Student.objects.create(
            photo='',
            full_name='Existing Class 9',
            father_name='Father',
            mother_name='Mother',
            student_id='CLS9001',
            current_class='9',
            class_roll=30,
            shift='Day',
            mobile_num='01711111111',
        )
        archived = Student.objects.create(
            photo='',
            full_name='Return to Class 9',
            father_name='Father',
            mother_name='Mother',
            student_id='OLD9001',
            current_class='10',
            class_roll=12,
            shift='Day',
            mobile_num='01722222222',
            old_student_year=2025,
        )

        response = self.client.post(
            reverse('myteacher:old_student_demotion'),
            {
                'target_class': '9',
                'student_ids': [str(archived.pk)],
            },
        )

        self.assertRedirects(response, reverse('myteacher:old_student_details'))
        archived.refresh_from_db()
        existing.refresh_from_db()
        self.assertEqual(archived.current_class, '9')
        self.assertIsNone(archived.old_student_year)
        self.assertEqual(archived.class_roll, 31)
        self.assertEqual(existing.class_roll, 30)

    def test_non_headmaster_cannot_view_old_student_details(self):
        self.create_teacher('Assistant Headmaster', 'old-student-assistant')

        response = self.client.get(reverse('myteacher:old_student_details'))

        self.assertEqual(response.status_code, 403)
        corner_response = self.client.get(reverse('myteacher:student_corner'))
        self.assertNotContains(corner_response, reverse('myteacher:old_student_details'))


class ManualASRTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            username='headmaster-manual-asr',
            password='test-password',
        )
        Teacher.objects.create(
            user=user,
            teacher_id='HM-ASR-1',
            teacher_name='Headmaster',
            designation='Headmaster',
            mobile='01700000000',
            email='headmaster-asr@example.com',
            teacher_img='',
            assigned_class='6',
        )
        self.client.force_login(user)
        self.year = datetime.date.today().year

    def test_teacher_entry_mode_adds_students_to_assigned_teachers_mark_entry(self):
        subject = Subject.objects.create(
            subject_name='Manual Roster Mathematics',
            subject_code='M707',
            subject_type='1',
            religion='None',
            class_level='7',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        form_response = self.client.get(reverse('myteacher:manual_asr'), {
            'action': 'result',
            'result_mode': 'teacher_entry',
            'class_level': '7',
            'exam_type': 'Annual Exam',
            'exam_year': str(self.year),
        })
        self.assertEqual(form_response.status_code, 200)
        self.assertContains(form_response, 'Enter names and rolls; teachers add marks')
        self.assertContains(form_response, 'Add Students to Teacher Mark Entry')
        self.assertNotContains(form_response, 'Subject marks')

        response = self.client.post(reverse('myteacher:manual_asr'), {
            'action': 'result',
            'result_mode': 'teacher_entry',
            'class_level': '7',
            'exam_type': 'Annual Exam',
            'exam_year': str(self.year),
            'full_name': ['Teacher Entry Student'],
            'class_roll': ['23'],
        })

        self.assertEqual(response.status_code, 302)
        student = Student.objects.get(current_class='7', class_roll=23)
        self.assertEqual(student.full_name, 'TEACHER ENTRY STUDENT')
        self.assertFalse(student.login_enabled)
        self.assertIsNone(student.user)
        self.assertEqual(len(student.student_id), 7)
        self.assertEqual(ManualASRBatch.objects.count(), 0)

        teacher_user = get_user_model().objects.create_user(
            username='manual-roster-subject-teacher',
            password='test-password',
        )
        teacher = Teacher.objects.create(
            user=teacher_user,
            teacher_id='MR-ASR-1',
            teacher_name='Subject Teacher',
            designation='Assistant Teacher',
            mobile='01700000001',
            email='manual-roster-teacher@example.com',
            teacher_img='',
            assigned_class='7',
        )
        TeacherSubjectAssignment.objects.create(teacher=teacher, subject=subject)
        self.client.force_login(teacher_user)
        mark_entry_response = self.client.get(reverse('myteacher:mark_entry'), {
            'class_level': '7',
            'subject_id': subject.pk,
            'exam_type': 'Annual',
            'exam_year': str(self.year),
        })

        self.assertEqual(mark_entry_response.status_code, 200)
        self.assertContains(mark_entry_response, 'TEACHER ENTRY STUDENT')
        self.assertIn(student, mark_entry_response.context['students'])

        self.client.force_login(get_user_model().objects.get(username='headmaster-manual-asr'))
        duplicate_response = self.client.post(reverse('myteacher:manual_asr'), {
            'action': 'result',
            'result_mode': 'teacher_entry',
            'class_level': '7',
            'exam_type': 'Annual Exam',
            'exam_year': str(self.year),
            'full_name': ['Duplicate Roll Student'],
            'class_roll': ['23'],
        })
        self.assertEqual(duplicate_response.status_code, 200)
        self.assertContains(duplicate_response, 'আগে থেকেই আছে')
        self.assertEqual(Student.objects.filter(current_class='7', class_roll=23).count(), 1)

    def test_teacher_entry_mode_also_works_for_seat_plan_and_admit_card(self):
        for action, name, roll in (
            ('seat', 'Seat Workflow Student', '31'),
            ('admit', 'Admit Workflow Student', '32'),
        ):
            response = self.client.post(reverse('myteacher:manual_asr'), {
                'action': action,
                'result_mode': 'teacher_entry',
                'class_level': '7',
                'exam_type': 'Annual Exam',
                'exam_year': str(self.year),
                'full_name': [name],
                'class_roll': [roll],
            })
            self.assertEqual(response.status_code, 302)
            self.assertTrue(
                Student.objects.filter(
                    current_class='7',
                    class_roll=int(roll),
                    full_name=name.upper(),
                ).exists()
            )

        self.assertEqual(Student.objects.count(), 2)
        self.assertEqual(ManualASRBatch.objects.count(), 0)

    def test_manual_asr_requires_a_workflow_option(self):
        response = self.client.post(reverse('myteacher:manual_asr'), {
            'action': 'seat',
            'class_level': '7',
            'full_name': ['Unselected Workflow Student'],
            'class_roll': ['41'],
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'একটি option নির্বাচন করুন')
        self.assertEqual(Student.objects.count(), 0)
        self.assertEqual(ManualASRBatch.objects.count(), 0)

    def test_selected_class_loads_its_routine_without_student_records(self):
        ExamRoutine.objects.create(
            class_name='7',
            exam_type='Annual Exam',
            exam_year=self.year,
            subject_name='Mathematics',
            subject_code='M701',
            exam_date=datetime.date(self.year, 11, 1),
            exam_time='10:00 AM',
        )

        response = self.client.get(reverse('myteacher:manual_asr'), {
            'action': 'admit',
            'result_mode': 'all_at_once',
            'class_level': '7',
            'exam_type': 'Annual Exam',
            'exam_year': self.year,
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Mathematics')
        self.assertContains(response, "Father's Name")
        self.assertEqual(Student.objects.count(), 0)

    def test_admit_and_seat_cards_render_with_optional_fields_and_photo_blank(self):
        common_data = {
            'class_level': '7',
            'exam_type': 'Annual Exam',
            'exam_year': str(self.year),
            'full_name': 'Manual Student',
            'student_id': '',
            'father_name': '',
            'mother_name': '',
            'class_roll': '',
            'religion': '',
            'student_religion': '',
            'group': '',
        }
        for action, expected_text in (('admit', 'ADMIT CARD'), ('seat', 'Print Seat Plan')):
            response = self.client.post(reverse('myteacher:manual_asr'), {
                **common_data,
                'action': action,
                'result_mode': 'all_at_once',
            })
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, expected_text)
            self.assertContains(response, 'MANUAL STUDENT' if action == 'admit' else 'Manual Student')
        self.assertEqual(Student.objects.count(), 0)

    def test_manual_seat_plan_only_shows_requested_fields_and_saves_section_session(self):
        form_response = self.client.get(reverse('myteacher:manual_asr'), {
            'action': 'seat',
            'result_mode': 'all_at_once',
            'class_level': '7',
            'exam_type': 'Annual Exam',
            'exam_year': self.year,
        })
        self.assertEqual(form_response.status_code, 200)
        self.assertContains(form_response, 'Student ID')
        self.assertContains(form_response, 'Section')
        self.assertContains(form_response, 'Session')
        self.assertNotContains(form_response, "Father's Name")
        self.assertNotContains(form_response, "Mother's Name")
        self.assertNotContains(form_response, 'Religion')

        response = self.client.post(reverse('myteacher:manual_asr'), {
            'action': 'seat',
            'result_mode': 'all_at_once',
            'class_level': '7',
            'exam_type': 'Annual Exam',
            'exam_year': str(self.year),
            'full_name': 'Manual Seat Student',
            'student_id': '7775364',
            'class_roll': '21',
            'section': 'A',
            'student_session': '2025',
            'student_group': 'General',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Manual Seat Student')
        self.assertContains(response, 'class="exam-info"')
        self.assertContains(response, f'Exam: Annual Exam-{self.year}')
        self.assertContains(response, '7775364')
        self.assertContains(response, 'Section')
        self.assertContains(response, 'Session')
        self.assertContains(response, ': 2025')
        self.assertContains(response, 'SL: 001')
        self.assertContains(response, 'Headmaster')
        self.assertContains(response, 'Khondokar Naser Uddin High School')
        self.assertContains(response, 'Hazi Foyez Uddin Cross Road, Boyra, GPO-9000, Khulna')
        self.assertContains(response, 'class="watermark"')
        self.assertContains(response, 'student-photo-placeholder')
        self.assertNotContains(response, "Father's Name")
        self.assertNotContains(response, "Mother's Name")
        self.assertNotContains(response, 'Religion')
        entry = ManualASRBatch.objects.get(action='seat').students.get()
        self.assertEqual(entry.section, 'A')
        self.assertEqual(entry.session, '2025')

        saved_response = self.client.get(reverse(
            'myteacher:manual_asr_saved_student_print',
            args=[entry.batch_id, entry.pk],
        ))
        self.assertContains(saved_response, ': A')
        self.assertContains(saved_response, ': 2025')

    def test_multiple_students_use_existing_seat_and_admit_page_counts(self):
        base_data = {
            'class_level': '7',
            'result_mode': 'all_at_once',
            'exam_type': 'Annual Exam',
            'exam_year': str(self.year),
            'full_name': [f'Manual Student {number}' for number in range(1, 10)],
        }

        seat_response = self.client.post(reverse('myteacher:manual_asr'), {
            **base_data,
            'action': 'seat',
        })
        self.assertEqual(seat_response.status_code, 200)
        self.assertEqual(seat_response.content.count(b'class="seat-card"'), 9)
        self.assertEqual(seat_response.content.count(b'<div class="page">'), 2)

        admit_response = self.client.post(reverse('myteacher:manual_asr'), {
            **base_data,
            'full_name': ['Manual Student 1', 'Manual Student 2', 'Manual Student 3'],
            'action': 'admit',
        })
        self.assertEqual(admit_response.status_code, 200)
        self.assertEqual(admit_response.content.count(b'class="admit-card"'), 3)
        self.assertEqual(admit_response.content.count(b'<div class="page">'), 2)
        self.assertEqual(Student.objects.count(), 0)

        seat_batch = ManualASRBatch.objects.get(action='seat')
        saved_page = self.client.get(reverse('myteacher:manual_asr_saved'))
        self.assertEqual(saved_page.status_code, 200)
        self.assertContains(saved_page, 'Manual Student 1')
        saved_all = self.client.get(reverse(
            'myteacher:manual_asr_saved_print',
            args=[seat_batch.pk],
        ))
        self.assertEqual(saved_all.status_code, 200)
        self.assertEqual(saved_all.content.count(b'class="seat-card"'), 9)

        one_student = seat_batch.students.first()
        saved_single = self.client.get(reverse(
            'myteacher:manual_asr_saved_student_print',
            args=[seat_batch.pk, one_student.pk],
        ))
        self.assertEqual(saved_single.status_code, 200)
        self.assertEqual(saved_single.content.count(b'class="seat-card"'), 1)

    def test_database_seat_plan_shows_only_requested_fields_eight_per_page(self):
        students = [
            Student.objects.create(
                photo='students/seat-plan-test.jpg',
                full_name=f'Database Seat Student {number}',
                father_name='Private Father',
                mother_name='Private Mother',
                student_id=f'800000{number}',
                current_class='7',
                class_roll=number,
                mobile_num='01700000000',
                group='Science',
                religion='Islam',
            )
            for number in range(1, 10)
        ]

        response = self.client.post(reverse('myteacher:generate_seat_plan'), {
            'student_ids': [str(student.pk) for student in students],
            'exam_name': 'Annual Exam',
            'exam_year': str(self.year),
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content.count(b'class="seat-card"'), 9)
        self.assertEqual(response.content.count(b'<div class="page">'), 2)
        self.assertContains(response, 'Database Seat Student 1')
        self.assertContains(response, 'Student ID')
        self.assertContains(response, 'Roll No')
        self.assertContains(response, 'class="exam-info"')
        self.assertContains(response, f'Exam: Annual Exam-{self.year}')
        self.assertContains(response, f': {self.year}')
        self.assertContains(response, 'SL: 001')
        self.assertContains(response, 'Headmaster')
        self.assertContains(response, 'Khondokar Naser Uddin High School')
        self.assertContains(response, 'Hazi Foyez Uddin Cross Road, Boyra, GPO-9000, Khulna')
        self.assertEqual(response.content.count(b'class="watermark"'), 9)
        self.assertEqual(response.content.count(b'class="student-photo"'), 9)
        self.assertNotContains(response, "Father's Name")
        self.assertNotContains(response, "Mother's Name")
        self.assertNotContains(response, 'Religion')
        self.assertNotContains(response, 'exam-tag')

    def test_database_and_manual_seat_plans_keep_student_sources_separate(self):
        database_student = Student.objects.create(
            photo='students/database-seat-student.jpg',
            full_name='Database Only Seat Student',
            father_name='Database Father',
            mother_name='Database Mother',
            student_id='7654321',
            current_class='7',
            class_roll=1,
            mobile_num='01700000000',
        )
        batch = ManualASRBatch.objects.create(
            created_by=get_user_model().objects.get(username='headmaster-manual-asr'),
            action='seat',
            class_level='7',
            exam_type='Annual Exam',
            exam_name='Annual Exam',
            exam_year=self.year,
        )
        batch.students.create(
            position=1,
            full_name='Manual Only Seat Student',
            student_id='MANUAL-1',
            roll_no='2',
            session=str(self.year),
            group='General',
        )

        manual_response = self.client.get(reverse(
            'myteacher:manual_asr_saved_print',
            args=[batch.pk],
        ))
        self.assertEqual(manual_response.status_code, 200)
        self.assertContains(manual_response, 'Manual Only Seat Student')
        self.assertContains(manual_response, f'Exam: Annual Exam-{self.year}')
        self.assertNotContains(manual_response, 'Database Only Seat Student')

        database_response = self.client.post(reverse('myteacher:generate_seat_plan'), {
            'student_ids': [str(database_student.pk)],
            'exam_name': 'Annual Exam',
            'exam_year': str(self.year),
        })
        self.assertEqual(database_response.status_code, 200)
        self.assertContains(database_response, 'Database Only Seat Student')
        self.assertContains(database_response, f'Exam: Annual Exam-{self.year}')
        self.assertNotContains(database_response, 'Manual Only Seat Student')

    def test_manual_result_uses_subject_marks_without_saving_student(self):
        subject = Subject.objects.create(
            subject_name='Mathematics',
            subject_code='M701',
            subject_type='1',
            religion='None',
            class_level='7',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        existing_student = Student.objects.create(
            photo='',
            full_name='Existing Class Student',
            father_name='Father',
            mother_name='Mother',
            student_id='7000001',
            gender='Male',
            current_class='7',
            class_roll=1,
            shift='Day',
            mobile_num='01700000000',
            religion='Islam',
        )
        Mark.objects.create(
            student=existing_student,
            subject=subject,
            exam_type='Annual',
            exam_year=self.year,
            subjective_mark=85,
        )
        previous_manual_batch = ManualASRBatch.objects.create(
            created_by=get_user_model().objects.get(username='headmaster-manual-asr'),
            action='result',
            class_level='7',
            exam_type='Annual Exam',
            exam_name='Annual Exam',
            exam_year=self.year,
        )
        previous_manual_batch.students.create(
            position=1,
            full_name='Prior Manual ASR Student',
            student_id='7000002',
            roll_no='2',
            result_snapshot={
                'total_marks': '80.00',
                'result_status': 'Pass',
                'overall_gpa': '4.00',
            },
        )

        response = self.client.post(reverse('myteacher:manual_asr'), {
            'action': 'result',
            'result_mode': 'all_at_once',
            'class_level': '7',
            'exam_type': 'Annual Exam',
            'exam_year': str(self.year),
            'full_name': ['Manual Result Student', 'Second Manual Result Student'],
            f'mark_0_{subject.pk}_subjective': '75',
            f'mark_0_{subject.pk}_objective': '0',
            f'mark_0_{subject.pk}_practical': '0',
            f'mark_0_{subject.pk}_class_test': '0',
            f'mark_1_{subject.pk}_subjective': '65',
            f'mark_1_{subject.pk}_objective': '0',
            f'mark_1_{subject.pk}_practical': '0',
            f'mark_1_{subject.pk}_class_test': '0',
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'MANUAL RESULT STUDENT')
        self.assertContains(response, 'SECOND MANUAL RESULT STUDENT')
        self.assertContains(response, 'Mathematics 1st')
        self.assertContains(response, 'A')
        self.assertEqual(response.content.count(b'class="manual-result-page"'), 2)
        self.assertEqual(Student.objects.count(), 1)
        self.assertEqual(Mark.objects.count(), 1)
        batch = ManualASRBatch.objects.exclude(pk=previous_manual_batch.pk).get(action='result')
        saved_entries = list(batch.students.order_by('position'))
        for entry in saved_entries:
            self.assertTrue(entry.result_snapshot['hide_class_ranking'])
            self.assertNotIn('position_display', entry.result_snapshot)
            self.assertNotIn('highest_total_mark_in_class', entry.result_snapshot)
        existing_result = get_student_result_summary(
            existing_student,
            'Annual',
            self.year,
        )
        self.assertEqual(existing_result['position_display'], '1st')
        self.assertEqual(existing_result['highest_total_mark_in_class'], Decimal('85.00'))
        result_cards_response = self.client.get(reverse('myteacher:student_results'), {
            'class_level': '7',
            'exam_type': 'Annual',
            'exam_year': str(self.year),
        })
        self.assertEqual(result_cards_response.status_code, 200)
        self.assertContains(result_cards_response, 'Manual ASR Result Cards')
        self.assertContains(result_cards_response, 'Prior Manual ASR Student')
        self.assertContains(result_cards_response, 'Manual Result Student')
        self.assertContains(result_cards_response, 'Second Manual Result Student')
        self.assertNotContains(result_cards_response, 'Position:')
        saved_response = self.client.get(reverse(
            'myteacher:manual_asr_saved_print',
            args=[batch.pk],
        ))
        self.assertEqual(saved_response.status_code, 200)
        self.assertContains(saved_response, 'Second Manual Result Student')
        self.assertEqual(saved_response.content.count(b'class="manual-result-page"'), 2)
        saved_single = self.client.get(reverse(
            'myteacher:manual_asr_saved_student_print',
            args=[batch.pk, batch.students.first().pk],
        ))
        self.assertEqual(saved_single.status_code, 200)
        self.assertEqual(saved_single.content.count(b'class="manual-result-page"'), 1)
        self.assertNotContains(saved_single, 'Position')
        self.assertNotContains(saved_single, 'Highest Total in Class')

    def test_existing_student_position_ignores_manual_asr_results(self):
        subject = Subject.objects.create(
            subject_name='Combined Ranking Mathematics',
            subject_code='CRM7',
            subject_type='1',
            religion='None',
            class_level='7',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        existing_student = Student.objects.create(
            photo='',
            full_name='Existing Ranked Student',
            father_name='Father',
            mother_name='Mother',
            student_id='7000991',
            gender='Male',
            current_class='7',
            class_roll=1,
            shift='Day',
            mobile_num='01700000991',
            religion='Islam',
        )
        Mark.objects.create(
            student=existing_student,
            subject=subject,
            exam_type='Annual',
            exam_year=self.year,
            subjective_mark=Decimal('40.00'),
        )

        manual_response = self.client.post(reverse('myteacher:manual_asr'), {
            'action': 'result',
            'result_mode': 'all_at_once',
            'class_level': '7',
            'exam_type': 'Annual Exam',
            'exam_year': str(self.year),
            'full_name': ['Higher Manual ASR Student'],
            'student_id': ['MANUAL-592'],
            'class_roll': ['2'],
            f'mark_0_{subject.pk}_subjective': '80',
            f'mark_0_{subject.pk}_objective': '',
            f'mark_0_{subject.pk}_practical': '',
            f'mark_0_{subject.pk}_class_test': '',
        })
        self.assertEqual(manual_response.status_code, 200)
        manual_result = manual_response.context['results'][0]
        self.assertTrue(manual_result['hide_class_ranking'])
        self.assertNotIn('position_display', manual_result)
        self.assertNotIn('highest_total_mark_in_class', manual_result)

        existing_result = get_student_result_summary(
            existing_student,
            'Annual',
            self.year,
        )

        self.assertEqual(existing_result['position_display'], '1st')
        self.assertEqual(
            existing_result['highest_total_mark_in_class'],
            Decimal('40.00'),
        )
        self.assertEqual(
            existing_result['highest_scorers'][0]['full_name'].casefold(),
            'existing ranked student',
        )
        result_cards = self.client.get(reverse('myteacher:student_results'), {
            'class_level': '7',
            'exam_type': 'Annual',
            'exam_year': str(self.year),
            'student_id': str(existing_student.pk),
        })
        self.assertEqual(result_cards.status_code, 200)
        self.assertEqual(result_cards.context['result_data']['position_display'], '1st')
        self.assertEqual(
            result_cards.context['result_data']['highest_total_mark_in_class'],
            Decimal('40.00'),
        )

    def test_manual_asr_can_compare_database_students_and_persist_toggle_in_saved_print(self):
        subject = Subject.objects.create(
            subject_name='Database Ranking Mathematics',
            subject_code='DRM7',
            subject_type='1',
            religion='None',
            class_level='7',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        existing_student = Student.objects.create(
            photo='',
            full_name='Existing Database Student',
            father_name='Father',
            mother_name='Mother',
            student_id='7000995',
            gender='Male',
            current_class='7',
            class_roll=1,
            shift='Day',
            mobile_num='01700000995',
            religion='Islam',
        )
        Mark.objects.create(
            student=existing_student,
            subject=subject,
            exam_type='Annual',
            exam_year=self.year,
            subjective_mark=Decimal('40.00'),
        )

        response = self.client.post(reverse('myteacher:manual_asr'), {
            'action': 'result',
            'result_mode': 'all_at_once',
            'compare_database_ranking': '1',
            'class_level': '7',
            'exam_type': 'Annual Exam',
            'exam_year': str(self.year),
            'full_name': ['Compared Manual Student'],
            'student_id': ['MANUAL-595'],
            'class_roll': ['2'],
            f'mark_0_{subject.pk}_subjective': '80',
            f'mark_0_{subject.pk}_objective': '',
            f'mark_0_{subject.pk}_practical': '',
            f'mark_0_{subject.pk}_class_test': '',
        })

        self.assertEqual(response.status_code, 200)
        result_data = response.context['results'][0]
        self.assertFalse(result_data['hide_class_ranking'])
        self.assertEqual(result_data['position_display'], '1st')
        self.assertEqual(result_data['highest_total_mark_in_class'], Decimal('80.00'))

        batch = ManualASRBatch.objects.get(action='result')
        self.assertTrue(batch.compare_database_ranking)
        saved_response = self.client.get(reverse(
            'myteacher:manual_asr_saved_print',
            args=[batch.pk],
        ))
        self.assertEqual(saved_response.status_code, 200)
        self.assertContains(saved_response, 'Position')
        self.assertContains(saved_response, '1st')
        self.assertContains(saved_response, 'Highest Total in Class')

        summary_response = self.client.get(reverse(
            'myteacher:student_results_summary_pdf',
        ), {
            'class_level': '7',
            'exam_type': 'Annual',
            'exam_year': str(self.year),
        })
        self.assertEqual(summary_response.status_code, 200)
        self.assertContains(summary_response, 'Compared Manual Student')
        self.assertContains(summary_response, '1st')

        edit_response = self.client.post(reverse(
            'myteacher:manual_asr_saved_edit',
            args=[batch.pk],
        ), {
            'full_name': ['Compared Manual Student'],
            'student_id': ['MANUAL-595'],
            'class_roll': ['2'],
            f'mark_0_{subject.pk}_subjective': '80',
            f'mark_0_{subject.pk}_objective': '',
            f'mark_0_{subject.pk}_practical': '',
            f'mark_0_{subject.pk}_class_test': '',
        })
        self.assertEqual(edit_response.status_code, 302)

        batch.refresh_from_db()
        entry = batch.students.get()
        self.assertFalse(batch.compare_database_ranking)
        self.assertTrue(entry.result_snapshot['hide_class_ranking'])
        self.assertNotIn('position_display', entry.result_snapshot)
        self.assertNotIn('highest_total_mark_in_class', entry.result_snapshot)

        saved_response = self.client.get(reverse(
            'myteacher:manual_asr_saved_print',
            args=[batch.pk],
        ))
        self.assertNotContains(saved_response, 'Position')
        self.assertNotContains(saved_response, 'Highest Total in Class')

    def test_result_summary_compares_all_manual_batches_with_database_in_one_ranking(self):
        subject = Subject.objects.create(
            subject_name='Combined Summary Ranking',
            subject_code='CSR7',
            subject_type='1',
            religion='None',
            class_level='7',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        existing_student = Student.objects.create(
            photo='',
            full_name='Existing Summary Student',
            father_name='Father',
            mother_name='Mother',
            student_id='7000996',
            gender='Male',
            current_class='7',
            class_roll=1,
            shift='Day',
            mobile_num='01700000996',
            religion='Islam',
        )
        Mark.objects.create(
            student=existing_student,
            subject=subject,
            exam_type='Annual',
            exam_year=self.year,
            subjective_mark=Decimal('60.00'),
        )

        batch_one = ManualASRBatch.objects.create(
            action='result',
            class_level='7',
            exam_type='Annual Exam',
            exam_name='Annual Exam',
            exam_year=self.year,
            compare_database_ranking=True,
        )
        ManualASRStudent.objects.create(
            batch=batch_one,
            position=1,
            full_name='Manual Summary Second',
            student_id='MANUAL-596',
            roll_no='2',
            result_snapshot={
                'has_marks_entered': True,
                'hide_class_ranking': False,
                'result_status': 'Pass',
                'overall_gpa': '4.00',
                'failed_subject_count': 0,
                'total_marks': '70.00',
                'total_possible_marks': '100.00',
                'marks': [{
                    'subject_name': subject.subject_name,
                    'subject_code': subject.subject_code,
                    'total_mark': '70.00',
                    'grade': 'A',
                }],
            },
        )

        batch_two = ManualASRBatch.objects.create(
            action='result',
            class_level='7',
            exam_type='Annual Exam',
            exam_name='Annual Exam',
            exam_year=self.year,
            compare_database_ranking=True,
        )
        ManualASRStudent.objects.create(
            batch=batch_two,
            position=1,
            full_name='Manual Summary First',
            student_id='MANUAL-597',
            roll_no='3',
            result_snapshot={
                'has_marks_entered': True,
                'hide_class_ranking': False,
                'result_status': 'Pass',
                'overall_gpa': '5.00',
                'failed_subject_count': 0,
                'total_marks': '80.00',
                'total_possible_marks': '100.00',
                'marks': [{
                    'subject_name': subject.subject_name,
                    'subject_code': subject.subject_code,
                    'total_mark': '80.00',
                    'grade': 'A+',
                }],
            },
        )

        summary_response = self.client.get(reverse(
            'myteacher:student_results_summary_pdf',
        ), {
            'class_level': '7',
            'exam_type': 'Annual',
            'exam_year': str(self.year),
        })
        self.assertEqual(summary_response.status_code, 200)
        self.assertContains(summary_response, 'Manual Summary First')
        self.assertContains(summary_response, 'Manual Summary Second')
        content = summary_response.content.decode()
        self.assertLess(
            content.index('Manual Summary First'),
            content.index('Manual Summary Second'),
        )

        existing_result = get_student_result_summary(
            existing_student,
            'Annual',
            self.year,
        )
        self.assertEqual(existing_result['position_display'], '3rd')

    def test_manual_asr_off_keeps_existing_database_ranking_without_manual_student(self):
        subject = Subject.objects.create(
            subject_name='Existing Only Ranking Mathematics',
            subject_code='EOR7',
            subject_type='1',
            religion='None',
            class_level='7',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        first_student = Student.objects.create(
            photo='',
            full_name='Existing Ranking First',
            father_name='Father',
            mother_name='Mother',
            student_id='7000997',
            gender='Male',
            current_class='7',
            class_roll=1,
            shift='Day',
            mobile_num='01700000997',
            religion='Islam',
        )
        second_student = Student.objects.create(
            photo='',
            full_name='Existing Ranking Second',
            father_name='Father',
            mother_name='Mother',
            student_id='7000998',
            gender='Male',
            current_class='7',
            class_roll=2,
            shift='Day',
            mobile_num='01700000998',
            religion='Islam',
        )
        Mark.objects.create(
            student=first_student,
            subject=subject,
            exam_type='Annual',
            exam_year=self.year,
            subjective_mark=Decimal('90.00'),
        )
        Mark.objects.create(
            student=second_student,
            subject=subject,
            exam_type='Annual',
            exam_year=self.year,
            subjective_mark=Decimal('70.00'),
        )

        manual_response = self.client.post(reverse('myteacher:manual_asr'), {
            'action': 'result',
            'result_mode': 'all_at_once',
            'class_level': '7',
            'exam_type': 'Annual Exam',
            'exam_year': str(self.year),
            'full_name': ['Excluded Manual Student'],
            'student_id': ['MANUAL-598'],
            'class_roll': ['3'],
            f'mark_0_{subject.pk}_subjective': '100',
            f'mark_0_{subject.pk}_objective': '',
            f'mark_0_{subject.pk}_practical': '',
            f'mark_0_{subject.pk}_class_test': '',
        })
        manual_result = manual_response.context['results'][0]
        self.assertTrue(manual_result['hide_class_ranking'])
        self.assertNotIn('position_display', manual_result)
        self.assertNotIn('highest_total_mark_in_class', manual_result)

        first_result = get_student_result_summary(first_student, 'Annual', self.year)
        second_result = get_student_result_summary(second_student, 'Annual', self.year)
        self.assertEqual(first_result['position_display'], '1st')
        self.assertEqual(second_result['position_display'], '2nd')

        batch = ManualASRBatch.objects.get(action='result')
        self.assertFalse(batch.compare_database_ranking)
        entry = batch.students.get()
        self.assertTrue(entry.result_snapshot['hide_class_ranking'])
        self.assertNotIn('position_display', entry.result_snapshot)
        self.assertNotIn('highest_total_mark_in_class', entry.result_snapshot)

        summary_response = self.client.get(reverse(
            'myteacher:student_results_summary_pdf',
        ), {
            'class_level': '7',
            'exam_type': 'Annual',
            'exam_year': str(self.year),
        })
        self.assertEqual(summary_response.status_code, 200)
        self.assertContains(summary_response, 'EXISTING RANKING FIRST')
        self.assertContains(summary_response, 'EXISTING RANKING SECOND')
        self.assertNotContains(summary_response, 'EXCLUDED MANUAL STUDENT')

    def test_manual_asr_hides_rank_and_database_students_keep_gpa_ranking(self):
        half_mark_subject = Subject.objects.create(
            subject_name='Ranking Subject One',
            subject_code='R701',
            subject_type='0',
            religion='None',
            class_level='7',
            has_practical=False,
            full_mark=Decimal('50.00'),
        )
        full_mark_subject = Subject.objects.create(
            subject_name='Ranking Subject Two',
            subject_code='R702',
            subject_type='0',
            religion='None',
            class_level='7',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        existing_student = Student.objects.create(
            photo='',
            full_name='Higher GPA Existing Student',
            father_name='Father',
            mother_name='Mother',
            student_id='7000992',
            gender='Male',
            current_class='7',
            class_roll=1,
            shift='Day',
            mobile_num='01700000992',
            religion='Islam',
        )
        Mark.objects.create(
            student=existing_student,
            subject=half_mark_subject,
            exam_type='Annual',
            exam_year=self.year,
            subjective_mark=Decimal('40.00'),
        )
        Mark.objects.create(
            student=existing_student,
            subject=full_mark_subject,
            exam_type='Annual',
            exam_year=self.year,
            subjective_mark=Decimal('35.00'),
        )

        manual_response = self.client.post(reverse('myteacher:manual_asr'), {
            'action': 'result',
            'result_mode': 'all_at_once',
            'class_level': '7',
            'exam_type': 'Annual Exam',
            'exam_year': str(self.year),
            'full_name': ['Higher Total Manual Student'],
            'student_id': ['MANUAL-593'],
            'class_roll': ['2'],
            f'mark_0_{half_mark_subject.pk}_subjective': '17',
            f'mark_0_{half_mark_subject.pk}_objective': '',
            f'mark_0_{half_mark_subject.pk}_practical': '',
            f'mark_0_{half_mark_subject.pk}_class_test': '',
            f'mark_0_{full_mark_subject.pk}_subjective': '60',
            f'mark_0_{full_mark_subject.pk}_objective': '',
            f'mark_0_{full_mark_subject.pk}_practical': '',
            f'mark_0_{full_mark_subject.pk}_class_test': '',
        })

        self.assertEqual(manual_response.status_code, 200)
        self.assertEqual(manual_response.context['results'][0]['total_marks'], Decimal('77.00'))
        self.assertTrue(manual_response.context['results'][0]['hide_class_ranking'])
        self.assertNotIn('position_display', manual_response.context['results'][0])
        existing_result = get_student_result_summary(existing_student, 'Annual', self.year)
        self.assertEqual(existing_result['total_marks'], Decimal('75.00'))
        self.assertEqual(existing_result['position_display'], '1st')

    def test_saved_manual_result_can_be_edited_and_saved_to_result_cards(self):
        subject = Subject.objects.create(
            subject_name='Saved Result Mathematics',
            subject_code='SRM7',
            subject_type='1',
            religion='None',
            class_level='7',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        response = self.client.post(reverse('myteacher:manual_asr'), {
            'action': 'result',
            'result_mode': 'all_at_once',
            'class_level': '7',
            'exam_type': 'Annual Exam',
            'exam_year': str(self.year),
            'full_name': ['Saved Result Student'],
            'student_id': ['SAVED-1'],
            'class_roll': ['1'],
            f'mark_0_{subject.pk}_subjective': '40',
            f'mark_0_{subject.pk}_objective': '0',
            f'mark_0_{subject.pk}_practical': '0',
            f'mark_0_{subject.pk}_class_test': '0',
        })
        self.assertEqual(response.status_code, 200)
        batch = ManualASRBatch.objects.get(action='result')
        entry = batch.students.get()
        entry.result_snapshot.pop('manual_marks')
        entry.save(update_fields=['result_snapshot'])
        saved_page = self.client.get(reverse('myteacher:manual_asr_saved'))
        self.assertEqual(saved_page.status_code, 200)
        self.assertContains(saved_page, 'Edit / Save again')

        edit_page = self.client.get(reverse(
            'myteacher:manual_asr_saved_edit',
            args=[batch.pk],
        ))
        self.assertEqual(edit_page.status_code, 200)
        self.assertContains(edit_page, 'Save result again')
        self.assertContains(edit_page, 'value="40.00"')

        save_response = self.client.post(reverse(
            'myteacher:manual_asr_saved_edit',
            args=[batch.pk],
        ), {
            'full_name': ['Edited Saved Result Student'],
            'student_id': ['SAVED-2'],
            'class_roll': ['2'],
            f'mark_0_{subject.pk}_subjective': '88',
            f'mark_0_{subject.pk}_objective': '0',
            f'mark_0_{subject.pk}_practical': '0',
            f'mark_0_{subject.pk}_class_test': '0',
        })

        self.assertRedirects(
            save_response,
            f"{reverse('myteacher:student_results')}?class_level=7"
            f"&exam_type=Annual&exam_year={self.year}",
            fetch_redirect_response=False,
        )
        entry.refresh_from_db()
        self.assertEqual(entry.full_name, 'Edited Saved Result Student')
        self.assertEqual(entry.student_id, 'SAVED-2')
        self.assertEqual(entry.roll_no, '2')
        self.assertEqual(entry.result_snapshot['total_marks'], '88.00')
        self.assertEqual(
            entry.result_snapshot['manual_marks'][str(subject.pk)]['subjective_mark'],
            '88',
        )
        result_cards = self.client.get(reverse('myteacher:student_results'), {
            'class_level': '7',
            'exam_type': 'Annual',
            'exam_year': str(self.year),
        })
        self.assertEqual(result_cards.status_code, 200)
        self.assertContains(result_cards, 'Edited Saved Result Student')
        self.assertNotContains(result_cards, 'Position:')
        self.assertNotContains(result_cards, 'Highest Total in Class')

    def test_manual_result_is_created_only_after_at_least_one_mark_is_entered(self):
        subject = Subject.objects.create(
            subject_name='Unmarked Result Mathematics',
            subject_code='URM7',
            subject_type='1',
            religion='None',
            class_level='7',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        response = self.client.post(reverse('myteacher:manual_asr'), {
            'action': 'result',
            'result_mode': 'all_at_once',
            'class_level': '7',
            'exam_type': 'Annual Exam',
            'exam_year': str(self.year),
            'full_name': ['Initially Unmarked Student'],
            'student_id': ['UNMARKED-1'],
            'class_roll': ['1'],
        })

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'কোনো নম্বর দেওয়া হয়নি')
        self.assertNotContains(response, 'class="manual-result-page"')
        batch = ManualASRBatch.objects.get(action='result')
        entry = batch.students.get()
        self.assertFalse(entry.result_snapshot['has_marks_entered'])
        self.assertNotIn('marks', entry.result_snapshot)
        self.assertEqual(Mark.objects.count(), 0)
        self.assertEqual(Student.objects.count(), 0)

        result_cards = self.client.get(reverse('myteacher:student_results'), {
            'class_level': '7',
            'exam_type': 'Annual',
            'exam_year': str(self.year),
        })
        self.assertEqual(result_cards.status_code, 200)
        self.assertNotContains(result_cards, 'Initially Unmarked Student')
        self.assertNotContains(result_cards, 'Manual ASR Result Cards')
        self.assertContains(
            self.client.get(reverse('myteacher:manual_asr_saved_print', args=[batch.pk])),
            'No result cards are available',
        )
        self.assertEqual(self.client.get(reverse(
            'myteacher:manual_asr_saved_student_print',
            args=[batch.pk, entry.pk],
        )).status_code, 400)

        edit_page = self.client.get(reverse('myteacher:manual_asr_saved_edit', args=[batch.pk]))
        self.assertEqual(edit_page.status_code, 200)
        self.assertContains(edit_page, f'name="mark_0_{subject.pk}_subjective" value=""')
        save_response = self.client.post(
            reverse('myteacher:manual_asr_saved_edit', args=[batch.pk]),
            {
                'full_name': ['Initially Unmarked Student'],
                'student_id': ['UNMARKED-1'],
                'class_roll': ['1'],
                f'mark_0_{subject.pk}_subjective': '76',
                f'mark_0_{subject.pk}_objective': '',
                f'mark_0_{subject.pk}_practical': '',
                f'mark_0_{subject.pk}_class_test': '',
            },
        )
        self.assertEqual(save_response.status_code, 302)
        entry.refresh_from_db()
        self.assertTrue(entry.result_snapshot['has_marks_entered'])
        self.assertEqual(entry.result_snapshot['total_marks'], '76.00')

        result_cards = self.client.get(reverse('myteacher:student_results'), {
            'class_level': '7',
            'exam_type': 'Annual',
            'exam_year': str(self.year),
        })
        self.assertContains(result_cards, 'Initially Unmarked Student')
        self.assertNotContains(result_cards, 'Position:')
        self.assertNotContains(result_cards, 'Highest Total in Class')

    @override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
    @patch('playwright.sync_api.sync_playwright', side_effect=RuntimeError('Browser unavailable'))
    def test_school_pad_save_preview_pdf_download_and_publish(self, mock_sync_playwright):
        SchoolStaffRecord.objects.create(
            name='Notice Email Teacher',
            teacher_type='TEACHER',
            designation='Assistant Teacher',
            email='notice-teacher@example.com',
            image='',
        )
        editor_page = self.client.get(reverse('myteacher:school_pad'))
        self.assertEqual(editor_page.status_code, 200)
        self.assertContains(editor_page, 'school-pad-shell')
        self.assertContains(editor_page, 'school-pad-editor-grid')
        self.assertContains(editor_page, '@media (max-width: 767px)')

        response = self.client.post(reverse('myteacher:school_pad'), {
            'action': 'publish',
            'title': 'Emergency Notice',
            'department': 'প্রশাসনিক শাখা',
            'memo_number': 'KNNUHS/NOTICE/2026/01',
            'pad_date': '2026-12-23',
            'recipient': 'সকল অভিভাবক ও শিক্ষার্থী',
            'subject': 'অভিভাবক সমাবেশ',
            'body': 'আগামীকাল সকাল ১০টায় অভিভাবক সমাবেশ অনুষ্ঠিত হবে।',
            'show_on_dashboard': '1',
            'show_on_ticker': '1',
            'is_new': '1',
        })
        if response.status_code == 200:
            self.fail(response.context.get('error') or 'School Pad PDF generation failed')
        self.assertEqual(response.status_code, 302)

        pad = SchoolPad.objects.get(title='Emergency Notice')
        self.assertTrue(pad.pdf_file.name)
        self.assertTrue(pad.published_notice)
        self.assertEqual(pad.published_notice.title, 'অভিভাবক সমাবেশ')
        self.assertTrue(pad.published_notice.show_on_dashboard)
        self.assertTrue(pad.published_notice.show_on_ticker)
        self.assertTrue(pad.published_notice.is_new)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('notice-teacher@example.com', mail.outbox[0].to)
        self.assertIn('অভিভাবক সমাবেশ', mail.outbox[0].subject)
        self.assertIn(reverse('notice_detail', args=[pad.published_notice.pk]), mail.outbox[0].body)
        self.assertTrue(any(
            content_type == 'text/html'
            for content, content_type in mail.outbox[0].alternatives
        ))
        self.assertEqual(Notice.objects.filter(pk=pad.published_notice.pk).count(), 1)
        self.assertTrue(pad.published_notice.file.storage.exists(pad.published_notice.file.name))
        with pad.published_notice.file.open('rb') as notice_pdf:
            notice_pdf.seek(0)
            pdf_bytes = notice_pdf.read()
        self.assertGreater(len(pdf_bytes), 1000)
        self.assertTrue(pdf_bytes.startswith(b'%PDF'))

        preview = self.client.get(reverse('myteacher:school_pad_preview', args=[pad.pk]))
        self.assertEqual(preview.status_code, 200)
        self.assertContains(preview, 'Emergency Notice')
        self.assertContains(preview, '/static/images/pad%20logo.png')
        self.assertContains(preview, '/static/images/sign-cropped.png')

        pdf = self.client.get(reverse('myteacher:school_pad_pdf', args=[pad.pk]))
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf['Content-Type'], 'application/pdf')
        pdf_reader = PyPDF2.PdfReader(BytesIO(b''.join(pdf.streaming_content)))
        self.assertEqual(len(pdf_reader.pages), 1)
        pdf_text = pdf_reader.pages[0].extract_text() or ''
        self.assertIn('Emergency Notice', pdf_text)

        live_pdf = self.client.post(
            reverse('myteacher:school_pad_live_pdf'),
            {
                'title': 'Live Government Logo Test',
                'memo_number': 'LIVE-1',
                'pad_date': '2026-12-23',
                'body': 'Live PDF body',
                'headmaster_name': 'MD. SALIM SARDER',
            },
        )
        self.assertEqual(live_pdf.status_code, 200)
        self.assertEqual(live_pdf['Content-Type'], 'application/pdf')

        notice_preview = self.client.get(reverse(
            'notice_preview',
            args=[pad.published_notice.pk],
        ))
        self.assertEqual(notice_preview.status_code, 200)
        self.assertEqual(notice_preview['Content-Type'], 'application/pdf')
        self.assertNotIn('attachment', notice_preview.get('Content-Disposition', ''))

        blank_pdf = self.client.get(reverse('myteacher:school_pad_blank_pdf'))
        self.assertEqual(blank_pdf.status_code, 200)
        self.assertEqual(blank_pdf['Content-Type'], 'application/pdf')
        blank_bytes = b''.join(blank_pdf.streaming_content)
        blank_reader = PyPDF2.PdfReader(BytesIO(blank_bytes))
        self.assertEqual(len(blank_reader.pages), 1)
        blank_text = blank_reader.pages[0].extract_text() or ''
        self.assertTrue(blank_text)
        self.assertEqual(SchoolPad().headmaster_name, 'মোঃ সেলিম সরদার')

        blank_without_signature = self.client.get(
            reverse('myteacher:school_pad_blank_pdf'),
            {'include_signature': '0'},
        )
        self.assertEqual(blank_without_signature.status_code, 200)
        blank_without_bytes = b''.join(blank_without_signature.streaming_content)
        blank_without_reader = PyPDF2.PdfReader(BytesIO(blank_without_bytes))
        self.assertEqual(len(blank_without_reader.pages), 1)

    def test_non_head_teacher_cannot_open_manual_asr(self):
        user = get_user_model().objects.create_user(
            username='regular-teacher-asr',
            password='test-password',
        )
        Teacher.objects.create(
            user=user,
            teacher_id='T-ASR-1',
            teacher_name='Regular Teacher',
            designation='Assistant Teacher',
            mobile='01700000001',
            email='teacher-asr@example.com',
            teacher_img='',
            assigned_class='6',
        )
        self.client.force_login(user)

        response = self.client.get(reverse('myteacher:manual_asr'))

        self.assertEqual(response.status_code, 403)


class SubjectMarkCompletionReportTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            username='subject-report-headmaster',
            password='test-password',
        )
        self.headmaster = Teacher.objects.create(
            user=user,
            teacher_id='T-SUBJECT-REPORT-HM',
            teacher_name='Headmaster',
            designation='Headmaster',
            mobile='01700000101',
            email='subject-report-hm@example.com',
            teacher_img='teachers/subject-report-headmaster.png',
            assigned_class='7',
        )
        self.client.force_login(user)
        self.year = 2026

    def create_teacher(self, username, teacher_id, name):
        user = get_user_model().objects.create_user(
            username=username,
            password='test-password',
        )
        return Teacher.objects.create(
            user=user,
            teacher_id=teacher_id,
            teacher_name=name,
            designation='Assistant Teacher',
            mobile='01700000102',
            email=f'{username}@example.com',
            teacher_img='',
            assigned_class='7',
        )

    def create_student(self, student_id, full_name, roll):
        return Student.objects.create(
            photo='',
            full_name=full_name,
            father_name='Father',
            mother_name='Mother',
            student_id=student_id,
            gender='Male',
            current_class='7',
            class_roll=roll,
            shift='Day',
            mobile_num='01700000103',
            religion='Islam',
        )

    def create_subject(self, name, code):
        return Subject.objects.create(
            subject_name=name,
            subject_code=code,
            subject_type='1',
            religion='None',
            class_level='7',
            full_mark=Decimal('100.00'),
        )

    def test_report_lists_assigned_teachers_missing_marks_and_all_zero_subjects(self):
        math_teacher = self.create_teacher('subject-report-math', 'T-SUBJECT-MATH', 'Math Teacher')
        science_teacher = self.create_teacher(
            'subject-report-science',
            'T-SUBJECT-SCIENCE',
            'Science Teacher',
        )
        math = self.create_subject('Mathematics', 'MAT7')
        science = self.create_subject('Science', 'SCI7')
        no_marks = self.create_subject('History', 'HIS7')
        unassigned = self.create_subject('Unassigned Subject', 'UN7')
        routine_only = self.create_subject('Routine Only', 'RO7')
        routine_only.is_routine_only = True
        routine_only.save(update_fields=['is_routine_only'])
        TeacherSubjectAssignment.objects.create(teacher=math_teacher, subject=math)
        TeacherSubjectAssignment.objects.create(teacher=science_teacher, subject=science)
        TeacherSubjectAssignment.objects.create(teacher=science_teacher, subject=no_marks)
        TeacherSubjectAssignment.objects.create(teacher=math_teacher, subject=routine_only)

        first_student = self.create_student('7001001', 'First Student', 1)
        second_student = self.create_student('7001002', 'Second Student', 2)
        Mark.objects.create(
            student=first_student,
            subject=math,
            exam_type='Annual',
            exam_year=self.year,
            subjective_mark=Decimal('50.00'),
        )
        for student in (first_student, second_student):
            Mark.objects.create(
                student=student,
                subject=science,
                exam_type='Annual',
                exam_year=self.year,
            )

        response = self.client.get(reverse('myteacher:student_subject_mark_report'), {
            'class_level': '7',
            'exam_type': 'Annual',
            'exam_year': str(self.year),
        })

        self.assertEqual(response.status_code, 200)
        rows = {row['subject'].subject_code: row for row in response.context['report_rows']}
        self.assertEqual(set(rows), {'MAT7', 'SCI7', 'HIS7'})
        self.assertEqual(rows['MAT7']['teachers'], 'Math Teacher')
        self.assertEqual(rows['MAT7']['entered_count'], 1)
        self.assertEqual(rows['MAT7']['missing_count'], 1)
        self.assertEqual(rows['MAT7']['finalized_count'], 1)
        self.assertEqual(rows['MAT7']['status'], 'Final submitted (incomplete)')
        self.assertEqual(rows['SCI7']['zero_count'], 2)
        self.assertEqual(rows['SCI7']['status'], 'All marks are 0')
        self.assertEqual(rows['HIS7']['entered_count'], 0)
        self.assertEqual(rows['HIS7']['status'], 'No marks entered')
        self.assertContains(response, 'Print / Save as PDF')
        self.assertContains(response, 'bg-red-200 text-red-950')
        self.assertContains(response, 'Science Teacher')

        dashboard = self.client.get(reverse('myteacher:dashboard'))
        self.assertEqual(dashboard.status_code, 200)
        self.assertContains(dashboard, 'Subject Mark Status Report')

        results_page = self.client.get(reverse('myteacher:student_results'), {
            'class_level': '7',
            'exam_type': 'Annual',
            'exam_year': str(self.year),
        })
        self.assertContains(results_page, reverse('myteacher:student_subject_mark_report'))

    def test_teacher_final_submission_updates_subject_status_report(self):
        teacher = self.create_teacher(
            'subject-report-final-teacher',
            'T-SUBJECT-FINAL',
            'Final Submit Teacher',
        )
        subject = self.create_subject('Final Submit Subject', 'FS7')
        TeacherSubjectAssignment.objects.create(teacher=teacher, subject=subject)
        students = [
            self.create_student('7001011', 'Final Submit Student One', 11),
            self.create_student('7001012', 'Final Submit Student Two', 12),
        ]
        post_data = {
            'class_level': '7',
            'subject_id': str(subject.pk),
            'exam_type': 'Annual',
            'exam_year': str(self.year),
        }
        for student in students:
            post_data.update({
                f'obj_{student.pk}': '10',
                f'sub_{student.pk}': '30',
                f'ct_{student.pk}': '10',
            })

        self.client.force_login(teacher.user)
        draft_response = self.client.post(
            reverse('myteacher:mark_entry'),
            {**post_data, 'save_draft': '1'},
        )
        self.assertEqual(draft_response.status_code, 302)

        self.client.force_login(self.headmaster.user)
        report_response = self.client.get(reverse('myteacher:student_subject_mark_report'), {
            'class_level': '7',
            'exam_type': 'Annual',
            'exam_year': str(self.year),
        })
        draft_row = next(
            row for row in report_response.context['report_rows']
            if row['subject'].pk == subject.pk
        )
        self.assertEqual(draft_row['status'], 'Draft only')
        self.assertEqual(draft_row['finalized_count'], 0)
        self.assertEqual(draft_row['draft_count'], 2)

        self.client.force_login(teacher.user)
        final_response = self.client.post(
            reverse('myteacher:mark_entry'),
            {**post_data, 'final_submit': '1'},
        )
        self.assertEqual(final_response.status_code, 302)

        self.client.force_login(self.headmaster.user)
        report_response = self.client.get(reverse('myteacher:student_subject_mark_report'), {
            'class_level': '7',
            'exam_type': 'Annual',
            'exam_year': str(self.year),
        })
        final_row = next(
            row for row in report_response.context['report_rows']
            if row['subject'].pk == subject.pk
        )
        self.assertEqual(final_row['status'], 'Complete')
        self.assertEqual(final_row['finalized_count'], 2)
        self.assertEqual(final_row['draft_count'], 0)

    def test_report_supports_all_classes_and_labels_each_subject_class(self):
        class_seven_teacher = self.create_teacher(
            'subject-report-all-class-seven',
            'T-SUBJECT-ALL-7',
            'Class Seven Teacher',
        )
        class_seven_subject = self.create_subject('Mathematics', 'MAT7')
        TeacherSubjectAssignment.objects.create(
            teacher=class_seven_teacher,
            subject=class_seven_subject,
        )
        class_seven_student = self.create_student('7001003', 'Class Seven Student', 1)
        Mark.objects.create(
            student=class_seven_student,
            subject=class_seven_subject,
            exam_type='Annual',
            exam_year=self.year,
            subjective_mark=Decimal('75.00'),
        )

        class_eight_teacher_user = get_user_model().objects.create_user(
            username='subject-report-all-class-eight',
            password='test-password',
        )
        class_eight_teacher = Teacher.objects.create(
            user=class_eight_teacher_user,
            teacher_id='T-SUBJECT-ALL-8',
            teacher_name='Class Eight Teacher',
            designation='Assistant Teacher',
            mobile='01700000105',
            email='subject-report-all-class-eight@example.com',
            teacher_img='',
            assigned_class='8',
        )
        class_eight_subject = Subject.objects.create(
            subject_name='Science',
            subject_code='SCI8',
            subject_type='1',
            religion='None',
            class_level='8',
            full_mark=Decimal('100.00'),
        )
        TeacherSubjectAssignment.objects.create(
            teacher=class_eight_teacher,
            subject=class_eight_subject,
        )
        class_eight_student = Student.objects.create(
            photo='',
            full_name='Class Eight Student',
            father_name='Father',
            mother_name='Mother',
            student_id='8001001',
            gender='Male',
            current_class='8',
            class_roll=1,
            shift='Day',
            mobile_num='01700000106',
            religion='Islam',
        )
        Mark.objects.create(
            student=class_eight_student,
            subject=class_eight_subject,
            exam_type='Annual',
            exam_year=self.year,
            subjective_mark=Decimal('80.00'),
        )

        response = self.client.get(reverse('myteacher:student_subject_mark_report'), {
            'class_level': 'all',
            'exam_type': 'Annual',
            'exam_year': str(self.year),
        })

        self.assertEqual(response.status_code, 200)
        rows = {
            (row['class_level'], row['subject'].subject_code): row
            for row in response.context['report_rows']
        }
        self.assertEqual(set(rows), {('7', 'MAT7'), ('8', 'SCI8')})
        self.assertEqual(rows[('7', 'MAT7')]['eligible_count'], 1)
        self.assertEqual(rows[('8', 'SCI8')]['eligible_count'], 1)
        self.assertContains(response, 'All Classes')
        self.assertContains(response, 'Class Eight Teacher')
        self.assertContains(response, 'SCI8')

    def test_non_headmaster_cannot_view_subject_mark_report(self):
        user = get_user_model().objects.create_user(
            username='subject-report-teacher',
            password='test-password',
        )
        Teacher.objects.create(
            user=user,
            teacher_id='T-SUBJECT-REPORT-TEACHER',
            teacher_name='Regular Teacher',
            designation='Assistant Teacher',
            mobile='01700000104',
            email='subject-report-teacher@example.com',
            teacher_img='',
            assigned_class='7',
        )
        self.client.force_login(user)

        response = self.client.get(reverse('myteacher:student_subject_mark_report'))

        self.assertEqual(response.status_code, 403)


class ResultSummarySubjectCodeTests(TestCase):
    def test_result_summary_uses_configured_subject_code(self):
        student = Student.objects.create(
            photo='',
            full_name='Test Student',
            father_name='Test Father',
            mother_name='Test Mother',
            student_id='1234567',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='6',
            class_roll=1,
            shift='Day',
            mobile_num='01700000000',
            group=None,
            religion='Islam',
        )
        subject = Subject.objects.create(
            subject_name='Bangla 1st',
            subject_code='B101',
            subject_type='1',
            religion='None',
            class_level='6',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        Mark.objects.create(
            student=student,
            subject=subject,
            exam_type='Half Yearly',
            exam_year=2026,
            objective_mark=Decimal('30.00'),
            subjective_mark=Decimal('40.00'),
            class_test_mark=Decimal('10.00'),
            practical_mark=Decimal('0.00'),
        )

        summary = get_student_result_summary(student, 'Half Yearly', '2026')

        self.assertEqual(summary['marks'][0]['subject_code'], 'B101')

    def test_result_summary_shows_zero_for_unentered_subject_when_other_marks_exist(self):
        student = Student.objects.create(
            photo='',
            full_name='Partial Marks Student',
            father_name='Father',
            mother_name='Mother',
            student_id='1234568',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='6',
            class_roll=2,
            shift='Day',
            mobile_num='01700000000',
            group=None,
            religion='Islam',
        )
        marked_subject = Subject.objects.create(
            subject_name='Marked Subject',
            subject_code='M101',
            subject_type='1',
            religion='None',
            class_level='6',
            full_mark=Decimal('100.00'),
        )
        unmarked_subject = Subject.objects.create(
            subject_name='Unmarked Subject',
            subject_code='U101',
            subject_type='1',
            religion='None',
            class_level='6',
            full_mark=Decimal('100.00'),
        )
        unsubmitted_subject = Subject.objects.create(
            subject_name='Not Yet Submitted Subject',
            subject_code='NS101',
            subject_type='1',
            religion='None',
            class_level='6',
            full_mark=Decimal('100.00'),
        )
        other_student = Student.objects.create(
            photo='',
            full_name='Other Student',
            father_name='Father',
            mother_name='Mother',
            student_id='1234560',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='6',
            class_roll=4,
            shift='Day',
            mobile_num='01700000004',
            group=None,
            religion='Islam',
        )
        Mark.objects.create(
            student=student,
            subject=marked_subject,
            exam_type='Annual',
            exam_year=2026,
            subjective_mark=Decimal('70.00'),
        )
        Mark.objects.create(
            student=other_student,
            subject=unmarked_subject,
            exam_type='Annual',
            exam_year=2026,
            subjective_mark=Decimal('30.00'),
        )
        Mark.objects.create(
            student=student,
            subject=unsubmitted_subject,
            exam_type='Annual',
            exam_year=2026,
            subjective_mark=Decimal('99.00'),
            is_final=False,
        )

        summary = get_student_result_summary(student, 'Annual', '2026')

        unmarked_result = next(
            mark for mark in summary['marks']
            if mark['subject_code'] == unmarked_subject.subject_code
        )
        self.assertEqual(unmarked_result['total_mark'], Decimal('0.00'))
        self.assertEqual(unmarked_result['subjective_mark'], Decimal('0.00'))
        self.assertEqual(unmarked_result['objective_mark'], Decimal('0.00'))
        self.assertEqual(summary['total_marks'], Decimal('70.00'))
        self.assertEqual(summary['total_possible_marks'], Decimal('200.00'))
        self.assertNotIn(
            unsubmitted_subject.subject_code,
            {mark['subject_code'] for mark in summary['marks']},
        )

    def test_result_summary_has_no_result_rows_when_no_subject_has_marks(self):
        student = Student.objects.create(
            photo='',
            full_name='No Marks Student',
            father_name='Father',
            mother_name='Mother',
            student_id='1234569',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='6',
            class_roll=3,
            shift='Day',
            mobile_num='01700000000',
            group=None,
            religion='Islam',
        )
        Subject.objects.create(
            subject_name='No Marks Subject',
            subject_code='N101',
            subject_type='1',
            religion='None',
            class_level='6',
        )

        summary = get_student_result_summary(student, 'Annual', '2026')

        self.assertFalse(summary['has_marks'])
        self.assertEqual(summary['marks'], [])

    def test_optional_subject_failure_renders_as_failing_row(self):
        student = SimpleNamespace(
            full_name='Optional Student',
            father_name='Father',
            mother_name='Mother',
            student_id='1234567',
            current_class='6',
            class_roll=1,
            shift='Day',
            group='Science',
            photo=None,
        )
        result_data = {
            'student': student,
            'verification_url': 'https://example.test/verify/signed-result/',
            'result_published': True,
            'marks': [
                {
                    'subject_code': 'B101',
                    'subject_name': 'Bangla 1st',
                    'full_mark': Decimal('100.00'),
                    'subjective_mark': Decimal('40.00'),
                    'objective_mark': Decimal('20.00'),
                    'practical_mark': Decimal('0.00'),
                    'class_test_mark': Decimal('10.00'),
                    'total_mark': Decimal('70.00'),
                    'combined_total_mark': Decimal('70.00'),
                    'gpa': '3.50',
                    'combined_gpa': '3.50',
                    'grade': 'A-',
                    'combined_grade': 'A-',
                    'group_rowspan': 1,
                    'show_combined': True,
                    'optional': False,
                },
                {
                    'subject_code': 'E401',
                    'subject_name': 'English 4th (4th Subject)',
                    'full_mark': Decimal('100.00'),
                    'subjective_mark': Decimal('20.00'),
                    'objective_mark': Decimal('10.00'),
                    'practical_mark': Decimal('0.00'),
                    'class_test_mark': Decimal('0.00'),
                    'total_mark': Decimal('30.00'),
                    'combined_total_mark': Decimal('30.00'),
                    'gpa': '0.00',
                    'combined_gpa': '0.00',
                    'grade': 'F',
                    'combined_grade': 'F',
                    'group_rowspan': 1,
                    'show_combined': True,
                    'optional': True,
                },
            ],
            'total_possible_marks': Decimal('200.00'),
            'total_marks': Decimal('100.00'),
            'overall_gpa': '3.50',
            'overall_grade': 'A-',
            'result_status': 'Pass',
        }
        html = render_to_string('myteacher/result_card_display.html', {
            'result_data': result_data,
            'selected_exam': 'Half Yearly',
            'selected_year': '2026',
        })

        self.assertIn('<tr class="failing-row">', html)
        self.assertIn('Open web preview', html)
        self.assertIn('https://example.test/verify/signed-result/?format=text', html)

        result_data['result_published'] = False
        unpublished_html = render_to_string('myteacher/result_card_display.html', {
            'result_data': result_data,
            'selected_exam': 'Half Yearly',
            'selected_year': '2026',
        })
        self.assertNotIn('Open web preview', unpublished_html)
        self.assertIn('Open plain-text result', unpublished_html)
        self.assertIn('data-qr="https://example.test/verify/signed-result/"', unpublished_html)

    def test_optional_subject_failure_does_not_change_pass_status_or_bonus(self):
        student = Student.objects.create(
            photo='',
            full_name='Optional Bonus Student',
            father_name='Father',
            mother_name='Mother',
            student_id='7654321',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='6',
            class_roll=2,
            shift='Day',
            mobile_num='01700000001',
            group=None,
            religion='Islam',
        )
        compulsory_subject = Subject.objects.create(
            subject_name='Bangla 1st',
            subject_code='B101',
            subject_type='1',
            religion='None',
            class_level='6',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        optional_subject = Subject.objects.create(
            subject_name='English 4th',
            subject_code='E401',
            subject_type='4',
            religion='None',
            class_level='6',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        Mark.objects.create(
            student=student,
            subject=compulsory_subject,
            exam_type='Half Yearly',
            exam_year=2026,
            objective_mark=Decimal('20.00'),
            subjective_mark=Decimal('30.00'),
            class_test_mark=Decimal('0.00'),
            practical_mark=Decimal('0.00'),
        )
        Mark.objects.create(
            student=student,
            subject=optional_subject,
            exam_type='Half Yearly',
            exam_year=2026,
            objective_mark=Decimal('10.00'),
            subjective_mark=Decimal('10.00'),
            class_test_mark=Decimal('0.00'),
            practical_mark=Decimal('0.00'),
        )

        summary = get_student_result_summary(student, 'Half Yearly', '2026')

        self.assertEqual(summary['result_status'], 'Pass')
        self.assertEqual(summary['overall_gpa'], Decimal('3.00'))
        self.assertEqual(summary['optional_benefit'], Decimal('0.00'))

    def test_summary_totals_include_displayed_optional_subjects_but_not_for_gpa(self):
        student = Student.objects.create(
            photo='',
            full_name='Optional Summary Student',
            father_name='Father',
            mother_name='Mother',
            student_id='4000001',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='6',
            class_roll=4,
            shift='Day',
            mobile_num='01700000014',
            group=None,
            religion='Islam',
        )
        compulsory_subject = Subject.objects.create(
            subject_name='Bangla 1st',
            subject_code='B101',
            subject_type='1',
            religion='None',
            class_level='6',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        optional_subject = Subject.objects.create(
            subject_name='English 4th',
            subject_code='E401',
            subject_type='4',
            religion='None',
            class_level='6',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )

        Mark.objects.create(
            student=student,
            subject=compulsory_subject,
            exam_type='Half Yearly',
            exam_year=2026,
            objective_mark=Decimal('20.00'),
            subjective_mark=Decimal('40.00'),
            class_test_mark=Decimal('0.00'),
            practical_mark=Decimal('0.00'),
        )
        Mark.objects.create(
            student=student,
            subject=optional_subject,
            exam_type='Half Yearly',
            exam_year=2026,
            objective_mark=Decimal('30.00'),
            subjective_mark=Decimal('50.00'),
            class_test_mark=Decimal('0.00'),
            practical_mark=Decimal('0.00'),
        )

        summary = get_student_result_summary(student, 'Half Yearly', '2026')

        self.assertEqual(summary['total_possible_marks'], Decimal('200.00'))
        self.assertEqual(summary['total_marks'], Decimal('140.00'))
        # According to business rule, optional bonus must not make overall GPA 5.00
        self.assertTrue(summary['overall_gpa'] < Decimal('5.00'))
        self.assertNotEqual(summary['overall_grade'], 'A+')


    def test_result_summary_includes_highest_mark_in_class(self):
        subject = Subject.objects.create(
            subject_name='Bangla 1st',
            subject_code='B101',
            subject_type='1',
            religion='None',
            class_level='6',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )

        first_student = Student.objects.create(
            photo='',
            full_name='First Student',
            father_name='Father',
            mother_name='Mother',
            student_id='2000001',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='6',
            class_roll=1,
            shift='Day',
            mobile_num='01700000011',
            group=None,
            religion='Islam',
        )
        second_student = Student.objects.create(
            photo='',
            full_name='Second Student',
            father_name='Father',
            mother_name='Mother',
            student_id='2000002',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='6',
            class_roll=2,
            shift='Day',
            mobile_num='01700000012',
            group=None,
            religion='Islam',
        )

        for student, total_mark in [(first_student, Decimal('85.00')), (second_student, Decimal('72.00'))]:
            Mark.objects.create(
                student=student,
                subject=subject,
                exam_type='Half Yearly',
                exam_year=2026,
                objective_mark=Decimal('20.00'),
                subjective_mark=total_mark,
                class_test_mark=Decimal('0.00'),
                practical_mark=Decimal('0.00'),
            )

        summary = get_student_result_summary(first_student, 'Half Yearly', '2026')

        self.assertEqual(summary['highest_total_mark_in_class'], Decimal('105.00'))

    def test_result_position_uses_competition_ranking_for_same_class_and_group(self):
        subject = Subject.objects.create(
            subject_name='Bangla 1st',
            subject_code='B101',
            subject_type='1',
            religion='None',
            class_level='6',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )

        first_student = Student.objects.create(
            photo='',
            full_name='First Student',
            father_name='Father',
            mother_name='Mother',
            student_id='1000001',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='6',
            class_roll=1,
            shift='Day',
            mobile_num='01700000001',
            group=None,
            religion='Islam',
        )
        tied_student = Student.objects.create(
            photo='',
            full_name='Tied Student',
            father_name='Father',
            mother_name='Mother',
            student_id='1000002',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='6',
            class_roll=2,
            shift='Day',
            mobile_num='01700000002',
            group=None,
            religion='Islam',
        )
        third_student = Student.objects.create(
            photo='',
            full_name='Third Student',
            father_name='Father',
            mother_name='Mother',
            student_id='1000003',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='6',
            class_roll=3,
            shift='Day',
            mobile_num='01700000003',
            group=None,
            religion='Islam',
        )
        lower_total_same_gpa_student = Student.objects.create(
            photo='',
            full_name='Lower Total Same GPA Student',
            father_name='Father',
            mother_name='Mother',
            student_id='1000004',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='6',
            class_roll=4,
            shift='Day',
            mobile_num='01700000004',
            group=None,
            religion='Islam',
        )

        for student, total_mark in [
            (first_student, Decimal('90.00')),
            (tied_student, Decimal('90.00')),
            (lower_total_same_gpa_student, Decimal('80.00')),
            (third_student, Decimal('60.00')),
        ]:
            Mark.objects.create(
                student=student,
                subject=subject,
                exam_type='Half Yearly',
                exam_year=2026,
                objective_mark=Decimal('0.00'),
                subjective_mark=total_mark,
                class_test_mark=Decimal('0.00'),
                practical_mark=Decimal('0.00'),
            )

        tied_summary = get_student_result_summary(tied_student, 'Half Yearly', '2026')
        lower_total_summary = get_student_result_summary(
            lower_total_same_gpa_student,
            'Half Yearly',
            '2026',
        )
        third_summary = get_student_result_summary(third_student, 'Half Yearly', '2026')

        self.assertEqual(tied_summary['position'], 1)
        self.assertEqual(tied_summary['position_display'], '1st')
        self.assertEqual(lower_total_summary['position'], 2)
        self.assertEqual(lower_total_summary['position_display'], '2nd')
        self.assertEqual(third_summary['position'], 3)
        self.assertEqual(third_summary['position_display'], '3rd')

    def test_failed_subject_count_precedes_total_marks_in_ranking(self):
        two_failed = {
            'result_status': 'Fail',
            'failed_subject_count': 2,
            'overall_gpa': Decimal('0.00'),
            'total_marks': Decimal('425.00'),
        }
        two_failed_lower_mark = {
            'result_status': 'Fail',
            'failed_subject_count': 2,
            'overall_gpa': Decimal('0.00'),
            'total_marks': Decimal('400.00'),
        }
        one_failed = {
            'result_status': 'Fail',
            'failed_subject_count': 1,
            'overall_gpa': Decimal('0.00'),
            'total_marks': Decimal('325.00'),
        }
        passed = {
            'result_status': 'Pass',
            'failed_subject_count': 0,
            'overall_gpa': Decimal('4.50'),
            'total_marks': Decimal('250.00'),
        }

        ranked = sorted(
            [two_failed_lower_mark, two_failed, one_failed, passed],
            key=_result_ranking_key,
        )

        self.assertIs(ranked[0], passed)
        self.assertIs(ranked[1], one_failed)
        self.assertIs(ranked[2], two_failed)
        self.assertIs(ranked[3], two_failed_lower_mark)

    def test_bangla_and_english_papers_count_as_single_failed_subjects(self):
        student = Student.objects.create(
            photo='',
            full_name='Combined Language Student',
            father_name='Father',
            mother_name='Mother',
            student_id='6000999',
            class_roll=99,
            current_class='6',
            religion='Islam',
            group=None,
        )
        bangla_first = Subject.objects.create(
            subject_name='Bangla 1st',
            subject_code='B101',
            subject_type='1',
            religion='None',
            class_level='6',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        bangla_second = Subject.objects.create(
            subject_name='Bangla 2nd',
            subject_code='B102',
            subject_type='2',
            religion='None',
            class_level='6',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        english_first = Subject.objects.create(
            subject_name='English 1st',
            subject_code='E101',
            subject_type='1',
            religion='None',
            class_level='6',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        english_second = Subject.objects.create(
            subject_name='English 2nd',
            subject_code='E102',
            subject_type='2',
            religion='None',
            class_level='6',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )

        for subject, total in (
            (bangla_first, Decimal('20.00')),
            (bangla_second, Decimal('20.00')),
            (english_first, Decimal('40.00')),
            (english_second, Decimal('40.00')),
        ):
            Mark.objects.create(
                student=student,
                subject=subject,
                exam_type='Annual',
                exam_year=2026,
                subjective_mark=total,
            )

        summary = get_student_result_summary(
            student,
            'Annual',
            '2026',
        )

        self.assertEqual(summary['failed_subject_count'], 1)
        self.assertEqual(summary['result_status'], 'Fail')

    def test_failed_students_receive_positions_after_passed_students(self):
        subject = Subject.objects.create(
            subject_name='Bangla 1st',
            subject_code='B101',
            subject_type='1',
            religion='None',
            class_level='6',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        second_subject = Subject.objects.create(
            subject_name='Mathematics',
            subject_code='M101',
            subject_type='0',
            religion='None',
            class_level='6',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )

        passed_student = Student.objects.create(
            photo='',
            full_name='Passed Student',
            father_name='Father',
            mother_name='Mother',
            student_id='3000001',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='6',
            class_roll=1,
            shift='Day',
            mobile_num='01700000005',
            group=None,
            religion='Islam',
        )
        failed_student = Student.objects.create(
            photo='',
            full_name='Failed Student',
            father_name='Father',
            mother_name='Mother',
            student_id='3000002',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='6',
            class_roll=2,
            shift='Day',
            mobile_num='01700000006',
            group=None,
            religion='Islam',
        )
        failed_in_more_subjects = Student.objects.create(
            photo='',
            full_name='Failed In More Subjects',
            father_name='Father',
            mother_name='Mother',
            student_id='3000003',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='6',
            class_roll=3,
            shift='Day',
            mobile_num='01700000007',
            group=None,
            religion='Islam',
        )

        Mark.objects.create(
            student=passed_student,
            subject=subject,
            exam_type='Half Yearly',
            exam_year=2026,
            objective_mark=Decimal('0.00'),
            subjective_mark=Decimal('34.00'),
            class_test_mark=Decimal('0.00'),
            practical_mark=Decimal('0.00'),
        )
        Mark.objects.create(
            student=failed_student,
            subject=subject,
            exam_type='Half Yearly',
            exam_year=2026,
            objective_mark=Decimal('0.00'),
            subjective_mark=Decimal('32.00'),
            class_test_mark=Decimal('0.00'),
            practical_mark=Decimal('0.00'),
        )
        Mark.objects.create(
            student=passed_student,
            subject=second_subject,
            exam_type='Half Yearly',
            exam_year=2026,
            objective_mark=Decimal('0.00'),
            subjective_mark=Decimal('34.00'),
            class_test_mark=Decimal('0.00'),
            practical_mark=Decimal('0.00'),
        )
        Mark.objects.create(
            student=failed_student,
            subject=second_subject,
            exam_type='Half Yearly',
            exam_year=2026,
            objective_mark=Decimal('0.00'),
            subjective_mark=Decimal('100.00'),
            class_test_mark=Decimal('0.00'),
            practical_mark=Decimal('0.00'),
        )
        for subject in (subject, second_subject):
            Mark.objects.create(
                student=failed_in_more_subjects,
                subject=subject,
                exam_type='Half Yearly',
                exam_year=2026,
                objective_mark=Decimal('0.00'),
                subjective_mark=Decimal('32.00'),
                class_test_mark=Decimal('0.00'),
                practical_mark=Decimal('0.00'),
            )

        passed_summary = get_student_result_summary(passed_student, 'Half Yearly', '2026')
        failed_summary = get_student_result_summary(failed_student, 'Half Yearly', '2026')
        failed_more_summary = get_student_result_summary(
            failed_in_more_subjects,
            'Half Yearly',
            '2026',
        )

        self.assertEqual(passed_summary['position'], 1)
        self.assertEqual(failed_summary['position'], 2)
        self.assertEqual(failed_summary['position_display'], '2nd')
        self.assertEqual(failed_more_summary['position'], 3)
        self.assertGreater(failed_summary['total_marks'], failed_more_summary['total_marks'])
        self.assertGreater(failed_summary['total_marks'], passed_summary['total_marks'])

    def test_grade_nine_fourth_subject_bonus_precedes_total_marks_for_cards_and_promotion(self):
        higher_gpa = Student.objects.create(
            photo='',
            full_name='Higher GPA Student',
            father_name='Father',
            mother_name='Mother',
            student_id='9000001',
            gender='Male',
            current_class='9',
            class_roll=1,
            shift='Day',
            mobile_num='01700000001',
            group='Science',
            religion='Islam',
        )
        higher_total = Student.objects.create(
            photo='',
            full_name='Higher Total Student',
            father_name='Father',
            mother_name='Mother',
            student_id='9000002',
            gender='Male',
            current_class='9',
            class_roll=2,
            shift='Day',
            mobile_num='01700000002',
            group='Science',
            religion='Islam',
        )
        compulsory_subjects = [
            Subject.objects.create(
                subject_name=f'Core Subject {index}',
                subject_code=f'C9{index}',
                subject_type='0',
                religion='None',
                class_level='9',
                has_practical=False,
                full_mark=Decimal('100.00'),
            )
            for index in range(1, 7)
        ]
        optional_subject = Subject.objects.create(
            subject_name='Fourth Subject',
            subject_code='O904',
            subject_type='4',
            religion='None',
            class_level='9',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )

        for index, subject in enumerate(compulsory_subjects):
            Mark.objects.create(
                student=higher_gpa,
                subject=subject,
                exam_type='Annual',
                exam_year=2026,
                subjective_mark=Decimal('70.00'),
            )
            Mark.objects.create(
                student=higher_total,
                subject=subject,
                exam_type='Annual',
                exam_year=2026,
                subjective_mark=(
                    Decimal('35.00') if index == 5 else Decimal('100.00')
                ),
            )
        Mark.objects.create(
            student=higher_gpa,
            subject=optional_subject,
            exam_type='Annual',
            exam_year=2026,
            subjective_mark=Decimal('100.00'),
        )

        higher_gpa_summary = get_student_result_summary(higher_gpa, 'Annual', 2026)
        higher_total_summary = get_student_result_summary(higher_total, 'Annual', 2026)
        annual_positions = _get_annual_result_positions('9', 2026)

        self.assertEqual(higher_gpa_summary['overall_gpa'], Decimal('4.50'))
        self.assertEqual(higher_total_summary['overall_gpa'], Decimal('4.33'))
        self.assertEqual(higher_gpa_summary['total_marks'], Decimal('520.00'))
        self.assertEqual(higher_total_summary['total_marks'], Decimal('535.00'))
        self.assertEqual(higher_gpa_summary['position'], 1)
        self.assertEqual(higher_total_summary['position'], 2)
        self.assertEqual(annual_positions[higher_gpa.pk], 1)
        self.assertEqual(annual_positions[higher_total.pk], 2)

    def test_position_and_highest_total_consistency_with_optional_subjects(self):
        # Create two students where one has an extra optional subject
        subject_core = Subject.objects.create(
            subject_name='Core Subject',
            subject_code='C101',
            subject_type='1',
            religion='None',
            class_level='6',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        optional_subject = Subject.objects.create(
            subject_name='Optional Subject',
            subject_code='O401',
            subject_type='4',
            religion='None',
            class_level='6',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )

        student_a = Student.objects.create(
            photo='',
            full_name='Student A',
            father_name='Father',
            mother_name='Mother',
            student_id='5000001',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='6',
            class_roll=1,
            shift='Day',
            mobile_num='01700000020',
            group=None,
            religion='Islam',
        )
        student_b = Student.objects.create(
            photo='',
            full_name='Student B',
            father_name='Father',
            mother_name='Mother',
            student_id='5000002',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='6',
            class_roll=2,
            shift='Day',
            mobile_num='01700000021',
            group=None,
            religion='Islam',
        )

        # Both get same core marks
        Mark.objects.create(student=student_a, subject=subject_core, exam_type='Half Yearly', exam_year=2026, objective_mark=Decimal('30.00'), subjective_mark=Decimal('40.00'), class_test_mark=Decimal('10.00'), practical_mark=Decimal('0.00'))
        Mark.objects.create(student=student_b, subject=subject_core, exam_type='Half Yearly', exam_year=2026, objective_mark=Decimal('30.00'), subjective_mark=Decimal('40.00'), class_test_mark=Decimal('10.00'), practical_mark=Decimal('0.00'))

        # Student A has an optional extra that boosts total
        Mark.objects.create(student=student_a, subject=optional_subject, exam_type='Half Yearly', exam_year=2026, objective_mark=Decimal('25.00'), subjective_mark=Decimal('25.00'), class_test_mark=Decimal('0.00'), practical_mark=Decimal('0.00'))

        summary_a = get_student_result_summary(student_a, 'Half Yearly', '2026')
        summary_b = get_student_result_summary(student_b, 'Half Yearly', '2026')

        # Student A's total should be higher due to optional subject
        self.assertTrue(summary_a['total_marks'] > summary_b['total_marks'])
        # Therefore Student A's position should be 1 and highest_total_in_class should equal Student A's total
        self.assertEqual(summary_a['position'], 1)
        self.assertEqual(summary_a['highest_total_mark_in_class'], summary_a['total_marks'])

    def test_final_gpa_not_five_with_compulsory_non_perfect(self):
        # Compulsory subjects not perfect, optional high score should not force overall GPA to 5.00
        subj1 = Subject.objects.create(
            subject_name='Compulsory 1',
            subject_code='C101',
            subject_type='1',
            religion='None',
            class_level='6',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        subj2 = Subject.objects.create(
            subject_name='Compulsory 2',
            subject_code='C102',
            subject_type='1',
            religion='None',
            class_level='6',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        optional = Subject.objects.create(
            subject_name='Optional High',
            subject_code='O401',
            subject_type='4',
            religion='None',
            class_level='6',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )

        student = Student.objects.create(
            photo='',
            full_name='GPA Check',
            father_name='Father',
            mother_name='Mother',
            student_id='6000001',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='6',
            class_roll=10,
            shift='Day',
            mobile_num='01700000010',
            group=None,
            religion='Islam',
        )

        # Give compulsory subjects A (gpa 4.00) each
        Mark.objects.create(student=student, subject=subj1, exam_type='Half Yearly', exam_year=2026, objective_mark=Decimal('30.00'), subjective_mark=Decimal('35.00'), class_test_mark=Decimal('10.00'), practical_mark=Decimal('0.00'))
        Mark.objects.create(student=student, subject=subj2, exam_type='Half Yearly', exam_year=2026, objective_mark=Decimal('30.00'), subjective_mark=Decimal('35.00'), class_test_mark=Decimal('10.00'), practical_mark=Decimal('0.00'))
        # Optional with very high marks (would be gpa 5.00)
        Mark.objects.create(student=student, subject=optional, exam_type='Half Yearly', exam_year=2026, objective_mark=Decimal('45.00'), subjective_mark=Decimal('50.00'), class_test_mark=Decimal('5.00'), practical_mark=Decimal('0.00'))

        summary = get_student_result_summary(student, 'Half Yearly', '2026')

        # Since compulsory average_gpa < 5.00, final overall_gpa must be less than 5.00
        self.assertTrue(isinstance(summary['overall_gpa'], Decimal))
        self.assertTrue(summary['overall_gpa'] < Decimal('5.00'))
        self.assertNotEqual(summary['overall_grade'], 'A+')

    def test_final_submit_keeps_result_unpublished_until_headmaster_toggle(self):
        user_model = get_user_model()
        user = user_model.objects.create_user(username='teacher1', password='secret123')
        teacher = Teacher.objects.create(
            user=user,
            teacher_id='T001',
            teacher_name='Test Teacher',
            designation='Assistant Teacher',
            mobile='01711111111',
            email='teacher1@example.com',
            teacher_img=SimpleUploadedFile('teacher.png', b'img', content_type='image/png'),
            assigned_class='6',
            is_class_teacher=False,
            class_teacher_of=None,
        )
        subject = Subject.objects.create(
            subject_name='Bangla 1st',
            subject_code='B101',
            subject_type='1',
            religion='None',
            class_level='6',
            has_practical=False,
            full_mark=Decimal('100.00'),
        )
        TeacherSubjectAssignment.objects.create(teacher=teacher, subject=subject)
        student = Student.objects.create(
            photo='',
            full_name='Test Student',
            father_name='Test Father',
            mother_name='Test Mother',
            student_id='1234567',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='6',
            class_roll=1,
            shift='Day',
            mobile_num='01700000000',
            group=None,
            religion='Islam',
        )

        factory = RequestFactory()
        request = factory.post(
            '/myteacher/mark-entry/',
            {
                'subject_id': str(subject.id),
                'class_level': '6',
                'exam_type': 'Half Yearly',
                'exam_year': '2026',
                'final_submit': '1',
                f'obj_{student.id}': '40',
                f'sub_{student.id}': '40',
                f'ct_{student.id}': '20',
            },
        )
        request.user = user
        setattr(request, 'session', {})
        messages = FallbackStorage(request)
        setattr(request, '_messages', messages)

        response = mark_entry_view(request)

        self.assertEqual(response.status_code, 302)
        publication = StudentResultPublication.objects.get(
            class_level='6',
            exam_type='Half Yearly',
            exam_year='2026',
        )
        self.assertFalse(publication.is_published)
        self.assertTrue(Mark.objects.get(student=student, subject=subject).is_final)

        draft_request = factory.post(
            '/myteacher/mark-entry/',
            {
                'subject_id': str(subject.id),
                'class_level': '6',
                'exam_type': 'Half Yearly',
                'exam_year': '2026',
                'save_draft': '1',
                f'obj_{student.id}': '20',
                f'sub_{student.id}': '20',
                f'ct_{student.id}': '10',
            },
        )
        draft_request.user = user
        setattr(draft_request, 'session', {})
        setattr(draft_request, '_messages', FallbackStorage(draft_request))

        draft_response = mark_entry_view(draft_request)

        self.assertEqual(draft_response.status_code, 302)
        draft_mark = Mark.objects.get(student=student, subject=subject)
        self.assertFalse(draft_mark.is_final)
        self.assertFalse(get_student_result_summary(
            student,
            'Half Yearly',
            2026,
        )['has_marks'])

    def test_user_screenshot_case(self):
        # Reproduce user-provided marks (screenshot) and verify final GPA/grade
        student = Student.objects.create(
            photo='',
            full_name='Screenshot Student',
            father_name='Father',
            mother_name='Mother',
            student_id='6001',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='9',
            class_roll=1,
            shift='Day',
            mobile_num='01700000060',
            group='General',
            religion='Islam',
        )

        def mk_subject(name, stype, full):
            return Subject.objects.create(
                subject_name=name,
                subject_code=name[:4].upper(),
                subject_type=stype,
                religion='None',
                class_level='9',
                has_practical=False,
                full_mark=Decimal(str(full)),
            )

        s1 = mk_subject('Bangla 1st', '1', 100)
        s2 = mk_subject('Bangla 2nd', '2', 50)
        s3 = mk_subject('English 1st', '1', 100)
        s4 = mk_subject('English 2nd', '2', 50)
        s5 = mk_subject('Agricultural Studies', '4', 50)
        s6 = mk_subject('Bangladesh and Global Studies', '1', 100)
        s7 = mk_subject('Mathematics', '1', 100)
        s8 = mk_subject('Science', '1', 100)

        # Create marks as provided: objective, subjective, class_test, practical
        Mark.objects.create(student=student, subject=s1, exam_type='Annual', exam_year=2025, objective_mark=Decimal('21'), subjective_mark=Decimal('32'), class_test_mark=Decimal('0'), practical_mark=Decimal('0'))
        Mark.objects.create(student=student, subject=s2, exam_type='Annual', exam_year=2025, objective_mark=Decimal('8'), subjective_mark=Decimal('23'), class_test_mark=Decimal('0'), practical_mark=Decimal('0'))
        Mark.objects.create(student=student, subject=s3, exam_type='Annual', exam_year=2025, objective_mark=Decimal('0'), subjective_mark=Decimal('65'), class_test_mark=Decimal('0'), practical_mark=Decimal('0'))
        Mark.objects.create(student=student, subject=s4, exam_type='Annual', exam_year=2025, objective_mark=Decimal('0'), subjective_mark=Decimal('24'), class_test_mark=Decimal('9'), practical_mark=Decimal('0'))
        Mark.objects.create(student=student, subject=s5, exam_type='Annual', exam_year=2025, objective_mark=Decimal('0'), subjective_mark=Decimal('0'), class_test_mark=Decimal('0'), practical_mark=Decimal('36'))
        Mark.objects.create(student=student, subject=s6, exam_type='Annual', exam_year=2025, objective_mark=Decimal('21'), subjective_mark=Decimal('40'), class_test_mark=Decimal('0'), practical_mark=Decimal('0'))
        Mark.objects.create(student=student, subject=s7, exam_type='Annual', exam_year=2025, objective_mark=Decimal('13'), subjective_mark=Decimal('31'), class_test_mark=Decimal('7'), practical_mark=Decimal('0'))
        Mark.objects.create(student=student, subject=s8, exam_type='Annual', exam_year=2025, objective_mark=Decimal('12'), subjective_mark=Decimal('34'), class_test_mark=Decimal('0'), practical_mark=Decimal('0'))

        summary = get_student_result_summary(student, 'Annual', 2025)

        # Print values to test output for manual inspection
        print('\n--- Screenshot Case Summary ---')
        print('Total marks:', summary['total_marks'])
        print('Total possible:', summary['total_possible_marks'])
        print('Overall GPA:', summary['overall_gpa'])
        print('Overall Grade:', summary['overall_grade'])
        print('Result status:', summary['result_status'])
        print('Highest in class:', summary['highest_total_mark_in_class'])
        print('Position:', summary['position'])
        print('--------------------------------')

        # Assertions: optional subject bonus must not force GPA to 5.00
        self.assertTrue(isinstance(summary['overall_gpa'], Decimal))
        self.assertTrue(summary['overall_gpa'] < Decimal('5.00'))
        self.assertNotEqual(summary['overall_grade'], 'A+')


class RoutineSubjectSelectionTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username='routine-teacher', password='test-password')
        Teacher.objects.create(
            user=user,
            teacher_id='RT001',
            teacher_name='Routine Teacher',
            designation='Assistant Teacher',
            mobile='01700000000',
            email='routine-teacher@example.com',
            assigned_class='6',
            teacher_img='',
            is_class_teacher=True,
            class_teacher_of='6',
        )
        self.client.force_login(user)

    def create_subject(self, group_name=''):
        return Subject.objects.create(
            subject_name='Mathematics',
            subject_code='109',
            subject_type='1',
            religion='None',
            class_level='9',
            group_name=group_name,
        )

    def routine_payload(self, subject, group_name='Science'):
        return {
            'save_routine': '1',
            'class_name': '9',
            'group_name': group_name,
            'subject_id': str(subject.pk),
            'date': '2026-10-11',
            'time': '10:00 AM',
            'exam_type': 'Half Yearly',
            'exam_year': '2026',
        }

    def test_routine_uses_subject_name_and_code_from_selected_subject(self):
        subject = self.create_subject('Science')

        response = self.client.post(reverse('myteacher:manage_routine'), self.routine_payload(subject))

        self.assertEqual(response.status_code, 302)
        routine = ExamRoutine.objects.get()
        self.assertEqual(routine.subject_name, 'Mathematics')
        self.assertEqual(routine.subject_code, '109')
        self.assertEqual(routine.group_name, 'Science')

    def test_routine_form_renders_subjects_with_class_and_group_data(self):
        subject = self.create_subject('Science')
        routine_only_subject = self.create_subject('Science')
        routine_only_subject.subject_name = 'Physics Practical'
        routine_only_subject.is_routine_only = True
        routine_only_subject.save()

        response = self.client.get(reverse('myteacher:manage_routine'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'value="{subject.pk}"')
        self.assertContains(response, f'value="{routine_only_subject.pk}"')
        self.assertContains(response, 'Physics Practical')
        self.assertContains(response, 'data-class-level="9"')
        self.assertContains(response, 'data-group-name="Science"')
        self.assertContains(response, 'data-code="109"')

    def test_group_specific_subject_cannot_be_saved_to_another_group(self):
        subject = self.create_subject('Science')
        payload = self.routine_payload(subject, 'Commerce')

        response = self.client.post(reverse('myteacher:manage_routine'), payload)

        self.assertEqual(response.status_code, 400)
        self.assertFalse(ExamRoutine.objects.exists())

    def test_general_routine_is_shown_in_each_class_nine_group(self):
        ExamRoutine.objects.create(
            class_name='9',
            group_name='',
            exam_type='Half Yearly',
            exam_year=2026,
            subject_name='Bangla',
            subject_code='101',
            exam_date='2026-10-11',
        )

        response = self.client.get(reverse('myteacher:view_routine'))
        cells = response.context['date_rows'][0]['cells']

        self.assertEqual([cells[index].subject_name for index in (3, 4, 5)], ['Bangla'] * 3)

    def test_single_class_routine_prints_portrait_with_letterhead_and_signatures(self):
        ExamRoutine.objects.create(
            class_name='9',
            group_name='Science',
            exam_type='Half Yearly',
            exam_year=2026,
            subject_name='Physics',
            subject_code='136',
            exam_date='2026-10-11',
        )

        response = self.client.get(reverse('myteacher:view_routine'), {'classes': ['9']})

        self.assertEqual(response.context['print_orientation'], 'portrait')
        self.assertTrue(response.context['single_class'])
        self.assertContains(response, 'খন্দকার নাসের উদ্দীন মাধ্যমিক বিদ্যালয়')
        self.assertContains(response, 'শ্রেণি শিক্ষক')
        self.assertContains(response, 'প্রধান শিক্ষক')
        self.assertContains(response, 'বিদ্যালয়ের পাওনা পরিশোধ পূর্বক')
        self.assertContains(response, 'size: portrait')

    def test_multiple_class_routine_prints_landscape_without_single_class_signatures(self):
        for class_name, subject_name in [('6', 'Bangla'), ('9', 'Mathematics')]:
            ExamRoutine.objects.create(
                class_name=class_name,
                group_name='' if class_name == '6' else 'Science',
                exam_type='Half Yearly',
                exam_year=2026,
                subject_name=subject_name,
                subject_code='101',
                exam_date='2026-10-11',
            )

        response = self.client.get(
            reverse('myteacher:view_routine'),
            {'classes': ['6', '9']},
        )

        self.assertEqual(response.context['print_orientation'], 'landscape')
        self.assertFalse(response.context['single_class'])
        self.assertContains(response, 'Class 6')
        self.assertContains(response, 'Class 9')
        self.assertNotContains(response, 'শ্রেণি শিক্ষক')
        self.assertContains(response, 'size: landscape')


class RoutineAdminSubjectSelectionTests(TestCase):
    def setUp(self):
        self.subject = Subject.objects.create(
            subject_name='Physics',
            subject_code='136',
            subject_type='1',
            religion='None',
            class_level='9',
            group_name='Science',
        )

    def routine_form_data(self, group_name='Science'):
        return {
            'class_name': '9',
            'group_name': group_name,
            'subject_option': str(self.subject.pk),
            'exam_type': 'Half Yearly',
            'exam_year': '2026',
            'exam_date': '2026-10-11',
            'exam_time': '10:00 AM',
        }

    def test_admin_routine_form_saves_subject_name_and_code(self):
        form = ExamRoutineAdminForm(data=self.routine_form_data())

        self.assertTrue(form.is_valid(), form.errors)
        routine = form.save()

        self.assertEqual(routine.subject_name, 'Physics')
        self.assertEqual(routine.subject_code, '136')

    def test_admin_routine_subject_choices_include_class_group_and_code(self):
        form = ExamRoutineAdminForm()
        rendered_subject_field = str(form['subject_option'])

        self.assertIn('Physics (136)', rendered_subject_field)
        self.assertIn('data-class-level="9"', rendered_subject_field)
        self.assertIn('data-group-name="Science"', rendered_subject_field)
        self.assertIn('data-code="136"', rendered_subject_field)

    def test_admin_routine_form_rejects_subject_from_another_group(self):
        form = ExamRoutineAdminForm(data=self.routine_form_data('Commerce'))

        self.assertFalse(form.is_valid())
        self.assertIn('subject_option', form.errors)


class RoutineOnlySubjectAdminTests(TestCase):
    def save_subject_form(self, data):
        form = SubjectAdminForm(data=data)
        self.assertTrue(form.is_valid(), form.errors)
        subject = form.save(commit=False)
        subject_admin = SubjectAdmin(Subject, admin.site)
        subject_admin.save_model(RequestFactory().post('/admin/myteacher/subject/add/'), subject, form, False)
        return form

    def subject_form_data(self, class_level, group_name='', **extra):
        return {
            'subject_name': 'Physics',
            'subject_code': '136',
            'subject_type': '1',
            'religion': 'None',
            'class_level': class_level,
            'group_name': group_name,
            'has_practical': '',
            'full_mark': '',
            **extra,
        }

    def test_subject_form_has_group_all_and_class_specific_routine_fields(self):
        form = SubjectAdminForm()

        self.assertIn(('ALL', 'All groups (Science, Humanities, Business Studies)'), form.fields['group_name'].choices)
        self.assertIn('middle_routine_subject', form.fields)
        self.assertIn('senior_routine_subject', form.fields)
        self.assertIn('subject_admin_form.js', str(form.media))

    def test_subject_change_admin_page_renders_existing_routine_subject(self):
        user = get_user_model().objects.create_superuser(
            username='subject-admin',
            email='subject-admin@example.com',
            password='test-password',
        )
        subject = Subject.objects.create(
            subject_name='Bangla',
            subject_code='101',
            subject_type='1',
            class_level='6',
        )
        Subject.objects.create(
            subject_name='Bangla + Practical',
            subject_code='101',
            subject_type='0',
            class_level='6',
            is_routine_only=True,
            routine_parent=subject,
        )
        self.client.force_login(user)

        response = self.client.get(reverse('admin:myteacher_subject_change', args=[subject.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id_middle_routine_subject')
        self.assertContains(response, 'Bangla + Practical')
        self.assertNotContains(response, 'id_senior_routine_subject')

    def test_subject_change_updates_existing_routine_subject(self):
        user = get_user_model().objects.create_superuser(
            username='subject-edit-admin',
            email='subject-edit-admin@example.com',
            password='test-password',
        )
        subject = Subject.objects.create(
            subject_name='Agricultural Studies',
            subject_code='134',
            subject_type='1',
            class_level='7',
        )
        routine_subject = Subject.objects.create(
            subject_name='Agricultural Studies + Practical',
            subject_code='134',
            subject_type='0',
            class_level='7',
            is_routine_only=True,
            routine_parent=subject,
        )
        self.client.force_login(user)

        response = self.client.post(
            reverse('admin:myteacher_subject_change', args=[subject.pk]),
            {
                'subject_name': 'Agricultural Studies',
                'subject_code': '134',
                'subject_type': '1',
                'religion': 'None',
                'class_level': '7',
                'group_name': '',
                'has_practical': '',
                'full_mark': '',
                'middle_routine_subject': 'Agricultural Studies and Practical',
                '_save': 'Save',
            },
        )

        self.assertEqual(response.status_code, 302)
        routine_subject.refresh_from_db()
        self.assertEqual(routine_subject.subject_name, 'Agricultural Studies and Practical')
        self.assertEqual(routine_subject.subject_code, '134')
        self.assertEqual(routine_subject.routine_parent, subject)

    def test_routine_only_subject_change_page_hides_mark_fields(self):
        user = get_user_model().objects.create_superuser(
            username='routine-subject-admin',
            email='routine-subject-admin@example.com',
            password='test-password',
        )
        subject = Subject.objects.create(
            subject_name='Agricultural Studies Practical',
            subject_code='134',
            subject_type='0',
            class_level='7',
            is_routine_only=True,
        )
        self.client.force_login(user)

        response = self.client.get(reverse('admin:myteacher_subject_change', args=[subject.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id_subject_name')
        self.assertContains(response, 'id_subject_code')
        self.assertNotContains(response, 'id_subject_type')
        self.assertNotContains(response, 'id_has_practical')
        self.assertNotContains(response, 'id_full_mark')
        self.assertNotContains(response, 'id_middle_routine_subject')
        self.assertNotContains(response, 'id_senior_routine_subject')

    def test_subject_add_page_places_routine_field_under_main_subject(self):
        user = get_user_model().objects.create_superuser(
            username='subject-add-admin',
            email='subject-add-admin@example.com',
            password='test-password',
        )
        self.client.force_login(user)

        response = self.client.get(reverse('admin:myteacher_subject_add'))
        content = response.content.decode()

        self.assertEqual(response.status_code, 200)
        self.assertLess(content.index('id_subject_name'), content.index('id_middle_routine_subject'))
        self.assertLess(content.index('id_middle_routine_subject'), content.index('id_subject_code'))

    def test_all_group_creates_each_group_and_routine_only_practical_entries(self):
        form = self.save_subject_form(self.subject_form_data(
            '9',
            'ALL',
            senior_routine_subject='Physics Practical',
        ))

        self.assertTrue(form.create_all_groups)
        subjects = Subject.objects.order_by('group_name', 'is_routine_only')
        self.assertEqual(subjects.count(), 6)
        self.assertEqual(
            list(subjects.filter(is_routine_only=False).values_list('group_name', flat=True)),
            ['Arts', 'Commerce', 'Science'],
        )
        self.assertEqual(
            list(subjects.filter(is_routine_only=True).values_list('group_name', flat=True)),
            ['Arts', 'Commerce', 'Science'],
        )
        self.assertEqual(
            list(subjects.filter(is_routine_only=True).values_list('subject_code', flat=True)),
            ['136', '136', '136'],
        )

    def test_class_ten_add_page_offers_all_groups_and_saves_subject_for_each(self):
        user = get_user_model().objects.create_superuser(
            username='all-groups-admin',
            email='all-groups-admin@example.com',
            password='test-password',
        )
        self.client.force_login(user)

        add_page = self.client.get(reverse('admin:myteacher_subject_add'))
        self.assertEqual(add_page.status_code, 200)
        self.assertContains(add_page, 'All groups (Science, Humanities, Business Studies)')
        self.assertContains(add_page, 'subject_admin_form.js')

        response = self.client.post(
            reverse('admin:myteacher_subject_add'),
            self.subject_form_data(
                '10',
                'ALL',
                subject_name='Agricultural Studies',
                subject_code='134',
                subject_type='1',
            ),
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            list(Subject.objects.filter(
                subject_name='Agricultural Studies',
                class_level='10',
                is_routine_only=False,
            ).order_by('group_name').values_list('group_name', flat=True)),
            ['Arts', 'Commerce', 'Science'],
        )

    def test_class_six_to_eight_combined_practical_is_routine_only(self):
        self.save_subject_form(self.subject_form_data(
            '6',
            middle_routine_subject='Science + Practical',
        ))

        practical = Subject.objects.get(subject_name='Science + Practical')
        self.assertTrue(practical.is_routine_only)
        self.assertEqual(practical.class_level, '6')
        self.assertEqual(practical.subject_code, '136')
        self.assertFalse(Subject.objects.filter(
            subject_name='Science + Practical',
            is_routine_only=False,
        ).exists())

    def test_all_groups_option_is_rejected_for_class_six_to_eight(self):
        form = SubjectAdminForm(data=self.subject_form_data('6', 'ALL'))

        self.assertFalse(form.is_valid())
        self.assertIn('group_name', form.errors)

    def test_routine_only_subjects_are_not_available_for_mark_entry(self):
        user = get_user_model().objects.create_user(
            username='routine-only-teacher',
            password='test-password',
        )
        teacher = Teacher.objects.create(
            user=user,
            teacher_id='RO001',
            teacher_name='Routine Only Teacher',
            designation='Assistant Teacher',
            mobile='01700000000',
            email='routine-only-teacher@example.com',
            assigned_class='6',
            teacher_img='',
        )
        regular_subject = Subject.objects.create(
            subject_name='Bangla',
            subject_type='1',
            class_level='6',
        )
        routine_subject = Subject.objects.create(
            subject_name='Bangla + Practical',
            subject_type='0',
            class_level='6',
            is_routine_only=True,
        )
        TeacherSubjectAssignment.objects.create(teacher=teacher, subject=regular_subject)
        TeacherSubjectAssignment.objects.create(teacher=teacher, subject=routine_subject)
        self.client.force_login(user)

        response = self.client.get(reverse('myteacher:mark_entry'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            list(response.context['assignments'].values_list('subject__subject_name', flat=True)),
            ['Bangla'],
        )
        self.assertNotContains(response, 'Bangla + Practical')


class HeadmasterMarkControlTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            username='headmaster-control',
            email='headmaster-control@example.com',
            password='test-password',
        )
        self.student = Student.objects.create(
            photo='',
            full_name='Control Student',
            father_name='Father',
            mother_name='Mother',
            student_id='8000001',
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='9',
            class_roll=1,
            shift='Day',
            mobile_num='01700000000',
            group='Science',
            religion='Islam',
        )
        self.subject = Subject.objects.create(
            subject_name='Physics',
            subject_type='1',
            religion='None',
            class_level='9',
            group_name='Science',
            has_practical=True,
            full_mark=Decimal('100.00'),
        )
        self.client.force_login(self.user)

    def test_headmaster_mark_control_page_is_separate_from_normal_mark_entry(self):
        response = self.client.get(reverse('myteacher:headmaster_mark_control'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Headmaster Mark Control')
        self.assertContains(response, 'Normal Mark Entry')
        self.assertContains(response, 'headmaster-mark-control')
        self.assertContains(response, 'data-bs-theme="dark"]')

    def test_mark_entry_does_not_save_a_mark_when_every_component_is_blank(self):
        Mark.objects.create(
            student=self.student,
            subject=self.subject,
            exam_type='Annual',
            exam_year=2026,
        )
        response = self.client.post(reverse('myteacher:mark_entry'), {
            'class_level': '9',
            'subject_id': str(self.subject.pk),
            'exam_type': 'Annual',
            'exam_year': '2026',
            f'obj_{self.student.pk}': '',
            f'sub_{self.student.pk}': '',
            f'ct_{self.student.pk}': '',
            f'prac_{self.student.pk}': '',
        })

        self.assertEqual(response.status_code, 302)
        self.assertFalse(Mark.objects.filter(
            student=self.student,
            subject=self.subject,
            exam_type='Annual',
            exam_year=2026,
        ).exists())

    def test_mark_control_exam_choices_follow_selected_class(self):
        class_nine = self.client.get(reverse('myteacher:headmaster_mark_control'), {
            'class_level': '9',
            'exam_type': 'Annual',
        })
        self.assertEqual(
            list(class_nine.context['exam_choices']),
            [
                ('Half Yearly', 'Half Yearly Examination'),
                ('Annual', 'Annual Examination'),
            ],
        )

        class_ten = self.client.get(reverse('myteacher:headmaster_mark_control'), {
            'class_level': '10',
            'exam_type': 'Pretest',
        })
        self.assertEqual(
            list(class_ten.context['exam_choices']),
            [
                ('Pretest', 'Pre-test Examination'),
                ('Test', 'Test Examination'),
            ],
        )

    def test_exam_year_dropdown_tracks_current_year_and_keeps_used_years(self):
        Mark.objects.create(
            student=self.student,
            subject=self.subject,
            exam_type='Annual',
            exam_year=2018,
            subjective_mark=Decimal('40.00'),
        )

        response = self.client.get(reverse('myteacher:headmaster_mark_control'), {
            'class_level': '9',
            'subject_id': str(self.subject.id),
            'exam_type': 'Annual',
        })

        current_year = datetime.date.today().year
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['selected_year'], str(current_year))
        self.assertIn('2018', response.context['exam_years'])
        self.assertIn(str(current_year), response.context['exam_years'])
        self.assertIn(str(current_year + 1), response.context['exam_years'])

    def test_headmaster_mark_control_shows_student_photo_and_details(self):
        response = self.client.get(reverse('myteacher:headmaster_mark_control'), {
            'class_level': '9',
            'subject_id': str(self.subject.id),
            'exam_type': 'Annual',
            'exam_year': '2026',
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context['students']), [self.student])
        self.assertContains(response, 'headmaster-mark-photo')
        self.assertContains(response, f'headmasterMarkModal{self.student.id}')
        self.assertContains(response, 'View</button>')
        self.assertContains(response, "Father's Name:")
        self.assertContains(response, "Mother's Name:")
        self.assertContains(response, 'Student ID:')

    def test_headmaster_can_update_marks_and_result_card_data(self):
        response = self.client.post(reverse('myteacher:headmaster_mark_control'), {
            'class_level': '9',
            'subject_id': str(self.subject.id),
            'exam_type': 'Annual',
            'exam_year': '2026',
            f'subjective_{self.student.id}': '40',
            f'objective_{self.student.id}': '30',
            f'class_test_{self.student.id}': '10',
            f'practical_{self.student.id}': '20',
            'final_submit': '1',
        })

        self.assertEqual(response.status_code, 302)
        mark = Mark.objects.get(
            student=self.student,
            subject=self.subject,
            exam_type='Annual',
            exam_year=2026,
        )
        self.assertEqual(mark.subjective_mark, Decimal('40.00'))
        self.assertEqual(mark.objective_mark, Decimal('30.00'))
        self.assertEqual(mark.practical_mark, Decimal('20.00'))
        self.assertEqual(mark.total_mark, Decimal('100.00'))
        self.assertTrue(mark.is_final)

    def test_headmaster_draft_marks_are_not_in_result_cards(self):
        response = self.client.post(reverse('myteacher:headmaster_mark_control'), {
            'class_level': '9',
            'subject_id': str(self.subject.pk),
            'exam_type': 'Annual',
            'exam_year': '2026',
            f'subjective_{self.student.pk}': '40',
            f'objective_{self.student.pk}': '40',
            f'class_test_{self.student.pk}': '20',
            f'practical_{self.student.pk}': '0',
            'save_draft': '1',
        })

        self.assertEqual(response.status_code, 302)
        mark = Mark.objects.get(student=self.student, subject=self.subject)
        self.assertFalse(mark.is_final)
        summary = get_student_result_summary(self.student, 'Annual', 2026)
        self.assertFalse(summary['has_marks'])

    def test_class_teacher_needs_admin_permission_for_mark_control(self):
        user = get_user_model().objects.create_user(
            username='class-mark-teacher',
            password='test-password',
        )
        teacher = Teacher.objects.create(
            user=user,
            teacher_id='CMT001',
            teacher_name='Class Mark Teacher',
            designation='Assistant Teacher',
            is_class_teacher=True,
            class_teacher_of='9',
            can_manage_all_class_subject_marks=False,
        )
        self.client.force_login(user)

        denied = self.client.get(reverse('myteacher:headmaster_mark_control'))
        self.assertEqual(denied.status_code, 403)

        teacher.can_manage_all_class_subject_marks = True
        teacher.save(update_fields=['can_manage_all_class_subject_marks'])

        allowed = self.client.get(reverse('myteacher:headmaster_mark_control'), {
            'class_level': '9',
            'subject_id': str(self.subject.id),
            'exam_type': 'Annual',
            'exam_year': '2026',
        })
        self.assertEqual(allowed.status_code, 200)
        self.assertContains(allowed, 'Class Teacher Mark Control')
        self.assertEqual(
            list(allowed.context['class_choices']),
            [('9', 'Class 9')],
        )
        self.assertTrue(
            all(subject.class_level == '9' for subject in allowed.context['subjects'])
        )

        wrong_class = self.client.get(reverse('myteacher:headmaster_mark_control'), {
            'class_level': '10',
        })
        self.assertEqual(wrong_class.status_code, 403)

    def test_class_teacher_mark_control_supports_multiple_admin_assigned_classes(self):
        user = get_user_model().objects.create_user(
            username='multi-class-mark-teacher',
            password='test-password',
        )
        teacher = Teacher.objects.create(
            user=user,
            teacher_id='MCM001',
            teacher_name='Multi Class Teacher',
            designation='Assistant Teacher',
            is_class_teacher=True,
            class_teacher_of='9',
            can_manage_all_class_subject_marks=True,
        )
        TeacherClassAssignment.objects.create(teacher=teacher, class_level='10')
        Subject.objects.create(
            subject_name='Class 10 Physics',
            subject_type='1',
            religion='None',
            class_level='10',
            group_name='Science',
            full_mark=Decimal('100.00'),
        )
        self.client.force_login(user)

        response = self.client.get(reverse('myteacher:headmaster_mark_control'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            list(response.context['class_choices']),
            [('9', 'Class 9'), ('10', 'Class 10')],
        )

        class_ten_response = self.client.get(reverse('myteacher:headmaster_mark_control'), {
            'class_level': '10',
        })
        self.assertEqual(class_ten_response.status_code, 200)
        self.assertTrue(
            all(subject.class_level == '10' for subject in class_ten_response.context['subjects'])
        )

        unauthorized = self.client.get(reverse('myteacher:headmaster_mark_control'), {
            'class_level': '8',
        })
        self.assertEqual(unauthorized.status_code, 403)

    def test_headmaster_mark_control_rejects_negative_and_over_total_marks(self):
        negative = self.client.post(reverse('myteacher:headmaster_mark_control'), {
            'class_level': '9',
            'subject_id': str(self.subject.id),
            'exam_type': 'Annual',
            'exam_year': '2026',
            f'subjective_{self.student.id}': '-1',
            'final_submit': '1',
        })
        self.assertEqual(negative.status_code, 302)
        self.assertFalse(Mark.objects.filter(student=self.student, subject=self.subject).exists())

        over_total = self.client.post(reverse('myteacher:headmaster_mark_control'), {
            'class_level': '9',
            'subject_id': str(self.subject.id),
            'exam_type': 'Annual',
            'exam_year': '2026',
            f'subjective_{self.student.id}': '60',
            f'objective_{self.student.id}': '50',
            'final_submit': '1',
        })
        self.assertEqual(over_total.status_code, 302)
        self.assertFalse(Mark.objects.filter(student=self.student, subject=self.subject).exists())


class GroupSpecificSubjectTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            username='group-subject-teacher',
            password='test-password',
        )
        self.teacher = Teacher.objects.create(
            user=user,
            teacher_id='GS001',
            teacher_name='Group Subject Teacher',
            designation='Assistant Teacher',
            mobile='01700000000',
            email='group-subject-teacher@example.com',
            assigned_class='9',
            teacher_img='',
        )
        self.user = user
        self.arts_student = self.create_student('7000001', 'Arts')
        self.commerce_student = self.create_student('7000002', 'Commerce')
        self.science_student = self.create_student('7000003', 'Science')
        self.arts_subject = self.create_subject('Arts Subject', 'Arts')
        self.general_subject = self.create_subject('General Subject')
        TeacherSubjectAssignment.objects.create(teacher=self.teacher, subject=self.arts_subject)
        TeacherSubjectAssignment.objects.create(teacher=self.teacher, subject=self.general_subject)

    def create_student(self, student_id, group):
        return Student.objects.create(
            photo='',
            full_name=f'{group} Student',
            father_name='Father',
            mother_name='Mother',
            student_id=student_id,
            gender='Male',
            date_of_birth='2008-01-01',
            current_class='9',
            class_roll=int(student_id[-1]),
            shift='Day',
            mobile_num='01700000000',
            group=group,
            religion='Islam',
        )

    def create_subject(self, subject_name, group_name=''):
        return Subject.objects.create(
            subject_name=subject_name,
            subject_type='1',
            religion='None',
            class_level='9',
            group_name=group_name,
        )

    def test_mark_entry_only_lists_and_saves_group_specific_students(self):
        self.client.force_login(self.user)
        url = reverse('myteacher:mark_entry')
        params = {
            'class_level': '9',
            'subject_id': self.arts_subject.id,
            'exam_type': 'Annual',
            'exam_year': '2026',
        }

        response = self.client.get(url, params)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context['students']), [self.arts_student])
        self.assertContains(response, 'Only Arts students are shown')

        response = self.client.post(url, {
            **params,
            'subject_id': str(self.arts_subject.id),
            'class_level': '9',
            'exam_type': 'Annual',
            'exam_year': '2026',
            f'obj_{self.arts_student.id}': '20',
            f'obj_{self.commerce_student.id}': '80',
        })

        self.assertEqual(response.status_code, 302)
        self.assertTrue(Mark.objects.filter(student=self.arts_student, subject=self.arts_subject).exists())
        self.assertFalse(Mark.objects.filter(student=self.commerce_student, subject=self.arts_subject).exists())

    def test_mark_entry_links_to_selected_result_card_page(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse('myteacher:mark_entry'), {
            'class_level': '9',
            'subject_id': self.arts_subject.id,
            'exam_type': 'Annual',
            'exam_year': '2026',
        })

        expected_url = (
            f'{reverse("myteacher:student_results")}'
            '?class_level=9&exam_type=Annual&exam_year=2026'
        )
        self.assertContains(response, 'ফলাফল কার্ড দেখুন')
        self.assertContains(response, expected_url)
        self.assertContains(response, 'grade-a-plus')
        self.assertContains(response, 'applyGradeColor')
        self.assertContains(response, f'data-bs-target="#modal{self.arts_student.id}"')
        self.assertContains(response, f'id="modal{self.arts_student.id}"')
        self.assertContains(response, 'Student Details')
        self.assertContains(response, 'Father\'s Name')

    def test_mark_entry_rejects_negative_marks_on_server(self):
        self.client.force_login(self.user)
        url = reverse('myteacher:mark_entry')

        response = self.client.post(url, {
            'class_level': '9',
            'subject_id': str(self.arts_subject.id),
            'exam_type': 'Annual',
            'exam_year': '2026',
            f'sub_{self.arts_student.id}': '-5',
        })

        self.assertEqual(response.status_code, 302)
        self.assertFalse(Mark.objects.filter(student=self.arts_student, subject=self.arts_subject).exists())

    def test_general_subject_is_available_to_every_group(self):
        self.client.force_login(self.user)

        response = self.client.get(reverse('myteacher:mark_entry'), {
            'class_level': '9',
            'subject_id': self.general_subject.id,
            'exam_type': 'Annual',
            'exam_year': '2026',
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            set(response.context['students']),
            {self.arts_student, self.commerce_student, self.science_student},
        )

    def test_other_group_subjects_are_excluded_from_result_cards_and_mark_validation(self):
        commerce_subject = self.create_subject('Commerce Subject', 'Commerce')
        marks = [
            Mark(
                mark_id=f'71000{index}',
                student=self.arts_student,
                subject=subject,
                exam_type='Annual',
                exam_year=2026,
                objective_mark=Decimal('20.00'),
            )
            for index, subject in enumerate(
                [self.arts_subject, commerce_subject, self.general_subject],
                start=1,
            )
        ]
        Mark.objects.bulk_create(marks)

        summary = get_student_result_summary(self.arts_student, 'Annual', 2026)
        result_subject_names = {row['subject_name'] for row in summary['marks']}
        result_card_subject_ids = set(self.arts_student.get_result_cards().values_list('subject_id', flat=True))

        self.assertEqual(result_subject_names, {'Arts Subject 1st', 'General Subject 1st'})
        self.assertEqual(result_card_subject_ids, {self.arts_subject.id, self.general_subject.id})
        with self.assertRaises(ValidationError):
            Mark.objects.create(
                student=self.arts_student,
                subject=commerce_subject,
                exam_type='Annual',
                exam_year=2026,
                objective_mark=Decimal('20.00'),
            )
