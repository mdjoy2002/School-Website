from itertools import groupby
from django.contrib.auth import get_user_model, logout, password_validation
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.views.decorators.http import require_POST

from django.core.signing import BadSignature, SignatureExpired, TimestampSigner
from django.contrib import messages
from django.core.mail import EmailMultiAlternatives
from email.mime.image import MIMEImage
from django.shortcuts import render, redirect, get_object_or_404
from .models import (
    Student, TeacherSubjectAssignment, Mark, Subject, ExamRoutine,
    TeacherClassAssignment, Teacher, Testimonial, StaffAccount,
)
from students.models import StudentAdmitCard, StudentPromotionHistory, StudentResultPublication
from sms_management.access import user_can_access_sms
from django.http import Http404, HttpResponse, HttpResponseBadRequest, HttpResponseForbidden, FileResponse
from django.core.files.base import ContentFile
from django.template.loader import get_template
from django.urls import reverse
from django.db.models import Case, IntegerField, Max, Q, Value, When
from django.db import transaction
from django.conf import settings
from django.contrib.staticfiles import finders
from django.utils import timezone
from django.utils.html import escape
from django.utils._os import safe_join
from main_app.models import Notice, SchoolInfo, SchoolPad, Staff as SchoolStaff, Teacher as SchoolStaffRecord
from decimal import Decimal, InvalidOperation
from io import BytesIO
from types import SimpleNamespace
import datetime
import os
import secrets
import re
from pathlib import Path
import base64
import mimetypes
from urllib.parse import unquote, urlparse

from django.contrib import messages
from django.shortcuts import render, redirect, get_object_or_404
from .models import Student, TeacherSubjectAssignment, Mark, Subject, ExamRoutine, TeacherClassAssignment, Teacher
from students.models import (
    ManualASRBatch,
    ManualASRStudent,
    StudentAdmitCard,
    StudentResultPublication,
)
from django.http import HttpResponse, HttpResponseForbidden
from django.template.loader import get_template
from django.urls import reverse
from django.db.models import Q
from decimal import Decimal, InvalidOperation
from io import BytesIO
import datetime


try:
    from xhtml2pdf import pisa
except ImportError:  # pragma: no cover - environment fallback
    pisa = None

try:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    KALPURUSH_FONT = os.path.join(settings.BASE_DIR, 'static', 'fonts', 'Kalpurush-v0.258.ttf')
    if os.path.isfile(KALPURUSH_FONT):
        try:
            pdfmetrics.registerFont(TTFont('Kalpurush', KALPURUSH_FONT))
        except Exception:
            pass
except Exception:
    pass


def calculate_grade_and_gpa(score):
    """Return (grade_str, gpa_decimal) for a numeric score (0-100).

    Uses Decimal for gpa to avoid floating point issues.
    """
    try:
        # Accept Decimal, int, float
        score = float(score)
    except (TypeError, ValueError):
        return '-', Decimal('0.00')

    if score >= 80:
        return 'A+', Decimal('5.00')
    if score >= 70:
        return 'A', Decimal('4.00')
    if score >= 60:
        return 'A-', Decimal('3.50')
    if score >= 50:
        return 'B', Decimal('3.00')
    if score >= 40:
        return 'C', Decimal('2.00')
    if score >= 33:
        return 'D', Decimal('1.00')
    return 'F', Decimal('0.00')


def calculate_grade_from_gpa(gpa):
    """Map a Decimal gpa to final grade string."""
    try:
        gpa_dec = Decimal(str(gpa))
    except Exception:
        return 'F'

    if gpa_dec >= Decimal('5.00'):
        return 'A+'
    if gpa_dec >= Decimal('4.00'):
        return 'A'
    if gpa_dec >= Decimal('3.50'):
        return 'A-'
    if gpa_dec >= Decimal('3.00'):
        return 'B'
    if gpa_dec >= Decimal('2.00'):
        return 'C'
    if gpa_dec >= Decimal('1.00'):
        return 'D'
    return 'F'


CLASS_PROMOTION_MAP = {
    '6': '7',
    '7': '8',
    '8': '9',
    '9': '10',
}

CLASS_DEMOTION_MAP = {
    '7': '6',
    '8': '7',
    '9': '8',
    '10': '9',
}


@login_required
def home(request):
    # শিক্ষক লগইন করা থাকলে তাকে ড্যাশবোর্ডে পাঠান
    return redirect('myteacher:dashboard') 


@require_POST
def teacher_logout_view(request):
    logout(request)
    return redirect('login')


@login_required
def teacher_profile(request):
    teacher = request.user.teacher
    return render(request, 'myteacher/profile.html', {'teacher': teacher})

@login_required
def dashboard_view(request):
    if StaffAccount.objects.filter(user_id=request.user.pk).exists():
        return redirect('myteacher:staff_dashboard')

    teacher = getattr(request.user, 'teacher', None)
    is_head_teacher = is_head_or_admin(teacher, request.user)
    can_manage_sms = user_can_access_sms(request.user, teacher)

    if teacher is None:
        if not request.user.is_superuser and not can_manage_sms:
            return HttpResponseForbidden("A teacher profile or SMS administrator permission is required.")
        if request.user.is_superuser:
            all_assignments = [
                SimpleNamespace(subject=subject)
                for subject in Subject.objects.filter(is_routine_only=False).order_by('class_level', 'subject_name')
            ]
            all_classes = sorted(
                {level for level, _ in Student.CLASS_CHOICES},
                key=lambda level: int(level),
            )
            return render(request, 'myteacher/dashboard.html', {
                'teacher': None,
                'time_greeting': 'Welcome',
                'assignments': all_assignments,
                'class_students': Student.objects.filter(
                    old_student_year__isnull=True,
                    departure_status='active',
                ).order_by('current_class', 'class_roll'),
                'student_class_choices': Student.CLASS_CHOICES,
                'selected_student_class': 'all',
                'assigned_classes': all_classes,
                'can_manage_routine': True,
                'is_head_teacher': True,
                'is_headmaster': True,
                'can_manage_all_class_subject_marks': True,
                'can_print_student_list': True,
                'can_print_result_cards': True,
                'can_print_custom_result_cards': True,
                'can_view_student_credentials': True,
                'can_generate_admit_cards': True,
                'can_generate_seat_plans': True,
                'can_print_id_cards': True,
                'can_print_result_summary': True,
                'can_use_manual_asr': True,
                'can_access_departure_management': True,
                'can_manage_sms': can_manage_sms,
            })
        return render(request, 'myteacher/dashboard.html', {
            'teacher': None,
            'assignments': [],
            'class_students': None,
            'assigned_classes': [],
            'can_manage_routine': False,
            'is_head_teacher': False,
            'is_headmaster': False,
            'can_access_departure_management': False,
            'can_manage_sms': True,
        })

    # Get all assignments for this teacher (subject-level class assignments for view only)
    assignments = TeacherSubjectAssignment.objects.filter(
        teacher=teacher,
        subject__is_routine_only=False,
    )
    class_assign_qs = TeacherClassAssignment.objects.filter(teacher=teacher).values_list('class_level', flat=True)
    subj_class_qs = TeacherSubjectAssignment.objects.filter(
        teacher=teacher,
        subject__is_routine_only=False,
    ).values_list('subject__class_level', flat=True)
    assigned_classes = sorted(set(list(class_assign_qs) + list(subj_class_qs)), key=lambda x: int(x))
    class_teacher_classes = get_class_teacher_assigned_classes(teacher)

    # Determine dashboard student list
    class_students = None
    selected_student_class = request.GET.get('student_class', 'all')
    valid_student_classes = {class_level for class_level, _ in Student.CLASS_CHOICES}
    if selected_student_class != 'all' and selected_student_class not in valid_student_classes:
        selected_student_class = 'all'

    if _manual_asr_allowed(request):
        class_students = Student.objects.filter(
            old_student_year__isnull=True,
            departure_status='active',
        )
        if selected_student_class != 'all':
            class_students = class_students.filter(current_class=selected_student_class)
        class_students = class_students.order_by('current_class', 'class_roll')
    elif class_teacher_classes:
        class_students = Student.objects.filter(
            current_class__in=class_teacher_classes,
            old_student_year__isnull=True,
            departure_status='active',
        ).order_by('current_class', 'class_roll')
    elif assigned_classes:
        class_students = Student.objects.filter(
            current_class__in=assigned_classes,
            old_student_year__isnull=True,
            departure_status='active',
        ).order_by('current_class', 'class_roll')

    current_hour = timezone.localtime().hour
    if current_hour < 12:
        time_greeting = 'Good morning'
    elif current_hour < 17:
        time_greeting = 'Good afternoon'
    else:
        time_greeting = 'Good evening'

    is_headmaster = teacher.designation == 'Headmaster'
    return render(request, 'myteacher/dashboard.html', {
        'teacher': teacher,
        'time_greeting': time_greeting,
        'assignments': assignments,
        'class_students': class_students,
        'student_class_choices': Student.CLASS_CHOICES,
        'selected_student_class': selected_student_class,
        'assigned_classes': assigned_classes,
        'class_teacher_classes': class_teacher_classes,
        'can_manage_routine': teacher.is_class_teacher or is_head_teacher,
        'is_head_teacher': is_head_teacher,
        'is_headmaster': is_headmaster,
        'can_manage_all_class_subject_marks': can_manage_all_class_subject_marks(teacher, request.user),
        'can_print_student_list': class_teacher_feature_allowed(teacher, request.user, 'can_print_student_list'),
        'can_print_result_cards': class_teacher_feature_allowed(teacher, request.user, 'can_print_result_cards'),
        'can_print_custom_result_cards': class_teacher_feature_allowed(teacher, request.user, 'can_print_custom_result_cards'),
        'can_view_student_credentials': class_teacher_feature_allowed(teacher, request.user, 'can_view_student_credentials'),
        'can_generate_admit_cards': class_teacher_feature_allowed(teacher, request.user, 'can_generate_admit_cards'),
        'can_generate_seat_plans': class_teacher_feature_allowed(teacher, request.user, 'can_generate_seat_plans'),
        'can_print_id_cards': class_teacher_feature_allowed(teacher, request.user, 'can_print_id_cards'),
        'can_print_result_summary': class_teacher_feature_allowed(teacher, request.user, 'can_print_result_summary'),
        'can_use_manual_asr': class_teacher_feature_allowed(teacher, request.user, 'can_use_manual_asr'),
        'can_access_departure_management': can_access_departure_management(teacher, request.user),
        'can_manage_sms': can_manage_sms,
    })


@login_required
def staff_dashboard_view(request):
    account = StaffAccount.objects.filter(
        user_id=request.user.pk,
    ).select_related('staff').first()
    if account is None:
        return HttpResponseForbidden("A staff account is required.")

    notices = Notice.objects.filter(
        is_active=True,
        show_on_dashboard=True,
    ).order_by('-created_at')[:6]
    return render(request, 'myteacher/staff_dashboard.html', {
        'account': account,
        'staff': account.staff,
        'notices': notices,
        'is_school_staff': True,
    })


@login_required
def staff_profile_view(request):
    account = StaffAccount.objects.filter(
        user_id=request.user.pk,
    ).select_related('staff').first()
    if account is None:
        return HttpResponseForbidden("A staff account is required.")

    return render(request, 'myteacher/staff_profile.html', {
        'account': account,
        'staff': account.staff,
        'is_school_staff': True,
    })


@login_required
def staff_management_view(request):
    teacher = getattr(request.user, 'teacher', None)
    if not is_head_or_admin(teacher, request.user):
        return HttpResponseForbidden("Head teacher or administrator permission is required.")

    staff_members = SchoolStaff.objects.filter(
        teacher_type='STAFF',
    ).select_related('myteacher_account__user').order_by('designation', 'name')
    return render(request, 'myteacher/staff_management.html', {
        'staff_members': staff_members,
        'staff_admin_add_url': (
            reverse('admin:myteacher_staffaccount_add')
            if request.user.has_perm('myteacher.add_staffaccount')
            else None
        ),
    })


@login_required
def teacher_directory_view(request):
    teacher = getattr(request.user, 'teacher', None)
    if not teacher or teacher.designation != 'Headmaster':
        return HttpResponseForbidden("Only the Headmaster can view the teacher directory.")

    scope = request.GET.get('scope', 'all')
    if scope not in {'all', 'teachers', 'staff'}:
        scope = 'all'

    teacher_directory = Teacher.objects.none()
    if scope in {'all', 'teachers'}:
        teacher_directory = Teacher.objects.order_by(
            Case(
                When(designation='Headmaster', then=Value(0)),
                default=Value(1),
                output_field=IntegerField(),
            ),
            'teacher_name',
        )

    staff_directory = SchoolStaff.objects.none()
    if scope in {'all', 'staff'}:
        staff_directory = SchoolStaff.objects.filter(
            teacher_type='STAFF',
        ).order_by('order', 'name')

    return render(request, 'myteacher/teacher_directory.html', {
        'teacher_directory': teacher_directory,
        'staff_directory': staff_directory,
        'directory_scope': scope,
    })


@login_required
def teacher_staff_usernames_view(request):
    teacher = getattr(request.user, 'teacher', None)
    if not teacher or teacher.designation != 'Headmaster':
        return HttpResponseForbidden("Only the Headmaster can view teacher and staff usernames.")

    teacher_accounts = list(Teacher.objects.select_related('user').order_by(
        Case(
            When(designation='Headmaster', then=Value(0)),
            default=Value(1),
            output_field=IntegerField(),
        ),
        'teacher_name',
    ))
    staff_accounts = list(SchoolStaff.objects.filter(
        teacher_type='STAFF',
    ).order_by('order', 'name'))
    staff_login_accounts = {
        account.staff_id: account
        for account in StaffAccount.objects.filter(
            staff__teacher_type='STAFF',
        ).select_related('user')
    }

    errors = []
    submitted_credentials = {}
    posted_usernames = {}
    selected_accounts = set()
    if request.method == 'POST':
        user_model = get_user_model()
        username_field_name = user_model.USERNAME_FIELD
        username_field = user_model._meta.get_field(username_field_name)
        planned_updates = []
        seen_usernames = set()
        account_rows = [
            ('teacher', profile, profile.user)
            for profile in teacher_accounts
        ] + [
            (
                'staff',
                profile,
                staff_login_accounts.get(profile.pk).user
                if staff_login_accounts.get(profile.pk)
                else None,
            )
            for profile in staff_accounts
        ]

        for account_type, profile, user in account_rows:
            account_key = f'{account_type}_{profile.pk}'
            if request.POST.get(f'{account_key}_update') != 'on':
                continue

            selected_accounts.add(account_key)
            username = request.POST.get(f'{account_key}_username', '').strip()
            password = request.POST.get(f'{account_key}_password', '')
            posted_usernames[account_key] = username
            row_label = getattr(profile, 'teacher_name', None) or profile.name

            if not username or not password:
                errors.append(f'{row_label}: select a username and enter a new password.')
                continue

            try:
                username = username_field.clean(username, user)
            except ValidationError as exc:
                errors.extend(f'{row_label}: {message}' for message in exc.messages)
                continue

            duplicate_user = user_model._default_manager.filter(
                **{username_field_name: username},
            )
            if user is not None:
                duplicate_user = duplicate_user.exclude(pk=user.pk)
            if duplicate_user.exists() or username in seen_usernames:
                errors.append(f'{row_label}: that username is already in use.')
                continue
            seen_usernames.add(username)

            candidate_user = user or user_model()
            setattr(candidate_user, username_field_name, username)
            try:
                password_validation.validate_password(password, candidate_user)
            except ValidationError as exc:
                errors.extend(f'{row_label}: {message}' for message in exc.messages)
                continue

            planned_updates.append({
                'account_type': account_type,
                'profile': profile,
                'user': user,
                'username': username,
                'password': password,
            })

        if not selected_accounts:
            errors.append('Select at least one account to update.')

        if not errors:
            with transaction.atomic():
                for update in planned_updates:
                    user = update['user']
                    if user is None:
                        user = user_model()
                        setattr(user, username_field_name, update['username'])
                    else:
                        setattr(user, username_field_name, update['username'])
                    user.set_password(update['password'])
                    user.save()

                    if update['account_type'] == 'staff':
                        staff_account = staff_login_accounts.get(update['profile'].pk)
                        if staff_account is None:
                            staff_account = StaffAccount(staff=update['profile'])
                        staff_account.user = user
                        staff_account.save()
                        staff_login_accounts[update['profile'].pk] = staff_account
                    submitted_credentials[
                        f'{update["account_type"]}_{update["profile"].pk}'
                    ] = {
                        'username': update['username'],
                        'password': update['password'],
                    }

    teacher_rows = []
    for profile in teacher_accounts:
        account_key = f'teacher_{profile.pk}'
        credentials = submitted_credentials.get(account_key, {})
        teacher_rows.append({
            'pk': profile.pk,
            'name': profile.teacher_name,
            'designation': profile.get_designation_display(),
            'photo': profile.teacher_img,
            'username': credentials.get('username', profile.user.get_username()),
            'password': credentials.get('password'),
            'input_username': posted_usernames.get(
                account_key,
                profile.user.get_username(),
            ),
            'selected': account_key in selected_accounts and bool(errors),
        })

    staff_rows = []
    for profile in staff_accounts:
        account_key = f'staff_{profile.pk}'
        staff_account = staff_login_accounts.get(profile.pk)
        user = staff_account.user if staff_account else None
        credentials = submitted_credentials.get(account_key, {})
        staff_rows.append({
            'pk': profile.pk,
            'name': profile.name,
            'designation': profile.get_designation_display(),
            'photo': profile.image,
            'username': credentials.get(
                'username',
                user.get_username() if user else None,
            ),
            'password': credentials.get('password'),
            'input_username': posted_usernames.get(
                account_key,
                user.get_username() if user else '',
            ),
            'has_login': user is not None,
            'selected': account_key in selected_accounts and bool(errors),
        })

    response = render(request, 'myteacher/teacher_staff_usernames.html', {
        'teacher_accounts': teacher_rows,
        'staff_accounts': staff_rows,
        'generated_on': timezone.localdate(),
        'credential_errors': errors,
        'credentials_were_set': bool(submitted_credentials),
    })
    response['Referrer-Policy'] = 'no-referrer'
    response['X-Robots-Tag'] = 'noindex, nofollow'
    response['Cache-Control'] = 'private, no-store, no-cache, must-revalidate'
    return response


@login_required
def headmaster_mark_control_view(request):
    teacher = getattr(request.user, 'teacher', None)
    if not can_manage_all_class_subject_marks(teacher, request.user):
        return HttpResponseForbidden("This account does not have permission to control all class subject marks.")

    is_full_mark_control = is_head_or_admin(teacher, request.user)
    assigned_classes = get_class_teacher_assigned_classes(teacher)
    mark_control_title = 'Headmaster Mark Control' if is_full_mark_control else 'Class Teacher Mark Control'

    requested_class = request.GET.get('class_level') or request.POST.get('class_level')
    selected_class = requested_class
    selected_subject = request.GET.get('subject_id') or request.POST.get('subject_id')
    selected_exam = request.GET.get('exam_type') or request.POST.get('exam_type')
    requested_year = request.GET.get('exam_year') or request.POST.get('exam_year')

    if not is_full_mark_control:
        if requested_class and requested_class not in assigned_classes:
            return HttpResponseForbidden("You can manage marks only for your assigned class.")
        selected_class = requested_class or (
            assigned_classes[0] if assigned_classes else None
        )

    class_choices = list(Student.CLASS_CHOICES) if is_full_mark_control else [
        (value, label)
        for value, label in Student.CLASS_CHOICES
        if value in assigned_classes
    ]

    exam_choices = get_mark_control_exam_choices(selected_class)
    valid_exam_values = {value for value, _ in exam_choices}
    if selected_exam and selected_exam not in valid_exam_values:
        selected_exam = exam_choices[0][0] if exam_choices else ''

    current_year = datetime.date.today().year
    available_years = set(
        Mark.objects.filter(
            student__current_class=selected_class,
        ).values_list('exam_year', flat=True).distinct()
    ) if selected_class else set()
    available_years.update(range(current_year - 3, current_year + 2))
    exam_years = [str(year) for year in sorted(available_years, reverse=True)]
    selected_year = requested_year or str(current_year)
    if selected_year not in exam_years:
        selected_year = str(current_year)

    subjects = Subject.objects.filter(
        class_level=selected_class,
        is_routine_only=False,
    ).order_by('subject_name') if selected_class else Subject.objects.none()
    selected_subject_obj = subjects.filter(pk=selected_subject).first() if selected_subject else None
    students = Student.objects.none()

    url = reverse('myteacher:headmaster_mark_control')

    if request.method == 'POST':
        if not selected_class or not selected_subject_obj or not selected_exam:
            messages.error(request, 'শ্রেণি, subject এবং পরীক্ষার ধরন নির্বাচন করুন।')
            return redirect(url)

        students_to_mark = Student.objects.filter(
            current_class=selected_class,
            old_student_year__isnull=True,
            departure_status='active',
        ).order_by('class_roll')
        if selected_subject_obj.is_religion_based:
            students_to_mark = students_to_mark.filter(
                religion=selected_subject_obj.effective_religion
            )
        if selected_subject_obj.group_name and selected_class in ('9', '10'):
            students_to_mark = students_to_mark.filter(group=selected_subject_obj.group_name)

        full_mark = selected_subject_obj.full_mark_value
        parsed_marks = []
        for student in students_to_mark:
            marks = {}
            for field, post_name in (
                ('subjective_mark', 'subjective'),
                ('objective_mark', 'objective'),
                ('practical_mark', 'practical'),
                ('class_test_mark', 'class_test'),
            ):
                raw_value = request.POST.get(f'{post_name}_{student.id}', '').strip() or '0'
                try:
                    value = Decimal(raw_value)
                except (TypeError, ValueError, InvalidOperation):
                    value = Decimal('NaN')
                if not value.is_finite() or value < 0:
                    messages.error(request, f'{student.full_name}: নম্বর সঠিক ও শূন্য বা তার বেশি হতে হবে।')
                    return redirect(
                        f"{url}?class_level={selected_class}&subject_id={selected_subject}"
                        f"&exam_type={selected_exam}&exam_year={selected_year}"
                    )
                marks[field] = value

            total = sum(marks.values(), Decimal('0.00'))
            if total > full_mark:
                messages.error(request, f'{student.full_name}: মোট নম্বর {full_mark} এর বেশি হতে পারবে না।')
                return redirect(
                    f"{url}?class_level={selected_class}&subject_id={selected_subject}"
                    f"&exam_type={selected_exam}&exam_year={selected_year}"
                )
            marks['is_final'] = 'final_submit' in request.POST
            parsed_marks.append((student, marks))

        with transaction.atomic():
            for student, marks in parsed_marks:
                Mark.objects.update_or_create(
                    student=student,
                    subject=selected_subject_obj,
                    exam_type=selected_exam,
                    exam_year=selected_year,
                    defaults=marks,
                )

            if 'final_submit' in request.POST:
                publication, _ = StudentResultPublication.objects.get_or_create(
                    class_level=selected_class,
                    exam_type=selected_exam,
                    exam_year=selected_year,
                    defaults={'is_published': False},
                )
                if publication.is_published:
                    publication.is_published = False
                    publication.save(update_fields=['is_published', 'updated_at'])
                messages.success(request, f'{mark_control_title}: চূড়ান্ত মার্ক ফলাফল কার্ডে আপডেট হয়েছে।')
            else:
                messages.info(request, f'{mark_control_title}: Draft হিসেবে মার্ক সংরক্ষণ হয়েছে।')

        return redirect(
            f"{url}?class_level={selected_class}&subject_id={selected_subject}"
            f"&exam_type={selected_exam}&exam_year={selected_year}"
        )

    if selected_class and selected_subject_obj and selected_exam and selected_year:
        students = Student.objects.filter(
            current_class=selected_class,
            old_student_year__isnull=True,
            departure_status='active',
        ).order_by('class_roll')
        if selected_subject_obj.is_religion_based:
            students = students.filter(religion=selected_subject_obj.effective_religion)
        if selected_subject_obj.group_name and selected_class in ('9', '10'):
            students = students.filter(group=selected_subject_obj.group_name)

        for student in students:
            mark = Mark.objects.filter(
                student=student,
                subject=selected_subject_obj,
                exam_type=selected_exam,
                exam_year=selected_year,
            ).first()
            student.existing_mark = mark
            if mark:
                percentage = (
                    mark.total_mark / selected_subject_obj.full_mark_value * Decimal('100.00')
                    if selected_subject_obj.full_mark_value else Decimal('0.00')
                )
                student.grade, student.gpa = calculate_grade_and_gpa(percentage)
            else:
                student.grade, student.gpa = 'F', '0.00'

    publication = None
    if selected_class and selected_exam and selected_year:
        publication = StudentResultPublication.objects.filter(
            class_level=selected_class,
            exam_type=selected_exam,
            exam_year=selected_year,
        ).first()

    return render(request, 'myteacher/headmaster_mark_control.html', {
        'class_choices': class_choices,
        'mark_control_title': mark_control_title,
        'subjects': subjects,
        'exam_choices': exam_choices,
        'exam_years': exam_years,
        'selected_class': selected_class,
        'selected_subject': selected_subject,
        'selected_exam': selected_exam,
        'selected_year': selected_year,
        'selected_subject_obj': selected_subject_obj,
        'students': students,
        'result_publication': publication,
        'is_full_mark_control': is_full_mark_control,
    })


