import random
import secrets
import string

from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models
from django.db.models import Q
from core.names import format_person_name


CLASS_PROMOTION_MAP = {
    '6': '7',
    '7': '8',
    '8': '9',
    '9': '10',
}


class Student(models.Model):
    CLASS_CHOICES = [
        ('6', 'Class 6'),
        ('7', 'Class 7'),
        ('8', 'Class 8'),
        ('9', 'Class 9'),
        ('10', 'Class 10'),
    ]

    GROUP_CHOICES = [
        (None, 'None'),
        ('Science', 'Science'),
        ('Arts', 'Humanities'),
        ('Commerce', 'Business Studies'),
    ]

    GENDER_CHOICES = [
        ('Male', 'Male'),
        ('Female', 'Female'),
        ('Other', 'Other'),
    ]

    RELIGION_CHOICES = [
        ('Islam', 'Islam'),
        ('Hindu', 'Hindu'),
        ('Buddhist', 'Buddhist'),
        ('Christian', 'Christian'),
    ]

    BLOOD_GROUP_CHOICES = [
        ('', 'Select blood group'),
        ('A+', 'A+'),
        ('A-', 'A-'),
        ('B+', 'B+'),
        ('B-', 'B-'),
        ('AB+', 'AB+'),
        ('AB-', 'AB-'),
        ('O+', 'O+'),
        ('O-', 'O-'),
    ]

    photo = models.ImageField(upload_to='students/', verbose_name="Student Photo")
    full_name = models.CharField(max_length=100, verbose_name="Full Name")
    father_name = models.CharField(max_length=100, verbose_name="Father's Name")
    mother_name = models.CharField(max_length=100, verbose_name="Mother's Name")
    student_id = models.CharField(max_length=7, unique=True, blank=True, verbose_name="Student ID (7 Digits)")
    registration_number = models.CharField(
        max_length=50,
        blank=True,
        verbose_name="Registration Number",
    )
    gender = models.CharField(max_length=10, choices=GENDER_CHOICES, default='Male', verbose_name="Gender")
    date_of_birth = models.DateField(null=True, blank=True, verbose_name="Date of Birth")
    blood_group = models.CharField(
        max_length=5, choices=BLOOD_GROUP_CHOICES, blank=True, default='', verbose_name="Blood Group"
    )
    current_class = models.CharField(max_length=2, choices=CLASS_CHOICES, verbose_name="Class")
    class_roll = models.PositiveIntegerField(verbose_name="Class Roll")
    old_student_year = models.PositiveSmallIntegerField(null=True, blank=True, db_index=True, verbose_name="Old Student Year")
    DEPARTURE_STATUS_CHOICES = [
        ('active', 'Active Student'),
        ('transferred', 'Transferred'),
        ('left_school', 'Left School'),
        ('family_relocation', 'Family Relocation'),
        ('financial_hardship', 'Financial Hardship'),
        ('discontinued_studies', 'Discontinued Studies'),
        ('guardian_request', 'Guardian Request'),
        ('health_reasons', 'Health Reasons'),
        ('disciplinary_action', 'Disciplinary Action'),
        ('other_reason', 'Other Reason'),
        ('deceased', 'Deceased'),
    ]
    departure_status = models.CharField(
        max_length=24,
        choices=DEPARTURE_STATUS_CHOICES,
        default='active',
        db_index=True,
        verbose_name='School Status',
    )
    departure_date = models.DateField(null=True, blank=True, verbose_name='Departure Date')
    departure_details = models.CharField(
        max_length=250,
        blank=True,
        default='',
        verbose_name='Departure Destination / Reason',
    )
    shift = models.CharField(max_length=10, default='Day', verbose_name="Shift")
    mobile_num = models.CharField(max_length=15, verbose_name="Mobile Number")
    group = models.CharField(max_length=20, choices=GROUP_CHOICES, null=True, blank=True, verbose_name="Group")
    religion = models.CharField(max_length=10, choices=RELIGION_CHOICES, default='Islam', verbose_name="Religion")

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='student_profile',
        verbose_name='System User',
    )
    generated_password = models.CharField(max_length=50, blank=True, null=True, verbose_name='Auto Generated Password')
    login_enabled = models.BooleanField(default=True, verbose_name='Login Enabled')
    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True, null=True, blank=True)

    def __str__(self):
        return f"{self.full_name} ({self.student_id})"

    @property
    def username(self):
        return self.user.username if self.user else self.student_id

    @staticmethod
    def generate_password(length=8):
        # Generate numeric-only password (digits only) as requested
        digits = string.digits
        return ''.join(random.choice(digits) for _ in range(length))

    def ensure_login_credentials(self):
        user_model = get_user_model()
        password = self.generated_password or self.generate_password()

        if self.user is None:
            username = self.student_id
            existing_user = user_model.objects.filter(username=username).first()
            if existing_user:
                self.user = existing_user
                self.user.set_password(password)
                self.user.save(update_fields=['password'])
            else:
                counter = 1
                while user_model.objects.filter(username=username).exists():
                    username = f"{self.student_id}{counter}"
                    counter += 1
                self.user = user_model.objects.create_user(username=username, password=password)
        else:
            self.user.set_password(password)
            self.user.save(update_fields=['password'])

        self.generated_password = password
        self.save(update_fields=['user', 'generated_password'])
        return self.user, password

    def set_login_password(self, password):
        if not self.user:
            self.ensure_login_credentials()
        self.user.set_password(password)
        self.user.save(update_fields=['password'])
        self.generated_password = password
        super().save(update_fields=['generated_password'])
        return self.user

    def save(self, *args, **kwargs):
        old_student_id = None
        if self.pk:
            old_student_id = Student.objects.filter(pk=self.pk).values_list('student_id', flat=True).first()

        new_record = self.pk is None
        self.full_name = format_person_name(self.full_name)
        self.father_name = format_person_name(self.father_name)
        self.mother_name = format_person_name(self.mother_name)
        if new_record and not self.student_id:
            while True:
                self.student_id = str(secrets.randbelow(10_000_000)).zfill(7)
                if not Student.objects.filter(student_id=self.student_id).exists():
                    break

        super().save(*args, **kwargs)

        if self.user and old_student_id and old_student_id != self.student_id:
            user_model = get_user_model()
            if not user_model.objects.filter(username=self.student_id).exclude(pk=self.user.pk).exists():
                self.user.username = self.student_id
                self.user.save(update_fields=['username'])

        if self.user is None and self.login_enabled and self.student_id:
            self.ensure_login_credentials()

    def set_login_password(self, raw_password):
        if not raw_password:
            return
        if self.user is None:
            self.ensure_login_credentials()
        self.user.set_password(raw_password)
        self.user.save(update_fields=['password'])
        self.generated_password = raw_password
        self.save(update_fields=['generated_password'])

    def promote_to_next_class(self):
        next_class = CLASS_PROMOTION_MAP.get(self.current_class)
        if not next_class:
            return False

        previous_class = self.current_class
        previous_roll = self.class_roll
        self.current_class = next_class
        self.save(update_fields=['current_class'])
        StudentPromotionHistory.objects.create(
            student=self,
            from_class=previous_class,
            to_class=next_class,
            from_roll=previous_roll,
            to_roll=self.class_roll,
        )
        return True

    def get_result_cards(self):
        Mark = apps.get_model('myteacher', 'Mark')
        marks = Mark.objects.filter(student=self).select_related('subject').filter(
            Q(subject__class_level__in=['6', '7', '8']) |
            Q(subject__class_level__in=['9', '10'], subject__group_name='') |
            Q(subject__class_level__in=['9', '10'], subject__group_name=self.group)
        )
        return marks.order_by('-exam_year', 'exam_type', 'subject__subject_name')

    def get_admit_cards(self):
        return self.saved_admit_cards.order_by('-exam_year', 'exam_type')

    def save_admit_card(self, exam_type, exam_year, exam_title):
        admit_card, _ = StudentAdmitCard.objects.update_or_create(
            student=self,
            exam_type=exam_type,
            exam_year=exam_year,
            defaults={
                'exam_title': exam_title,
                'class_level': self.current_class,
            }
        )
        return admit_card

    def get_routines(self):
        ExamRoutine = apps.get_model('myteacher', 'ExamRoutine')
        Subject = apps.get_model('myteacher', 'Subject')
        student_group = self.group if self.group else 'General'
        routines = ExamRoutine.objects.filter(
            class_name=self.current_class
        ).filter(
            Q(group_name=student_group) | Q(group_name='General') | Q(group_name='') | Q(group_name__isnull=True)
        ).order_by('exam_date')

        routine_rows = list(routines)
        subjects = Subject.objects.filter(
            class_level=self.current_class,
            subject_name__in={routine.subject_name for routine in routine_rows},
        )
        matching_routine_ids = []
        for routine in routine_rows:
            matching_subjects = [
                subject for subject in subjects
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
                name = routine.subject_name.strip().lower()
                religions = {
                    religion for keyword, religion in (
                        ('islam', 'Islam'),
                        ('hindu', 'Hindu'),
                        ('buddhist', 'Buddhist'),
                        ('christian', 'Christian'),
                    )
                    if keyword in name
                }

            subject_types = {subject.subject_type for subject in matching_subjects}
            routine.display_subject_name = routine.subject_name
            if len(subject_types) == 1:
                subject_type = subject_types.pop()
                if subject_type in ('1', '2'):
                    type_label = '1st' if subject_type == '1' else '2nd'
                    if type_label.lower() not in routine.subject_name.lower():
                        routine.display_subject_name = f'{routine.subject_name} {type_label}'
                elif subject_type == '4' and '4th subject' not in routine.subject_name.lower():
                    routine.display_subject_name = f'{routine.subject_name} (4th Subject)'

            if not religions or self.religion in religions:
                matching_routine_ids.append(routine.pk)

        matching_routine_ids = set(matching_routine_ids)
        return [
            routine for routine in routine_rows
            if routine.pk in matching_routine_ids
        ]

    class Meta:
        verbose_name = 'Student'
        verbose_name_plural = 'Students'
        ordering = ['class_roll', 'full_name']


class StudentAdmitCard(models.Model):
    student = models.ForeignKey('Student', on_delete=models.CASCADE, related_name='saved_admit_cards', verbose_name='Student')
    class_level = models.CharField(max_length=2, choices=Student.CLASS_CHOICES, verbose_name='Class')
    exam_type = models.CharField(max_length=50, verbose_name='Exam Type')
    exam_year = models.IntegerField(verbose_name='Exam Year')
    exam_title = models.CharField(max_length=100, verbose_name='Exam Title')
    generated_at = models.DateTimeField(auto_now=True, verbose_name='Generated On')

    def __str__(self):
        return f'{self.student.full_name} — {self.exam_title}'

    @property
    def display_name(self):
        return f'Class {self.class_level} • {self.exam_title} ({self.exam_year})'

    class Meta:
        verbose_name = 'Saved Admit Card'
        verbose_name_plural = 'Saved Admit Cards'
        unique_together = ('student', 'exam_type', 'exam_year')
        ordering = ['-exam_year', 'exam_type', 'student__class_roll']


class StudentPromotionHistory(models.Model):
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='promotion_history', verbose_name='Student')
    from_class = models.CharField(max_length=2, choices=Student.CLASS_CHOICES, verbose_name='From Class')
    to_class = models.CharField(max_length=2, choices=Student.CLASS_CHOICES, verbose_name='To Class')
    from_roll = models.PositiveIntegerField(null=True, blank=True, verbose_name='From Class Roll')
    to_roll = models.PositiveIntegerField(null=True, blank=True, verbose_name='To Class Roll')
    promoted_at = models.DateTimeField(auto_now_add=True, verbose_name='Promoted On')

    def __str__(self):
        return f"{self.student.full_name}: {self.from_class} → {self.to_class}"

    class Meta:
        verbose_name = 'Student Promotion History'
        verbose_name_plural = 'Student Promotion Histories'
        ordering = ['-promoted_at']


