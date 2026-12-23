import mimetypes
import os
import logging
import smtplib
import unicodedata

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.cache import cache
from django.conf import settings
from django.core.validators import validate_email
from django.db import transaction
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET
from PIL import Image, UnidentifiedImageError
from .admission_pdf import (
    generate_admission_pdf,
)
from .models import (
    AdmissionSequence, Notice, Slider, EntryPopupImage, SchoolInfo, LeadershipProfile,
    CommitteeMember, Teacher, GalleryCategory,
    GalleryImage, ContactMessage, ExamRoutine, StudentCornerData,
    AdmissionInfo, AdmissionApplication, AdmissionApplySettings, ResultData,
    DailyVisitor, VisitorProfile,
)
from core.names import format_person_name
from .security import form_submission_allowed, get_client_ip, is_spam_honeypot_filled

logger = logging.getLogger(__name__)


@require_GET
def visitor_heartbeat(request):
    ip_address = get_client_ip(request)
    visitor_uuid = request.COOKIES.get('visitor_uuid')
    if ip_address and visitor_uuid:
        profile = VisitorProfile.objects.filter(visitor_uuid=visitor_uuid).first()
        if profile:
            today = timezone.localdate()
            now = timezone.now()
            _, created = DailyVisitor.objects.get_or_create(
                date=today,
                ip_address=ip_address,
                defaults={
                    'session_key': '',
                    'visitor_profile': profile,
                    'last_request_at': now,
                },
            )
            if created:
                cache.delete(f'visitor-counts:{today.isoformat()}')
            else:
                DailyVisitor.objects.filter(date=today, ip_address=ip_address).update(
                    last_request_at=now,
                )

    response = HttpResponse(status=204)
    response['Cache-Control'] = 'no-store'
    return response


def _normalize_phone_number(value):
    return ''.join(
        str(unicodedata.decimal(character))
        for character in value
        if character.isdecimal()
    )


# হোম পেজের ভিউ
def home(request):
    # ১. নিউজ টিকারে (সর্বশেষ) দেখানোর জন্য সাধারণ নোটিশ + পরীক্ষার রুটিন (Ticker=True)
    ticker_notices = Notice.objects.filter(is_active=True, show_on_ticker=True).order_by('-created_at')
    ticker_routines = ExamRoutine.objects.filter(show_on_ticker=True).order_by('-created_at')
    
    # ২. হোমপেজ নোটিশ বোর্ডে সর্বোচ্চ ৭টি আইটেম দেখানো হবে যাতে বোর্ডে অতিরিক্ত ফাঁকা জায়গা না থাকে
    featured_notices = list(
        Notice.objects.filter(is_active=True, show_on_dashboard=True).order_by('-created_at')[:5]
    )
    featured_routines = list(
        ExamRoutine.objects.filter(show_on_notice=True).order_by('-created_at')[:2]
    )
    
    # নিউজ টিকারে হেডলাইন হিসেবে ব্যবহারের জন্য সাধারণ নোটিশ লিস্ট
    notices = Notice.objects.filter(is_active=True).order_by('-created_at')
    
    # হোমপেজে দেখানোর জন্য সর্বশেষ ৬টি গ্যালারি ইভেন্ট (শুধু যাদের কভার ইমেজ আছে)
    gallery_categories = GalleryCategory.objects.exclude(cover_image='').order_by('-created_at')[:6]
    
    # স্লাইডশোর জন্য একটিভ স্লাইডারগুলো নিয়ে আসা
    sliders = Slider.objects.filter(is_active=True).order_by('-created_at')

    # আমাদের সম্পর্কে (School Info) ডাটা নিয়ে আসা
    school_info = SchoolInfo.objects.first()

    leadership_profiles = LeadershipProfile.objects.in_bulk(field_name='profile_type')

    president_profile = leadership_profiles.get('PRESIDENT') or leadership_profiles.get('COMMITTEE')

    # হোমপেজে দেখানোর জন্য প্রথম ৪ জন শিক্ষক (স্লাইস ব্যবহার করা হয়েছে)
    teachers = Teacher.objects.all().order_by('order')[:4]

    context = {
        'ticker_notices': ticker_notices,
        'ticker_routines': ticker_routines,
        'featured_notices': featured_notices,
        'featured_routines': featured_routines,
        'notice_board_item_count': len(featured_notices) + len(featured_routines),
        'notices': notices,
        'gallery_categories': gallery_categories,
        'sliders': sliders,
        'school_info': school_info,

        'founder_profile': leadership_profiles.get('FOUNDER'),
        'headmaster_profile': leadership_profiles.get('HEADMASTER'),
        'president_profile': president_profile,
        'committee_profile': president_profile,

        'teachers': teachers,
        'entry_popup_images': [
            {'url': image.image.url, 'title': image.title}
            for image in EntryPopupImage.objects.filter(is_active=True).exclude(image='').order_by('order', 'pk')
        ],
    }
    
    return render(request, 'index.html', context)