@login_required
def mark_entry_view(request):
    teacher = getattr(request.user, 'teacher', None)
    is_master = request.user.is_superuser or is_head_or_admin(teacher, request.user)

    if is_master:
        assignments = [
            SimpleNamespace(subject=subject)
            for subject in Subject.objects.filter(is_routine_only=False).order_by('class_level', 'subject_name')
        ]
        assigned_classes = sorted(
            {subject.subject.class_level for subject in assignments},
            key=lambda level: int(level),
        )
    else:
        if teacher is None:
            return HttpResponseForbidden("A teacher profile is required.")
        assignments = TeacherSubjectAssignment.objects.filter(
            teacher=teacher,
            subject__is_routine_only=False,
        )
        assigned_classes = list(set(list(TeacherClassAssignment.objects.filter(teacher=teacher).values_list('class_level', flat=True)) + list(TeacherSubjectAssignment.objects.filter(teacher=teacher, subject__is_routine_only=False).values_list('subject__class_level', flat=True))))
    
    selected_class = request.GET.get('class_level')
    selected_subject = request.GET.get('subject_id')
    selected_exam = request.GET.get('exam_type')
    selected_year = request.GET.get('exam_year') or str(datetime.date.today().year)
    exam_years = [str(year) for year in range(datetime.date.today().year - 3, datetime.date.today().year + 2)]
    
    students = None
    selected_subject_obj = None
    
    # Validate selected class is assigned to teacher
    if selected_class and selected_class not in assigned_classes:
        return HttpResponseForbidden("You are not authorized to access this class.")

    if selected_class and selected_subject and selected_exam and selected_year:
        if is_master:
            selected_subject_obj = Subject.objects.filter(
                id=selected_subject,
                class_level=selected_class,
                is_routine_only=False,
            ).first()
        else:
            assignment = assignments.filter(subject_id=selected_subject, subject__class_level=selected_class).first()
            selected_subject_obj = assignment.subject if assignment else None
        if not selected_subject_obj:
            return HttpResponseForbidden("You are not authorized to enter marks for this subject/class.")
        if selected_subject_obj.is_religion_based:
            students = Student.objects.filter(
                current_class=selected_class,
                religion=selected_subject_obj.effective_religion,
                old_student_year__isnull=True,
                departure_status='active',
            ).order_by('class_roll')
        else:
            students = Student.objects.filter(
                current_class=selected_class,
                old_student_year__isnull=True,
                departure_status='active',
            ).order_by('class_roll')
        if selected_subject_obj.group_name and selected_class in ['9', '10']:
            students = students.filter(group=selected_subject_obj.group_name)
        subject_full_mark = selected_subject_obj.full_mark_value
        
        for student in students:
            student.mark = Mark.objects.filter(
                student=student, 
                subject=selected_subject_obj,
                exam_type=selected_exam,
                exam_year=selected_year,
            ).first()
            if student.mark:
                student.total_mark = student.mark.total_mark
                percentage = (student.total_mark / subject_full_mark * Decimal('100.00')) if subject_full_mark else Decimal('0.00')
                student.grade, student.gpa = calculate_grade_and_gpa(percentage)
            else:
                student.total_mark = Decimal('0.00')
                student.grade, student.gpa = calculate_grade_and_gpa(0)

    if request.method == 'POST':
        subject_id = request.POST.get('subject_id')
        s_class = request.POST.get('class_level')
        exam_type = request.POST.get('exam_type')
        exam_year = request.POST.get('exam_year') or str(datetime.date.today().year)
        url = reverse('myteacher:mark_entry')
        
        # Validate class is assigned to teacher
        if s_class not in assigned_classes:
            return HttpResponseForbidden("Unauthorized access!")

        if is_master:
            selected_subject_obj = Subject.objects.filter(
                id=subject_id,
                class_level=s_class,
                is_routine_only=False,
            ).first()
        else:
            assignment = assignments.filter(subject_id=subject_id, subject__class_level=s_class).first()
            selected_subject_obj = assignment.subject if assignment else None
        if not selected_subject_obj:
            return HttpResponseForbidden("Unauthorized access!")

        students_to_mark = Student.objects.filter(
            current_class=s_class,
            old_student_year__isnull=True,
            departure_status='active',
        )
        if selected_subject_obj.is_religion_based:
            students_to_mark = students_to_mark.filter(religion=selected_subject_obj.effective_religion)
        if selected_subject_obj.group_name and s_class in ['9', '10']:
            students_to_mark = students_to_mark.filter(group=selected_subject_obj.group_name)

        subject_full_mark = selected_subject_obj.full_mark_value or Decimal('0.00')
        parsed_marks = []
        students_without_marks = []
        for student in students_to_mark:
            raw_components = (
                request.POST.get(f'obj_{student.id}', ''),
                request.POST.get(f'sub_{student.id}', ''),
                request.POST.get(f'ct_{student.id}', ''),
                request.POST.get(f'prac_{student.id}', ''),
            )
            if not any(value.strip() for value in raw_components):
                students_without_marks.append(student.pk)
                continue

            obj, sub, ct, prac = [
                value.strip() or '0'
                for value in raw_components
            ]

            parsed_values = []
            for label, raw_value in (
                ('Objective', obj),
                ('Subjective', sub),
                ('Class Test', ct),
                ('Practical', prac),
            ):
                try:
                    value = Decimal(str(raw_value).strip())
                except (TypeError, ValueError, InvalidOperation):
                    value = Decimal('0.00')
                if not value.is_finite():
                    messages.error(request, f'{student.full_name}: {label} নম্বর সঠিকভাবে লিখুন।')
                    return redirect(f"{url}?class_level={s_class}&subject_id={subject_id}&exam_type={exam_type}&exam_year={exam_year}")
                if value < 0:
                    messages.error(request, f'{student.full_name}: {label} নম্বর ঋণাত্মক হতে পারবে না।')
                    return redirect(f"{url}?class_level={s_class}&subject_id={subject_id}&exam_type={exam_type}&exam_year={exam_year}")
                parsed_values.append(value)

            obj, sub, ct, prac = parsed_values

            total_mark = obj + sub + ct + prac
            if (
                obj > subject_full_mark or
                sub > subject_full_mark or
                ct > subject_full_mark or
                (selected_subject_obj.has_practical and prac > subject_full_mark) or
                total_mark > subject_full_mark
            ):
                messages.error(request, f'সর্বোচ্চ {subject_full_mark} নম্বরের বেশি বা মোট নম্বর {subject_full_mark} এর বেশি দেওয়া যাবে না।')
                return redirect(f"{url}?class_level={s_class}&subject_id={subject_id}&exam_type={exam_type}&exam_year={exam_year}")

            parsed_marks.append((student, obj, sub, ct, prac))

        if students_without_marks:
            Mark.objects.filter(
                student_id__in=students_without_marks,
                subject_id=subject_id,
                exam_type=exam_type,
                exam_year=exam_year,
            ).delete()

        for student, obj, sub, ct, prac in parsed_marks:
            Mark.objects.update_or_create(
                student=student,
                subject_id=subject_id,
                exam_type=exam_type,
                exam_year=exam_year,
                defaults={
                    'objective_mark': obj,
                    'subjective_mark': sub,
                    'class_test_mark': ct,
                    'practical_mark': prac,
                    'exam_year': exam_year,
                    'is_final': 'final_submit' in request.POST,
                }
            )

        if 'final_submit' in request.POST:
            publication, created = StudentResultPublication.objects.get_or_create(
                class_level=s_class,
                exam_type=exam_type,
                exam_year=exam_year,
                defaults={'is_published': False}
            )
            if publication.is_published:
                publication.is_published = False
                publication.save(update_fields=['is_published', 'updated_at'])
            messages.success(request, 'Final Submit সম্পন্ন হয়েছে। মার্কগুলো ফলাফল কার্ডে সংরক্ষিত হয়েছে। প্রকাশের দায়িত্ব Headmaster-এর Publish/Unpublish বোতামে থাকবে।')
        elif 'save_draft' in request.POST:
            publication, created = StudentResultPublication.objects.get_or_create(
                class_level=s_class,
                exam_type=exam_type,
                exam_year=exam_year,
                defaults={'is_published': False}
            )
            if publication.is_published:
                publication.is_published = False
                publication.save(update_fields=['is_published', 'updated_at'])
            messages.info(request, 'Draft হিসেবে সংরক্ষণ করা হয়েছে। পরে আবার ঢুকে সম্পাদনা করতে পারবেন।')
        elif 'unpublish' in request.POST:
            publication, created = StudentResultPublication.objects.get_or_create(
                class_level=s_class,
                exam_type=exam_type,
                exam_year=exam_year,
                defaults={'is_published': False}
            )
            if publication.is_published:
                publication.is_published = False
                publication.save(update_fields=['is_published', 'updated_at'])
            messages.warning(request, 'ফলাফল বর্তমানে অপ্রকাশিত অবস্থায় ফিরে গেছে।')

        url = reverse('myteacher:mark_entry')
        return redirect(f"{url}?class_level={s_class}&subject_id={subject_id}&exam_type={exam_type}&exam_year={exam_year}")

    publication = None
    result_published = False
    if selected_class and selected_subject and selected_exam and selected_year:
        publication = StudentResultPublication.objects.filter(
            class_level=selected_class,
            exam_type=selected_exam,
            exam_year=selected_year
        ).first()
        result_published = publication.is_published if publication else False

    return render(request, 'myteacher/mark_entry.html', {
        'assignments': assignments,
        'assigned_classes': list(assigned_classes),
        'is_master_account': is_master,
        'selected_class': selected_class,
        'selected_subject': selected_subject,
        'selected_exam': selected_exam,
        'selected_year': selected_year,
        'exam_years': exam_years,
        'selected_subject_obj': selected_subject_obj,
        'students': students,
        'result_publication': publication,
        'result_published': result_published,
    })

@login_required
def mark_entry_history_view(request):
    teacher = getattr(request.user, 'teacher', None)
    is_master = request.user.is_superuser or is_head_or_admin(teacher, request.user)

    if is_master:
        assignments = [
            SimpleNamespace(subject=subject)
            for subject in Subject.objects.filter(is_routine_only=False).order_by('class_level', 'subject_name')
        ]
        assigned_classes = sorted(
            {subject.subject.class_level for subject in assignments},
            key=lambda level: int(level),
        )
    else:
        if teacher is None:
            return HttpResponseForbidden("A teacher profile is required.")
        assignments = TeacherSubjectAssignment.objects.filter(
            teacher=teacher,
            subject__is_routine_only=False,
        )
        assigned_classes = list(set(list(TeacherClassAssignment.objects.filter(teacher=teacher).values_list('class_level', flat=True)) + list(TeacherSubjectAssignment.objects.filter(teacher=teacher, subject__is_routine_only=False).values_list('subject__class_level', flat=True))))

    selected_class = request.GET.get('class_level')
    selected_subject = request.GET.get('subject_id')
    selected_exam = request.GET.get('exam_type')
    selected_year = request.GET.get('exam_year')

    marks = Mark.objects.none()
    selected_subject_obj = None

    exam_years = sorted(set(Mark.objects.values_list('exam_year', flat=True)), reverse=True)

    if selected_class:
        if selected_class not in assigned_classes:
            return HttpResponseForbidden("You are not authorized to access this class.")

        marks = Mark.objects.filter(
            student__current_class=selected_class,
            subject__is_routine_only=False,
        )

        if selected_subject:
            selected_subject_obj = get_object_or_404(Subject, id=selected_subject)
            marks = marks.filter(subject=selected_subject_obj)

        if selected_exam:
            marks = marks.filter(exam_type=selected_exam)

        if selected_year:
            marks = marks.filter(exam_year=selected_year)

        marks = marks.select_related('student', 'subject').order_by('student__class_roll')

        for mark in marks:
            full_mark = mark.subject.full_mark_value or 100
            percentage = (mark.total_mark / full_mark * Decimal('100.00')) if full_mark else Decimal('0.00')
            mark.grade, mark.gpa = calculate_grade_and_gpa(percentage)

    return render(request, 'myteacher/mark_entry_history.html', {
        'assignments': assignments,
        'assigned_classes': list(assigned_classes),
        'is_master_account': is_master,
        'selected_class': selected_class,
        'selected_subject': selected_subject,
        'selected_exam': selected_exam,
        'selected_year': selected_year,
        'selected_subject_obj': selected_subject_obj,
        'exam_years': exam_years,
        'marks': marks,
    })

# mark show view and print button


@login_required
def testimonial_view(request):
    teacher = getattr(request.user, 'teacher', None)
    if not request.user.is_superuser and (not teacher or not is_head_or_admin(teacher, request.user)):
        return HttpResponseForbidden("শুধুমাত্র Headmaster বা Admin এই পেজ ব্যবহার করতে পারবেন।")

    query = request.GET.get('q', '').strip()
    students = Student.objects.none()
    if query:
        students = Student.objects.filter(
            Q(full_name__icontains=query) |
            Q(student_id__icontains=query) |
            Q(class_roll__icontains=query)
        ).order_by('current_class', 'class_roll')[:25]

    selected_student = None
    student_id = request.GET.get('student_id') or request.POST.get('student_id')
    if student_id:
        selected_student = get_object_or_404(Student, pk=student_id)

    saved_testimonial = Testimonial.objects.filter(student=selected_student).first() if selected_student else None

    values = {
        'serial_number': saved_testimonial.serial_number if saved_testimonial else '',
        'generated_date': saved_testimonial.generated_date.strftime('%d/%m/%Y') if saved_testimonial and saved_testimonial.generated_date else '',
        'student_id': selected_student.student_id if selected_student else '',
        'name': saved_testimonial.name if saved_testimonial else (selected_student.full_name if selected_student else ''),
        'father_name': saved_testimonial.father_name if saved_testimonial else (selected_student.father_name if selected_student else ''),
        'mother_name': saved_testimonial.mother_name if saved_testimonial else (selected_student.mother_name if selected_student else ''),
        'class_level': saved_testimonial.class_level if saved_testimonial else (selected_student.current_class if selected_student else ''),
        'group': saved_testimonial.group if saved_testimonial else (selected_student.group if selected_student else ''),
        'roll': saved_testimonial.roll if saved_testimonial else (str(selected_student.class_roll) if selected_student else ''),
        'registration': saved_testimonial.registration if saved_testimonial else '',
        'session': saved_testimonial.session if saved_testimonial else '',
        'date_of_birth': saved_testimonial.date_of_birth if saved_testimonial else (selected_student.date_of_birth.strftime('%d/%m/%Y') if selected_student and selected_student.date_of_birth else ''),
        'gender': saved_testimonial.gender if saved_testimonial else (selected_student.gender if selected_student else ''),
        'status': saved_testimonial.status if saved_testimonial else 'current',
        'ssc_year': saved_testimonial.ssc_year if saved_testimonial else '',
        'ssc_board': saved_testimonial.ssc_board if saved_testimonial else '',
        'candidate_type': saved_testimonial.candidate_type if saved_testimonial else 'Regular',
        'gpa': saved_testimonial.gpa if saved_testimonial else '',
    }
    if selected_student and selected_student.departure_status != 'active':
        values['status'] = 'current_past'
    errors = []
    generated = False
    pdf_url = None

    if request.method == 'POST':
        for key in values:
            if key != 'student_id' and key in request.POST:
                values[key] = request.POST.get(key, '').strip()
        if selected_student and selected_student.departure_status != 'active':
            values['status'] = 'current_past'
        if not selected_student:
            errors.append('প্রথমে একজন শিক্ষার্থী নির্বাচন করুন।')
        if values['status'] not in ('current', 'current_present', 'current_past', 'ssc_passed'):
            errors.append('Student Status সঠিকভাবে নির্বাচন করুন।')
        if values['gender'] not in ('Male', 'Female'):
            errors.append('Gender নির্বাচন করুন।')
        if values['status'] == 'ssc_passed':
            if not values['ssc_year'].isdigit() or not 1900 <= int(values['ssc_year']) <= datetime.date.today().year + 1:
                errors.append('SSC Examination Year সঠিকভাবে দিন।')
            if not values['ssc_board']:
                errors.append('SSC Board দিন।')
            try:
                if not Decimal(values['gpa']) <= Decimal('5.00') or Decimal(values['gpa']) < Decimal('0.00'):
                    raise InvalidOperation
            except (InvalidOperation, TypeError, ValueError):
                errors.append('GPA অবশ্যই 0.00 থেকে 5.00-এর মধ্যে হতে হবে।')
        if not errors:
            if saved_testimonial and saved_testimonial.serial_number:
                values['serial_number'] = saved_testimonial.serial_number
            else:
                last_serial = Testimonial.objects.aggregate(max_serial=Max('serial_number'))['max_serial'] or 0
                values['serial_number'] = last_serial + 1
            generated_date = datetime.date.today()
            values['generated_date'] = generated_date.strftime('%d/%m/%Y')
            testimonial_values = {
                key: value for key, value in values.items()
                if key != 'student_id'
            }
            testimonial_values['generated_date'] = generated_date
            Testimonial.objects.update_or_create(
                student=selected_student,
                defaults=testimonial_values,
            )
            generated = True
            pdf_token = TimestampSigner().sign_object({
                'user_id': request.user.pk,
                'student_id': selected_student.pk,
            })
            pdf_url = f"{reverse('myteacher:testimonial_pdf')}?token={pdf_token}"

    return render(request, 'myteacher/testimonial.html', {
        'teacher': teacher,
        'query': query,
        'saved_testimonials': Testimonial.objects.select_related('student').order_by('-generated_date', '-serial_number'),
        'students': students,
        'selected_student': selected_student,
        'values': values,
        'errors': errors,
        'generated': generated,
        'saved_testimonial': saved_testimonial,
        'pdf_url': pdf_url,
    })


@login_required
def student_departures_view(request):
    teacher = getattr(request.user, 'teacher', None)
    is_departure_admin = bool(
        request.user.is_superuser
        or (teacher and teacher.designation == 'Headmaster')
    )
    assigned_classes = get_class_teacher_assigned_classes(teacher) if teacher else []
    can_manage_departures = can_access_departure_management(teacher, request.user)
    if not can_manage_departures:
        return HttpResponseForbidden("আপনার এই পেজ ব্যবহারের অনুমতি নেই।")

    errors = []
    selected_departure_status = ''
    selected_departure_student = ''
    departure_details_value = ''
    departure_date_value = ''
    restorable_statuses = [
        value for value, _ in Student.DEPARTURE_STATUS_CHOICES
        if value not in ('active', 'deceased')
    ]
    query = request.GET.get('q', '').strip()
    available_students = Student.objects.filter(
        departure_status='active',
    ).order_by('current_class', 'class_roll', 'full_name')
    if not is_departure_admin:
        available_students = available_students.filter(current_class__in=assigned_classes)

    if request.method == 'POST':
        action = request.POST.get('action', 'add')
        student_id = request.POST.get('student_id', '').strip()
        if action in ('restore_same_class', 'restore_new_class'):
            if not is_departure_admin:
                return HttpResponseForbidden("শুধুমাত্র প্রধান শিক্ষক শিক্ষার্থীকে ফেরত আনতে পারবেন।")
            student = None
            if student_id.isdigit():
                student = Student.objects.filter(
                    pk=int(student_id),
                    departure_status__in=restorable_statuses,
                ).first()
            if not student:
                errors.append('ফেরত আনার জন্য একটি school-leaving status থাকা শিক্ষার্থী নির্বাচন করুন।')
            elif action == 'restore_same_class':
                roll_in_use = Student.objects.filter(
                    current_class=student.current_class,
                    class_roll=student.class_roll,
                    old_student_year__isnull=True,
                    departure_status='active',
                ).exclude(pk=student.pk).exists()
                if roll_in_use:
                    errors.append(
                        f'Class {student.current_class}-এ roll {student.class_roll} ইতিমধ্যে ব্যবহৃত হচ্ছে। '
                        'একই roll-এ ফেরানো যাবে না; অন্য class নির্বাচন করুন।'
                    )
                else:
                    student.departure_status = 'active'
                    student.departure_date = None
                    student.departure_details = ''
                    student.old_student_year = None
                    student.save(update_fields=[
                        'departure_status',
                        'departure_date',
                        'departure_details',
                        'old_student_year',
                        'updated_at',
                    ])
                    messages.success(
                        request,
                        f'{student.full_name} আগের Class {student.current_class}, Roll {student.class_roll}-এ ফিরেছে।',
                    )
                    return redirect('myteacher:student_departures')
            else:
                target_class = request.POST.get('target_class', '').strip()
                if target_class not in dict(Student.CLASS_CHOICES):
                    errors.append('ফেরত আসার জন্য সঠিক class নির্বাচন করুন।')
                elif target_class == student.current_class:
                    errors.append('আগের class-এ ফিরতে "Keep Previous Class / Roll" অপশনটি ব্যবহার করুন।')
                else:
                    with transaction.atomic():
                        last_roll = Student.objects.filter(
                            current_class=target_class,
                            old_student_year__isnull=True,
                            departure_status='active',
                        ).aggregate(max_roll=Max('class_roll'))['max_roll'] or 0
                        student.current_class = target_class
                        student.class_roll = last_roll + 1
                        student.departure_status = 'active'
                        student.departure_date = None
                        student.departure_details = ''
                        student.old_student_year = None
                        student.save(update_fields=[
                            'current_class',
                            'class_roll',
                            'departure_status',
                            'departure_date',
                            'departure_details',
                            'old_student_year',
                            'updated_at',
                        ])
                    messages.success(
                        request,
                        f'{student.full_name} Class {target_class}-এ Roll {student.class_roll} নিয়ে ফিরেছে।',
                    )
                    return redirect('myteacher:student_departures')
        else:
            departure_status = request.POST.get('departure_status', '').strip()
            selected_departure_student = student_id
            departure_details_value = request.POST.get('departure_details', '').strip()
            departure_date_value = request.POST.get('departure_date', '').strip()
            selected_departure_status = departure_status
            valid_departure_statuses = {
                value for value, _ in Student.DEPARTURE_STATUS_CHOICES
                if value != 'active'
            }
            if departure_status not in valid_departure_statuses:
                errors.append('শিক্ষার্থী school ছাড়ার সঠিক কারণ নির্বাচন করুন।')
            if len(departure_details_value) > 250:
                errors.append('বিস্তারিত সর্বোচ্চ ২৫০ অক্ষরের মধ্যে লিখুন।')
            student_queryset = Student.objects.filter(
                pk=student_id,
                departure_status='active',
            )
            if not is_departure_admin:
                student_queryset = student_queryset.filter(
                    current_class__in=assigned_classes,
                )
            student = student_queryset.first()
            if not student:
                errors.append('তালিকাভুক্তির জন্য একটি বর্তমান শিক্ষার্থী নির্বাচন করুন।')
            departure_date = None
            if departure_date_value:
                try:
                    departure_date = datetime.date.fromisoformat(departure_date_value)
                except ValueError:
                    errors.append('তারিখটি সঠিকভাবে নির্বাচন করুন।')

            if not errors:
                student.departure_status = departure_status
                student.departure_date = departure_date
                student.departure_details = departure_details_value
                student.save(update_fields=[
                    'departure_status',
                    'departure_date',
                    'departure_details',
                    'updated_at',
                ])
                messages.success(request, f'{student.full_name} school departure তালিকায় যোগ করা হয়েছে।')
                return redirect('myteacher:student_departures')

    departed_students = Student.objects.filter(
        departure_status__in=[
            value for value, _ in Student.DEPARTURE_STATUS_CHOICES
            if value not in ('active',)
        ],
    )
    if not is_departure_admin:
        departed_students = departed_students.filter(current_class__in=assigned_classes)
    if query:
        departed_students = departed_students.filter(
            Q(full_name__icontains=query) |
            Q(student_id__icontains=query) |
            Q(class_roll__icontains=query)
        )
    departed_students = departed_students.order_by(
        '-departure_date',
        'current_class',
        'class_roll',
        'full_name',
    )
    return render(request, 'myteacher/student_departures.html', {
        'teacher': teacher,
        'available_students': available_students,
        'departed_students': departed_students,
        'departure_status_choices': Student.DEPARTURE_STATUS_CHOICES[1:],
        'restorable_statuses': restorable_statuses,
        'can_restore_departures': is_departure_admin,
        'selected_departure_status': selected_departure_status,
        'selected_departure_student': selected_departure_student,
        'departure_details_value': departure_details_value,
        'departure_date_value': departure_date_value,
        'class_choices': (
            Student.CLASS_CHOICES
            if is_departure_admin
            else [
                (value, label)
                for value, label in Student.CLASS_CHOICES
                if value in assigned_classes
            ]
        ),
        'query': query,
        'errors': errors,
    })


@login_required
def student_departure_report_view(request):
    teacher = getattr(request.user, 'teacher', None)
    is_departure_admin = bool(
        request.user.is_superuser
        or (teacher and teacher.designation == 'Headmaster')
    )
    assigned_classes = get_class_teacher_assigned_classes(teacher) if teacher else []
    if not can_access_departure_management(teacher, request.user):
        return HttpResponseForbidden("আপনার এই রিপোর্ট দেখার অনুমতি নেই।")

    raw_student_ids = request.GET.getlist('student_ids')
    if not raw_student_ids:
        messages.error(request, 'রিপোর্টের জন্য অন্তত একজন শিক্ষার্থী নির্বাচন করুন।')
        return redirect('myteacher:student_departures')
    if any(not student_id.isdigit() or int(student_id) <= 0 for student_id in raw_student_ids):
        return HttpResponseBadRequest('Select valid departure-list students.')

    student_ids = list(dict.fromkeys(int(student_id) for student_id in raw_student_ids))
    departed_statuses = [
        value for value, _ in Student.DEPARTURE_STATUS_CHOICES
        if value != 'active'
    ]
    students_queryset = Student.objects.filter(
        pk__in=student_ids,
        departure_status__in=departed_statuses,
    )
    if not is_departure_admin:
        outside_assigned_classes = students_queryset.exclude(
            current_class__in=assigned_classes,
        ).exists()
        if outside_assigned_classes:
            return HttpResponseForbidden('আপনি শুধু নিজের assigned class-এর রিপোর্ট তৈরি করতে পারবেন।')
        students_queryset = students_queryset.filter(current_class__in=assigned_classes)
    students_by_id = {student.pk: student for student in students_queryset}
    if len(students_by_id) != len(student_ids):
        return HttpResponseBadRequest('One or more selected students are not in the departure list.')

    return render(request, 'myteacher/student_departure_report.html', {
        'students': [students_by_id[student_id] for student_id in student_ids],
        'generated_on': timezone.localdate(),
        'print_only': True,
    })


def testimonial_pdf_view(request):
    token = request.GET.get('token', '')
    try:
        payload = TimestampSigner().unsign_object(token, max_age=300)
    except (BadSignature, SignatureExpired, ValueError):
        return HttpResponse('PDF link expired or invalid. Generate the testimonial again.', status=400)

    user = request.user
    if not user.is_authenticated or user.pk != payload.get('user_id'):
        return HttpResponseForbidden('You are not authorized to generate this PDF.')

    teacher = getattr(user, 'teacher', None)
    if not user.is_superuser and (not teacher or not is_head_or_admin(teacher, user)):
        return HttpResponseForbidden('Only Headmaster or Admin can open this testimonial.')

    student = get_object_or_404(Student, pk=payload.get('student_id'))
    testimonial = get_object_or_404(Testimonial, student=student)
    values = {
        'serial_number': testimonial.serial_number or '',
        'generated_date': testimonial.generated_date.strftime('%d/%m/%Y') if testimonial.generated_date else '',
        'student_id': student.student_id,
        'name': testimonial.name,
        'father_name': testimonial.father_name,
        'mother_name': testimonial.mother_name,
        'class_level': testimonial.class_level,
        'group': testimonial.group,
        'roll': testimonial.roll,
        'registration': testimonial.registration,
        'session': testimonial.session,
        'date_of_birth': testimonial.date_of_birth,
        'gender': testimonial.gender,
        'status': 'current_past' if student.departure_status != 'active' else testimonial.status,
        'ssc_year': testimonial.ssc_year,
        'ssc_board': testimonial.ssc_board,
        'candidate_type': testimonial.candidate_type,
        'gpa': testimonial.gpa,
    }
    return render(request, 'myteacher/testimonial.html', {
        'generated': True,
        'values': values,
        'print_only': True,
    })


@login_required
def testimonial_blank_print_view(request, status):
    user = request.user
    teacher = getattr(user, 'teacher', None)
    if not user.is_superuser and (not teacher or not is_head_or_admin(teacher, user)):
        return HttpResponseForbidden('Only Headmaster or Admin can open this testimonial.')
    if status not in ('current', 'current_present', 'current_past', 'ssc_passed'):
        return HttpResponseBadRequest('Choose a valid testimonial type.')

    values = {
        'serial_number': '',
        'generated_date': '',
        'student_id': '',
        'name': '',
        'father_name': '',
        'mother_name': '',
        'class_level': '',
        'group': '',
        'roll': '',
        'registration': '',
        'session': '',
        'date_of_birth': '',
        'gender': '',
        'status': status,
        'ssc_year': '',
        'ssc_board': '',
        'candidate_type': '',
        'gpa': '',
    }
    return render(request, 'myteacher/testimonial.html', {
        'generated': True,
        'values': values,
        'blank_template': True,
        'blank_status': status,
        'print_only': True,
    })


