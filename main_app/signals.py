from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from django.utils import timezone
from datetime import datetime
from django.core.files.base import ContentFile

from .models import (
    AdmissionInfo,
    AdmissionApplication,
    CommitteeMember,
    EntryPopupImage,
    ExamRoutine,
    GalleryCategory,
    GalleryImage,
    LeadershipProfile,
    Notice,
    ResultData,
    SchoolInfo,
    Slider,
    StudentCornerData,
    Teacher,
    TickerNews,
)


def touch_school_info_update(**kwargs):
    if kwargs.get('sender') is SchoolInfo:
        return

    school_info = SchoolInfo.objects.first()
    if not school_info:
        school_info = SchoolInfo.objects.create(
            title='আমাদের সম্পর্কে',
            description='স্কুলের তথ্য',
            address='বয়রা, খুলনা, বাংলাদেশ',
            phone_main='+৮৮০',
            email='info@example.com',
        )

    school_info.last_updated = timezone.now()
    school_info.save(update_fields=['last_updated'])


@receiver(post_save, sender=Notice)
@receiver(post_delete, sender=Notice)
def notice_update(sender, **kwargs):
    touch_school_info_update(sender=sender, **kwargs)


@receiver(post_save, sender=TickerNews)
@receiver(post_delete, sender=TickerNews)
def ticker_update(sender, **kwargs):
    touch_school_info_update(sender=sender, **kwargs)


@receiver(post_save, sender=Slider)
@receiver(post_delete, sender=Slider)
def slider_update(sender, **kwargs):
    touch_school_info_update(sender=sender, **kwargs)


@receiver(post_save, sender=EntryPopupImage)
@receiver(post_delete, sender=EntryPopupImage)
def entry_popup_update(sender, **kwargs):
    touch_school_info_update(sender=sender, **kwargs)


@receiver(post_save, sender=GalleryCategory)
@receiver(post_delete, sender=GalleryCategory)
def gallery_category_update(sender, **kwargs):
    touch_school_info_update(sender=sender, **kwargs)


@receiver(post_save, sender=GalleryImage)
@receiver(post_delete, sender=GalleryImage)
def gallery_image_update(sender, **kwargs):
    touch_school_info_update(sender=sender, **kwargs)


@receiver(post_save, sender=LeadershipProfile)
@receiver(post_delete, sender=LeadershipProfile)
def leadership_profile_update(sender, **kwargs):
    touch_school_info_update(sender=sender, **kwargs)


@receiver(post_save, sender=CommitteeMember)
@receiver(post_delete, sender=CommitteeMember)
def committee_member_update(sender, **kwargs):
    touch_school_info_update(sender=sender, **kwargs)


@receiver(post_save, sender=Teacher)
@receiver(post_delete, sender=Teacher)
def teacher_update(sender, **kwargs):
    touch_school_info_update(sender=sender, **kwargs)


@receiver(post_save, sender=ExamRoutine)
@receiver(post_delete, sender=ExamRoutine)
def exam_routine_update(sender, **kwargs):
    touch_school_info_update(sender=sender, **kwargs)


@receiver(post_save, sender=StudentCornerData)
@receiver(post_delete, sender=StudentCornerData)
def student_corner_update(sender, **kwargs):
    touch_school_info_update(sender=sender, **kwargs)


@receiver(post_save, sender=AdmissionInfo)
@receiver(post_delete, sender=AdmissionInfo)
def admission_info_update(sender, **kwargs):
    touch_school_info_update(sender=sender, **kwargs)


@receiver(post_save, sender=AdmissionApplication)
def approved_admission_create_student(sender, instance, **kwargs):
    if instance.status != 'APPROVED' or not instance.assigned_roll:
        return

    from students.models import Student

    existing = Student.objects.filter(registration_number=instance.application_id).first()
    class_map = {'ষষ্ঠ': '6', 'সপ্তম': '7', 'অষ্টম': '8', 'নবম': '9', 'দশম': '10'}
    assigned_class = instance.get_assigned_class_display() or instance.admission_class
    current_class = class_map.get(assigned_class, class_map.get(instance.admission_class, '6'))
    data = instance.application_data or {}

    if existing:
        existing.current_class = current_class
        existing.class_roll = instance.assigned_roll
        existing.save(update_fields=['current_class', 'class_roll'])
        return

    date_of_birth = None
    raw_birth_date = data.get('date_of_birth', '')
    if raw_birth_date:
        try:
            date_of_birth = datetime.strptime(str(raw_birth_date), '%Y-%m-%d').date()
        except ValueError:
            date_of_birth = None

    gender_map = {'ছেলে': 'Male', 'মেয়ে': 'Female', 'অন্যান্য': 'Other'}
    religion_map = {'ইসলাম': 'Islam', 'হিন্দু': 'Hindu', 'বৌদ্ধ': 'Buddhist', 'খ্রিস্টান': 'Christian'}
    student = Student(
        full_name=data.get('student_name_en') or data.get('student_name_bn') or 'Unnamed Student',
        father_name=data.get('father_name_en') or data.get('father_name_bn') or '-',
        mother_name=data.get('mother_name_en') or data.get('mother_name_bn') or '-',
        registration_number=instance.application_id,
        gender=gender_map.get(data.get('gender'), 'Male'),
        date_of_birth=date_of_birth,
        blood_group=data.get('blood_group') or '',
        current_class=current_class,
        class_roll=instance.assigned_roll,
        old_student_year=instance.academic_year,
        shift=data.get('shift') or 'Day',
        mobile_num=data.get('guardian_mobile') or data.get('father_mobile') or data.get('mother_mobile') or '',
        group=data.get('group') or None,
        religion=religion_map.get(data.get('religion'), 'Islam'),
        login_enabled=True,
    )
    if instance.student_photo:
        with instance.student_photo.open('rb') as photo:
            student.photo.save(
                instance.student_photo.name.rsplit('/', 1)[-1],
                ContentFile(photo.read()),
                save=False,
            )
    student.save()


@receiver(post_save, sender=ResultData)
@receiver(post_delete, sender=ResultData)
def result_data_update(sender, **kwargs):
    touch_school_info_update(sender=sender, **kwargs)