class StudentAdmitCardSetting(models.Model):
    class_level = models.CharField(max_length=2, choices=Student.CLASS_CHOICES, verbose_name='Class')
    exam_type = models.CharField(max_length=50, verbose_name='Exam Type')
    exam_year = models.IntegerField(verbose_name='Exam Year')
    is_enabled = models.BooleanField(default=False, verbose_name='Enable Admit Card for Students')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Created On')

    @property
    def display_name(self):
        return f'Class {self.class_level} • {self.exam_type} • {self.exam_year}'

    def __str__(self):
        return self.display_name

    class Meta:
        verbose_name = 'Student Admit Card Setting'
        verbose_name_plural = 'Student Admit Card Settings'
        unique_together = ('class_level', 'exam_type', 'exam_year')
        ordering = ['-exam_year', 'exam_type', 'class_level']


class StudentResultPublication(models.Model):
    class_level = models.CharField(max_length=2, choices=Student.CLASS_CHOICES, verbose_name='Class')
    exam_type = models.CharField(max_length=50, verbose_name='Exam Type')
    exam_year = models.IntegerField(verbose_name='Exam Year')
    is_published = models.BooleanField(default=False, verbose_name='Published')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Updated On')

    @property
    def display_name(self):
        status = 'Published' if self.is_published else 'Unpublished'
        return f'Class {self.class_level} • {self.exam_type} • {self.exam_year} ({status})'

    def __str__(self):
        return self.display_name

    class Meta:
        verbose_name = 'Student Result Publication'
        verbose_name_plural = 'Student Result Publications'
        unique_together = ('class_level', 'exam_type', 'exam_year')
        ordering = ['-exam_year', 'exam_type', 'class_level']