def testimonial_pdf_page(request, token):
    try:
        payload = TimestampSigner().unsign_object(token, max_age=300)
    except (BadSignature, SignatureExpired, ValueError):
        return HttpResponse('PDF link expired or invalid.', status=400)
    if request.user.is_authenticated and request.user.pk != payload.get('user_id'):
        return HttpResponseForbidden('You are not authorized to view this PDF.')
    student = get_object_or_404(Student, pk=payload.get('student_id'))
    testimonial = get_object_or_404(Testimonial, student=student)
    context = {
        'generated': True,
        'pdf_mode': True,
        'print_only': True,
        'values': {
            'serial_number': testimonial.serial_number or '',
            'generated_date': testimonial.generated_date.strftime('%d/%m/%Y') if testimonial.generated_date else '',
            'student_id': student.student_id,
            'name': testimonial.name,
            'father_name': testimonial.father_name,
            'mother_name': testimonial.mother_name,
            'class_level': testimonial.class_level,
            'group': testimonial.group,
            'roll': testimonial.roll,
            'registration': testimonial.registration,
            'session': testimonial.session,
            'date_of_birth': testimonial.date_of_birth,
            'gender': testimonial.gender,
            'status': 'current_past' if student.departure_status != 'active' else testimonial.status,
            'ssc_year': testimonial.ssc_year,
            'ssc_board': testimonial.ssc_board,
            'candidate_type': testimonial.candidate_type,
            'gpa': testimonial.gpa,
        },
    }
    return render(request, 'myteacher/testimonial.html', context)
def manage_routine_view(request):
    teacher = request.user.teacher
    is_head_teacher = is_head_or_admin(teacher, request.user)

    # Only class teachers and head/admin may manage routines
    if not teacher.is_class_teacher and not is_head_teacher:
        return HttpResponseForbidden("আপনি রুটিন তৈরি বা সম্পাদনা করার অনুমোদিত নন।")

    routines = ExamRoutine.objects.all().order_by('exam_date', 'class_name')

    edit_mode = False
    routine_id = ''
    class_name = ''
    group_name = ''
    exam_type = 'Half Yearly'
    exam_year = datetime.date.today().year
    subject = ''
    subject_code = ''
    selected_subject_id = None
    date = ''
    time = '10:00 AM'
    selected_apply_to = []
    selected_bulk_groups = []
    available_subjects = Subject.objects.order_by('class_level', 'subject_name', 'subject_code', 'group_name')

    if request.method == 'POST':
        if 'save_routine' in request.POST:
            hidden_id = request.POST.get('routine_id')
            c = request.POST.get('class_name')
            g = request.POST.get('group_name', '') if c in ['9', '10'] else ''
            if c not in dict(ExamRoutine.CLASS_CHOICES):
                return HttpResponseBadRequest("Invalid class.")
            if g not in dict(ExamRoutine.GROUP_CHOICES):
                return HttpResponseBadRequest("Invalid group.")

            existing_routine = get_object_or_404(ExamRoutine, id=hidden_id) if hidden_id else None
            selected_subject_id = request.POST.get('subject_id')
            subject_obj = None
            if selected_subject_id == 'legacy' and existing_routine:
                if existing_routine.class_name != c or (existing_routine.group_name or '') != g:
                    return HttpResponseBadRequest("Choose a subject defined for the selected class and group.")
                s = existing_routine.subject_name
                sc = existing_routine.subject_code
            else:
                if selected_subject_id == 'legacy':
                    return HttpResponseBadRequest("Choose a subject defined for the selected class.")
                subject_obj = Subject.objects.filter(pk=selected_subject_id, class_level=c).first()
                if not subject_obj:
                    return HttpResponseBadRequest("Choose a subject defined for the selected class.")
                if subject_obj.group_name and subject_obj.group_name != g:
                    return HttpResponseBadRequest("This subject is not available for the selected group.")
                s = subject_obj.subject_name
                sc = subject_obj.subject_code

            # Class teachers and head/admin may save routines for any class
            et = request.POST.get('exam_type')
            ey = request.POST.get('exam_year') or datetime.date.today().year
            d = request.POST.get('date')
            t = request.POST.get('time')
            extra_classes = request.POST.getlist('apply_to')
            bulk_groups = request.POST.getlist('bulk_groups')
            valid_classes = dict(ExamRoutine.CLASS_CHOICES)
            valid_groups = dict(ExamRoutine.GROUP_CHOICES)
            if any(extra_class not in valid_classes for extra_class in extra_classes):
                return HttpResponseBadRequest("Invalid additional class.")
            if any(group not in valid_groups or not group for group in bulk_groups):
                return HttpResponseBadRequest("Invalid additional group.")
            if subject_obj and subject_obj.group_name and any(
                extra_class in ['9', '10'] and any(group != subject_obj.group_name for group in bulk_groups)
                for extra_class in extra_classes
            ):
                return HttpResponseBadRequest("A group-specific subject cannot be applied to a different group.")

            if existing_routine:
                routine = existing_routine
                routine.class_name = c
                routine.group_name = g
                routine.exam_type = et
                routine.exam_year = ey
                routine.subject_name = s
                routine.subject_code = sc
                routine.exam_date = d
                routine.exam_time = t
                routine.save()
            else:
                routine = ExamRoutine.objects.create(
                    class_name=c,
                    group_name=g,
                    exam_type=et,
                    exam_year=ey,
                    subject_name=s,
                    subject_code=sc,
                    exam_date=d,
                    exam_time=t
                )
                for ec in extra_classes:
                    if ec != c:
                        if ec in ['9', '10'] and bulk_groups:
                            for bg in bulk_groups:
                                ExamRoutine.objects.create(
                                    class_name=ec,
                                    group_name=bg,
                                    exam_type=routine.exam_type,
                                    exam_year=routine.exam_year,
                                    subject_name=routine.subject_name,
                                    subject_code=routine.subject_code,
                                    exam_date=routine.exam_date,
                                    exam_time=routine.exam_time
                                )
                        else:
                            ExamRoutine.objects.create(
                                class_name=ec,
                                group_name='' if ec not in ['9', '10'] else g,
                                exam_type=routine.exam_type,
                                exam_year=routine.exam_year,
                                subject_name=routine.subject_name,
                                subject_code=routine.subject_code,
                                exam_date=routine.exam_date,
                                exam_time=routine.exam_time
                            )
            return redirect('myteacher:manage_routine')

        elif 'clear_all' in request.POST:
            ExamRoutine.objects.all().delete()
            return redirect('myteacher:manage_routine')

    if request.method == 'GET' and 'edit' in request.GET:
        edit_mode = True
        routine_id = request.GET.get('edit')
        routine = get_object_or_404(ExamRoutine, id=routine_id)
        class_name = routine.class_name
        group_name = routine.group_name or ''
        exam_type = routine.exam_type
        exam_year = routine.exam_year
        subject = routine.subject_name
        subject_code = routine.subject_code
        matching_subjects = Subject.objects.filter(
            class_level=class_name,
            subject_name=subject,
            subject_code=subject_code,
        )
        if class_name in ['9', '10']:
            matching_subject = matching_subjects.filter(group_name=group_name).first()
            if not matching_subject and group_name:
                matching_subject = matching_subjects.filter(group_name='').first()
        else:
            matching_subject = matching_subjects.filter(group_name='').first()
        selected_subject_id = matching_subject.id if matching_subject else 'legacy'
        date = routine.exam_date.strftime('%Y-%m-%d')
        time = routine.exam_time

    return render(request, 'myteacher/manage_routine.html', {
        'routines': routines,
        'edit_mode': edit_mode,
        'routine_id': routine_id,
        'class_name': class_name,
        'group_name': group_name,
        'exam_type': exam_type,
        'exam_year': exam_year,
        'subject': subject,
        'subject_code': subject_code,
        'selected_subject_id': selected_subject_id,
        'available_subjects': available_subjects,
        'date': date,
        'time': time,
        'selected_apply_to': selected_apply_to,
        'selected_bulk_groups': selected_bulk_groups,
    })

# ডিলিট এবং কপি ভিউ
def delete_routine(request, id):
    teacher = request.user.teacher
    is_head_teacher = is_head_or_admin(teacher, request.user)
    if not teacher.is_class_teacher and not is_head_teacher:
        return HttpResponseForbidden("আপনি রুটিন মুছে ফেলার অনুমোদিত নন।")

    routine = get_object_or_404(ExamRoutine, id=id)
    routine.delete()
    return redirect('myteacher:manage_routine')

def copy_routine(request, from_id, target_class):
    teacher = request.user.teacher
    is_head_teacher = is_head_or_admin(teacher, request.user)
    if not teacher.is_class_teacher and not is_head_teacher:
        return HttpResponseForbidden("আপনি রুটিন কপি করার অনুমোদিত নন।")

    original = get_object_or_404(ExamRoutine, id=from_id)
    original.pk = None  # নতুন অবজেক্ট তৈরির জন্য
    original.class_name = target_class
    original.group_name = original.group_name if target_class in ['9', '10'] else ''
    original.save()
    return redirect('myteacher:manage_routine')

@login_required
def view_routine(request):
    years = ExamRoutine.objects.order_by('-exam_year').values_list('exam_year', flat=True).distinct()
    selected_year = request.GET.get('year')
    selected_type = request.GET.get('type', '')
    available_classes = [value for value, _ in ExamRoutine.CLASS_CHOICES]
    requested_classes = request.GET.getlist('classes')
    if requested_classes:
        if any(class_name not in available_classes for class_name in requested_classes):
            return HttpResponseBadRequest("Invalid class filter.")
        selected_classes = [class_name for class_name in available_classes if class_name in requested_classes]
    else:
        selected_classes = available_classes

    if not selected_year:
        selected_year = years[0] if years else datetime.date.today().year

    exam_types = ExamRoutine.objects.filter(exam_type__isnull=False).exclude(exam_type='').values_list('exam_type', flat=True).distinct()

    routines = ExamRoutine.objects.filter(exam_year=selected_year)
    if selected_type:
        routines = routines.filter(exam_type=selected_type)
    routines = routines.filter(class_name__in=selected_classes)

    routine_columns = []
    for class_name in selected_classes:
        groups = ['Science', 'Commerce', 'Arts'] if class_name in ['9', '10'] else ['']
        for group_name in groups:
            routine_columns.append({
                'class_name': class_name,
                'group_name': group_name,
                'label': f"Class {class_name}" + (f" — {group_name}" if group_name else ''),
            })

    dates = routines.order_by('exam_date').values_list('exam_date', flat=True).distinct()

    date_rows = []
    print_rows = []
    for exam_date in dates:
        row = {'date': exam_date, 'cells': []}

        def find_routine(class_name, group_name=''):
            matching_routines = routines.filter(class_name=class_name, exam_date=exam_date)
            routine = matching_routines.filter(group_name=group_name).order_by('exam_time', 'id').first()
            if not routine and class_name in ['9', '10'] and group_name:
                routine = matching_routines.filter(Q(group_name='') | Q(group_name__isnull=True)).order_by('exam_time', 'id').first()
            return routine

        for column in routine_columns:
            routine = find_routine(column['class_name'], column['group_name'])
            row['cells'].append(routine)
            if len(selected_classes) == 1 and routine:
                print_rows.append({
                    'date': exam_date,
                    'group_name': column['group_name'],
                    'routine': routine,
                })

        date_rows.append(row)

    return render(request, 'myteacher/view_routine.html', {
        'years': years,
        'exam_types': exam_types,
        'selected_year': selected_year,
        'selected_type': selected_type,
        'available_classes': available_classes,
        'selected_classes': selected_classes,
        'routine_columns': routine_columns,
        'single_class': len(selected_classes) == 1,
        'print_orientation': 'portrait' if len(selected_classes) == 1 else 'landscape',
        'single_class_name': selected_classes[0] if len(selected_classes) == 1 else '',
        'date_rows': date_rows,
        'print_rows': print_rows,
        'now_year': datetime.date.today().year,
    })


@login_required
def student_corner_view(request):
    teacher = request.user.teacher
    is_head_teacher = is_head_or_admin(teacher, request.user)
    class_teacher_classes = get_teacher_class_teacher_classes(teacher)
    own_class_teacher_classes = get_teacher_own_class_teacher_classes(teacher)
    
    if is_head_teacher:
        assigned_classes = list(
            Student.objects.filter(old_student_year__isnull=True, departure_status='active')
            .order_by('current_class')
            .values_list('current_class', flat=True)
            .distinct()
        )
    else:
        assigned_classes = get_teacher_allowed_classes(teacher)
        if teacher.class_teacher_of and teacher.class_teacher_of not in assigned_classes:
            assigned_classes.insert(0, teacher.class_teacher_of)
        if not assigned_classes and own_class_teacher_classes:
            assigned_classes = own_class_teacher_classes
    
    class_options = ['all'] + assigned_classes if is_head_teacher else assigned_classes
    selected_class = request.GET.get('class_level')
    search_query = request.GET.get('search', '').strip()

    students = Student.objects.none()
    class_students = None
    
    if assigned_classes:
        if selected_class == 'all' and is_head_teacher:
            class_students = Student.objects.filter(
                old_student_year__isnull=True,
                departure_status='active',
            ).order_by('current_class', 'class_roll')
            if search_query:
                class_students = class_students.filter(
                    Q(full_name__icontains=search_query) |
                    Q(student_id__icontains=search_query) |
                    Q(father_name__icontains=search_query) |
                    Q(mother_name__icontains=search_query)
                )
            students = class_students
        else:
            if selected_class and selected_class in assigned_classes:
                current_class = selected_class
            else:
                current_class = assigned_classes[0]
            
            class_students = Student.objects.filter(
                current_class=current_class,
                old_student_year__isnull=True,
                departure_status='active',
            ).order_by('class_roll')
            if search_query:
                class_students = class_students.filter(
                    Q(full_name__icontains=search_query) |
                    Q(student_id__icontains=search_query) |
                    Q(father_name__icontains=search_query) |
                    Q(mother_name__icontains=search_query)
                )
            students = class_students
            selected_class = current_class

    return render(request, 'myteacher/student_corner.html', {
        'teacher': teacher,
        'assigned_classes': assigned_classes,
        'class_options': class_options,
        'selected_class': selected_class,
        'class_students': class_students,
        'students': students,
        'search_query': search_query,
        'can_generate_admit': class_teacher_feature_allowed(teacher, request.user, 'can_generate_admit_cards', selected_class),
        'can_view_old_students': teacher.designation == 'Headmaster',
        'can_generate_seat': class_teacher_feature_allowed(teacher, request.user, 'can_generate_seat_plans', selected_class),
        'is_head_teacher': is_head_teacher,
    })


@login_required
def old_student_details_view(request):
    teacher = getattr(request.user, 'teacher', None)
    if not teacher or teacher.designation != 'Headmaster':
        return HttpResponseForbidden("শুধুমাত্র প্রধান শিক্ষক পুরাতন শিক্ষার্থীদের তথ্য দেখতে পারবেন।")

    old_students = Student.objects.filter(
        old_student_year__isnull=False,
    ).order_by('-old_student_year', 'full_name')
    year_groups = []
    for year, group in groupby(old_students, key=lambda student: student.old_student_year):
        year_groups.append({'year': year, 'students': list(group)})

    return render(request, 'myteacher/old_student_details.html', {
        'year_groups': year_groups,
        'available_years': [year_group['year'] for year_group in year_groups],
    })


@login_required
@require_POST
def old_student_demotion_view(request):
    teacher = getattr(request.user, 'teacher', None)
    if not teacher or teacher.designation != 'Headmaster':
        return HttpResponseForbidden("শুধুমাত্র প্রধান শিক্ষক পুরাতন শিক্ষার্থীদের তথ্য পরিবর্তন করতে পারবেন।")

    target_class = request.POST.get('target_class')
    if target_class not in [value for value, _ in Student.CLASS_CHOICES]:
        return HttpResponseBadRequest("বৈধ ক্লাস নির্বাচন করুন।")

    student_ids = request.POST.getlist('student_ids')
    if not student_ids:
        return HttpResponseBadRequest("অন্তত একজন পুরাতন শিক্ষার্থী নির্বাচন করুন।")

    old_students = list(Student.objects.filter(
        pk__in=student_ids,
        old_student_year__isnull=False,
    ).order_by('old_student_year', 'class_roll', 'full_name'))
    if not old_students:
        return HttpResponseBadRequest("কোনো বৈধ পুরাতন শিক্ষার্থী নির্বাচন করা হয়নি।")

    target_max_roll = Student.objects.filter(
        current_class=target_class,
        old_student_year__isnull=True,
    ).aggregate(max_roll=Max('class_roll'))['max_roll'] or 0

    with transaction.atomic():
        for student in old_students:
            previous_class = student.current_class
            previous_roll = student.class_roll
            target_max_roll += 1
            student.class_roll = target_max_roll
            student.current_class = target_class
            student.old_student_year = None
            student.save(update_fields=['class_roll', 'current_class', 'old_student_year'])
            StudentPromotionHistory.objects.create(
                student=student,
                from_class=previous_class,
                to_class=target_class,
                from_roll=previous_roll,
                to_roll=target_max_roll,
            )

    messages.success(
        request,
        f'{len(old_students)} জন পুরাতন শিক্ষার্থী ক্লাস {target_class}-এ ফিরিয়ে আনা হয়েছে।',
    )
    return redirect('myteacher:old_student_details')


@login_required
def id_cards_view(request):
    teacher = request.user.teacher
    is_head_teacher = is_head_or_admin(teacher, request.user)
    if not class_teacher_feature_allowed(teacher, request.user, 'can_print_id_cards'):
        return HttpResponseForbidden("ID card print permission denied.")
    class_teacher_classes = get_teacher_class_teacher_classes(teacher)
    viewable_classes = get_teacher_viewable_classes(teacher, request.user)

    selected_class = request.GET.get('class_level')
    if selected_class and selected_class not in viewable_classes:
        selected_class = None

    if not selected_class:
        if class_teacher_classes:
            selected_class = class_teacher_classes[0]
        elif viewable_classes:
            selected_class = viewable_classes[0]

    students = Student.objects.none()
    if selected_class:
        students = Student.objects.filter(
            current_class=selected_class,
            old_student_year__isnull=True,
            departure_status='active',
        ).order_by('class_roll')

    can_download = class_teacher_feature_allowed(
        teacher,
        request.user,
        'can_print_id_cards',
        selected_class,
    )
    current_year = datetime.date.today().year
    default_expiry_date = datetime.date(current_year, 12, 31)

    return render(request, 'myteacher/id_cards.html', {
        'teacher': teacher,
        'assigned_classes': viewable_classes,
        'selected_class': selected_class,
        'students': students,
        'can_download': can_download,
        'current_year': current_year,
        'default_expiry_date': default_expiry_date,
        'is_head_teacher': is_head_teacher,
    })


@login_required
def clear_student_records_view(request):
    teacher = request.user.teacher
    if not is_head_or_admin(teacher, request.user):
        return HttpResponseForbidden("আপনি এই অপারেশনটি করার অনুমোদিত নন।")

    cleared_count = 0
    if request.method == 'POST':
        student_ids = request.POST.getlist('student_ids[]')
        if student_ids:
            students = Student.objects.filter(id__in=student_ids)
            for student in students:
                if hasattr(student, 'saved_admit_cards'):
                    student.saved_admit_cards.all().delete()
                cleared_count += 1

        if cleared_count:
            messages.success(request, f'{cleared_count} জন ছাত্র/ছাত্রীর অ্যাডমিট কার্ড মুছে ফেলা হয়েছে।')
        else:
            messages.warning(request, 'কোনো ছাত্র/ছাত্রী নির্বাচন করা হয়নি বা মুছার মতো তথ্য পাওয়া যায়নি।')

        return redirect(request.META.get('HTTP_REFERER', reverse('myteacher:student_corner')))

    return HttpResponseForbidden("Invalid request method.")


def _get_annual_result_positions(class_level, exam_year):
    students = list(Student.objects.filter(current_class=class_level))
    result_by_student = {
        student.pk: {
            'student': student,
            'marks': [],
            'total_marks': Decimal('0.00'),
        }
        for student in students
    }

    finalized_subject_ids = _finalized_subject_ids_for_class(
        class_level,
        'Annual',
        exam_year,
    )
    class_subjects = list(Subject.objects.filter(
        class_level=class_level,
        pk__in=finalized_subject_ids,
        is_routine_only=False,
    ))
    marks = Mark.objects.filter(
        student__current_class=class_level,
        subject_id__in=finalized_subject_ids,
        exam_type='Annual',
        exam_year=exam_year,
        is_final=True,
    ).select_related('student', 'subject')
    for mark in marks:
        student = mark.student
        if mark.subject.is_religion_based and mark.subject.effective_religion != student.religion:
            continue
        if not mark.subject.is_available_for_student(student):
            continue

        result = result_by_student[student.pk]
        result['marks'].append(mark)
        result['total_marks'] += mark.total_mark

    ranked_groups = {}
    for result in result_by_student.values():
        result.update(_calculate_result_ranking_metrics(
            result['student'],
            result['marks'],
            class_subjects,
        ))
        group_key = result['student'].group or ''
        ranked_groups.setdefault(group_key, []).append(result)

    positions = {}
    for group_results in ranked_groups.values():
        group_results.sort(key=_result_ranking_key)
        previous_key = None
        position = 0
        for result in group_results:
            ranking_key = _result_ranking_key(result)
            if previous_key is None or ranking_key != previous_key:
                position += 1
                previous_key = ranking_key
            positions[result['student'].pk] = position

    return positions