# সকল নোটিশ টেবিল পেজের ভিউ (notices.html)
def all_notices_view(request):
    all_notices = Notice.objects.filter(is_active=True).order_by('-created_at')
    
    context = {
        'all_notices': all_notices,
    }
    
    return render(request, 'notices.html', context)


def notice_detail_view(request, notice_id):
    notice = get_object_or_404(Notice, id=notice_id, is_active=True)
    if hasattr(notice, 'school_pad') and notice.school_pad:
        from myteacher.views import _sync_school_pad_notice_pdf
        _sync_school_pad_notice_pdf(notice.school_pad)
        notice.refresh_from_db()
    return render(request, 'notice_detail.html', {'notice': notice})


def notice_download_view(request, notice_id):
    notice = get_object_or_404(Notice, id=notice_id, is_active=True)
    if hasattr(notice, 'school_pad') and notice.school_pad:
        from myteacher.views import _sync_school_pad_notice_pdf
        _sync_school_pad_notice_pdf(notice.school_pad)
        notice.refresh_from_db()
    return _pdf_download_response(notice.file)


def notice_preview_view(request, notice_id):
    notice = get_object_or_404(Notice, id=notice_id, is_active=True)
    if hasattr(notice, 'school_pad') and notice.school_pad:
        from myteacher.views import _sync_school_pad_notice_pdf
        _sync_school_pad_notice_pdf(notice.school_pad)
        notice.refresh_from_db()
    if not notice.file or not notice.file.storage.exists(notice.file.name):
        raise Http404
    response = FileResponse(
        notice.file.open('rb'),
        as_attachment=False,
        content_type='application/pdf',
    )
    response['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return response


def _pdf_download_response(file_field):
    if not file_field or not file_field.storage.exists(file_field.name):
        raise Http404
    response = FileResponse(
        file_field.open('rb'),
        as_attachment=True,
        filename=os.path.basename(file_field.name),
        content_type=mimetypes.guess_type(file_field.name)[0] or 'application/pdf',
    )
    response.block_size = 64 * 1024
    response['Content-Length'] = str(file_field.size)
    response['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response['Accept-Ranges'] = 'bytes'
    return response


@require_GET
def exam_routine_download_view(request, routine_id):
    routine = get_object_or_404(ExamRoutine, id=routine_id)
    return _pdf_download_response(routine.pdf_file)


@require_GET
def student_corner_pdf_download_view(request, item_id):
    item = get_object_or_404(StudentCornerData, id=item_id)
    return _pdf_download_response(item.pdf_file)


@require_GET
def admission_pdf_download_view(request, item_id):
    item = get_object_or_404(AdmissionInfo, id=item_id)
    return _pdf_download_response(item.pdf_file)


@require_GET
def result_pdf_download_view(request, item_id):
    item = get_object_or_404(ResultData, id=item_id)
    return _pdf_download_response(item.file)


# পরীক্ষার রুটিন টেবিল পেজের ভিউ (exam_routine.html)
def exam_routine_view(request):
    routines = ExamRoutine.objects.all().order_by('-created_at')
    
    context = {
        'routines': routines,
    }
    
    return render(request, 'exam_routine.html', context)


# --- শিক্ষার্থী কর্নার ডাইনামিক ভিউ ---
def student_corner_detail(request, category_name):
    category_map = {
        'info': 'INFO',
        'seats': 'SEAT',
        'dress': 'DRESS',
        'class-routine': 'CLASS_ROUTINE',
        'syllabus': 'SYLLABUS',
        'exam-routine': 'EXAM_ROUTINE',
        'holiday': 'HOLIDAY',
    }
    
    titles = {
        'info': 'শ্রেণী ও লিঙ্গভিত্তিক শিক্ষার্থী তথ্য',
        'seats': 'শ্রেণী ভিত্তিক আসন সংখ্যা',
        'dress': 'স্কুল-কলেজের ড্রেস সম্পর্কিত তথ্য',
        'class-routine': 'ক্লাস রুটিন',
        'syllabus': 'সিলেবাস',
        'exam-routine': 'পরীক্ষার রুটিন',
        'holiday': 'ছুটির তালিকা',
    }
    
    db_category = category_map.get(category_name)
    if db_category == 'EXAM_ROUTINE':
        student_corner_items = list(StudentCornerData.objects.filter(category=db_category).order_by('-created_at'))
        exam_routine = list(ExamRoutine.objects.all().order_by('-created_at'))
        items = sorted(
            student_corner_items + exam_routine,
            key=lambda obj: obj.created_at,
            reverse=True
        )
    else:
        items = StudentCornerData.objects.filter(category=db_category).order_by('-created_at')
    
    context = {
        'items': items,
        'page_title': titles.get(category_name, 'শিক্ষার্থী কর্নার')
    }
    return render(request, 'student_corner_page.html', context)


# --- ভর্তি আবেদন ফর্ম ---
def admission_application_form(request):
    school_info = SchoolInfo.objects.first()
    admission_settings = AdmissionApplySettings.objects.filter(is_active=True).first()
    if not admission_settings:
        return render(request, 'admission_application_closed.html', {'school_info': school_info})

    def render_form(form_values=None, status=200):
        class_fees = {
            admission_class: str(admission_settings.fee_for_class(admission_class))
            for admission_class, _ in AdmissionApplication.ADMISSION_CLASS_CHOICES
        }
        return render(request, 'admission_application_form.html', {
            'school_info': school_info,
            'admission_settings': admission_settings,
            'class_fees': class_fees,
            'fee_charge_items': admission_settings.fee_charge_list(),
            'form_values': form_values or {},
            'document_options': {
                admission_class: admission_settings.documents_for_class(admission_class)
                for admission_class, _ in AdmissionApplication.ADMISSION_CLASS_CHOICES
            },
            'selected_documents': (
                form_values.getlist('submitted_documents')
                if hasattr(form_values, 'getlist') else []
            ),
        }, status=status)

    if request.method == 'POST':
        if is_spam_honeypot_filled(request):
            messages.error(request, 'ফর্মটি গ্রহণ করা যায়নি।')
            return render_form(request.POST, status=400)
        submission_allowed = form_submission_allowed(request, 'admission')
        if submission_allowed is None:
            messages.error(request, 'আপনার অনুরোধ যাচাই করা যায়নি। অনুগ্রহ করে পরে চেষ্টা করুন।')
            return render_form(request.POST, status=503)
        if not submission_allowed:
            messages.error(request, 'অনেকবার আবেদন পাঠানো হয়েছে। ১০ মিনিট পরে আবার চেষ্টা করুন।')
            return render_form(request.POST, status=429)

        allowed_fields = (
            'email', 'student_name_bn', 'student_name_en', 'date_of_birth', 'birth_reg_no', 'gender',
            'religion', 'blood_group', 'nationality', 'special_support_info', 'admission_class',
            'academic_year', 'section', 'roll_no', 'group', 'shift', 'admission_date',
            'admission_type', 'father_name', 'father_occupation', 'father_mobile', 'mother_name',
            'father_name_bn', 'father_name_en', 'mother_name_bn', 'mother_name_en',
            'father_nid', 'mother_occupation', 'mother_mobile', 'mother_nid',
            'guardian_name', 'guardian_relation', 'guardian_mobile', 'parent_nid',
            'emergency_contact', 'present_address',
            'permanent_address', 'village', 'post_office', 'upazila', 'district', 'postcode',
            'present_village', 'present_post_office', 'present_postcode', 'present_upazila',
            'present_district', 'present_division', 'permanent_village', 'permanent_post_office',
            'permanent_postcode', 'permanent_upazila', 'permanent_district', 'permanent_division',
            'previous_school_name', 'previous_school_address', 'last_study_class',
            'last_exam_result', 'previous_roll', 'board_exam_info', 'tc_reference',
            'payment_reference',
        )
        form_data = {key: request.POST.get(key, '').strip() for key in allowed_fields}
        for name_field in ('student_name_en', 'father_name_en', 'mother_name_en', 'father_name', 'mother_name'):
            if form_data.get(name_field):
                form_data[name_field] = format_person_name(form_data[name_field])
        selected_document_values = set(request.POST.getlist('submitted_documents'))
        form_data['attached_documents'] = []
        form_data['same_as_permanent'] = 'হ্যাঁ' if request.POST.get('same_as_permanent') else 'না'
        raw_year = form_data['academic_year'].translate(str.maketrans('০১২৩৪৫৬৭৮৯', '0123456789'))
        try:
            academic_year = int(raw_year)
        except ValueError:
            academic_year = None
        if form_data['email']:
            try:
                validate_email(form_data['email'])
            except ValidationError:
                messages.error(request, 'একটি সঠিক ইমেইল ঠিকানা দিন।')
                return render_form(request.POST)
        if (
            form_data['admission_class'] not in dict(AdmissionApplication.ADMISSION_CLASS_CHOICES)
            or not academic_year
            or academic_year < 1900
            or academic_year > 9999
            or len(raw_year) != 4
        ):
            messages.error(request, 'ভর্তির শ্রেণি এবং চার অঙ্কের শিক্ষাবর্ষ নির্বাচন করুন।')
            return render_form(request.POST)

        payment_methods = {
            'bkash': ('বিকাশ', 'bkash_enabled'),
            'nagad': ('নগদ', 'nagad_enabled'),
            'in_school': ('স্কুলে সরাসরি', 'in_school_enabled'),
        }
        selected_payment = request.POST.get('payment_method', '')
        if (
            selected_payment not in payment_methods
            or not getattr(admission_settings, payment_methods[selected_payment][1])
        ):
            messages.error(request, 'অনুগ্রহ করে চালু থাকা একটি বৈধ পেমেন্ট মাধ্যম নির্বাচন করুন।')
            return render_form(request.POST)
        preview_fee = admission_settings.fee_for_class(form_data['admission_class'])
        if preview_fee > 0 and selected_payment in ('bkash', 'nagad') and not form_data['payment_reference']:
            messages.error(request, 'বিকাশ/নগদ পেমেন্টের Transaction ID / রেফারেন্স নম্বর দিন।')
            return render_form(request.POST)

        uploaded_photo = request.FILES.get('student_photo')
        if not all(form_data[key] for key in (
            'student_name_bn', 'student_name_en', 'date_of_birth', 'birth_reg_no', 'gender', 'nationality',
            'father_name_bn', 'father_name_en', 'father_occupation', 'father_mobile', 'father_nid',
            'mother_name_bn', 'mother_name_en', 'mother_occupation', 'mother_mobile', 'mother_nid',
            'guardian_name', 'guardian_relation', 'guardian_mobile', 'parent_nid', 'emergency_contact',
        )) or not uploaded_photo:
            messages.error(request, 'শিক্ষার্থী, পিতা-মাতা ও অভিভাবকের সকল আবশ্যক তথ্য পূরণ করে শিক্ষার্থীর ছবি আপলোড করুন।')
            return render_form(request.POST)
        if uploaded_photo.size > 300 * 1024:
            messages.error(request, 'শিক্ষার্থীর ছবির আকার ৩০০ KB-এর মধ্যে হতে হবে।')
            return render_form(request.POST)
        guardian_phone = _normalize_phone_number(form_data['guardian_mobile'])
        if not 7 <= len(guardian_phone) <= 15:
            messages.error(request, 'Application ID তৈরির জন্য অভিভাবকের সঠিক মোবাইল নম্বর দিন।')
            return render_form(request.POST)
        required_phone_fields = (
            ('father_mobile', 'পিতার মোবাইল নম্বর'),
            ('mother_mobile', 'মাতার মোবাইল নম্বর'),
            ('emergency_contact', 'জরুরি যোগাযোগ নম্বর'),
        )
        for field_name, label in required_phone_fields:
            phone = _normalize_phone_number(form_data[field_name])
            if not 7 <= len(phone) <= 15:
                messages.error(request, f'{label} সঠিকভাবে লিখুন।')
                return render_form(request.POST)
        try:
            image = Image.open(uploaded_photo)
            image.verify()
        except (UnidentifiedImageError, OSError):
            messages.error(request, 'শিক্ষার্থীর ছবির জন্য একটি বৈধ image file আপলোড করুন।')
            return render_form(request.POST)
        uploaded_photo.seek(0)

        class_code = f"{6 + [name for name, _ in AdmissionApplication.ADMISSION_CLASS_CHOICES].index(form_data['admission_class']):02d}"
        try:
            with transaction.atomic():
                admission_settings = AdmissionApplySettings.objects.select_for_update().get(
                    pk=1, is_active=True
                )
                if not getattr(admission_settings, payment_methods[selected_payment][1]):
                    messages.error(request, 'অনুগ্রহ করে চালু থাকা একটি বৈধ পেমেন্ট মাধ্যম নির্বাচন করুন।')
                    return render_form(request.POST)

                fee = admission_settings.fee_for_class(form_data['admission_class'])
                form_data['attached_documents'] = [
                    document for document in admission_settings.documents_for_class(form_data['admission_class'])
                    if document in selected_document_values
                ]
                if fee > 0 and selected_payment in ('bkash', 'nagad') and not form_data['payment_reference']:
                    messages.error(request, 'বিকাশ/নগদ পেমেন্টের Transaction ID / রেফারেন্স নম্বর দিন।')
                    return render_form(request.POST)

                sequence, _ = AdmissionSequence.objects.get_or_create(
                    admission_class=form_data['admission_class'],
                    academic_year=academic_year,
                )
                application_number = sequence.next_application_number
                class_roll = sequence.next_roll_number
                year_code = str(academic_year)[-2:]
                application_id = f'KNU-{year_code}{class_code}-{application_number:03d}'
                form_data.update({
                    'application_id': application_id,
                    'class_roll_number': str(class_roll).zfill(2),
                    'payment_method': selected_payment,
                    'payment_method_display': payment_methods[selected_payment][0],
                    'application_fee': str(fee),
                    'fee_charge_items': admission_settings.fee_charge_list(),
                    'payment_status': 'অপেক্ষমাণ' if fee > 0 else 'মওকুফ',
                    'admission_status': 'অপেক্ষমাণ',
                    'assigned_class': form_data['admission_class'],
                })
                application = AdmissionApplication.objects.create(
                    application_id=application_id,
                    email=form_data['email'],
                    admission_class=form_data['admission_class'],
                    academic_year=academic_year,
                    class_roll_number=class_roll,
                    application_fee=fee,
                    payment_status='PENDING' if fee > 0 else 'WAIVED',
                    assigned_class=form_data['admission_class'],
                    application_data=form_data,
                    student_photo=uploaded_photo,
                )
                sequence.next_application_number += 1
                sequence.next_roll_number += 1
                sequence.save(update_fields=['next_application_number', 'next_roll_number'])
        except AdmissionApplySettings.DoesNotExist:
            return render(request, 'admission_application_closed.html', {'school_info': school_info})

        generate_admission_pdf(application)
        request.session['admission_application_id'] = application.pk
        status_url = request.build_absolute_uri(reverse('admission_status_lookup'))
        if application.email:
            application_data = application.application_data
            email_body = (
                f"আপনার ভর্তি আবেদন গ্রহণ করা হয়েছে।\n"
                f"শিক্ষার্থীর নাম: {application_data.get('student_name_bn') or '-'} / "
                f"{application_data.get('student_name_en') or '-'}\n"
                f"পিতার নাম: {application_data.get('father_name_bn') or '-'} / "
                f"{application_data.get('father_name_en') or '-'}\n"
                f"মাতার নাম: {application_data.get('mother_name_bn') or '-'} / "
                f"{application_data.get('mother_name_en') or '-'}\n"
                f"আবেদিত শ্রেণি: {application.get_admission_class_display()} — "
                f"শিক্ষাবর্ষ: {application.academic_year}\n"
                f"Application ID: {application.application_id}\n"
                f"শ্রেণিভিত্তিক রোল: {class_roll:02d}\n"
                f"আবেদনের অবস্থা: অপেক্ষমাণ\n"
                f"আবেদনের অবস্থা দেখতে: {status_url}\n"
            )
            try:
                send_mail(
                    subject=f'ভর্তি আবেদন গ্রহণ — {application.application_id}',
                    message=email_body,
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[application.email],
                    fail_silently=False,
                )
                messages.success(
                    request,
                    f'আবেদন জমা হয়েছে। আপনার Application ID: {application.application_id}। নিশ্চিতকরণ ইমেইল পাঠানো হয়েছে।',
                )
            except (smtplib.SMTPException, OSError, RuntimeError):
                logger.exception('Admission confirmation email could not be sent for %s', application.application_id)
                messages.warning(
                    request,
                    f'আবেদন জমা হয়েছে। আপনার Application ID: {application.application_id}। ইমেইল পাঠানো যায়নি; এই ID সংরক্ষণ করুন।',
                )
        else:
            messages.success(
                request,
                f'আবেদন জমা হয়েছে। আপনার Application ID: {application.application_id}। আবেদন-অবস্থা দেখতে এই ID বা অভিভাবকের মোবাইল নম্বর ব্যবহার করুন।',
            )
        return redirect('admission_application_print')

    return render_form()


def admission_status_lookup(request):
    applications = []
    application = None
    searched = False
    if request.method == 'POST':
        searched = True
        search_value = (
            request.POST.get('search_value')
            or request.POST.get('application_id')
            or request.POST.get('email')
            or request.POST.get('mobile')
            or ''
        ).strip()
        legacy_application_id = request.POST.get('application_id', '').strip()
        legacy_email = request.POST.get('email', '').strip()
        normalized_search = _normalize_phone_number(search_value)
        if search_value:
            if legacy_application_id and legacy_email:
                applications = list(AdmissionApplication.objects.filter(
                    application_id__iexact=legacy_application_id,
                    email__iexact=legacy_email,
                ))
            elif '@' in search_value:
                applications = list(AdmissionApplication.objects.filter(
                    email__iexact=search_value,
                ).order_by('admission_class', '-submitted_at'))
            elif search_value.upper().startswith('KNU-'):
                matched = AdmissionApplication.objects.filter(
                    application_id__iexact=search_value,
                ).first()
                applications = [matched] if matched else []
            else:
                applications = [
                    item for item in AdmissionApplication.objects.all().order_by('admission_class', '-submitted_at')
                    if any(
                        normalized_search and normalized_search in _normalize_phone_number(str(item.application_data.get(key, '') or ''))
                        for key in (
                            'guardian_mobile', 'father_mobile', 'mother_mobile',
                            'emergency_contact',
                        )
                    )
                ]
        if applications:
            application = applications[0]
            request.session['admission_status_application_ids'] = [item.pk for item in applications]
            request.session['admission_status_application_id'] = application.pk
        else:
            request.session.pop('admission_status_application_id', None)
            request.session.pop('admission_status_application_ids', None)
    return render(request, 'admission_application_status.html', {
        'application': application,
        'applications': applications,
        'searched': searched,
    })


def admission_status_pdf(request):
    application_id = request.GET.get('application_id')
    if application_id:
        allowed_ids = request.session.get('admission_status_application_ids', [])
        allowed_application = AdmissionApplication.objects.filter(
            application_id__iexact=application_id,
        ).first()
        if not allowed_application or allowed_application.pk not in allowed_ids:
            raise Http404
        application = allowed_application
    else:
        application_id = request.session.get('admission_status_application_id')
    if not application_id:
        raise Http404
    application = get_object_or_404(AdmissionApplication, pk=application_id) if not request.GET.get('application_id') else application
    return admission_application_print(request, application=application)


# --- ভর্তি আবেদন ফরম প্রিভিউ/প্রিন্ট ---
def admission_application_print(request, application=None):
    if application is None:
        application_id = request.session.get('admission_application_id')
        application = get_object_or_404(AdmissionApplication, pk=application_id) if application_id else None
    form_data = dict(application.application_data) if application else {}
    if application:
        attached_documents = form_data.get('attached_documents', [])
        if isinstance(attached_documents, str):
            attached_documents = [item.strip() for item in attached_documents.split(',') if item.strip()]
        form_data['attached_documents'] = attached_documents
        fee_charge_items = form_data.get('fee_charge_items', [])
        if 'fee_charge_items' not in form_data:
            admission_settings = AdmissionApplySettings.objects.filter(is_active=True).first()
            fee_charge_items = admission_settings.fee_charge_list() if admission_settings else []
        if isinstance(fee_charge_items, str):
            fee_charge_items = fee_charge_items.splitlines()
        form_data['fee_charge_items'] = [
            item.strip() for item in fee_charge_items if isinstance(item, str) and item.strip()
        ]
        form_data.update({
            'email': application.email,
            'application_id': application.application_id,
            'class_roll_number': f'{application.class_roll_number:02d}' if application.class_roll_number else '',
            'admission_status': application.get_status_display(),
            'payment_status': application.get_payment_status_display(),
            'assigned_class': application.get_assigned_class_display() or '',
            'assigned_section': application.get_assigned_section_display() or '',
            'assigned_roll': f'{application.assigned_roll:02d}' if application.assigned_roll else '',
            'approver_name': application.approver_name,
            'approval_date': application.admission_confirmed_at.strftime('%d-%m-%Y') if application.admission_confirmed_at else '',
            'office_comment': application.office_comment,
        })
    else_data = {
        'school_name_bangla': 'খন্দকার নাসের উদ্দিন মাধ্যমিক বিদ্যালয়',
        'school_name_english': 'Khondokar Naser Uddin High School',
        'school_code': 'KNS-001',
        'address': 'বয়রা, খুলনা, বাংলাদেশ',
    }
    school_info = SchoolInfo.objects.first()
    if school_info:
        else_data.update({
            'school_name_bangla': school_info.school_name_bangla or else_data['school_name_bangla'],
            'school_name_english': school_info.school_name_english or else_data['school_name_english'],
            'school_code': school_info.school_code or else_data['school_code'],
            'address': school_info.address or else_data['address'],
        })
    merged_data = {**else_data, **form_data}
    context = {
        'form_data': merged_data,
        'school_info': school_info,
        'application': application,
    }
    return render(request, 'admission_application_print.html', context)


def admission_application_download_pdf(request):
    application_id = request.session.get('admission_application_id')
    if not application_id:
        raise Http404
    application = get_object_or_404(AdmissionApplication, pk=application_id)
    return admission_application_print(request, application=application)


def admission_application_student_photo(request):
    application_id = request.session.get('admission_application_id')
    if not application_id:
        raise Http404
    application = get_object_or_404(AdmissionApplication, pk=application_id)
    if (
        not application.student_photo
        or not application.student_photo.storage.exists(application.student_photo.name)
    ):
        raise Http404
    content_type = mimetypes.guess_type(application.student_photo.name)[0] or 'application/octet-stream'
    return FileResponse(application.student_photo.open('rb'), content_type=content_type)


# --- ভর্তি তথ্য ডাইনামিক ভিউ ---
def admission_detail(request, category):
    titles = {
        'form': 'ভর্তি আবেদন ফরম',
        'guide': 'ভর্তি নির্দেশিকা',
        'result': 'ভর্তি পরীক্ষার ফলাফল',
        'fees': 'বেতন ও ফি সমূহ',
    }
    
    admission_data = AdmissionInfo.objects.filter(category=category).order_by('-created_at')
    
    context = {
        'items': admission_data,
        'page_title': titles.get(category, 'ভর্তি তথ্য')
    }
    return render(request, 'admission_detail.html', context)


# --- নতুন সংযোজন: ফলাফল ডাইনামিক ভিউ ---
def result_category_view(request, category):
    titles = {
        'public': 'পাবলিক পরীক্ষার ফলাফল',
        'internal': 'স্কুল ও কলেজের ফলাফল',
    }
    
    items = ResultData.objects.filter(category=category).order_by('-created_at')
    
    context = {
        'items': items,
        'page_title': titles.get(category, 'ফলাফল')
    }
    return render(request, 'result_detail.html', context)


# শিক্ষক ও কর্মচারীবৃন্দের জন্য আলাদা পেজের ভিউ
def teachers_view(request):
    if request.method == 'POST':
        if not request.user.is_authenticated or not (request.user.is_staff or request.user.is_superuser):
            messages.error(request, "আপনার অনুমতি নেই। লগইন করে পুনরায় চেষ্টা করুন।")
            return redirect('teachers_page')

        teacher_id = request.POST.get('teacher_id')
        teacher = get_object_or_404(Teacher, id=teacher_id)
        teacher.subject = request.POST.get('subject', '').strip()
        selected_designation = request.POST.get('designation')
        allowed_designations = {
            'HEAD': ['Headmaster'],
            'TEACHER': ['Senior Teacher', 'Assistant Teacher'],
            'STAFF': ['Night Guard', 'Cleaner', 'Aya'],
        }.get(teacher.teacher_type, [])
        if selected_designation in allowed_designations:
            teacher.designation = selected_designation
        teacher.save()
        messages.success(request, "শিক্ষক তথ্য সফলভাবে হালনাগাদ করা হয়েছে।")
        return redirect('teachers_page')

    teachers = Teacher.objects.all().order_by('order')
    designation_options_by_type = {
        'HEAD': [('Headmaster', 'প্রতিষ্ঠান প্রধান')],
        'TEACHER': [
            ('Senior Teacher', 'সিনিয়র শিক্ষক'),
            ('Assistant Teacher', 'সহকারী শিক্ষক'),
        ],
        'STAFF': [
            ('Kormochari', 'কর্মচারী'),
        ],
    }
    
    context = {
        'teachers': teachers,
        'designation_options_by_type': designation_options_by_type,
        'can_edit_teachers': request.user.is_authenticated and (request.user.is_staff or request.user.is_superuser),
    }
    
    return render(request, 'teachers.html', context)


def committee_view(request):
    members_by_category = [
        {
            'value': category_value,
            'name': category_label,
            'members': CommitteeMember.objects.filter(category=category_value),
        }
        for category_value, category_label in CommitteeMember.CATEGORY_CHOICES
    ]
    return render(request, 'committee.html', {'members_by_category': members_by_category})


# গ্যালারি পেজের জন্য ভিউ (যেখানে সব ফোল্ডার/ইভেন্ট দেখা যাবে)
def gallery_view(request):
    # শুধুমাত্র সেই ক্যাটাগরিগুলো নিন যেগুলোতে ছবি আছে
    categories = GalleryCategory.objects.exclude(cover_image='').prefetch_related('images').order_by('-created_at')
    
    context = {
        'categories': categories,
    }
    
    return render(request, 'gallery.html', context)


# যোগাযোগ পেজের জন্য ভিউ (অভিযোগ সেভ করার লজিকসহ)
def contact_view(request):
    school_info = SchoolInfo.objects.first()
    context = {'school_info': school_info}

    if request.method == 'POST':
        if is_spam_honeypot_filled(request):
            messages.error(request, 'ফর্মটি গ্রহণ করা যায়নি।')
            return render(request, 'contact.html', context, status=400)
        submission_allowed = form_submission_allowed(request, 'contact')
        if submission_allowed is None:
            messages.error(request, 'আপনার অনুরোধ যাচাই করা যায়নি। অনুগ্রহ করে পরে চেষ্টা করুন।')
            return render(request, 'contact.html', context, status=503)
        if not submission_allowed:
            messages.error(request, 'অনেকবার বার্তা পাঠানো হয়েছে। ১০ মিনিট পরে আবার চেষ্টা করুন।')
            return render(request, 'contact.html', context, status=429)

        name = request.POST.get('name', '').strip()
        phone = request.POST.get('phone', '').strip()
        subject = request.POST.get('subject', '').strip()
        message_text = request.POST.get('message', '').strip()
        if (
            not all((name, phone, subject, message_text))
            or len(name) > 100
            or len(phone) > 15
            or len(subject) > 200
        ):
            messages.error(request, 'অনুগ্রহ করে সব তথ্য সঠিকভাবে পূরণ করুন।')
            return render(request, 'contact.html', context, status=400)

        ContactMessage.objects.create(
            name=name,
            phone=phone,
            subject=subject,
            message=message_text
        )
        
        messages.success(request, "আপনার অভিযোগ বা বার্তাটি সফলভাবে জমা হয়েছে। ধন্যবাদ!")
        
        return redirect('contact')

    return render(request, 'contact.html', context)