class ManualASRBatch(models.Model):
    ACTION_CHOICES = [
        ('seat', 'Seat Plan'),
        ('admit', 'Admit Card'),
        ('result', 'Result Card'),
    ]

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='manual_asr_batches',
    )
    action = models.CharField(max_length=10, choices=ACTION_CHOICES)
    class_level = models.CharField(max_length=2, choices=Student.CLASS_CHOICES)
    exam_type = models.CharField(max_length=50, blank=True)
    exam_name = models.CharField(max_length=100, blank=True)
    exam_year = models.PositiveIntegerField()
    compare_database_ranking = models.BooleanField(
        default=False,
        verbose_name='Compare with database students for position',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'{self.get_action_display()} — Class {self.class_level} — {self.exam_year}'

    class Meta:
        ordering = ['-created_at']


class ManualASRStudent(models.Model):
    batch = models.ForeignKey(
        ManualASRBatch,
        on_delete=models.CASCADE,
        related_name='students',
    )
    position = models.PositiveIntegerField()
    full_name = models.CharField(max_length=150, blank=True)
    student_id = models.CharField(max_length=50, blank=True)
    father_name = models.CharField(max_length=150, blank=True)
    mother_name = models.CharField(max_length=150, blank=True)
    roll_no = models.CharField(max_length=30, blank=True)
    section = models.CharField(max_length=50, blank=True)
    session = models.CharField(max_length=20, blank=True)
    religion = models.CharField(max_length=20, blank=True)
    group = models.CharField(max_length=20, blank=True)
    photo = models.ImageField(upload_to='manual_asr/', blank=True)
    routine_snapshot = models.JSONField(default=list, encoder=DjangoJSONEncoder, blank=True)
    result_snapshot = models.JSONField(default=dict, encoder=DjangoJSONEncoder, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.full_name or f'Manual student #{self.position}'

    class Meta:
        ordering = ['position', 'id']


class StudentTicker(models.Model):
    title = models.CharField(max_length=120, blank=True, verbose_name='Ticker Title')
    message = models.TextField(verbose_name='Ticker Message')
    show_to_all = models.BooleanField(default=False, verbose_name='Show to All Students')
    target_students = models.ManyToManyField(
        Student,
        blank=True,
        related_name='tickers',
        verbose_name='Target Students',
        help_text='Leave blank if showing to all students, otherwise select specific students.'
    )
    is_active = models.BooleanField(default=True, verbose_name='Active')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='Created On')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='Updated On')

    def __str__(self):
        return self.title or self.message[:50]

    class Meta:
        verbose_name = 'Student Ticker'
        verbose_name_plural = 'Student Tickers'
        ordering = ['-is_active', '-updated_at']