@login_required
def student_promotion_view(request):
    teacher = request.user.teacher
    is_admin_or_head = is_head_or_admin(teacher, request.user)

    if not teacher.is_class_teacher and not is_admin_or_head:
        return HttpResponseForbidden("আপনি এই অপারেশনটি করার অনুমোদিত নন।")

    if is_admin_or_head:
        allowed_classes = [value for value, _ in Student.CLASS_CHOICES]
    else:
        if teacher.is_class_teacher and teacher.class_teacher_of:
            allowed_classes = [teacher.class_teacher_of]
        else:
            allowed_classes = get_teacher_allowed_classes(teacher)

    allowed_classes = sorted(set([c for c in allowed_classes if c]), key=lambda x: int(x))
    if not allowed_classes:
        return HttpResponseForbidden("আপনার কোনো ক্লাস প্রোমোশন করার অনুমোদিত নেই।")

    selected_class = request.GET.get('selected_class') or request.POST.get('selected_class')
    if selected_class and selected_class not in allowed_classes:
        return HttpResponseForbidden("আপনি এই ক্লাসের জন্য অনুমোদিত নন।")

    if not selected_class:
        selected_class = allowed_classes[0]

    graduation_year = datetime.date.today().year
    next_class = 'Old Student' if selected_class == '10' else CLASS_PROMOTION_MAP.get(selected_class)
    previous_class = CLASS_DEMOTION_MAP.get(selected_class)
    promotion_targets = [
        (value, label)
        for value, label in Student.CLASS_CHOICES
        if int(value) > int(selected_class)
    ]
    demotion_targets = [
        (value, label)
        for value, label in Student.CLASS_CHOICES
        if int(value) < int(selected_class)
    ]
    students = list(Student.objects.filter(
        current_class=selected_class,
        old_student_year__isnull=True,
        departure_status='active',
    ).order_by('class_roll'))
    annual_exam_year = Mark.objects.filter(
        student__current_class=selected_class,
        student__old_student_year__isnull=True,
        student__departure_status='active',
        exam_type='Annual',
        is_final=True,
    ).aggregate(latest_year=Max('exam_year'))['latest_year']
    automatic_roll_assignment = selected_class != '10' and annual_exam_year is not None
    annual_positions = {}
    if automatic_roll_assignment:
        annual_positions = _get_annual_result_positions(selected_class, annual_exam_year)
        for student in students:
            student.annual_position = annual_positions.get(student.pk)

        students.sort(key=lambda student: (
            (student.group or '') if selected_class == '9' else '',
            student.annual_position is None,
            student.annual_position or 0,
            student.class_roll,
            student.full_name.casefold(),
            student.pk,
        ))
    status = None
    status_type = None

    if request.method == 'POST':
        selected_class = request.POST.get('selected_class') or selected_class
        if selected_class not in allowed_classes:
            return HttpResponseForbidden("আপনি এই ক্লাসের জন্য অনুমোদিত নন।")

        next_class = 'Old Student' if selected_class == '10' else CLASS_PROMOTION_MAP.get(selected_class)
        previous_class = CLASS_DEMOTION_MAP.get(selected_class)
        selected_ids = request.POST.getlist('promote_student')
        action = request.POST.get('action', 'promote')
        promote_target_class = request.POST.get('promote_target_class')
        if action == 'promote' and promote_target_class and promote_target_class != next_class:
            action = 'promote_manual'
        promoted_count = 0
        moved_count = 0

        if action == 'demote':
            target_class = request.POST.get('demote_target_class')
            if not target_class:
                target_class = previous_class
            target_options = [
                value for value, _ in Student.CLASS_CHOICES
                if int(value) < int(selected_class)
            ]
            if target_class not in target_options:
                status = f"Class {selected_class} থেকে নির্বাচিত ক্লাসে ডিমোট করা যাবে না।"
                status_type = 'warning'
            elif not selected_ids:
                status = 'কমপক্ষে একজন ছাত্র নির্বাচন করুন ডিমোশন করার জন্য।'
                status_type = 'danger'
            else:
                selected_id_set = set(selected_ids)
                selected_students = [
                    student for student in students
                    if str(student.pk) in selected_id_set
                ]
                selected_students.sort(key=lambda student: (
                    student.class_roll,
                    student.full_name.casefold(),
                    student.pk,
                ))
                target_max_roll = Student.objects.filter(
                    current_class=target_class,
                    old_student_year__isnull=True,
                    departure_status='active',
                ).aggregate(max_roll=Max('class_roll'))['max_roll'] or 0
                with transaction.atomic():
                    for student in selected_students:
                        previous_class_value = student.current_class
                        previous_roll = student.class_roll
                        target_max_roll += 1
                        student.class_roll = target_max_roll
                        student.current_class = target_class
                        student.save(update_fields=['class_roll', 'current_class'])
                        StudentPromotionHistory.objects.create(
                            student=student,
                            from_class=previous_class_value,
                            to_class=target_class,
                            from_roll=previous_roll,
                            to_roll=target_max_roll,
                        )
                        moved_count += 1

                status = f'{moved_count} জন ছাত্র/ছাত্রী ক্লাস {target_class} এ ডিমোট হয়েছে।'
                status_type = 'success'
        elif action == 'promote_manual':
            target_class = request.POST.get('promote_target_class')
            target_options = [
                value for value, _ in Student.CLASS_CHOICES
                if int(value) > int(selected_class)
            ]
            if selected_class == '10':
                status = 'Class 10-এর ছাত্রকে manual promotion করা যাবে না।'
                status_type = 'warning'
            elif target_class not in target_options:
                status = 'বৈধ destination class নির্বাচন করুন।'
                status_type = 'danger'
            elif not selected_ids:
                status = 'কমপক্ষে একজন ছাত্র নির্বাচন করুন প্রোমোশন করার জন্য।'
                status_type = 'danger'
            else:
                selected_id_set = set(selected_ids)
                selected_students = [
                    student for student in students
                    if str(student.pk) in selected_id_set
                ]
                selected_students.sort(key=lambda student: (
                    student.class_roll,
                    student.full_name.casefold(),
                    student.pk,
                ))
                target_max_roll = Student.objects.filter(
                    current_class=target_class,
                    old_student_year__isnull=True,
                    departure_status='active',
                ).aggregate(max_roll=Max('class_roll'))['max_roll'] or 0
                with transaction.atomic():
                    for student in selected_students:
                        target_max_roll += 1
                        previous_class_value = student.current_class
                        previous_roll = student.class_roll
                        student.class_roll = target_max_roll
                        student.current_class = target_class
                        student.save(update_fields=['class_roll', 'current_class'])
                        StudentPromotionHistory.objects.create(
                            student=student,
                            from_class=previous_class_value,
                            to_class=target_class,
                            from_roll=previous_roll,
                            to_roll=target_max_roll,
                        )
                        promoted_count += 1
                status = f'{promoted_count} জন ছাত্র/ছাত্রী ক্লাস {target_class} এ প্রোমোট হয়েছে।'
                status_type = 'success'
        elif not next_class:
            status = f"Class {selected_class} থেকে আর কোন ক্লাসে প্রোমোট করা যাবে না।"
            status_type = 'warning'
        elif not selected_ids:
            status = 'কমপক্ষে একজন ছাত্র নির্বাচন করুন প্রোমোশন করার জন্য।'
            status_type = 'danger'
        elif automatic_roll_assignment:
            selected_id_set = set(selected_ids)
            selected_students = [
                student for student in students
                if str(student.pk) in selected_id_set
            ]
            selected_students.sort(key=lambda student: (
                (student.group or '') if selected_class == '9' else '',
                annual_positions.get(student.pk) is None,
                annual_positions.get(student.pk) or 0,
                student.class_roll,
                student.full_name.casefold(),
                student.pk,
            ))
            group_rolls = {}
            with transaction.atomic():
                for student in selected_students:
                    group_key = (student.group or '') if selected_class == '9' else ''
                    group_rolls[group_key] = group_rolls.get(group_key, 0) + 1
                    previous_roll = student.class_roll
                    student.class_roll = group_rolls[group_key]
                    student.current_class = next_class
                    student.save(update_fields=['class_roll', 'current_class'])
                    StudentPromotionHistory.objects.create(
                        student=student,
                        from_class=selected_class,
                        to_class=next_class,
                        from_roll=previous_roll,
                        to_roll=student.class_roll,
                    )
                    promoted_count += 1
        else:
            for student_id in selected_ids:
                student = Student.objects.filter(
                    id=student_id,
                    current_class=selected_class,
                    old_student_year__isnull=True,
                    departure_status='active',
                ).first()
                if not student:
                    continue

                roll_value = request.POST.get(f'roll_{student.id}')
                if roll_value:
                    try:
                        student.class_roll = int(roll_value)
                    except (ValueError, TypeError):
                        pass

                if selected_class == '10':
                    student.old_student_year = graduation_year
                else:
                    student.current_class = next_class
                student.save()
                promoted_count += 1

        if action in ('demote', 'promote_manual'):
            pass
        elif promoted_count:
            if selected_class == '10':
                status = f'{promoted_count} জন ছাত্র/ছাত্রী {graduation_year} সালের পুরাতন শিক্ষার্থী হিসেবে সংরক্ষিত হয়েছে।'
            elif automatic_roll_assignment:
                status = f'{promoted_count} জন ছাত্র/ছাত্রী Annual Exam-এর position অনুযায়ী নতুন roll সহ ক্লাস {next_class} এ প্রোমোট হয়েছে।'
            else:
                status = f'{promoted_count} জন ছাত্র/ছাত্রী এখন ক্লাস {next_class} এ প্রোমোট হয়েছে।'
            status_type = 'success'
        else:
            status = 'কোন ছাত্র/ছাত্রী প্রোমোট হয়নি।'
            status_type = 'warning'

        return redirect(f"{reverse('myteacher:student_promotion')}?selected_class={selected_class}")

    return render(request, 'myteacher/student_promotion.html', {
        'teacher': teacher,
        'students': students,
        'current_class': selected_class,
        'next_class': next_class,
        'status': status,
        'status_type': status_type,
        'promotion_classes': Student.CLASS_CHOICES,
        'allowed_classes': allowed_classes,
        'selected_class': selected_class,
        'graduation_year': graduation_year,
        'annual_exam_year': annual_exam_year,
        'automatic_roll_assignment': automatic_roll_assignment,
        'previous_class': previous_class,
        'promotion_targets': promotion_targets,
        'demotion_targets': demotion_targets,
    })


@login_required
def seat_plan_view(request):
    teacher = request.user.teacher
    assigned_class = teacher.class_teacher_of if teacher.is_class_teacher else None
    students = Student.objects.filter(
        current_class=assigned_class,
        old_student_year__isnull=True,
        departure_status='active',
    ).order_by('class_roll') if assigned_class else None
    return render(request, 'myteacher/seat_plan.html', {
        'teacher': teacher,
        'assigned_class': assigned_class,
        'students': students,
    })


def is_head_or_admin(teacher, user):
    return user.is_superuser or bool(
        teacher and teacher.designation in ['Headmaster', 'Assistant Headmaster']
    )


def can_manage_all_class_subject_marks(teacher, user):
    if is_head_or_admin(teacher, user):
        return True
    return bool(
        teacher
        and teacher.is_class_teacher
        and get_class_teacher_assigned_classes(teacher)
        and getattr(teacher, 'can_manage_all_class_subject_marks', False)
    )


def get_class_teacher_assigned_classes(teacher):
    if not teacher or not teacher.is_class_teacher:
        return []
    assigned_classes = set(
        TeacherClassAssignment.objects.filter(teacher=teacher).values_list(
            'class_level',
            flat=True,
        )
    )
    if teacher.class_teacher_of:
        assigned_classes.add(teacher.class_teacher_of)
    return sorted(assigned_classes, key=int)


def get_mark_control_exam_choices(class_level):
    if class_level == '10':
        return (
            ('Pretest', 'Pre-test Examination'),
            ('Test', 'Test Examination'),
        )
    if class_level in ('6', '7', '8', '9'):
        return (
            ('Half Yearly', 'Half Yearly Examination'),
            ('Annual', 'Annual Examination'),
        )
    return ()


def class_teacher_feature_allowed(teacher, user, feature_name, selected_class=None):
    if is_head_or_admin(teacher, user):
        return True
    assigned_classes = get_class_teacher_assigned_classes(teacher)
    if not assigned_classes:
        return False
    if selected_class and selected_class not in assigned_classes:
        return False
    return bool(getattr(teacher, feature_name, False))


def can_access_departure_management(teacher, user):
    if user.is_superuser or (teacher and teacher.designation == 'Headmaster'):
        return True
    return bool(
        teacher
        and teacher.is_class_teacher
        and teacher.can_manage_student_departures
        and get_class_teacher_assigned_classes(teacher)
    )


def get_teacher_allowed_classes(teacher):
    return list(set(list(TeacherClassAssignment.objects.filter(teacher=teacher).values_list('class_level', flat=True)) + list(TeacherSubjectAssignment.objects.filter(teacher=teacher, subject__is_routine_only=False).values_list('subject__class_level', flat=True))))


def get_teacher_class_teacher_classes(teacher):
    assigned_classes = list(set(list(TeacherClassAssignment.objects.filter(teacher=teacher).values_list('class_level', flat=True)) + list(TeacherSubjectAssignment.objects.filter(teacher=teacher, subject__is_routine_only=False).values_list('subject__class_level', flat=True))))
    if not assigned_classes and teacher.is_class_teacher and teacher.class_teacher_of:
        assigned_classes = [teacher.class_teacher_of]
    return assigned_classes


def get_teacher_own_class_teacher_classes(teacher):
    return get_class_teacher_assigned_classes(teacher)


def get_teacher_viewable_classes(teacher, user):
    if is_head_or_admin(teacher, user):
        return list(Student.objects.order_by('current_class').values_list('current_class', flat=True).distinct())

    allowed_classes = get_teacher_allowed_classes(teacher)
    class_teacher_classes = get_teacher_class_teacher_classes(teacher)
    if class_teacher_classes:
        for c in class_teacher_classes:
            if c not in allowed_classes:
                allowed_classes.append(c)
    return allowed_classes


def _finalized_subject_ids_for_class(class_level, exam_type, exam_year=None):
    final_marks = Mark.objects.filter(
        subject__class_level=class_level,
        exam_type=exam_type,
        is_final=True,
    )
    if exam_year is not None:
        try:
            final_marks = final_marks.filter(exam_year=int(exam_year))
        except (TypeError, ValueError):
            return set()
    return set(final_marks.values_list('subject_id', flat=True).distinct())


def _get_combined_language_paper_key(subject):
    subject_name = subject.subject_name.strip().lower()
    subject_type = subject.subject_type
    if subject_type in ('1', '2'):
        if 'bangla' in subject_name:
            return 'bangla'
        if 'english' in subject_name:
            return 'english'
    return None


def _calculate_result_ranking_metrics(student, marks, class_subjects, result_class=None):
    completed_marks = list(marks)
    has_marks = bool(completed_marks)
    entered_subject_ids = {mark.subject_id for mark in completed_marks}
    for subject in class_subjects:
        if (
            subject.pk not in entered_subject_ids
            and (not subject.is_religion_based or subject.effective_religion == student.religion)
            and subject.is_available_for_student(student)
        ):
            completed_marks.append(SimpleNamespace(
                subject=subject,
                subject_id=subject.pk,
                total_mark=Decimal('0.00'),
            ))

    grouped_marks = {}
    compulsory_gpa_total = Decimal('0.00')
    optional_benefit = Decimal('0.00')
    compulsory_subject_count = 0
    fail_count = 0

    def add_compulsory_result(grade, gpa):
        nonlocal compulsory_gpa_total, compulsory_subject_count, fail_count
        gpa_value = Decimal(str(gpa))
        compulsory_gpa_total += gpa_value
        compulsory_subject_count += 1
        if grade == 'F':
            fail_count += 1

    for mark in completed_marks:
        subject_type = mark.subject.subject_type
        subject_name = mark.subject.subject_name.strip().lower()
        if subject_type == '4':
            full_mark = mark.subject.full_mark_value
            percentage = (
                mark.total_mark / full_mark * Decimal('100.00')
                if full_mark else Decimal('0.00')
            )
            grade, gpa = calculate_grade_and_gpa(percentage)
            gpa_value = Decimal(str(gpa))
            if grade != 'F' and gpa_value > Decimal('2.00'):
                optional_benefit += gpa_value - Decimal('2.00')
            continue

        combined_key = _get_combined_language_paper_key(mark.subject)
        if combined_key:
            grouped_marks.setdefault(combined_key, []).append(mark)
            continue

        full_mark = mark.subject.full_mark_value
        percentage = (
            mark.total_mark / full_mark * Decimal('100.00')
            if full_mark else Decimal('0.00')
        )
        grade, gpa = calculate_grade_and_gpa(percentage)
        add_compulsory_result(grade, gpa)

    for grouped in grouped_marks.values():
        if len(grouped) > 1:
            full_mark = sum(mark.subject.full_mark_value for mark in grouped)
            total_mark = sum(mark.total_mark for mark in grouped)
        else:
            full_mark = grouped[0].subject.full_mark_value
            total_mark = grouped[0].total_mark
        percentage = (
            total_mark / full_mark * Decimal('100.00')
            if full_mark else Decimal('0.00')
        )
        grade, gpa = calculate_grade_and_gpa(percentage)
        add_compulsory_result(grade, gpa)

    if fail_count or not has_marks:
        overall_gpa = Decimal('0.00')
        result_status = 'Fail'
    else:
        result_status = 'Pass'
        if str(result_class or student.current_class) in ('9', '10') and compulsory_subject_count:
            gpa_total = compulsory_gpa_total + optional_benefit
        else:
            gpa_total = compulsory_gpa_total
        overall_gpa = (
            min(gpa_total / compulsory_subject_count, Decimal('5.00')).quantize(Decimal('0.00'))
            if compulsory_subject_count else Decimal('0.00')
        )

    return {
        'result_status': result_status,
        'overall_gpa': overall_gpa,
        'failed_subject_count': fail_count,
    }


def _result_ranking_key(result):
    try:
        overall_gpa = Decimal(str(result.get('overall_gpa') or '0'))
    except (InvalidOperation, TypeError, ValueError):
        overall_gpa = Decimal('0.00')
    try:
        total_marks = Decimal(str(result.get('total_marks') or '0'))
    except (InvalidOperation, TypeError, ValueError):
        total_marks = Decimal('0.00')

    if result.get('result_status') == 'Pass':
        return (
            0,
            0,
            -overall_gpa,
            -total_marks,
        )

    failed_subject_count = int(result.get('failed_subject_count') or 0)
    return (
        1,
        failed_subject_count,
        -total_marks,
        -overall_gpa,
    )


def _manual_ranking_candidates(class_level, exam_type, exam_year):
    exam_labels = [
        label
        for label in ('Half Yearly', 'Annual Exam', 'Pre Test Exam', 'Test Exam')
        if _manual_asr_mark_exam_type(label) == exam_type
    ]
    candidates = []
    batches = ManualASRBatch.objects.filter(
        action='result',
        compare_database_ranking=True,
        class_level=str(class_level),
        exam_year=int(exam_year),
        exam_type__in=exam_labels,
    ).prefetch_related('students')
    for batch in batches:
        for entry in batch.students.all():
            snapshot = entry.result_snapshot
            if (
                not snapshot
                or not snapshot.get('has_marks_entered', True)
                or not _has_nonzero_result_marks(snapshot)
            ):
                continue
            candidate_student = SimpleNamespace(
                pk=None,
                full_name=entry.full_name,
                class_roll=entry.roll_no,
                current_class=batch.class_level,
                group=entry.group,
                manual_asr=True,
            )
            candidates.append({
                'student': candidate_student,
                'total_marks': Decimal(str(snapshot.get('total_marks') or '0')),
                'overall_gpa': Decimal(str(snapshot.get('overall_gpa') or '0')),
                'result_status': snapshot.get('result_status') or 'Fail',
                'failed_subject_count': int(snapshot.get('failed_subject_count') or 0),
                'has_marks': True,
            })
    return candidates


def get_student_result_summary(student, exam_type, exam_year=None):
    marks = Mark.objects.filter(
        student=student,
        exam_type=exam_type,
        is_final=True,
    ).select_related('subject').order_by('subject__subject_name')
    if exam_year is not None:
        try:
            exam_year = int(exam_year)
            marks = marks.filter(exam_year=exam_year)
        except (TypeError, ValueError):
            pass

    mark_list = list(marks)
    historical_class_levels = {
        str(mark.subject.class_level)
        for mark in mark_list
        if mark.subject.class_level
    }
    result_class = (
        next(iter(historical_class_levels))
        if len(historical_class_levels) == 1
        else str(student.current_class)
    )

    finalized_subject_ids = _finalized_subject_ids_for_class(
        result_class,
        exam_type,
        exam_year,
    )
    marks = marks.filter(subject_id__in=finalized_subject_ids)

    filtered_marks = []
    for mark in marks:
        if mark.subject.is_religion_based and mark.subject.effective_religion != mark.student.religion:
            continue
        if not mark.subject.is_available_for_student(mark.student):
            continue
        filtered_marks.append(mark)
    marks = filtered_marks
    class_subjects = list(Subject.objects.filter(
        class_level=result_class,
        pk__in=finalized_subject_ids,
        is_routine_only=False,
    ).order_by('subject_name'))

    def available_subjects_for(candidate_student):
        return [
            subject for subject in class_subjects
            if (
                (not subject.is_religion_based
                 or subject.effective_religion == candidate_student.religion)
                and subject.is_available_for_student(candidate_student)
            )
        ]

    def include_unentered_subjects(candidate_student, candidate_marks):
        if not candidate_marks:
            return candidate_marks
        entered_subject_ids = {mark.subject_id for mark in candidate_marks}
        completed_marks = list(candidate_marks)
        for subject in available_subjects_for(candidate_student):
            if subject.pk not in entered_subject_ids:
                completed_marks.append(SimpleNamespace(
                    subject=subject,
                    subjective_mark=Decimal('0.00'),
                    objective_mark=Decimal('0.00'),
                    class_test_mark=Decimal('0.00'),
                    practical_mark=Decimal('0.00'),
                    total_mark=Decimal('0.00'),
                    subject_id=subject.pk,
                ))
        return sorted(completed_marks, key=lambda mark: mark.subject.subject_name)

    entered_marks = marks
    marks = include_unentered_subjects(student, marks)
    subject_results = []
    total_marks = Decimal('0.00')
    total_possible_marks = Decimal('0.00')
    total_gpa = Decimal('0.00')
    compulsory_gpa_total = Decimal('0.00')
    subject_count = 0
    compulsory_subject_count = 0
    fail_count = 0
    optional_benefit = Decimal('0.00')
    routine_codes = {}

    def get_subject_code(subject_name, subject_obj=None, subject_type=None):
        cache_key = (subject_name or '', subject_type or '', getattr(subject_obj, 'pk', None))
        if cache_key in routine_codes:
            return routine_codes[cache_key]

        code = ''
        if subject_obj is not None and getattr(subject_obj, 'subject_code', ''):
            code = subject_obj.subject_code
        elif subject_name:
            code = ExamRoutine.objects.filter(
                class_name=student.current_class,
                exam_type=exam_type,
                exam_year=exam_year,
                subject_name__iexact=subject_name
            ).values_list('subject_code', flat=True).first() or ''

        routine_codes[cache_key] = code
        return code

    def add_paper_label(subject_name, label):
        if label and not subject_name.lower().endswith(f' {label.lower()}'):
            return f'{subject_name} {label}'
        return subject_name

    # Group Bangla/English papers into one combined subject grade
    grouped_marks = {}
    for mark in marks:
        subject_type = mark.subject.subject_type
        lower_name = mark.subject.subject_name.strip().lower()

        if subject_type == '4':
            obtained = mark.total_mark
            subject_max = mark.subject.full_mark_value
            percentage = (obtained / subject_max * Decimal('100.00')) if subject_max else Decimal('0.00')
            grade, gpa = calculate_grade_and_gpa(percentage)
            try:
                gpa_value = Decimal(str(gpa))
            except Exception:
                gpa_value = Decimal('0.00')

            if percentage >= Decimal('33.00') and grade != 'F' and gpa_value > Decimal('2.00'):
                benefit = gpa_value - Decimal('2.00')
            else:
                benefit = Decimal('0.00')
            optional_benefit += benefit
            total_gpa += Decimal(gpa)

            subject_type_label = '4th'
            subject_name = f"{mark.subject.subject_name} ({subject_type_label} Subject)"

            subject_results.append({
                'subject_name': subject_name,
                'subject_code': get_subject_code(mark.subject.subject_name, mark.subject, mark.subject.subject_type),
                'subject_type': mark.subject.get_subject_type_display() if hasattr(mark.subject, 'get_subject_type_display') else mark.subject.subject_type,
                'has_practical': mark.subject.has_practical,
                'objective_mark': mark.objective_mark,
                'subjective_mark': mark.subjective_mark,
                'class_test_mark': mark.class_test_mark,
                'practical_mark': mark.practical_mark or Decimal('0.00'),
                'total_mark': obtained,
                'full_mark': subject_max,
                'grade': grade,
                'gpa': gpa,
                'group_rowspan': 1,
                'show_combined': True,
                'optional': True,
                'benefit': benefit.quantize(Decimal('0.00')),
            })
            total_marks += obtained
            total_possible_marks += subject_max
            subject_count += 1
            continue

        combined_key = _get_combined_language_paper_key(mark.subject)
        is_combined_subject = combined_key is not None

        if is_combined_subject:
            grouped_marks.setdefault(combined_key, []).append(mark)
        else:
            obtained = mark.total_mark
            subject_max = mark.subject.full_mark_value
            percentage = (obtained / subject_max * Decimal('100.00')) if subject_max else Decimal('0.00')
            grade, gpa = calculate_grade_and_gpa(percentage)
            subject_type_label = None
            if subject_type == '1':
                subject_type_label = '1st'
            elif subject_type == '2':
                subject_type_label = '2nd'
            elif subject_type == '4':
                subject_type_label = '4th'
            subject_name = mark.subject.subject_name
            if subject_type_label and subject_type != '4':
                subject_name = add_paper_label(subject_name, subject_type_label)

            subject_results.append({
                'subject_name': subject_name,
                'subject_code': get_subject_code(mark.subject.subject_name, mark.subject, mark.subject.subject_type),
                'subject_type': mark.subject.get_subject_type_display() if hasattr(mark.subject, 'get_subject_type_display') else mark.subject.subject_type,
                'has_practical': mark.subject.has_practical,
                'objective_mark': mark.objective_mark,
                'subjective_mark': mark.subjective_mark,
                'class_test_mark': mark.class_test_mark,
                'practical_mark': mark.practical_mark or Decimal('0.00'),
                'total_mark': obtained,
                'full_mark': subject_max,
                'grade': grade,
                'gpa': gpa,
                'group_rowspan': 1,
                'show_combined': True,
            })
            total_marks += obtained
            total_possible_marks += subject_max
            total_gpa += Decimal(gpa)
            compulsory_gpa_total += Decimal(gpa)
            subject_count += 1
            compulsory_subject_count += 1
            if mark.subject.subject_type != '4' and grade == 'F':
                fail_count += 1

    for lower_name, grouped in grouped_marks.items():
        if len(grouped) > 1:
            grouped.sort(key=lambda m: m.subject.subject_type)
            combined_full_mark = sum(m.subject.full_mark_value for m in grouped)
            combined_total_mark = sum(m.total_mark for m in grouped)
            combined_percentage = (combined_total_mark / combined_full_mark * Decimal('100.00')) if combined_full_mark else Decimal('0.00')
            combined_grade, combined_gpa = calculate_grade_and_gpa(combined_percentage)

            for index, mark in enumerate(grouped):
                subject_type_label = '1st' if mark.subject.subject_type == '1' else '2nd' if mark.subject.subject_type == '2' else ''
                subject_name = add_paper_label(mark.subject.subject_name, subject_type_label)

                row = {
                    'subject_name': subject_name,
                    'subject_code': get_subject_code(mark.subject.subject_name, mark.subject, mark.subject.subject_type),
                    'subject_type': mark.subject.get_subject_type_display() if hasattr(mark.subject, 'get_subject_type_display') else mark.subject.subject_type,
                    'has_practical': mark.subject.has_practical,
                    'objective_mark': mark.objective_mark,
                    'subjective_mark': mark.subjective_mark,
                    'class_test_mark': mark.class_test_mark,
                    'practical_mark': mark.practical_mark or Decimal('0.00'),
                    'total_mark': mark.total_mark,
                    'full_mark': mark.subject.full_mark_value,
                    'group_rowspan': len(grouped),
                    'show_combined': index == 0,
                    'combined_grade': combined_grade,
                    'grade': combined_grade,
                }

                if index == 0:
                    row.update({
                        'combined_total_mark': combined_total_mark,
                        'combined_gpa': combined_gpa,
                        'combined_percentage': combined_percentage.quantize(Decimal('0.00')),
                        'gpa': combined_gpa,
                        'grade': combined_grade,
                    })
                    total_gpa += Decimal(combined_gpa)
                    compulsory_gpa_total += Decimal(combined_gpa)
                    subject_count += 1
                    compulsory_subject_count += 1
                    if mark.subject.subject_type != '4' and combined_grade == 'F':
                        fail_count += 1
                subject_results.append(row)
                total_marks += mark.total_mark
                total_possible_marks += mark.subject.full_mark_value
        else:
            mark = grouped[0]
            obtained = mark.total_mark
            subject_max = mark.subject.full_mark_value
            percentage = (obtained / subject_max * Decimal('100.00')) if subject_max else Decimal('0.00')
            grade, gpa = calculate_grade_and_gpa(percentage)
            subject_type = mark.subject.subject_type
            subject_type_label = None
            if subject_type == '1':
                subject_type_label = '1st'
            elif subject_type == '2':
                subject_type_label = '2nd'
            subject_name = mark.subject.subject_name
            if subject_type_label:
                subject_name = add_paper_label(subject_name, subject_type_label)

            subject_results.append({
                'subject_name': subject_name,
                'subject_code': get_subject_code(mark.subject.subject_name, mark.subject, mark.subject.subject_type),
                'subject_type': mark.subject.get_subject_type_display() if hasattr(mark.subject, 'get_subject_type_display') else mark.subject.subject_type,
                'has_practical': mark.subject.has_practical,
                'objective_mark': mark.objective_mark,
                'subjective_mark': mark.subjective_mark,
                'class_test_mark': mark.class_test_mark,
                'practical_mark': mark.practical_mark or Decimal('0.00'),
                'total_mark': obtained,
                'full_mark': subject_max,
                'grade': grade,
                'gpa': gpa,
                'group_rowspan': 1,
                'show_combined': True,
                'combined_total_mark': obtained,
                'combined_gpa': gpa,
                'combined_grade': grade,
                'combined_percentage': percentage.quantize(Decimal('0.00')),
            })
            total_marks += obtained
            total_possible_marks += subject_max
            total_gpa += Decimal(gpa)
            compulsory_gpa_total += Decimal(gpa)
            subject_count += 1
            compulsory_subject_count += 1
            if mark.subject.subject_type != '4' and grade == 'F':
                fail_count += 1

    subject_results.sort(key=lambda entry: (
        0 if entry['subject_name'].lower().startswith('bangla 1st') else
        1 if entry['subject_name'].lower().startswith('bangla 2nd') else
        2 if entry['subject_name'].lower().startswith('english 1st') else
        3 if entry['subject_name'].lower().startswith('english 2nd') else
        10,
        entry['subject_name'].lower()
    ))

    if subject_count > 0 and total_possible_marks > 0:
        average_mark = total_marks / subject_count
        overall_percentage = (total_marks / total_possible_marks * Decimal('100.00'))
        if str(student.current_class) in ('9', '10') and compulsory_subject_count:
            average_gpa = min(
                (compulsory_gpa_total + optional_benefit) / compulsory_subject_count,
                Decimal('5.00'),
            ).quantize(Decimal('0.00'))
        else:
            average_gpa = (
                compulsory_gpa_total / compulsory_subject_count
            ).quantize(Decimal('0.00')) if compulsory_subject_count else Decimal('0.00')

        # Only compulsory subjects determine pass/fail. If any compulsory subject failed, overall is Fail.
        if fail_count > 0:
            average_gpa = Decimal('0.00')
            overall_grade = 'F'
            overall_gpa = Decimal('0.00')
        else:
            overall_gpa = average_gpa
            overall_grade = calculate_grade_from_gpa(overall_gpa)

        result_status = 'Pass' if fail_count == 0 else 'Fail'
    else:
        average_mark = Decimal('0.00')
        average_gpa = Decimal('0.00')
        overall_grade = '-'
        overall_gpa = '0.00'
        overall_percentage = Decimal('0.00')
        result_status = 'Incomplete'

    def get_total_marks_for_candidate(candidate_student):
        if not finalized_subject_ids:
            return Decimal('0.00'), False, []

        candidate_marks = Mark.objects.filter(
            student=candidate_student,
            subject_id__in=finalized_subject_ids,
            exam_type=exam_type,
            is_final=True,
        ).select_related('subject').order_by('subject__subject_name')
        if exam_year is not None:
            try:
                candidate_marks = candidate_marks.filter(exam_year=int(exam_year))
            except (TypeError, ValueError):
                pass

        filtered_candidate_marks = []
        for mark in candidate_marks:
            if mark.subject.is_religion_based and mark.subject.effective_religion != candidate_student.religion:
                continue
            if not mark.subject.is_available_for_student(candidate_student):
                continue
            filtered_candidate_marks.append(mark)

        candidate_total = Decimal('0.00')
        for mark in filtered_candidate_marks:
            candidate_total += mark.total_mark
        return candidate_total, bool(filtered_candidate_marks), filtered_candidate_marks

    def get_ordinal_suffix(value):
        if value is None:
            return '-'
        if 10 <= value % 100 <= 20:
            suffix = 'th'
        else:
            suffix = {1: 'st', 2: 'nd', 3: 'rd'}.get(value % 10, 'th')
        return f'{value}{suffix}'

    group_value = student.group if student.group else None
    ranked_marks = Mark.objects.filter(
        subject_id__in=finalized_subject_ids,
        exam_type=exam_type,
        is_final=True,
    )
    if exam_year is not None:
        ranked_marks = ranked_marks.filter(exam_year=exam_year)
    ranked_student_ids = ranked_marks.values_list('student_id', flat=True).distinct()
    ranked_students = Student.objects.filter(pk__in=ranked_student_ids)
    if group_value is not None:
        ranked_students = ranked_students.filter(group=group_value)
    else:
        ranked_students = ranked_students.filter(Q(group__isnull=True) | Q(group=''))

    ranked_results = []
    for candidate_student in ranked_students:
        candidate_total_marks, candidate_has_marks, candidate_marks = get_total_marks_for_candidate(
            candidate_student
        )
        if not candidate_has_marks:
            continue
        candidate_metrics = _calculate_result_ranking_metrics(
            candidate_student,
            candidate_marks,
            class_subjects,
            result_class,
        )
        ranked_results.append({
            'student': candidate_student,
            'total_marks': candidate_total_marks,
            **candidate_metrics,
            'has_marks': candidate_has_marks,
        })

    for manual_candidate in _manual_ranking_candidates(
        student.current_class,
        exam_type,
        exam_year,
    ):
        manual_student = manual_candidate['student']
        manual_group = manual_student.group or None
        if group_value is not None:
            if manual_group != group_value:
                continue
        elif manual_group:
            continue
        ranked_results.append(manual_candidate)

    ranked_results.sort(key=_result_ranking_key)

    highest_total_mark_in_class = max((entry['total_marks'] for entry in ranked_results), default=Decimal('0.00'))
    highest_scorers = [
        {
            'full_name': entry['student'].full_name,
            'class_roll': entry['student'].class_roll,
        }
        for entry in ranked_results
        if entry['has_marks'] and entry['total_marks'] == highest_total_mark_in_class
    ]
    position = None
    previous_key = None
    current_position = 0
    for entry in ranked_results:
        ranking_key = _result_ranking_key(entry)
        if previous_key is None or ranking_key != previous_key:
            current_position += 1
            previous_key = ranking_key

        if entry['student'].pk == student.pk:
            position = current_position
            break

    result_data = {
        'student': student,
        'result_class': result_class,
        'marks': subject_results,
        'subject_count': subject_count,
        'total_marks': total_marks,
        'total_possible_marks': total_possible_marks,
        'percentage': overall_percentage.quantize(Decimal('0.00')) if subject_count and total_possible_marks > 0 else Decimal('0.00'),
        'average_mark': average_mark.quantize(Decimal('0.00')) if subject_count else average_mark,
        'average_gpa': average_gpa,
        'overall_gpa': overall_gpa,
        'overall_grade': overall_grade,
        'optional_benefit': optional_benefit.quantize(Decimal('0.00')),
        'result_status': result_status,
        'failed_subject_count': fail_count,
        'has_marks': subject_count > 0,
        'position': position,
        'position_display': get_ordinal_suffix(position) if position else '-',
        'highest_total_mark_in_class': highest_total_mark_in_class,
        'highest_scorers': highest_scorers,
        'highest_total_scope': (
            f"Class {result_class}"
            + (f" · {group_value} group" if group_value else '')
        ),
        'hide_class_ranking': False,
    }
    return result_data


def _get_jsc_historical_roll(student, exam_year):
    roll_snapshot = Mark.objects.filter(
        student=student,
        exam_type='Annual',
        exam_year=exam_year,
        is_final=True,
        subject__class_level='8',
        student_roll_snapshot__isnull=False,
    ).values_list('student_roll_snapshot', flat=True).first()
    if roll_snapshot is not None:
        return roll_snapshot

    promotion = student.promotion_history.filter(
        from_class='8',
        from_roll__isnull=False,
    ).order_by('-promoted_at').first()
    if promotion:
        return promotion.from_roll

    for batch in ManualASRBatch.objects.filter(
        action='result',
        class_level='8',
        exam_year=exam_year,
    ).order_by('-created_at'):
        entry = batch.students.filter(
            student_id__iexact=student.student_id,
        ).exclude(roll_no='').first()
        if entry:
            return entry.roll_no
        entry = batch.students.filter(
            full_name__iexact=student.full_name,
        ).exclude(roll_no='').first()
        if entry:
            return entry.roll_no

    return student.class_roll


@login_required
def jsc_certificate_view(request):
    teacher = getattr(request.user, 'teacher', None)
    if not is_head_or_admin(teacher, request.user):
        return HttpResponseForbidden("Only headmaster or assistant headmaster can generate JSC certificates.")

    annual_class_eight_marks = Mark.objects.filter(
        exam_type='Annual',
        is_final=True,
        subject__class_level='8',
        subject__is_routine_only=False,
    )
    exam_years = list(
        annual_class_eight_marks.values_list('exam_year', flat=True)
        .distinct()
        .order_by('-exam_year')
    )

    requested_year = request.GET.get('exam_year')
    try:
        requested_year = int(requested_year) if requested_year else None
    except (TypeError, ValueError):
        requested_year = None
    selected_year = requested_year if requested_year in exam_years else (exam_years[0] if exam_years else None)

    students = Student.objects.none()
    if selected_year is not None:
        student_ids = annual_class_eight_marks.filter(
            exam_year=selected_year,
        ).values_list('student_id', flat=True).distinct()
        certificate_students = []
        for student in Student.objects.filter(pk__in=student_ids).order_by('class_roll', 'full_name'):
            result_data = get_student_result_summary(student, 'Annual', selected_year)
            if result_data['has_marks']:
                certificate_students.append(student)
        students = certificate_students

    return render(request, 'myteacher/jsc_certificate.html', {
        'exam_years': exam_years,
        'selected_year': selected_year,
        'students': students,
    })


@login_required
def jsc_certificate_print_view(request, student_id):
    teacher = getattr(request.user, 'teacher', None)
    if not is_head_or_admin(teacher, request.user):
        return HttpResponseForbidden("Only headmaster or assistant headmaster can generate JSC certificates.")

    try:
        exam_year = int(request.GET.get('exam_year', ''))
    except (TypeError, ValueError) as exc:
        raise Http404 from exc

    student = get_object_or_404(Student, pk=student_id)
    has_annual_marks = Mark.objects.filter(
        student=student,
        exam_type='Annual',
        exam_year=exam_year,
        is_final=True,
        subject__class_level='8',
        subject__is_routine_only=False,
    ).exists()
    if not has_annual_marks:
        raise Http404

    result_data = get_student_result_summary(student, 'Annual', exam_year)
    if not result_data['has_marks']:
        raise Http404

    return render(request, 'myteacher/jsc_certificate.html', {
        'student': student,
        'result_data': result_data,
        'exam_year': exam_year,
        'jsc_historical_roll': _get_jsc_historical_roll(student, exam_year),
        'certificate_number': f"JSC-{exam_year}-{student.student_id or student.pk}",
        'generated_on': timezone.localdate(),
    })


@login_required
def jsc_certificate_bulk_print_view(request):
    teacher = getattr(request.user, 'teacher', None)
    if not is_head_or_admin(teacher, request.user):
        return HttpResponseForbidden("Only headmaster or assistant headmaster can generate JSC certificates.")

    try:
        exam_year = int(request.GET.get('exam_year', ''))
    except (TypeError, ValueError) as exc:
        raise Http404 from exc

    student_ids = request.GET.getlist('student_ids')
    if not student_ids:
        raise Http404

    certificates = []
    students = Student.objects.filter(
        pk__in=student_ids,
    ).order_by('class_roll', 'full_name')

    for student in students:
        has_annual_marks = Mark.objects.filter(
            student=student,
            exam_type='Annual',
            exam_year=exam_year,
            is_final=True,
            subject__class_level='8',
            subject__is_routine_only=False,
        ).exists()
        if not has_annual_marks:
            continue
        result_data = get_student_result_summary(student, 'Annual', exam_year)
        if result_data['has_marks']:
            certificates.append({
                'student': student,
                'result_data': result_data,
                'jsc_historical_roll': _get_jsc_historical_roll(student, exam_year),
                'certificate_number': f"JSC-{exam_year}-{student.student_id or student.pk}",
            })

    if not certificates:
        raise Http404

    return render(request, 'myteacher/jsc_certificate.html', {
        'bulk_certificates': certificates,
        'exam_year': exam_year,
        'generated_on': timezone.localdate(),
    })


def _generate_browser_pdf(template_src, context_dict, print_background=True):
    try:
        template = get_template(template_src)
        html = template.render(context_dict)

        def embed_static_assets(source):
            for static_match in re.findall(r'/static/[^\'")\s]+', source):
                relative_path = static_match.lstrip('/').removeprefix('static/')
                relative_path = unquote(relative_path)
                resolved = finders.find(relative_path)
                if isinstance(resolved, (list, tuple)):
                    resolved = resolved[0] if resolved else None
                if resolved and os.path.isfile(resolved):
                    content_type = mimetypes.guess_type(resolved)[0] or 'application/octet-stream'
                    with open(resolved, 'rb') as asset_file:
                        data_uri = (
                            f"data:{content_type};base64,"
                            f"{base64.b64encode(asset_file.read()).decode('ascii')}"
                        )
                    source = source.replace(static_match, data_uri)
            return source

        html = embed_static_assets(html)
        from playwright.sync_api import sync_playwright
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.set_content(html, wait_until='networkidle')
            page.wait_for_timeout(1200)
            page.emulate_media(media='print')
            pdf_bytes = page.pdf(
                format='A4',
                print_background=print_background,
                prefer_css_page_size=True,
                margin={'top': '6mm', 'right': '6mm', 'bottom': '6mm', 'left': '6mm'},
            )
            browser.close()
            if pdf_bytes:
                return pdf_bytes
    except Exception:
        return None


def render_to_pdf(template_src, context_dict):
    if pisa is None:
        return None

    template = get_template(template_src)
    html = template.render(context_dict)
    result = BytesIO()
    pdf_status = pisa.CreatePDF(html, dest=result, link_callback=_pdf_link_callback)
    if pdf_status.err:
        return None
    return result.getvalue()


def _pdf_link_callback(uri, rel):
    path = unquote(urlparse(uri).path)
    static_prefix = '/' + urlparse(settings.STATIC_URL).path.lstrip('/')
    media_prefix = '/' + urlparse(settings.MEDIA_URL).path.lstrip('/')

    if path.startswith(static_prefix):
        resolved = finders.find(path[len(static_prefix):].lstrip('/'))
        if isinstance(resolved, (list, tuple)):
            resolved = resolved[0] if resolved else None
        if resolved and os.path.isfile(resolved):
            return resolved
    elif path.startswith(media_prefix):
        relative_path = path[len(media_prefix):].lstrip('/')
        resolved = safe_join(settings.MEDIA_ROOT, relative_path)
        if os.path.isfile(resolved):
            return resolved

    return uri


def _school_pad_allowed(request):
    teacher = getattr(request.user, 'teacher', None)
    return is_head_or_admin(teacher, request.user)


def _school_pad_context(pad=None):
    school_info = SchoolInfo.objects.first()
    return {
        'pad': pad,
        'school_info': school_info,
        'logo_url': '/static/images/pad%20logo.png',
        'show_signature': True,
    }


def _render_school_pad_reportlab(pad, context=None):
    try:
        from reportlab.lib.colors import HexColor
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import mm
        from reportlab.pdfgen import canvas
        from reportlab.platypus import Paragraph
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.lib.utils import ImageReader
    except Exception:
        return None

    font_path = finders.find('fonts/Kalpurush-v0.258.ttf')
    font_name = 'Helvetica'
    if font_path and os.path.isfile(font_path):
        try:
            pdfmetrics.registerFont(TTFont('Kalpurush', font_path))
            font_name = 'Kalpurush'
        except Exception:
            pass

    result = BytesIO()
    pdf = canvas.Canvas(result, pagesize=A4)
    width, height = A4
    navy = HexColor('#0b2a5b')
    gold = HexColor('#b8913a')
    green = HexColor('#0f6b4f')

    pdf.setFillColor(HexColor('#ffffff'))
    pdf.setStrokeColor(navy)
    pdf.rect(6 * mm, 6 * mm, width - 12 * mm, height - 12 * mm, fill=1, stroke=1)
    pdf.setStrokeColor(gold)
    pdf.rect(8.5 * mm, 8.5 * mm, width - 17 * mm, height - 17 * mm, fill=0, stroke=1)

    def draw_centered(text, y, font_size, color, max_width=None, center_x=None):
        style = ParagraphStyle(
            name='SchoolPadCentered',
            fontName=font_name,
            fontSize=font_size,
            leading=font_size * 1.25,
            alignment=1,
            textColor=color,
            shaping=1,
            wordWrap='RTL',
        )
        paragraph = Paragraph(str(text).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;'), style)
        available_width = max_width or (width - 36 * mm)
        paragraph.wrapOn(pdf, available_width, 30 * mm)
        paragraph.drawOn(pdf, (center_x or (width / 2)) - (paragraph.width / 2), y - (paragraph.height / 2))

    logo_path = finders.find('images/pad logo.png')
    if logo_path and os.path.isfile(logo_path):
        try:
            pdf.drawImage(ImageReader(logo_path), 18 * mm, height - 50 * mm, width=30 * mm, height=30 * mm, preserveAspectRatio=True, mask='auto')
        except Exception:
            pass

    draw_centered('খন্দকার নাসের উদ্দীন মাধ্যমিক বিদ্যালয়', height - 30 * mm, 19, navy)
    draw_centered('Khondoker Naser Uddin High School', height - 38 * mm, 12, green)
    draw_centered('বিসমিল্লাহির রহমানির রহিম', height - 43 * mm, 10, green)
    draw_centered('শিক্ষা   •   শান্তি   •   প্রগতি', height - 47 * mm, 10, green)
    draw_centered('হাজী ফয়েজ উদ্দীন ক্রস রোড', height - 51 * mm, 10, navy)
    draw_centered('পোস্টঃ জিপিও-৯০০০, থানাঃ সোনাডাঙ্গা, জেলাঃ খুলনা', height - 56 * mm, 10, navy)
    pdf.setFillColor(navy)
    pdf.rect(18 * mm, height - 64 * mm, width - 36 * mm, 6 * mm, fill=1, stroke=0)
    pdf.setFillColor(HexColor('#ffffff'))
    pdf.setFont(font_name, 9.5)
    pdf.drawString(20 * mm, height - 62 * mm, 'বিদ্যালয় কোডঃ ৩৫৭৪')
    pdf.drawRightString(width - 20 * mm, height - 62 * mm, 'EIIN: ১১৭৪০৭')

    pdf.setFillColor(navy)
    pdf.setFont(font_name, 11)
    memo = pad.memo_number or '………………'
    date_text = pad.bangla_pad_date or '……/……/……'
    pdf.drawString(18 * mm, height - 68 * mm, f'স্মারক নং- খঃনাঃউঃমাঃবিঃ/ {memo}')
    pdf.drawRightString(width - 18 * mm, height - 68 * mm, f'তারিখঃ {date_text}')

    pdf.setStrokeColor(gold)
    pdf.line(18 * mm, height - 72 * mm, width - 18 * mm, height - 72 * mm)
    pdf.setFillColor(navy)
    if pad.recipient:
        pdf.setFont(font_name, 10)
        pdf.drawString(18 * mm, height - 78 * mm, f'প্রতি: {pad.recipient}')
    if pad.subject:
        pdf.setFont(font_name, 10)
        pdf.drawRightString(width - 18 * mm, height - 78 * mm, f'বিষয়: {pad.subject}')
    draw_centered(pad.title or '', height - 86 * mm, 15, navy)

    body_style = ParagraphStyle(
        name='SchoolPadBody',
        fontName=font_name,
        fontSize=11.5,
        leading=18,
        alignment=4,
        textColor=HexColor('#111111'),
        shaping=1,
        wordWrap='RTL',
    )
    body_text = (pad.body or '').replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('\n', '<br/>')
    body = Paragraph(body_text, body_style)
    body.wrapOn(pdf, width - 36 * mm, 120 * mm)
    body.drawOn(pdf, 18 * mm, height - 205 * mm)

    show_signature = not context or context.get('show_signature', True)
    if show_signature:
        sign_y = 48 * mm
        if pad.headmaster_signature:
            signature_path = safe_join(settings.MEDIA_ROOT, pad.headmaster_signature.name)
            if os.path.isfile(signature_path):
                try:
                    pdf.drawImage(ImageReader(signature_path), width - 70 * mm, sign_y + 15 * mm, width=45 * mm, height=18 * mm, preserveAspectRatio=True, mask='auto')
                except Exception:
                    pass
        elif os.path.isfile(finders.find('images/sign-cropped.png') or ''):
            try:
                pdf.drawImage(ImageReader(finders.find('images/sign-cropped.png')), width - 70 * mm, sign_y + 15 * mm, width=45 * mm, height=18 * mm, preserveAspectRatio=True, mask='auto')
            except Exception:
                pass
        pdf.setStrokeColor(navy)
        pdf.line(width - 78 * mm, sign_y + 12 * mm, width - 18 * mm, sign_y + 12 * mm)
        pdf.setFillColor(navy)
        pdf.setFont(font_name, 10)
        signature_center_x = width - 48 * mm
        draw_centered(pad.headmaster_name or 'মোঃ সেলিম সরদার', sign_y + 6 * mm, 10, navy, 70 * mm, signature_center_x)
        draw_centered('প্রধান শিক্ষক', sign_y, 10, navy, 70 * mm, signature_center_x)
        draw_centered('খন্দকার নাসের উদ্দীন মাধ্যমিক বিদ্যালয়', sign_y - 6 * mm, 9, navy, 70 * mm, signature_center_x)

    pdf.showPage()
    pdf.save()
    pdf_bytes = result.getvalue()
    if pdf_bytes.startswith(b'%PDF'):
        return pdf_bytes
    return None


def _generate_school_pad_pdf(pad, context=None):
    template = get_template('myteacher/school_pad_pdf.html')
    html = template.render(context or _school_pad_context(pad))

    font_path = finders.find('fonts/Kalpurush-v0.258.ttf')
    if font_path and os.path.isfile(font_path):
        with open(font_path, 'rb') as font_file:
            font_data = base64.b64encode(font_file.read()).decode('ascii')
        html = html.replace(
            '<head>',
            '<head><style>@font-face { font-family: Kalpurush; src: url(data:font/truetype;base64,' + font_data + ') format("truetype"); }</style>',
            1,
        )

    for static_url in set(re.findall(r'/static/[^\s"\'<>]+', html)):
        relative_path = unquote(urlparse(static_url).path).lstrip('/').removeprefix('static/')
        resolved = finders.find(relative_path)
        if isinstance(resolved, (list, tuple)):
            resolved = resolved[0] if resolved else None
        if resolved and os.path.isfile(resolved):
            with open(resolved, 'rb') as asset_file:
                asset_bytes = asset_file.read()
            content_type = mimetypes.guess_type(resolved)[0] or 'application/octet-stream'
            data_uri = f"data:{content_type};base64,{base64.b64encode(asset_bytes).decode('ascii')}"
            html = html.replace(static_url, data_uri)

    if pad.headmaster_signature:
        signature_path = safe_join(settings.MEDIA_ROOT, pad.headmaster_signature.name)
        if os.path.isfile(signature_path):
            with open(signature_path, 'rb') as signature_file:
                signature_bytes = signature_file.read()
            content_type = mimetypes.guess_type(signature_path)[0] or 'image/png'
            signature_uri = f"data:{content_type};base64,{base64.b64encode(signature_bytes).decode('ascii')}"
            html = html.replace(pad.headmaster_signature.url, signature_uri)

    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page.set_content(html, wait_until='networkidle')
            page.emulate_media(media='print')
            pdf_bytes = page.pdf(
                format='A4',
                print_background=True,
                prefer_css_page_size=True,
                margin={'top': '0', 'right': '0', 'bottom': '0', 'left': '0'},
            )
            browser.close()
            if pdf_bytes:
                return pdf_bytes
    except Exception:
        pass

    try:
        from weasyprint import HTML
        pdf_bytes = HTML(string=html, base_url=settings.BASE_DIR).write_pdf()
        if pdf_bytes and pdf_bytes.startswith(b'%PDF'):
            return pdf_bytes
    except Exception:
        pass

    reportlab_bytes = _render_school_pad_reportlab(pad, context)
    if reportlab_bytes:
        return reportlab_bytes

    if pisa is None:
        return None
    result = BytesIO()
    pdf_status = pisa.CreatePDF(html, dest=result, link_callback=_pdf_link_callback)
    if pdf_status.err:
        return None
    pdf_bytes = result.getvalue()
    if not pdf_bytes or not pdf_bytes.startswith(b'%PDF'):
        return None
    return pdf_bytes


def _save_school_pad_pdf(pad):
    pdf_bytes = _generate_school_pad_pdf(pad)
    if pdf_bytes is None:
        return False
    filename = f"school-pad-{pad.pk}-{timezone.localdate().isoformat()}.pdf"
    pad.pdf_file.save(filename, ContentFile(pdf_bytes), save=True)
    return True


def _sync_school_pad_notice_pdf(pad):
    if not pad or not pad.published_notice:
        return
    pdf_bytes = _generate_school_pad_pdf(pad)
    if not pdf_bytes and pad.pdf_file and pad.pdf_file.storage.exists(pad.pdf_file.name):
        pad.pdf_file.open('rb')
        pad.pdf_file.seek(0)
        pdf_bytes = pad.pdf_file.read()
    if not pdf_bytes:
        return
    notice = pad.published_notice
    notice.file.save(
        f"notice-school-pad-{pad.pk}.pdf",
        ContentFile(pdf_bytes),
        save=True,
    )


def _send_school_pad_notice_email(request, notice):
    recipients = set()
    for email in SchoolStaffRecord.objects.exclude(email__isnull=True).exclude(email='').values_list('email', flat=True):
        recipients.add(email.strip().lower())
    for email in Teacher.objects.exclude(email__isnull=True).exclude(email='').values_list('email', flat=True):
        recipients.add(email.strip().lower())

    if not recipients:
        return 0

    notice_url = request.build_absolute_uri(reverse('notice_detail', args=[notice.pk]))
    headline = escape(notice.title)
    description = escape(notice.description or 'নতুন নোটিশ প্রকাশ করা হয়েছে।')
    plain_description = notice.description or 'নতুন নোটিশ প্রকাশ করা হয়েছে।'
    html_body = f"""
  <!doctype html>
<html lang="bn">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
</head>
<body style="margin:0;padding:0;background:#eaf0f4;font-family:'Kalpurush','Noto Serif Bengali','Noto Sans Bengali','Hind Siliguri',Arial,sans-serif;">
  <div style="display:none;max-height:0;overflow:hidden;opacity:0;">নতুন নোটিশ: {headline}</div>

  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" bgcolor="#eaf0f4">
    <tr>
      <td align="center" style="padding:32px 12px;">
        <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:600px;background:#ffffff;border-radius:18px;overflow:hidden;border:1px solid #d5e0e8;">

          <!-- Header -->
          <tr>
            <td align="center" bgcolor="#0f3550" style="padding:32px 24px 28px;background:#0f3550;background:linear-gradient(160deg,#0b2a41,#1a5872);">
              <table role="presentation" cellspacing="0" cellpadding="0">
                <tr>
                  <td align="center" valign="middle" width="58" height="58" style="width:58px;height:58px;border:2px solid #e3b84e;border-radius:50%;background:#ffffff;">
                    <img src="cid:school-logo" alt="বিদ্যালয়ের লোগো" width="54" height="54" style="display:block;width:54px;height:54px;object-fit:contain;border-radius:50%;">
                  </td>
                </tr>
              </table>
              <div style="margin-top:14px;font-size:23px;line-height:1.5;font-weight:700;color:#ffffff;">খন্দকার নাসের উদ্দীন<br>মাধ্যমিক বিদ্যালয়</div>
            </td>
          </tr>
          <tr>
            <td height="5" bgcolor="#e3b84e" style="height:5px;line-height:5px;font-size:0;">&nbsp;</td>
          </tr>

          <!-- Notice -->
          <tr>
            <td style="padding:32px 28px 12px;">
              <span style="display:inline-block;padding:5px 14px;border-radius:30px;background:#fdf3da;color:#805b08;font-size:13px;font-weight:700;">নতুন নোটিশ</span>
              <h1 style="margin:16px 0 20px;font-size:25px;line-height:1.5;color:#0f3550;">{headline}</h1>
              <table role="presentation" width="100%" cellspacing="0" cellpadding="0">
                <tr>
                  <td bgcolor="#f5f8fa" style="padding:18px 20px;background:#f5f8fa;border-left:4px solid #1a5872;border-radius:6px;font-size:16px;line-height:1.85;color:#3f4f61;white-space:pre-line;">{description}</td>
                </tr>
              </table>
            </td>
          </tr>

          <!-- Button -->
          <tr>
            <td align="center" style="padding:20px 28px 34px;">
              <table role="presentation" cellspacing="0" cellpadding="0">
                <tr>
                  <td align="center" bgcolor="#e3b84e" style="border-radius:40px;background:#e3b84e;">
                    <a href="{escape(notice_url)}" style="display:inline-block;padding:14px 36px;color:#0b2a41;text-decoration:none;font-size:16px;font-weight:700;">সম্পূর্ণ নোটিশ দেখুন</a>
                  </td>
                </tr>
              </table>
              <p style="margin:18px 0 0;font-size:12px;line-height:1.7;color:#718096;">বাটন কাজ না করলে এই লিংকটি ব্রাউজারে খুলুন:<br>
                <a href="{escape(notice_url)}" style="color:#1a5872;word-break:break-all;">{escape(notice_url)}</a>
              </p>
            </td>
          </tr>

          <!-- Footer -->
          <tr>
            <td align="center" bgcolor="#0f3550" style="padding:20px 28px;background:#0f3550;color:#c5d6e2;font-size:12px;line-height:1.8;">
              <strong style="color:#f4d98c;">খন্দকার নাসের উদ্দীন মাধ্যমিক বিদ্যালয়</strong><br>
              এই ইমেইলটি বিদ্যালয় পোর্টাল থেকে স্বয়ংক্রিয়ভাবে পাঠানো হয়েছে।
            </td>
          </tr>
        </table>
      </td>
    </tr>
  </table>
</body>
</html>
    """
    text_body = f"নোটিশ প্রকাশিত হয়েছে\n\n{notice.title}\n\n{plain_description}\n\nনোটিশ দেখুন: {notice_url}"
    email = EmailMultiAlternatives(
        subject=f"[নোটিশ] {notice.title}",
        body=text_body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=sorted(recipients),
    )
    email.attach_alternative(html_body, 'text/html')
    logo_path = finders.find('images/logo.png')
    if logo_path:
        with open(logo_path, 'rb') as logo_file:
            inline_logo = MIMEImage(logo_file.read())
        inline_logo.add_header('Content-ID', '<school-logo>')
        inline_logo.add_header('Content-Disposition', 'inline', filename='school-logo.png')
        email.attach(inline_logo)
    email.send(fail_silently=False)
    return len(recipients)


@login_required
def school_pad_view(request, pad_id=None):
    if not _school_pad_allowed(request):
        return HttpResponseForbidden("Only headmaster or assistant headmaster can manage School Pad.")

    pad = get_object_or_404(SchoolPad, pk=pad_id) if pad_id else None
    if request.method == 'POST':
        action = request.POST.get('action', 'save')
        if action == 'delete' and pad:
            pad.delete()
            messages.success(request, 'School Pad deleted.')
            return redirect('myteacher:school_pad')

        title = request.POST.get('title', '').strip()
        body = request.POST.get('body', '').strip()
        if not title:
            return render(request, 'myteacher/school_pad.html', {
                **_school_pad_context(pad),
                'error': 'School Pad-এর title লিখুন।',
            })
        if not body:
            return render(request, 'myteacher/school_pad.html', {
                **_school_pad_context(pad),
                'error': 'School Pad-এর বিবরণ লিখুন।',
            })

        raw_date = request.POST.get('pad_date', '').strip()
        pad_date = None
        if raw_date:
            try:
                pad_date = datetime.date.fromisoformat(raw_date)
            except ValueError:
                pad_date = None

        values = {
            'title': title,
            'department': request.POST.get('department', '').strip(),
            'memo_number': request.POST.get('memo_number', '').strip(),
            'pad_date': pad_date,
            'recipient': request.POST.get('recipient', '').strip(),
            'subject': request.POST.get('subject', '').strip(),
            'body': body,
            'headmaster_name': request.POST.get(
                'headmaster_name',
                'মোঃ সেলিম সরদার',
            ).strip(),
            'show_on_ticker': request.POST.get('show_on_ticker') == '1',
            'show_on_dashboard': request.POST.get('show_on_dashboard') == '1',
            'is_new': request.POST.get('is_new') == '1',
        }
        if pad:
            for field, value in values.items():
                setattr(pad, field, value)
            pad.save()
        else:
            pad = SchoolPad.objects.create(created_by=request.user, **values)

        if not _save_school_pad_pdf(pad):
            context = _school_pad_context(pad)
            context['error'] = 'PDF generate করা যায়নি। xhtml2pdf installation বা template যাচাই করুন।'
            return render(request, 'myteacher/school_pad.html', context)

        if action == 'publish':
            notice_values = {
                'title': pad.subject or pad.title,
                'description': pad.body,
                'show_on_ticker': pad.show_on_ticker,
                'show_on_dashboard': pad.show_on_dashboard,
                'is_new': pad.is_new,
                'is_active': True,
            }
            pad.pdf_file.open('rb')
            pad.pdf_file.seek(0)
            published_pdf = pad.pdf_file.read()
            notice_was_created = pad.published_notice_id is None
            if pad.published_notice:
                notice = pad.published_notice
                for field, value in notice_values.items():
                    setattr(notice, field, value)
                notice.save()
                notice.file.save(
                    f"notice-school-pad-{pad.pk}.pdf",
                    ContentFile(published_pdf),
                    save=True,
                )
            else:
                notice = Notice.objects.create(**notice_values)
                notice.file.save(
                    f"notice-school-pad-{pad.pk}.pdf",
                    ContentFile(published_pdf),
                    save=True,
                )
                pad.published_notice = notice
                pad.save(update_fields=['published_notice'])
            _sync_school_pad_notice_pdf(pad)
            try:
                emailed_count = _send_school_pad_notice_email(request, notice) if notice_was_created else 0
            except Exception as exc:
                emailed_count = 0
                messages.warning(request, f'নোটিশ publish হয়েছে, তবে ইমেইল পাঠানো যায়নি: {exc}')
            success_message = 'School Pad PDF তৈরি এবং নোটিশ বোর্ডে publish করা হয়েছে।'
            if notice_was_created:
                if emailed_count:
                    success_message += f' মোট {emailed_count} জন teacher/staff-কে ইমেইল পাঠানো হয়েছে।'
                else:
                    success_message += ' কোনো teacher/staff ইমেইল পাওয়া যায়নি।'
            messages.success(request, success_message)
        else:
            messages.success(request, 'School Pad save এবং PDF তৈরি করা হয়েছে।')

        return redirect('myteacher:school_pad_edit', pad_id=pad.pk)

    pads = SchoolPad.objects.select_related('published_notice').all()
    context = _school_pad_context(pad)
    context['pads'] = pads
    if pad is None:
        context['pad'] = SchoolPad(
            title='',
            department='',
            memo_number='',
            pad_date=None,
            recipient='',
            subject='',
            body='',
            headmaster_name='মোঃ সেলিম সরদার',
            show_on_dashboard=True,
            is_new=True,
        )
    return render(request, 'myteacher/school_pad.html', context)


@login_required
def school_pad_preview_view(request, pad_id):
    if not _school_pad_allowed(request):
        return HttpResponseForbidden("Only headmaster or assistant headmaster can view School Pad.")
    pad = get_object_or_404(SchoolPad, pk=pad_id)
    return render(request, 'myteacher/school_pad_pdf.html', _school_pad_context(pad))


@login_required
@require_POST
def school_pad_live_pdf_view(request):
    if not _school_pad_allowed(request):
        return HttpResponseForbidden("Only headmaster or assistant headmaster can download School Pad.")

    raw_date = request.POST.get('pad_date', '').strip()
    pad_date = None
    if raw_date:
        try:
            pad_date = datetime.date.fromisoformat(raw_date)
        except ValueError:
            pad_date = None

    pad = SchoolPad(
        title=request.POST.get('title', '').strip(),
        memo_number=request.POST.get('memo_number', '').strip(),
        pad_date=pad_date,
        body=request.POST.get('body', '').strip(),
        headmaster_name=request.POST.get('headmaster_name', '').strip() or 'মোঃ সেলিম সরদার',
    )
    pdf_bytes = _generate_school_pad_pdf(pad)
    if pdf_bytes is None:
        return HttpResponse('PDF generate করা যায়নি।', status=500)
    return FileResponse(
        BytesIO(pdf_bytes),
        as_attachment=True,
        filename='school-pad.pdf',
        content_type='application/pdf',
    )


@login_required
def school_pad_blank_pdf_view(request):
    if not _school_pad_allowed(request):
        return HttpResponseForbidden("Only headmaster or assistant headmaster can download blank School Pad.")
    pad = SchoolPad(
        title='',
        memo_number='',
        pad_date=None,
        body='',
        headmaster_name='মোঃ সেলিম সরদার',
    )
    include_signature = request.GET.get('include_signature', '1') not in ('0', 'false', 'no', 'off')
    context = _school_pad_context(pad)
    context['show_signature'] = include_signature
    pdf_bytes = _generate_school_pad_pdf(pad, context=context)
    if pdf_bytes is None:
        return HttpResponse('Blank PDF generate করা যায়নি।', status=500)
    return FileResponse(
        BytesIO(pdf_bytes),
        as_attachment=True,
        filename='blank-school-pad.pdf',
        content_type='application/pdf',
    )


@login_required
def school_pad_pdf_view(request, pad_id):
    if not _school_pad_allowed(request):
        return HttpResponseForbidden("Only headmaster or assistant headmaster can download School Pad.")
    pad = get_object_or_404(SchoolPad, pk=pad_id)
    if not pad.pdf_file or not pad.pdf_file.storage.exists(pad.pdf_file.name):
        if not _save_school_pad_pdf(pad):
            return HttpResponse('PDF generate করা যায়নি।', status=500)
    pad.pdf_file.open('rb')
    return FileResponse(
        pad.pdf_file,
        as_attachment=True,
        filename=f"school-pad-{pad.pk}.pdf",
        content_type='application/pdf',
    )


_RESULT_CARD_SIGNER = TimestampSigner(salt='myteacher.result-card')


def _result_card_verification_url(request, student, exam_type, exam_year):
    token = _RESULT_CARD_SIGNER.sign_object({
        'student_id': student.pk,
        'exam_type': exam_type,
        'exam_year': str(exam_year),
    })
    return request.build_absolute_uri(reverse(
        'public_result_card_verify',
        kwargs={'token': token},
    ))


def _manual_asr_mark_exam_type(exam_type):
    return {
        'Half Yearly': 'Half Yearly',
        'Annual Exam': 'Annual',
        'Pre Test Exam': 'Pretest',
        'Test Exam': 'Test',
    }.get(exam_type)


def _hide_manual_result_ranking(result_data):
    for key in (
        'position',
        'position_display',
        'highest_total_mark_in_class',
        'highest_scorers',
        'highest_total_scope',
    ):
        result_data.pop(key, None)
    result_data['hide_class_ranking'] = True
    return result_data


def _manual_ordinal_suffix(value):
    if value is None:
        return '-'
    if 10 <= value % 100 <= 20:
        suffix = 'th'
    else:
        suffix = {1: 'st', 2: 'nd', 3: 'rd'}.get(value % 10, 'th')
    return f'{value}{suffix}'


def _apply_manual_database_ranking(batch, entries, result_datas, exam_type, excluded_student_ids=None):
    if not batch.compare_database_ranking:
        for result_data in result_datas:
            _hide_manual_result_ranking(result_data)
        return result_datas

    excluded_student_ids = set(excluded_student_ids or [])

    grouped_manual = {}
    for entry, result_data in zip(entries, result_datas):
        group_value = entry.group or None
        grouped_manual.setdefault(group_value, []).append((entry, result_data))

    for group_value, manual_pairs in grouped_manual.items():
        existing_students = Student.objects.filter(current_class=batch.class_level)
        if excluded_student_ids:
            existing_students = existing_students.exclude(pk__in=excluded_student_ids)
        if group_value is not None:
            existing_students = existing_students.filter(group=group_value)
        else:
            existing_students = existing_students.filter(Q(group__isnull=True) | Q(group=''))

        candidates = []
        for existing_student in existing_students:
            existing_result = get_student_result_summary(
                existing_student,
                exam_type,
                batch.exam_year,
            )
            if existing_result.get('has_marks'):
                candidates.append(existing_result)
        candidates.extend(result_data for _, result_data in manual_pairs)
        candidates.sort(key=_result_ranking_key)
        manual_result_ids = {id(result_data) for _, result_data in manual_pairs}

        previous_key = None
        current_position = 0
        for candidate in candidates:
            ranking_key = _result_ranking_key(candidate)
            if previous_key is None or ranking_key != previous_key:
                current_position += 1
                previous_key = ranking_key
            if id(candidate) in manual_result_ids:
                manual_position = current_position
                entry = next(
                    entry
                    for entry, result_data in manual_pairs
                    if result_data is candidate
                )
                candidate['position'] = manual_position
                candidate['position_display'] = _manual_ordinal_suffix(manual_position)
                candidate['hide_class_ranking'] = False

        highest_total = max(
            (
                Decimal(str(candidate.get('total_marks') or '0'))
                for candidate in candidates
            ),
            default=Decimal('0.00'),
        )
        highest_scorers = []
        for candidate in candidates:
            candidate_student = candidate.get('student')
            candidate_total = Decimal(str(candidate.get('total_marks') or '0'))
            if candidate_student and candidate_total == highest_total:
                manual_entry = next(
                    (
                        entry for entry, manual_result in manual_pairs
                        if manual_result is candidate
                    ),
                    None,
                )
                if manual_entry is not None:
                    highest_scorers.append({
                        'full_name': manual_entry.full_name,
                        'class_roll': manual_entry.roll_no,
                    })
                else:
                    highest_scorers.append({
                        'full_name': candidate_student.full_name,
                        'class_roll': candidate_student.class_roll,
                    })

        for entry, result_data in manual_pairs:
            result_data['highest_total_mark_in_class'] = highest_total
            result_data['highest_scorers'] = highest_scorers
            result_data['highest_total_scope'] = (
                f"Class {batch.class_level}"
                + (f" · {group_value} group" if group_value else '')
            )

    return result_datas


def _format_result_card_plain_text(result_data, exam_type, exam_year, result_published):
    student = result_data['student']
    lines = [
        'KHONDOKER NASER UDDIN HIGH SCHOOL',
        'ACADEMIC RESULT',
        '=' * 32,
        f"Student: {student.full_name}",
        f"Student ID: {student.student_id}",
        f"Class: {result_data.get('result_class') or student.current_class}",
        f"Roll: {student.class_roll}",
        f"Exam: {exam_type}",
        f"Session: {exam_year}",
        '',
        'SUBJECT-WISE RESULT',
        '-' * 32,
    ]

    for index, mark in enumerate(result_data['marks'], start=1):
        code = mark.get('subject_code') or '-'
        lines.extend([
            f"{index}. {mark['subject_name']} [{code}]",
            f"   Full marks: {mark['full_mark']}",
            (
                f"   CQ: {mark['subjective_mark']} | MCQ: {mark['objective_mark']} | "
                f"Practical: {mark['practical_mark']} | Class test: {mark['class_test_mark']}"
            ),
        ])
        if mark.get('show_combined'):
            total = mark.get('combined_total_mark', mark['total_mark'])
            gpa = mark.get('combined_gpa', mark['gpa'])
            grade = mark.get('combined_grade', mark['grade'])
            if mark.get('group_rowspan', 1) > 1:
                lines.append(f"   Combined total: {total} | GPA: {gpa} | Grade: {grade}")
            else:
                lines.append(
                    f"   Total: {total}/{mark['full_mark']} | GPA: {gpa} | Grade: {grade}"
                )
        else:
            lines.append('   Combined result: shown with the first paper')
        lines.append('')

    lines.extend([
        'OVERALL RESULT',
        '-' * 32,
        f"Total obtained: {result_data['total_marks']}/{result_data['total_possible_marks']}",
        f"Percentage: {result_data['percentage']}%",
        f"GPA: {result_data['overall_gpa']}",
        f"Grade: {result_data['overall_grade']}",
        f"Status: {result_data['result_status']}",
        f"Position: {result_data['position_display']}",
        f"Highest total in class: {result_data['highest_total_mark_in_class']}",
        'Highest scorer(s): ' + (
            ', '.join(
                f"{scorer['full_name']} (Roll {scorer['class_roll']})"
                for scorer in result_data['highest_scorers']
            ) or '-'
        ),
        '',
        (
            'This result has been published by the school.'
            if result_published
            else 'This result has not been published by the school.'
        ),
    ])
    return '\n'.join(lines)


def _has_nonzero_result_marks(result_data):
    subject_marks = result_data.get('marks')
    if subject_marks:
        return any(
            Decimal(str(subject_mark.get('total_mark') or '0')) != Decimal('0.00')
            for subject_mark in subject_marks
        )
    return Decimal(str(result_data.get('total_marks') or '0')) != Decimal('0.00')


def student_result_verification_legacy_redirect(request, token):
    target_url = reverse('public_result_card_verify', kwargs={'token': token})
    query_string = request.GET.urlencode()
    if query_string:
        target_url = f'{target_url}?{query_string}'
    return redirect(target_url)


def student_result_verification_view(request, token):
    try:
        payload = _RESULT_CARD_SIGNER.unsign_object(token)
    except BadSignature as exc:
        raise Http404 from exc

    if not isinstance(payload, dict):
        raise Http404

    student_id = payload.get('student_id')
    exam_type = payload.get('exam_type')
    try:
        exam_year = int(payload.get('exam_year'))
    except (TypeError, ValueError) as exc:
        raise Http404 from exc

    if type(student_id) is not int or not isinstance(exam_type, str) or not exam_type:
        raise Http404

    student = get_object_or_404(Student, pk=student_id)
    result_data = get_student_result_summary(student, exam_type, exam_year)
    if not result_data['has_marks'] or not _has_nonzero_result_marks(result_data):
        raise Http404
    result_class = result_data['result_class']
    publication = StudentResultPublication.objects.filter(
        class_level=result_class,
        exam_type=exam_type,
        exam_year=exam_year,
    ).first()
    result_published = bool(publication and publication.is_published)

    if not result_published or request.GET.get('format') == 'text':
        plain_text_result = _format_result_card_plain_text(
            result_data,
            exam_type,
            exam_year,
            result_published,
        )
        response = HttpResponse(plain_text_result, content_type='text/plain; charset=utf-8')
        response['Content-Disposition'] = 'inline; filename="student-result.txt"'
        return response

    return render(request, 'myteacher/result_card_verification.html', {
        'result_data': result_data,
        'selected_exam': exam_type,
        'selected_year': exam_year,
        'plain_text_url': f'{request.build_absolute_uri(request.path)}?format=text',
    })


@login_required
def student_results_view(request):
    teacher = request.user.teacher
    is_head_teacher = is_head_or_admin(teacher, request.user)
    if not (
        class_teacher_feature_allowed(teacher, request.user, 'can_print_result_cards')
        or class_teacher_feature_allowed(teacher, request.user, 'can_print_result_summary')
    ):
        return HttpResponseForbidden("Result card print permission denied.")

    manual_result_batches = ManualASRBatch.objects.filter(action='result')
    result_classes = list(
        Mark.objects.order_by('subject__class_level')
            .values_list('subject__class_level', flat=True)
            .distinct()
    )
    result_classes = sorted(
        set(result_classes) | set(manual_result_batches.values_list('class_level', flat=True)),
        key=int,
    )
    if not is_head_teacher:
        result_classes = [teacher.class_teacher_of] if teacher.class_teacher_of in result_classes else []

    selected_class = request.GET.get('class_level') or (result_classes[0] if result_classes else None)

    exam_choices = []
    if selected_class:
        exam_choices = list(
            Mark.objects.filter(subject__class_level=selected_class)
                .order_by('exam_type')
                .values_list('exam_type', flat=True)
                .distinct()
        )
        manual_exam_choices = {
            _manual_asr_mark_exam_type(exam_type)
            for exam_type in manual_result_batches.filter(
                class_level=selected_class,
            ).values_list('exam_type', flat=True).distinct()
        }

        exam_choices.extend(sorted(
            exam_type for exam_type in manual_exam_choices
            if exam_type and exam_type not in exam_choices
        ))

    selected_exam = request.GET.get('exam_type') or (exam_choices[0] if exam_choices else None)
    if selected_exam and selected_exam not in exam_choices:
        selected_exam = exam_choices[0] if exam_choices else None

    exam_years = []
    if selected_class and selected_exam:
        exam_years = [str(year) for year in Mark.objects.filter(
            subject__class_level=selected_class,
            exam_type=selected_exam
        ).order_by('-exam_year').values_list('exam_year', flat=True).distinct()]
    elif selected_class:
        exam_years = [str(year) for year in Mark.objects.filter(
            subject__class_level=selected_class
        ).order_by('-exam_year').values_list('exam_year', flat=True).distinct()]
    if selected_class and selected_exam:
        manual_exam_labels = [
            label for label, mapped_exam in (
                ('Half Yearly', 'Half Yearly'),
                ('Annual Exam', 'Annual'),
                ('Pre Test Exam', 'Pretest'),
                ('Test Exam', 'Test'),
            )
            if mapped_exam == selected_exam
        ]
        manual_years = manual_result_batches.filter(
            class_level=selected_class,
            exam_type__in=manual_exam_labels,
        ).values_list('exam_year', flat=True).distinct()
        exam_years = sorted(
            set(exam_years) | {str(year) for year in manual_years},
            key=int,
            reverse=True,
        )

    if not exam_years:
        exam_years = [str(datetime.date.today().year)]

    selected_year = request.GET.get('exam_year') or exam_years[0]
    if selected_year not in exam_years:
        selected_year = exam_years[0]

    search_query = request.GET.get('search', '').strip()
    student_pk = request.GET.get('student_id', '').strip()
    if request.method == 'POST':
        if not is_head_teacher:
            return HttpResponseForbidden("Only headmaster or assistant headmaster can publish results.")
        selected_class = request.POST.get('class_level') or selected_class
        selected_exam = request.POST.get('exam_type') or selected_exam
        selected_year = request.POST.get('exam_year') or selected_year
        if 'toggle_publish' in request.POST and selected_class and selected_exam and selected_year:
            publication, created = StudentResultPublication.objects.get_or_create(
                class_level=selected_class,
                exam_type=selected_exam,
                exam_year=selected_year,
                defaults={'is_published': True}
            )
            if not created:
                publication.is_published = not publication.is_published
                publication.save(update_fields=['is_published', 'updated_at'])
            status = 'published' if publication.is_published else 'unpublished'
            # Remove previous result-toggle messages from the storage so they don't accumulate
            from django.contrib.messages import get_messages
            storage = get_messages(request)
            kept = []
            for m in storage:
                try:
                    text = str(m.message)
                except Exception:
                    text = ''
                if 'Result cards have been' in text:
                    continue
                kept.append(m)
            # Re-add the non-toggle messages back into the storage
            for m in kept:
                messages.add_message(request, m.level, m.message, extra_tags=getattr(m, 'tags', ''))

            messages.success(request, f'Result cards have been {status} for Class {selected_class}, {selected_exam} {selected_year}.')
            return redirect(f"{reverse('myteacher:student_results')}?class_level={selected_class}&exam_type={selected_exam}&exam_year={selected_year}")

    publication = None
    result_published = False
    if selected_class and selected_exam and selected_year:
        publication = StudentResultPublication.objects.filter(
            class_level=selected_class,
            exam_type=selected_exam,
            exam_year=selected_year
        ).first()
        result_published = publication.is_published if publication else False

    class_students = Student.objects.none()
    student_summary = None
    class_summary = []
    manual_result_entries = []

    if selected_class and selected_exam and selected_year:
        result_student_ids = list(
            Mark.objects.filter(
                subject__class_level=selected_class,
                exam_type=selected_exam,
                exam_year=selected_year,
                is_final=True,
            ).values_list('student_id', flat=True).distinct()
        )

        class_students = Student.objects.filter(id__in=result_student_ids).order_by('class_roll')
        if search_query:
            class_students = class_students.filter(
                Q(full_name__icontains=search_query) |
                Q(student_id__icontains=search_query)
            )

        summaries_by_student_id = {}
        for student in class_students:
            summary = get_student_result_summary(student, selected_exam, selected_year)
            if not _has_nonzero_result_marks(summary):
                continue
            summary['verification_url'] = _result_card_verification_url(
                request, student, selected_exam, selected_year
            )
            summary['result_published'] = result_published
            summaries_by_student_id[student.pk] = summary
        class_students = class_students.filter(pk__in=summaries_by_student_id)
        class_summary = [
            summaries_by_student_id[student.pk]
            for student in class_students
        ]

        if student_pk and student_pk.isdigit():
            selected_student = get_object_or_404(
                Student,
                id=int(student_pk),
                id__in=result_student_ids
            )
            student_summary = get_student_result_summary(selected_student, selected_exam, selected_year)
            if not _has_nonzero_result_marks(student_summary):
                raise Http404
            student_summary['verification_url'] = _result_card_verification_url(
                request, selected_student, selected_exam, selected_year
            )
            student_summary['result_published'] = result_published

        if selected_exam:
            manual_exam_labels = [
                label for label, mapped_exam in (
                    ('Half Yearly', 'Half Yearly'),
                    ('Annual Exam', 'Annual'),
                    ('Pre Test Exam', 'Pretest'),
                    ('Test Exam', 'Test'),
                )
                if mapped_exam == selected_exam
            ]
            if is_head_teacher:
                batches = manual_result_batches.filter(
                    class_level=selected_class,
                    exam_type__in=manual_exam_labels,
                    exam_year=int(selected_year),
                ).prefetch_related('students')
                on_entries = []
                on_results = []
                off_entries = []
                off_results = []
                on_items = []
                off_items = []
                ranking_batch = None
                for batch in batches:
                    entries = [
                        entry for entry in batch.students.all()
                        if (
                            entry.result_snapshot
                            and entry.result_snapshot.get('has_marks_entered', True)
                            and _has_nonzero_result_marks(entry.result_snapshot)
                        )
                    ]
                    results = []
                    for entry in entries:
                        result_data = dict(entry.result_snapshot)
                        result_data['student'] = _manual_asr_result_student(
                            entry,
                            batch,
                            _manual_asr_restore_routines(entry.routine_snapshot),
                        )
                        results.append(result_data)
                    if batch.compare_database_ranking:
                        ranking_batch = ranking_batch or batch
                        on_entries.extend(entries)
                        on_results.extend(results)
                        on_items.extend(
                            (entry, result_data, batch)
                            for entry, result_data in zip(entries, results)
                        )
                    else:
                        off_entries.extend(entries)
                        off_results.extend(results)
                        off_items.extend(
                            (entry, result_data, batch)
                            for entry, result_data in zip(entries, results)
                        )
                if ranking_batch:
                    _apply_manual_database_ranking(
                        ranking_batch,
                        on_entries,
                        on_results,
                        selected_exam,
                    )
                if off_entries:
                    _apply_manual_database_ranking(
                        ranking_batch or manual_result_batches.filter(
                            class_level=selected_class
                        ).first(),
                        off_entries,
                        off_results,
                        selected_exam,
                    )
                combined = on_items + off_items
                for entry, result_data, item_batch in combined:
                    if search_query and not (
                        search_query.casefold() in entry.full_name.casefold()
                        or search_query.casefold() in entry.student_id.casefold()
                    ):
                        continue
                    manual_result_entries.append({
                        'batch': item_batch,
                        'student': entry,
                        'result': result_data,
                    })
                manual_result_entries.sort(
                    key=lambda item: item['batch'].created_at,
                    reverse=True,
                )

    can_download = class_teacher_feature_allowed(
        teacher,
        request.user,
        'can_print_result_cards',
        selected_class,
    )

    return render(request, 'myteacher/student_results.html', {
        'teacher': teacher,
        'allowed_classes': result_classes,
        'exam_choices': exam_choices,
        'exam_years': exam_years,
        'selected_class': selected_class,
        'selected_exam': selected_exam,
        'selected_year': selected_year,
        'search_query': search_query,
        'class_students': class_students,
        'manual_result_entries': manual_result_entries,
        'result_data': student_summary,
        'class_summary': class_summary,
        'can_download': can_download,
        'can_print_result_summary': class_teacher_feature_allowed(
            teacher,
            request.user,
            'can_print_result_summary',
            selected_class,
        ),
        'is_head_teacher': is_head_teacher,
        'result_published': result_published,
        'publication': publication,
    })

@login_required
def student_results_pdf_view(request, student_id):
    teacher = request.user.teacher
    selected_exam = request.GET.get('exam_type') or (Mark.EXAM_CHOICES[0][0] if Mark.EXAM_CHOICES else 'Half Yearly')
    selected_year = request.GET.get('exam_year') or str(datetime.date.today().year)
    student = get_object_or_404(Student, id=student_id)

    student_summary = get_student_result_summary(student, selected_exam, selected_year)
    if not student_summary['has_marks'] or not _has_nonzero_result_marks(student_summary):
        raise Http404
    student_summary['verification_url'] = _result_card_verification_url(
        request, student, selected_exam, selected_year
    )
    student_summary['result_published'] = StudentResultPublication.objects.filter(
        class_level=student_summary['result_class'],
        exam_type=selected_exam,
        exam_year=selected_year,
        is_published=True,
    ).exists()
    is_head_teacher = is_head_or_admin(teacher, request.user)
    if not class_teacher_feature_allowed(
        teacher,
        request.user,
        'can_print_result_cards',
        student_summary['result_class'],
    ):
        return HttpResponseForbidden("Result card print permission denied.")

    context = {
        'result_data': student_summary,
        'selected_exam': selected_exam,
        'selected_year': selected_year,
    }
    if request.GET.get('format', '').strip().lower() == 'pdf':
        pdf_bytes = _generate_browser_pdf(
            'myteacher/result_card_print_pdf.html',
            context,
        )
        if pdf_bytes is None:
            return HttpResponse('PDF তৈরি করা যায়নি। Print / Save as PDF option ব্যবহার করুন।', status=500)
        return FileResponse(
            BytesIO(pdf_bytes),
            as_attachment=True,
            filename=f"result-card-{student.student_id or student.pk}.pdf",
            content_type='application/pdf',
        )
    html = get_template('myteacher/result_card_print_pdf.html').render(context)
    return HttpResponse(html, content_type='text/html; charset=utf-8')


@login_required
def student_results_summary_pdf_view(request):
    teacher = getattr(request.user, 'teacher', None)
    is_head_teacher = is_head_or_admin(teacher, request.user)
    reportable_classes = {str(class_level) for class_level in range(6, 11)}
    scope = request.GET.get('scope', 'class')
    selected_class = request.GET.get('class_level', '').strip()
    selected_exam = request.GET.get('exam_type', '').strip()
    selected_year = request.GET.get('exam_year', '').strip()

    if scope not in ('class', 'all') or not selected_exam or not selected_year:
        return HttpResponseBadRequest('A valid report scope, exam, and year are required.')
    try:
        exam_year = int(selected_year)
    except ValueError:
        return HttpResponseBadRequest('A valid exam year is required.')

    marks = Mark.objects.filter(
        exam_type=selected_exam,
        exam_year=exam_year,
        is_final=True,
    )
    manual_exam_labels = [
        label for label in (
            'Half Yearly',
            'Annual Exam',
            'Pre Test Exam',
            'Test Exam',
        )
        if _manual_asr_mark_exam_type(label) == selected_exam
    ]
    manual_result_batches = ManualASRBatch.objects.filter(
        action='result',
        class_level__in=reportable_classes,
        exam_year=exam_year,
        exam_type__in=manual_exam_labels,
    )
    if scope == 'all':
        if not is_head_teacher:
            return HttpResponseForbidden('Only headmaster or assistant headmaster can download all-class reports.')
        class_levels = set(
            marks.filter(subject__class_level__in=reportable_classes)
            .values_list('subject__class_level', flat=True)
        )
        class_levels.update(manual_result_batches.values_list('class_level', flat=True))
        class_levels = sorted(
            class_levels,
            key=lambda class_level: int(class_level) if class_level.isdigit() else 0,
        )
    else:
        if selected_class not in reportable_classes:
            return HttpResponseBadRequest('Class reports are available for classes 6 to 10.')
        if not class_teacher_feature_allowed(
            teacher,
            request.user,
            'can_print_result_summary',
            selected_class,
        ):
            return HttpResponseForbidden('Class result summary print permission denied.')
        class_levels = [selected_class]

    result_groups = []
    for class_level in class_levels:
        student_ids = marks.filter(
            subject__class_level=class_level,
        ).values_list('student_id', flat=True).distinct()
        students = Student.objects.filter(pk__in=student_ids).order_by('class_roll', 'full_name')
        results = []
        for student in students:
            result = get_student_result_summary(student, selected_exam, exam_year)
            if not result['has_marks'] or not _has_nonzero_result_marks(result):
                continue
            result['photo_available'] = bool(
                student.photo and student.photo.storage.exists(student.photo.name)
            )
            results.append(result)
        results.sort(key=lambda result: (
            result['position'] if result['position'] else 999999,
            int(result['student'].class_roll)
            if str(result['student'].class_roll).isdigit()
            else 999999,
            result['student'].full_name,
        ))
        on_entries = []
        on_results = []
        off_entries = []
        off_results = []
        ranking_batch = None
        for batch in manual_result_batches.filter(
            class_level=class_level,
        ).order_by('-created_at', '-pk').prefetch_related('students'):
            for entry in batch.students.all():
                snapshot = entry.result_snapshot
                if (
                    not snapshot
                    or not snapshot.get('has_marks_entered', True)
                    or not _has_nonzero_result_marks(snapshot)
                ):
                    continue
                result = dict(snapshot)
                result['student'] = _manual_asr_result_student(
                    entry,
                    batch,
                    _manual_asr_restore_routines(entry.routine_snapshot),
                )
                result['photo_available'] = bool(
                    result['student'].photo
                    and result['student'].photo.storage.exists(
                        result['student'].photo.name
                    )
                )
                if batch.compare_database_ranking:
                    ranking_batch = ranking_batch or batch
                    on_entries.append(entry)
                    on_results.append(result)
                else:
                    off_entries.append(entry)
                    off_results.append(result)
        if ranking_batch:
            _apply_manual_database_ranking(
                ranking_batch,
                on_entries,
                on_results,
                selected_exam,
            )
        if off_entries:
            _apply_manual_database_ranking(
                ranking_batch or manual_result_batches.filter(class_level=class_level).first(),
                off_entries,
                off_results,
                selected_exam,
            )
        results.extend(on_results)
        results.extend(off_results)
        results.sort(key=lambda result: (
            result['position'] if result.get('position') else 999999,
            int(result['student'].class_roll)
            if str(result['student'].class_roll).isdigit()
            else 999999,
            result['student'].full_name,
        ))

        if results:
            component_fields = (
                'subjective_mark',
                'objective_mark',
                'practical_mark',
                'class_test_mark',
            )
            for result in results:
                for subject_mark in result.get('marks', []):
                    for field in component_fields:
                        value = subject_mark.get(field)
                        show_component = (
                            Decimal(str(value or '0')) != Decimal('0')
                        )
                        if field == 'practical_mark':
                            show_component = show_component and subject_mark.get(
                                'has_practical',
                                bool(value),
                            )
                        subject_mark[f'show_{field}'] = show_component

                for subject_mark in result.get('marks', []):
                    name = str(subject_mark.get('subject_name', '')).strip().casefold()
                    if 'bangla' in name or 'english' in name:
                        if '1st' in name:
                            subject_mark['combined_pair_start'] = True
                            subject_mark['combined_pair_grade'] = subject_mark.get(
                                'combined_grade',
                                subject_mark.get('grade'),
                            )
                            subject_mark['combined_pair_language'] = (
                                'Bangla' if 'bangla' in name else 'English'
                            )
                        elif '2nd' in name:
                            subject_mark['combined_pair_member'] = True

            subject_names = []
            for result in results:
                for subject_mark in result.get('marks', []):
                    subject_name = subject_mark['subject_name']
                    if subject_name not in subject_names:
                        subject_names.append(subject_name)

            for result in results:
                marks_by_exact_name = {
                    subject_mark['subject_name']: subject_mark
                    for subject_mark in result.get('marks', [])
                }
                result['subject_columns'] = [
                    marks_by_exact_name.get(subject_name)
                    for subject_name in subject_names
                ]

            column_weights = [9, 10, 10, 42, 10]
            column_weights.extend([15] * len(subject_names))
            column_weights.extend([20, 14, 14, 16])
            total_column_weight = sum(column_weights)
            column_widths = [
                f'{weight / total_column_weight * 100:.3f}%'
                for weight in column_weights
            ]
            result_groups.append({
                'class_level': class_level,
                'results': results,
                'subjects': subject_names,
                'column_widths': column_widths,
                'column_count': len(column_widths),
            })

    if not result_groups:
        raise Http404

    printed_classes = [str(group['class_level']) for group in result_groups]
    if scope == 'all':
        if len(printed_classes) == 1:
            report_title = f"Class {printed_classes[0]} Result Summary - {selected_exam} {exam_year}"
        elif printed_classes:
            report_title = (
                f"Class {printed_classes[0]} to {printed_classes[-1]} "
                f"Result Summary - {selected_exam} {exam_year}"
            )
        else:
            report_title = f"All Classes Result Summary - {selected_exam} {exam_year}"
    else:
        report_title = f"Class {selected_class} Result Summary - {selected_exam} {exam_year}"

    context = {
        'result_groups': result_groups,
        'selected_exam': selected_exam,
        'selected_year': exam_year,
        'all_classes': scope == 'all',
        'report_title': report_title,
        'school_info': SchoolInfo.objects.first(),
    }
    html = get_template('myteacher/student_results_summary_pdf.html').render(context)
    return HttpResponse(html, content_type='text/html; charset=utf-8')


@login_required
def student_subject_mark_report_view(request):
    teacher = getattr(request.user, 'teacher', None)
    if not is_head_or_admin(teacher, request.user):
        return HttpResponseForbidden('Only headmaster or assistant headmaster can view subject mark reports.')

    class_choices = [('all', 'All Classes')] + list(Student.CLASS_CHOICES)
    exam_choices = Mark.EXAM_CHOICES
    selected_class = request.GET.get('class_level', '').strip()
    selected_exam = request.GET.get('exam_type', '').strip()
    selected_year = request.GET.get('exam_year', '').strip()
    report_rows = []
    report_loaded = False

    if selected_class and selected_class not in dict(class_choices):
        return HttpResponseBadRequest('Select a valid class.')
    if selected_exam and selected_exam not in dict(exam_choices):
        return HttpResponseBadRequest('Select a valid exam.')

    exam_year = None
    if selected_year:
        try:
            exam_year = int(selected_year)
        except ValueError:
            return HttpResponseBadRequest('Select a valid exam year.')

    if selected_class and selected_exam and exam_year is not None:
        assignments_query = TeacherSubjectAssignment.objects.filter(
            subject__is_routine_only=False,
        )
        if selected_class != 'all':
            assignments_query = assignments_query.filter(
                subject__class_level=selected_class,
            )
        assignments = list(assignments_query.select_related(
            'teacher',
            'subject',
        ).order_by(
            'subject__class_level',
            'subject__subject_name',
            'teacher__teacher_name',
        ))
        subjects_by_id = {}
        teachers_by_subject = {}
        for assignment in assignments:
            subject = assignment.subject
            subjects_by_id[subject.pk] = subject
            teachers_by_subject.setdefault(subject.pk, set()).add(
                assignment.teacher.teacher_name
            )

        students_query = Student.objects.filter(old_student_year__isnull=True, departure_status='active')
        if selected_class != 'all':
            students_query = students_query.filter(current_class=selected_class)
        students = list(students_query.order_by(
            'current_class',
            'class_roll',
            'full_name',
        ))
        subject_ids = list(subjects_by_id)
        marks_query = Mark.objects.filter(
            student__old_student_year__isnull=True,
            student__departure_status='active',
            subject_id__in=subject_ids,
            exam_type=selected_exam,
            exam_year=exam_year,
        )
        if selected_class != 'all':
            marks_query = marks_query.filter(student__current_class=selected_class)
        marks = list(marks_query.select_related('student', 'subject'))
        marks_by_subject = {}
        for mark in marks:
            marks_by_subject.setdefault(mark.subject_id, []).append(mark)

        for subject in sorted(
            subjects_by_id.values(),
            key=lambda item: (
                int(item.class_level) if item.class_level.isdigit() else 0,
                item.subject_name.casefold(),
                item.subject_code.casefold(),
            ),
        ):
            eligible_student_ids = {
                student.pk
                for student in students
                if (
                    student.current_class == subject.class_level
                    and (not subject.is_religion_based
                     or subject.effective_religion == student.religion)
                    and subject.is_available_for_student(student)
                )
            }
            subject_marks = [
                mark for mark in marks_by_subject.get(subject.pk, [])
                if mark.student_id in eligible_student_ids
            ]
            marked_student_ids = {mark.student_id for mark in subject_marks}
            finalized_student_ids = {
                mark.student_id for mark in subject_marks if mark.is_final
            }
            zero_mark_student_ids = {
                mark.student_id for mark in subject_marks
                if mark.is_final and mark.total_mark == Decimal('0.00')
            }
            eligible_count = len(eligible_student_ids)
            entered_count = len(marked_student_ids)
            finalized_count = len(finalized_student_ids)
            draft_count = len(marked_student_ids - finalized_student_ids)
            missing_count = max(eligible_count - finalized_count, 0)
            zero_count = len(zero_mark_student_ids)

            if not eligible_count:
                status = 'No eligible students'
            elif not finalized_count:
                status = 'Draft only' if entered_count else 'No marks entered'
            elif missing_count:
                status = 'Final submitted (incomplete)'
            elif zero_count == eligible_count:
                status = 'All marks are 0'
            elif zero_count:
                status = 'Complete (some marks are 0)'
            else:
                status = 'Complete'

            report_rows.append({
                'subject': subject,
                'class_level': subject.class_level,
                'teachers': ', '.join(sorted(teachers_by_subject[subject.pk])),
                'eligible_count': eligible_count,
                'entered_count': entered_count,
                'finalized_count': finalized_count,
                'draft_count': draft_count,
                'missing_count': missing_count,
                'zero_count': zero_count,
                'status': status,
            })
        report_loaded = True

    return render(request, 'myteacher/student_subject_mark_report.html', {
        'class_choices': class_choices,
        'selected_class_label': (
            'All Classes' if selected_class == 'all'
            else dict(class_choices).get(selected_class, '')
        ),
        'exam_choices': exam_choices,
        'selected_class': selected_class,
        'selected_exam': selected_exam,
        'selected_year': selected_year or str(datetime.date.today().year),
        'report_rows': report_rows,
        'report_loaded': report_loaded,
    })


@login_required
def generate_admit_card(request):
    if request.method == 'POST':
        teacher = request.user.teacher
        class_teacher_classes = get_teacher_class_teacher_classes(teacher)
        is_head_teacher = is_head_or_admin(teacher, request.user)
        if not class_teacher_feature_allowed(teacher, request.user, 'can_generate_admit_cards'):
            return HttpResponseForbidden("Admit card permission denied.")
        
        student_ids = request.POST.getlist('student_ids')
        exam_name = request.POST.get('exam_name') or 'Examination'
        exam_year = request.POST.get('exam_year') or datetime.date.today().year

        if not student_ids:
            student_ids = request.POST.getlist('student_ids[]')

        if not student_ids:
            return render(request, 'myteacher/error.html', {'message': 'অনুগ্রহ করে স্টুডেন্ট সিলেক্ট করুন!'})

        students = Student.objects.filter(id__in=student_ids)
        for student in students:
            if not is_head_teacher and student.current_class not in class_teacher_classes:
                return HttpResponseForbidden("You are not authorized to generate admit card for this student!")
        
        students = students.order_by('current_class', 'class_roll')
        exam_title = f"{exam_name} - {exam_year}"
        for student in students:
            student.save_admit_card(exam_type=exam_name, exam_year=exam_year, exam_title=exam_title)
        context = {
            'students': students,
            'exam_title': exam_title,
            'exam_year': exam_year,
            'selected_ids': student_ids,
        }
        return render(request, 'myteacher/admit_card_template.html', context)
    return render(request, 'myteacher/error.html', {'message': 'Invalid Request'})


@login_required
def generate_seat_plan(request):
    if request.method == 'POST':
        teacher = request.user.teacher
        class_teacher_classes = get_teacher_class_teacher_classes(teacher)
        is_head_teacher = is_head_or_admin(teacher, request.user)
        if not class_teacher_feature_allowed(teacher, request.user, 'can_generate_seat_plans'):
            return HttpResponseForbidden("Seat plan permission denied.")
        
        student_ids = request.POST.getlist('student_ids')
        exam_name = request.POST.get('exam_name')
        exam_year = request.POST.get('exam_year')

        if not student_ids:
            student_ids = request.POST.getlist('student_ids[]')

        if not student_ids:
            return render(request, 'myteacher/error.html', {'message': 'অনুগ্রহ করে স্টুডেন্ট সিলেক্ট করুন!'})

        # Validate that all students belong to assigned classes
        students = Student.objects.filter(id__in=student_ids)
        own_class_teacher_classes = get_teacher_own_class_teacher_classes(teacher)
        for student in students:
            if not is_head_teacher and student.current_class not in own_class_teacher_classes:
                return HttpResponseForbidden("You are not authorized to generate seat plan for this student!")
        
        students = students.order_by('current_class', 'class_roll')
        return render(request, 'myteacher/seat_plan_template.html', {
            'students': students,
            'exam_name': exam_name,
            'exam_year': exam_year,
            'logo_url': '/static/images/logo.png',
        })
    return render(request, 'myteacher/error.html', {'message': 'Invalid Request'})


def _manual_asr_allowed(request):
    teacher = getattr(request.user, 'teacher', None)
    if is_head_or_admin(teacher, request.user):
        return True
    if not teacher or not teacher.is_class_teacher:
        return False
    return bool(getattr(teacher, 'can_use_manual_asr', False))


def _manual_asr_context(request, action):
    get_value = lambda key, default='': request.GET.get(key, request.POST.get(key, default))
    result_mode = get_value('result_mode')
    if result_mode not in ('all_at_once', 'teacher_entry'):
        result_mode = ''
    class_level = get_value('class_level').strip()
    valid_classes = dict(Student.CLASS_CHOICES)
    if class_level not in valid_classes:
        class_level = ''

    exam_type = get_value('exam_type').strip()
    valid_exams = dict(ExamRoutine.EXAM_CHOICES)
    if exam_type not in valid_exams:
        exam_type = ''

    exam_year = get_value('exam_year').strip() or str(datetime.date.today().year)
    try:
        exam_year = str(int(exam_year))
    except ValueError:
        exam_year = str(datetime.date.today().year)

    group = request.GET.get(
        'group',
        request.POST.get('routine_group', request.POST.get('group', '')),
    ).strip()
    if group not in dict(Subject._meta.get_field('group_name').choices):
        group = ''
    religion = request.GET.get(
        'religion',
        request.POST.get('routine_religion', request.POST.get('religion', '')),
    ).strip()
    if religion not in dict(Student.RELIGION_CHOICES):
        religion = ''
    compare_database_ranking = get_value('compare_database_ranking', '').strip().lower() in (
        '1',
        'true',
        'yes',
        'on',
    )

    routines = ExamRoutine.objects.none()
    subjects = Subject.objects.none()
    if class_level:
        routine_filters = {'class_name': class_level, 'exam_year': int(exam_year)}
        if exam_type:
            routine_filters['exam_type'] = exam_type
        routines = ExamRoutine.objects.filter(**routine_filters).order_by('exam_date')
        if class_level in ('9', '10'):
            if group:
                routines = routines.filter(
                    Q(group_name=group) | Q(group_name='') | Q(group_name__isnull=True)
                )
            else:
                routines = routines.filter(
                    Q(group_name='') | Q(group_name__isnull=True)
                )
        if religion:
            routine_rows = list(routines)
            routine_subjects = Subject.objects.filter(
                class_level=class_level,
                subject_name__in={routine.subject_name for routine in routine_rows},
            )
            matching_routines = []
            for routine in routine_rows:
                matching_subjects = [
                    subject for subject in routine_subjects
                    if subject.subject_name == routine.subject_name
                ]
                exact_code_subjects = [
                    subject for subject in matching_subjects
                    if subject.subject_code == routine.subject_code
                ]
                if exact_code_subjects:
                    matching_subjects = exact_code_subjects
                group_subjects = [
                    subject for subject in matching_subjects
                    if (subject.group_name or '') == (routine.group_name or '')
                ]
                if group_subjects:
                    matching_subjects = group_subjects
                religions = {
                    subject.effective_religion
                    for subject in matching_subjects
                    if subject.effective_religion != 'None'
                }
                if not religions:
                    subject_name = routine.subject_name.strip().lower()
                    religions = {
                        value for keyword, value in (
                            ('islam', 'Islam'),
                            ('hindu', 'Hindu'),
                            ('buddhist', 'Buddhist'),
                            ('christian', 'Christian'),
                        )
                        if keyword in subject_name
                    }
                if not religions or religion in religions:
                    matching_routines.append(routine)
            routines = matching_routines
        subjects = Subject.objects.filter(
            class_level=class_level,
            is_routine_only=False,
        ).order_by('subject_name')
        if class_level in ('9', '10'):
            if group:
                subjects = subjects.filter(Q(group_name='') | Q(group_name=group))
            else:
                subjects = subjects.filter(group_name='')
        if religion:
            subjects = [
                subject for subject in subjects
                if not subject.is_religion_based or subject.effective_religion == religion
            ]

    return {
        'action': action,
        'result_mode': result_mode,
        'class_choices': Student.CLASS_CHOICES,
        'exam_choices': ExamRoutine.EXAM_CHOICES,
        'group_choices': Subject._meta.get_field('group_name').choices,
        'religion_choices': Student.RELIGION_CHOICES,
        'selected_class': class_level,
        'selected_exam': exam_type,
        'selected_year': exam_year,
        'selected_group': group,
        'selected_religion': religion,
        'compare_database_ranking': compare_database_ranking,
        'routines': routines,
        'subjects': subjects,
        'loaded': bool(class_level),
    }


def _manual_asr_photo(uploaded):
    if not uploaded:
        return None
    if uploaded.size > 5 * 1024 * 1024:
        raise ValueError('ছবির সাইজ ৫ MB-এর কম হতে হবে।')

    from PIL import Image, UnidentifiedImageError

    try:
        image = Image.open(uploaded)
        if image.format not in ('JPEG', 'PNG', 'WEBP'):
            raise ValueError('শুধু JPG, PNG অথবা WEBP ছবি ব্যবহার করুন।')
        image.verify()
    except (UnidentifiedImageError, OSError):
        raise ValueError('আপলোড করা ফাইলটি বৈধ ছবি নয়।')

    uploaded.seek(0)
    return uploaded


def _manual_asr_post_value(request, name, index):
    values = request.POST.getlist(name)
    if index < len(values):
        return values[index].strip()
    return request.POST.get(name, '').strip()


def _manual_asr_entry_data(request, index, uploaded_photo):
    religions = request.POST.getlist('student_religion')
    groups = request.POST.getlist('student_group')
    entry = {
        'full_name': _manual_asr_post_value(request, 'full_name', index),
        'student_id': _manual_asr_post_value(request, 'student_id', index),
        'father_name': _manual_asr_post_value(request, 'father_name', index),
        'mother_name': _manual_asr_post_value(request, 'mother_name', index),
        'roll_no': _manual_asr_post_value(request, 'class_roll', index),
        'section': _manual_asr_post_value(request, 'section', index),
        'session': _manual_asr_post_value(request, 'student_session', index),
        'religion': religions[index].strip() if index < len(religions) else request.POST.get('religion', '').strip(),
        'group': groups[index].strip() if index < len(groups) else request.POST.get('group', '').strip(),
        'photo': _manual_asr_photo(uploaded_photo),
    }
    for field in ('full_name', 'father_name', 'mother_name'):
        if len(entry[field]) > 100:
            raise ValueError(f'{field.replace("_", " ").title()} ১০০ অক্ষরের মধ্যে লিখুন।')
    if len(entry['student_id']) > 50 or len(entry['roll_no']) > 30:
        raise ValueError('Student ID ৫০ এবং Roll No ৩০ অক্ষরের মধ্যে লিখুন।')
    if len(entry['section']) > 50 or len(entry['session']) > 20:
        raise ValueError('Section ৫০ এবং Session ২০ অক্ষরের মধ্যে লিখুন।')
    return entry


def _manual_asr_mark_values(request, subjects, student_index):
    mark_values = {}
    for subject in subjects:
        values = []
        for field in ('subjective', 'objective', 'practical', 'class_test'):
            raw_value = request.POST.get(
                f'mark_{student_index}_{subject.pk}_{field}',
                request.POST.get(f'mark_{subject.pk}_{field}', ''),
            ).strip() or '0'
            try:
                value = Decimal(raw_value)
            except InvalidOperation:
                raise ValueError(f'{subject.subject_name}: নম্বর সঠিকভাবে লিখুন।')
            if not value.is_finite():
                raise ValueError(f'{subject.subject_name}: নম্বর সঠিকভাবে লিখুন।')
            if value < 0:
                raise ValueError(f'{subject.subject_name}: নম্বর ঋণাত্মক হতে পারবে না।')
            values.append(value)
        subjective, objective, practical, class_test = values
        obtained = sum(values, Decimal('0.00'))
        if obtained > subject.full_mark_value:
            raise ValueError(f'{subject.subject_name}: প্রাপ্ত নম্বর পূর্ণ নম্বরের বেশি হতে পারবে না।')
        mark_values[subject.pk] = {
            'subject': subject,
            'subjective_mark': subjective,
            'objective_mark': objective,
            'practical_mark': practical,
            'class_test_mark': class_test,
        }
    return mark_values


def _manual_asr_has_entered_marks(request, subjects, student_index):
    for subject in subjects:
        for field in ('subjective', 'objective', 'practical', 'class_test'):
            value = request.POST.get(
                f'mark_{student_index}_{subject.pk}_{field}',
                request.POST.get(f'mark_{subject.pk}_{field}', ''),
            )
            if value.strip():
                return True
    return False


def _manual_asr_manual_marks_snapshot(student_marks):
    return {
        str(subject_id): {
            field: str(mark_values_for_subject[field])
            for field in (
                'subjective_mark',
                'objective_mark',
                'practical_mark',
                'class_test_mark',
            )
        }
        for subject_id, mark_values_for_subject in student_marks.items()
    }


def _manual_asr_result_student(entry, batch, routines):
    return SimpleNamespace(
        full_name=entry.full_name,
        student_id=entry.student_id,
        father_name=entry.father_name,
        mother_name=entry.mother_name,
        class_roll=entry.roll_no,
        section=entry.section,
        session=entry.session or batch.exam_year,
        religion=entry.religion,
        current_class=batch.class_level,
        group=entry.group,
        shift='Day',
        photo=entry.photo,
        get_routines=lambda: routines,
    )


def _manual_asr_temporary_student(entry, batch):
    student_id = str(secrets.randbelow(10_000_000)).zfill(7)
    while Student.objects.filter(student_id=student_id).exists():
        student_id = str(secrets.randbelow(10_000_000)).zfill(7)
    try:
        class_roll = int(entry.roll_no)
    except (TypeError, ValueError):
        class_roll = 0
    if class_roll < 0:
        class_roll = 0
    return Student.objects.create(
        full_name=entry.full_name,
        father_name=entry.father_name,
        mother_name=entry.mother_name,
        student_id=student_id,
        gender='Other',
        current_class=batch.class_level,
        class_roll=class_roll,
        shift='Day',
        mobile_num='',
        group=entry.group or None,
        religion=entry.religion or 'Islam',
        login_enabled=False,
        photo=entry.photo.name if entry.photo else '',
    )


@login_required
def manual_asr_view(request):
    if not _manual_asr_allowed(request):
        return HttpResponseForbidden("Only headmaster or assistant headmaster can use Manual ASR.")

    action = request.POST.get('action', '') if request.method == 'POST' else request.GET.get('action', '')
    if action not in ('seat', 'admit', 'result'):
        action = ''

    teacher = getattr(request.user, 'teacher', None)
    if action and not class_teacher_feature_allowed(teacher, request.user, 'can_use_manual_asr'):
        return HttpResponseForbidden("Manual ASR permission denied.")

    context = _manual_asr_context(request, action)
    if request.method == 'POST':
        if not action:
            return HttpResponseBadRequest('Select a Manual ASR document type.')
        if not context['result_mode']:
            context['error'] = 'Manual document তৈরি অথবা Teacher Mark Entry-তে student যোগ—একটি option নির্বাচন করুন।'
            return render(request, 'myteacher/manual_asr.html', context)
        class_level = request.POST.get('class_level', '').strip()
        if class_level not in dict(Student.CLASS_CHOICES):
            context['error'] = 'শ্রেণি নির্বাচন করুন।'
            return render(request, 'myteacher/manual_asr.html', context)

        try:
            student_count = len(request.POST.getlist('full_name'))
            if not student_count:
                context['error'] = 'কমপক্ষে একজন শিক্ষার্থীর এন্ট্রি যোগ করুন।'
                return render(request, 'myteacher/manual_asr.html', context)
            photos = [
                _manual_asr_photo(request.FILES.get(f'photo_{index}'))
                for index in range(student_count)
            ]
            entry_data = [
                _manual_asr_entry_data(request, index, photos[index])
                for index in range(student_count)
            ]
            if context['result_mode'] == 'teacher_entry':
                roll_numbers = []
                for data in entry_data:
                    if not data['full_name']:
                        raise ValueError('শিক্ষার্থীর নাম লিখুন।')
                    try:
                        roll_number = int(data['roll_no'])
                    except (TypeError, ValueError):
                        raise ValueError('প্রতিটি শিক্ষার্থীর সঠিক roll number লিখুন।')
                    if roll_number <= 0:
                        raise ValueError('Roll number অবশ্যই ১ বা তার বেশি হতে হবে।')
                    data['roll_no'] = str(roll_number)
                    roll_numbers.append(roll_number)
                    if class_level in ('9', '10') and data['group'] not in ('Science', 'Commerce', 'Arts'):
                        raise ValueError('Class 9/10-এর প্রতিটি শিক্ষার্থীর group নির্বাচন করুন।')
                    if data['religion'] and data['religion'] not in dict(Student.RELIGION_CHOICES):
                        raise ValueError('শিক্ষার্থীর সঠিক religion নির্বাচন করুন।')

                if len(set(roll_numbers)) != len(roll_numbers):
                    raise ValueError('একই submission-এ একই roll number একাধিকবার দেওয়া যাবে না।')

                existing_rolls = list(Student.objects.filter(
                    current_class=class_level,
                    old_student_year__isnull=True,
                    departure_status='active',
                    class_roll__in=roll_numbers,
                ).values_list('class_roll', flat=True))
                if existing_rolls:
                    rolls = ', '.join(str(roll) for roll in sorted(set(existing_rolls)))
                    raise ValueError(
                        f'এই class-এ roll {rolls} আগে থেকেই আছে। Existing student-কে আবার যোগ করবেন না।'
                    )

            subjects = list(context['subjects'])
            mark_values = [
                _manual_asr_mark_values(request, subjects, index)
                for index in range(student_count)
            ] if action == 'result' and context['result_mode'] == 'all_at_once' else []
        except ValueError as error:
            context['error'] = str(error)
            return render(request, 'myteacher/manual_asr.html', context)

        exam_name = request.POST.get('exam_name', '').strip() or context['selected_exam'] or 'Examination'
        if len(exam_name) > 100:
            context['error'] = 'Exam name ১০০ অক্ষরের মধ্যে লিখুন।'
            return render(request, 'myteacher/manual_asr.html', context)
        routine_snapshot = [
            {
                'exam_date': routine.exam_date.isoformat(),
                'subject_name': routine.subject_name,
                'subject_code': routine.subject_code,
                'exam_time': routine.exam_time,
            }
            for routine in context['routines']
        ]
        with transaction.atomic():
            if context['result_mode'] == 'teacher_entry':
                for data in entry_data:
                    Student.objects.create(
                        photo='',
                        full_name=data['full_name'],
                        father_name='',
                        mother_name='',
                        student_id='',
                        gender='Other',
                        current_class=class_level,
                        class_roll=int(data['roll_no']),
                        shift='Day',
                        mobile_num='',
                        group=data['group'] or None,
                        religion=data['religion'] or 'Islam',
                        login_enabled=False,
                    )
                messages.success(
                    request,
                    f'{len(entry_data)} জন শিক্ষার্থী Class {class_level}-এ যোগ হয়েছে। '
                    'তারা এখন assigned subject-এর Teacher Mark Entry-তে দেখা যাবে।',
                )
                return redirect(
                    f"{reverse('myteacher:mark_entry')}?class_level={class_level}"
                )

            batch = ManualASRBatch.objects.create(
                created_by=request.user,
                action=action,
                class_level=class_level,
                exam_type=context['selected_exam'],
                exam_name=exam_name,
                exam_year=int(context['selected_year']),
                compare_database_ranking=bool(context['compare_database_ranking']),
            )
            saved_students = [
                ManualASRStudent.objects.create(
                    batch=batch,
                    position=index + 1,
                    routine_snapshot=routine_snapshot,
                    **data,
                )
                for index, data in enumerate(entry_data)
            ]

            if action == 'seat':
                students = [
                    _manual_asr_result_student(
                        entry,
                        batch,
                        _manual_asr_restore_routines(entry.routine_snapshot),
                    )
                    for entry in saved_students
                ]
                return render(request, 'myteacher/seat_plan_template.html', {
                    'students': students,
                    'exam_name': exam_name,
                    'exam_year': context['selected_year'],
                    'logo_url': '/static/images/logo.png',
                    'manual_asr': True,
                    'saved_batch': batch,
                })
            if action == 'admit':
                students = [
                    _manual_asr_result_student(
                        entry,
                        batch,
                        _manual_asr_restore_routines(entry.routine_snapshot),
                    )
                    for entry in saved_students
                ]
                return render(request, 'myteacher/admit_card_template.html', {
                    'students': students,
                    'exam_title': f"{exam_name} - {context['selected_year']}",
                    'exam_year': context['selected_year'],
                    'saved_batch': batch,
                })

            result_exam_type = {
                'Half Yearly': 'Half Yearly',
                'Annual Exam': 'Annual',
                'Pre Test Exam': 'Pretest',
                'Test Exam': 'Test',
            }.get(context['selected_exam'], 'Half Yearly')
            has_marks_by_student = [
                _manual_asr_has_entered_marks(request, subjects, index)
                for index in range(len(saved_students))
            ]
            temporary_students = []
            marked_entries = []
            marked_student_marks = []
            unmarked_student_count = 0
            for entry, student_marks, has_marks in zip(
                saved_students,
                mark_values,
                has_marks_by_student,
            ):
                if not has_marks:
                    entry.result_snapshot = {
                        'has_marks_entered': False,
                        'manual_marks': _manual_asr_manual_marks_snapshot(student_marks),
                    }
                    entry.save(update_fields=['result_snapshot'])
                    unmarked_student_count += 1
                    continue
                temporary_student = _manual_asr_temporary_student(entry, batch)
                temporary_students.append(temporary_student)
                marked_entries.append(entry)
                marked_student_marks.append(student_marks)
                Mark.objects.bulk_create([
                    Mark(
                        student=temporary_student,
                        subject=mark_values_for_subject['subject'],
                        exam_type=result_exam_type,
                        exam_year=batch.exam_year,
                        objective_mark=mark_values_for_subject['objective_mark'],
                        subjective_mark=mark_values_for_subject['subjective_mark'],
                        practical_mark=mark_values_for_subject['practical_mark'],
                        class_test_mark=mark_values_for_subject['class_test_mark'],
                    )
                    for mark_values_for_subject in student_marks.values()
                ])

            results = []
            for entry, temporary_student in zip(marked_entries, temporary_students):
                result_data = get_student_result_summary(
                    temporary_student,
                    result_exam_type,
                    batch.exam_year,
                )
                result_data['student'].student_id = entry.student_id
                result_data['student'].class_roll = entry.roll_no
                results.append(result_data)
            _apply_manual_database_ranking(
                batch,
                marked_entries,
                results,
                result_exam_type,
                excluded_student_ids=[student.pk for student in temporary_students],
            )
            for entry, result_data, student_marks in zip(
                marked_entries,
                results,
                marked_student_marks,
            ):
                entry.result_snapshot = {
                    key: value for key, value in result_data.items()
                    if key != 'student'
                }
                entry.result_snapshot['has_marks_entered'] = True
                entry.result_snapshot['manual_marks'] = _manual_asr_manual_marks_snapshot(
                    student_marks
                )
                entry.save(update_fields=['result_snapshot'])

            Student.objects.filter(pk__in=[student.pk for student in temporary_students]).delete()
            return render(request, 'myteacher/manual_asr_result.html', {
                'results': results,
                'unmarked_student_count': unmarked_student_count,
                'selected_exam': exam_name,
                'selected_year': context['selected_year'],
                'saved_batch': batch,
            })

    return render(request, 'myteacher/manual_asr.html', context)


def _manual_asr_restore_routines(snapshot):
    return [
        SimpleNamespace(
            exam_date=datetime.date.fromisoformat(item['exam_date']),
            subject_name=item['subject_name'],
            display_subject_name=item['subject_name'],
            subject_code=item['subject_code'],
            exam_time=item['exam_time'],
        )
        for item in snapshot
    ]


@login_required
def manual_asr_saved_view(request):
    if not _manual_asr_allowed(request):
        return HttpResponseForbidden("Only headmaster or assistant headmaster can access saved Manual ASR documents.")
    batches = ManualASRBatch.objects.prefetch_related('students')
    return render(request, 'myteacher/manual_asr_saved.html', {'batches': batches})


def _manual_asr_saved_edit_context(batch, entries, post_data=None):
    subjects = list(Subject.objects.filter(
        class_level=batch.class_level,
        is_routine_only=False,
    ).order_by('subject_name'))
    subject_by_id = {str(subject.pk): subject for subject in subjects}
    entry_marks = []

    for entry in entries:
        saved_marks = entry.result_snapshot.get('manual_marks') or {}
        marks_by_subject = {
            subject_by_id[subject_id].pk: values
            for subject_id, values in saved_marks.items()
            if subject_id in subject_by_id
        }

        if not marks_by_subject:
            used_subject_ids = set()
            for saved_mark in entry.result_snapshot.get('marks', []):
                saved_name = str(saved_mark.get('subject_name', '')).casefold()
                saved_code = str(saved_mark.get('subject_code', '')).strip()
                candidates = [
                    subject for subject in subjects
                    if subject.pk not in used_subject_ids
                    and saved_code
                    and subject.subject_code == saved_code
                ]
                if '1st' in saved_name:
                    typed_candidates = [subject for subject in candidates if subject.subject_type == '1']
                    candidates = typed_candidates or candidates
                elif '2nd' in saved_name:
                    typed_candidates = [subject for subject in candidates if subject.subject_type == '2']
                    candidates = typed_candidates or candidates
                if not candidates:
                    normalized_name = saved_name.replace('(4th subject)', '').strip()
                    for suffix in (' 1st', ' 2nd'):
                        if normalized_name.endswith(suffix):
                            normalized_name = normalized_name[:-len(suffix)].strip()
                    candidates = [
                        subject for subject in subjects
                        if subject.pk not in used_subject_ids
                        and subject.subject_name.casefold() == normalized_name
                    ]
                if candidates:
                    subject = candidates[0]
                    used_subject_ids.add(subject.pk)
                    marks_by_subject[subject.pk] = saved_mark

        entry_marks.append(marks_by_subject)

    subject_ids = {
        subject_id
        for marks_by_subject in entry_marks
        for subject_id in marks_by_subject
    }
    editable_subjects = [subject for subject in subjects if subject.pk in subject_ids]
    edit_entries = []
    for index, (entry, marks_by_subject) in enumerate(zip(entries, entry_marks)):
        has_marks_entered = entry.result_snapshot.get('has_marks_entered', True)
        mark_rows = []
        for subject in editable_subjects:
            values = marks_by_subject.get(subject.pk, {})
            mark_rows.append({
                'subject': subject,
                'subjective_mark': values.get('subjective_mark', '0') if has_marks_entered else '',
                'objective_mark': values.get('objective_mark', '0') if has_marks_entered else '',
                'practical_mark': values.get('practical_mark', '0') if has_marks_entered else '',
                'class_test_mark': values.get('class_test_mark', '0') if has_marks_entered else '',
            })
        edit_entry = {
            'entry': entry,
            'index': index,
            'has_marks_entered': has_marks_entered,
            'full_name': entry.full_name,
            'student_id': entry.student_id,
            'roll_no': entry.roll_no,
            'mark_rows': mark_rows,
        }
        if post_data is not None:
            for field, form_field in (
                ('full_name', 'full_name'),
                ('student_id', 'student_id'),
                ('roll_no', 'class_roll'),
            ):
                values = post_data.getlist(form_field)
                if index < len(values):
                    edit_entry[field] = values[index]
            for row in mark_rows:
                for field in (
                    'subjective_mark',
                    'objective_mark',
                    'practical_mark',
                    'class_test_mark',
                ):
                    row[field] = post_data.get(
                        f"mark_{index}_{row['subject'].pk}_{field[:-5]}",
                        row[field],
                    )
        edit_entries.append(edit_entry)

    return {
        'batch': batch,
        'edit_entries': edit_entries,
        'subjects': editable_subjects,
    }


@login_required
def manual_asr_saved_edit_view(request, batch_id):
    if not _manual_asr_allowed(request):
        return HttpResponseForbidden("Only headmaster or assistant headmaster can edit saved Manual ASR results.")
    batch = get_object_or_404(ManualASRBatch, pk=batch_id, action='result')
    entries = list(batch.students.all())
    context = _manual_asr_saved_edit_context(
        batch,
        entries,
        request.POST if request.method == 'POST' else None,
    )

    if request.method == 'POST':
        names = request.POST.getlist('full_name')
        student_ids = request.POST.getlist('student_id')
        roll_numbers = request.POST.getlist('class_roll')
        compare_database_ranking = request.POST.get(
            'compare_database_ranking',
            '',
        ).strip().lower() in ('1', 'true', 'yes', 'on')
        if not (
            len(names) == len(entries)
            and len(student_ids) == len(entries)
            and len(roll_numbers) == len(entries)
        ):
            context['error'] = 'শিক্ষার্থীর তথ্য অসম্পূর্ণ। পৃষ্ঠাটি refresh করে আবার চেষ্টা করুন।'
            return render(request, 'myteacher/manual_asr_saved_edit.html', context)

        try:
            if not context['subjects']:
                raise ValueError('এই saved result-এ edit করার subject marks পাওয়া যায়নি।')
            for name, student_id, roll_number in zip(names, student_ids, roll_numbers):
                if not name.strip():
                    raise ValueError('প্রতিটি শিক্ষার্থীর নাম লিখুন।')
                if len(name) > 150 or len(student_id) > 50 or len(roll_number) > 30:
                    raise ValueError('নাম, Student ID অথবা Roll-এর দৈর্ঘ্য সীমার মধ্যে রাখুন।')
            mark_values = [
                _manual_asr_mark_values(request, context['subjects'], index)
                for index in range(len(entries))
            ]
            has_marks_by_student = [
                _manual_asr_has_entered_marks(request, context['subjects'], index)
                for index in range(len(entries))
            ]
        except ValueError as error:
            context['error'] = str(error)
            return render(request, 'myteacher/manual_asr_saved_edit.html', context)

        result_exam_type = _manual_asr_mark_exam_type(batch.exam_type) or batch.exam_type
        with transaction.atomic():
            batch.compare_database_ranking = compare_database_ranking
            batch.save(update_fields=['compare_database_ranking'])
            temporary_students = []
            marked_entries = []
            marked_student_marks = []
            for index, (entry, student_marks, has_marks) in enumerate(zip(
                entries,
                mark_values,
                has_marks_by_student,
            )):
                entry.full_name = names[index].strip()
                entry.student_id = student_ids[index].strip()
                entry.roll_no = roll_numbers[index].strip()
                if not has_marks:
                    entry.result_snapshot = {
                        'has_marks_entered': False,
                        'manual_marks': _manual_asr_manual_marks_snapshot(student_marks),
                    }
                    entry.save(update_fields=[
                        'full_name',
                        'student_id',
                        'roll_no',
                        'result_snapshot',
                    ])
                    continue
                temporary_student = _manual_asr_temporary_student(entry, batch)
                temporary_students.append(temporary_student)
                marked_entries.append(entry)
                marked_student_marks.append(student_marks)
                Mark.objects.bulk_create([
                    Mark(
                        student=temporary_student,
                        subject=mark_values_for_subject['subject'],
                        exam_type=result_exam_type,
                        exam_year=batch.exam_year,
                        objective_mark=mark_values_for_subject['objective_mark'],
                        subjective_mark=mark_values_for_subject['subjective_mark'],
                        practical_mark=mark_values_for_subject['practical_mark'],
                        class_test_mark=mark_values_for_subject['class_test_mark'],
                    )
                    for mark_values_for_subject in student_marks.values()
                ])

            results = []
            for entry, temporary_student in zip(marked_entries, temporary_students):
                result_data = get_student_result_summary(
                    temporary_student,
                    result_exam_type,
                    batch.exam_year,
                )
                result_data['student'].student_id = entry.student_id
                result_data['student'].class_roll = entry.roll_no
                results.append(result_data)
            _apply_manual_database_ranking(
                batch,
                marked_entries,
                results,
                result_exam_type,
                excluded_student_ids=[student.pk for student in temporary_students],
            )
            for entry, result_data, student_marks in zip(
                marked_entries,
                results,
                marked_student_marks,
            ):
                entry.result_snapshot = {
                    key: value for key, value in result_data.items()
                    if key != 'student'
                }
                entry.result_snapshot['has_marks_entered'] = True
                entry.result_snapshot['manual_marks'] = _manual_asr_manual_marks_snapshot(
                    student_marks
                )
                entry.save(update_fields=[
                    'full_name',
                    'student_id',
                    'roll_no',
                    'result_snapshot',
                ])

            Student.objects.filter(pk__in=[student.pk for student in temporary_students]).delete()

        messages.success(request, 'Manual ASR result edit করে আবার save করা হয়েছে।')
        return redirect(
            f"{reverse('myteacher:student_results')}?class_level={batch.class_level}"
            f"&exam_type={result_exam_type}&exam_year={batch.exam_year}"
        )

    return render(request, 'myteacher/manual_asr_saved_edit.html', context)


@login_required
def manual_asr_saved_print_view(request, batch_id, student_id=None):
    if not _manual_asr_allowed(request):
        return HttpResponseForbidden("Only headmaster or assistant headmaster can print saved Manual ASR documents.")
    batch = get_object_or_404(ManualASRBatch, pk=batch_id)
    students = batch.students.all()
    if student_id is not None:
        students = students.filter(pk=student_id)
        if not students.exists():
            return HttpResponseBadRequest('The selected student is not part of this saved batch.')

    if batch.action == 'result':
        all_entries = list(batch.students.all())
        if any(not entry.result_snapshot for entry in all_entries):
            return HttpResponse('Saved result data is unavailable for this batch.', status=500)
        printable_entries = [
            entry for entry in all_entries
            if entry.result_snapshot.get('has_marks_entered', True)
            and _has_nonzero_result_marks(entry.result_snapshot)
        ]
        if student_id is not None:
            if not any(entry.pk == student_id for entry in printable_entries):
                return HttpResponseBadRequest('No result card is available because this student has no marks.')
            entries = [entry for entry in printable_entries if entry.pk == student_id]
        else:
            entries = printable_entries
        if not entries:
            return HttpResponse('No result cards are available because no marks have been entered.')

        all_results = []
        for entry in printable_entries:
            result_data = dict(entry.result_snapshot)
            result_data['student'] = _manual_asr_result_student(
                entry,
                batch,
                _manual_asr_restore_routines(entry.routine_snapshot),
            )
            all_results.append(result_data)
        _apply_manual_database_ranking(
            batch,
            printable_entries,
            all_results,
            _manual_asr_mark_exam_type(batch.exam_type) or batch.exam_type,
        )
        selected_entry_ids = {entry.pk for entry in entries}
        results = [result for entry, result in zip(printable_entries, all_results)
                   if entry.pk in selected_entry_ids]
        if request.GET.get('format', '').strip().lower() == 'pdf':
            pdf_bytes = _generate_browser_pdf(
                'myteacher/manual_asr_result.html',
                {
                    'results': results,
                    'selected_exam': batch.exam_name or batch.exam_type or 'Examination',
                    'selected_year': batch.exam_year,
                    'saved_batch': batch,
                },
            )
            if pdf_bytes is None:
                return HttpResponse('PDF তৈরি করা যায়নি।', status=500)
            return FileResponse(
                BytesIO(pdf_bytes),
                as_attachment=True,
                filename=f"manual-asr-result-{batch.pk}.pdf",
                content_type='application/pdf',
            )
        return render(request, 'myteacher/manual_asr_result.html', {
            'results': results,
            'selected_exam': batch.exam_name or batch.exam_type or 'Examination',
            'selected_year': batch.exam_year,
            'saved_batch': batch,
        })

    entries = list(students)
    print_students = [
        _manual_asr_result_student(
            entry,
            batch,
            _manual_asr_restore_routines(entry.routine_snapshot),
        )
        for entry in entries
    ]
    if batch.action == 'seat':
        return render(request, 'myteacher/seat_plan_template.html', {
            'students': print_students,
            'exam_name': batch.exam_name or batch.exam_type or 'Examination',
            'exam_year': batch.exam_year,
            'logo_url': '/static/images/logo.png',
            'manual_asr': True,
            'saved_batch': batch,
        })
    return render(request, 'myteacher/admit_card_template.html', {
        'students': print_students,
        'exam_title': f"{batch.exam_name or batch.exam_type or 'Examination'} - {batch.exam_year}",
        'exam_year': batch.exam_year,
        'saved_batch': batch,
    })

# models.py-তে যোগ করুন
def get_routines(self):
    return ExamRoutine.objects.filter(class_name=self.current_class).order_by('exam_date')

@login_required
def student_list_view(request):
    teacher = request.user.teacher
    is_head_teacher = is_head_or_admin(teacher, request.user)
    class_filter = request.GET.get('class_filter', '')

    if is_head_teacher:
        students_qs = Student.objects.filter(old_student_year__isnull=True, departure_status='active')
    else:
        allowed_classes = get_teacher_allowed_classes(teacher)
        own_class_teacher_classes = get_teacher_own_class_teacher_classes(teacher)
        if own_class_teacher_classes:
            allowed_classes = list(set(allowed_classes) | set(own_class_teacher_classes))
        students_qs = Student.objects.filter(
            current_class__in=allowed_classes,
            old_student_year__isnull=True,
            departure_status='active',
        )

    if class_filter:
        students_qs = students_qs.filter(current_class=class_filter)

    students = students_qs.order_by('current_class', 'class_roll')
    can_generate_admit = class_teacher_feature_allowed(
        teacher,
        request.user,
        'can_generate_admit_cards',
        class_filter or None,
    )
    can_generate_seat = class_teacher_feature_allowed(
        teacher,
        request.user,
        'can_generate_seat_plans',
        class_filter or None,
    )
    return render(request, 'myteacher/student_list.html', {
        'students': students,
        'selected_class': class_filter,
        'is_head_teacher': is_head_teacher,
        'can_generate_admit': can_generate_admit,
        'can_generate_seat': can_generate_seat,
    })


@login_required
def student_list_report_view(request):
    teacher = request.user.teacher
    is_head_teacher = is_head_or_admin(teacher, request.user)
    if not class_teacher_feature_allowed(teacher, request.user, 'can_print_student_list'):
        return HttpResponseForbidden('Student list print permission denied.')

    if is_head_teacher:
        selected_class = request.GET.get('class_filter', 'all')
        class_options = [{'value': 'all', 'label': 'All Classes'}] + [
            {'value': value, 'label': f'Class {value}'} for value, _ in Student.CLASS_CHOICES
        ]
        students = Student.objects.filter(
            old_student_year__isnull=True,
            departure_status='active',
        ).order_by('current_class', 'class_roll')
        if selected_class and selected_class != 'all':
            students = students.filter(current_class=selected_class)
    else:
        selected_class = teacher.class_teacher_of or 'all'
        class_options = [{'value': selected_class, 'label': f'Class {selected_class}'}] if selected_class else []
        students = Student.objects.filter(
            current_class=selected_class,
            old_student_year__isnull=True,
            departure_status='active',
        ).order_by('class_roll') if selected_class else Student.objects.none()

    class_groups = []
    if selected_class == 'all':
        for class_level, group in groupby(students, key=lambda s: s.current_class):
            class_groups.append({'class_level': class_level, 'students': list(group)})
    else:
        class_groups.append({'class_level': selected_class, 'students': list(students)})

    selected_label = 'All Classes' if selected_class == 'all' else f'Class {selected_class}'

    return render(request, 'myteacher/student_list_report.html', {
        'school_name': 'খন্দকার নাসের উদ্দীন মাধ্যমিক বিদ্যালয়',
        'logo_url': '/static/images/logo.png',
        'class_groups': class_groups,
        'generated_on': datetime.date.today(),
        'selected_class': selected_class,
        'selected_label': selected_label,
        'class_options': class_options,
    })
