from django import forms
from django.utils import timezone

from main_app.models import Staff
from myteacher.models import Teacher
from students.models import Student

from .models import SMSCampaign
from .services import normalize_phone_number


CLASS_SMS_CHOICES = [
    ('6', 'ষষ্ঠ শ্রেণি'),
    ('7', 'সপ্তম শ্রেণি'),
    ('8', 'অষ্টম শ্রেণি'),
    ('9', 'নবম শ্রেণি'),
    ('10', 'দশম শ্রেণি'),
]


class SMSComposeForm(forms.Form):
    gateway = forms.ChoiceField(
        choices=SMSCampaign.ACTIVE_GATEWAY_CHOICES,
        label='SMS Gateway',
        initial='bulksmsbd',
    )
    audience = forms.ChoiceField(
        choices=SMSCampaign.AUDIENCE_CHOICES,
        label='কাদের কাছে SMS পাঠাবেন?',
    )
    title = forms.CharField(
        label='ক্যাম্পেইনের শিরোনাম',
        max_length=150,
        initial='SMS Campaign',
    )
    message = forms.CharField(
        label='আপনার বার্তা',
        widget=forms.Textarea(attrs={'rows': 6}),
        max_length=1600,
        help_text='বাংলা ও ইংরেজি—দুই ভাষাতেই লিখতে পারবেন। প্রত্যেক প্রাপকের জন্য তার category অনুযায়ী নাম ও শিক্ষার্থীর নাম স্বয়ংক্রিয়ভাবে বসবে।',
    )
    scheduled_at = forms.DateTimeField(
        label='পরে পাঠানোর সময় (ঐচ্ছিক)',
        required=False,
        input_formats=['%Y-%m-%dT%H:%M'],
        widget=forms.DateTimeInput(attrs={'type': 'datetime-local'}),
    )
    classes = forms.MultipleChoiceField(
        choices=CLASS_SMS_CHOICES,
        required=False,
        widget=forms.CheckboxSelectMultiple,
        label='শ্রেণি নির্বাচন করুন',
    )
    selected_class = forms.ChoiceField(
        choices=[('', 'প্রথমে শ্রেণি নির্বাচন করুন'), *CLASS_SMS_CHOICES],
        required=False,
        label='শিক্ষার্থীর শ্রেণি',
    )
    old_student_year = forms.ChoiceField(
        choices=[('', 'প্রথমে সাল নির্বাচন করুন')],
        required=False,
        label='পুরাতন শিক্ষার্থীর সাল',
        help_text='শিক্ষার্থীকে যেই সনে পুরাতন শিক্ষার্থী করা হয়েছে, সেই সাল অনুযায়ী প্রাপক দেখাবে।',
    )
    selected_students = forms.ModelMultipleChoiceField(
        queryset=Student.objects.none(),
        required=False,
        widget=forms.MultipleHiddenInput,
        label='শিক্ষার্থী নির্বাচন করুন',
    )
    selected_teachers = forms.ModelMultipleChoiceField(
        queryset=Teacher.objects.none(),
        required=False,
        widget=forms.CheckboxSelectMultiple(attrs={'class': 'recipient-checkbox-list'}),
        label='শিক্ষক নির্বাচন করুন',
    )
    selected_office_staff = forms.ModelMultipleChoiceField(
        queryset=Staff.objects.none(),
        required=False,
        widget=forms.SelectMultiple(attrs={'size': 10}),
        label='অফিস স্টাফ নির্বাচন করুন',
    )
    test_number = forms.CharField(
        required=False,
        max_length=32,
        label='পরীক্ষার মোবাইল নম্বর',
        help_text='প্রথমে নির্বাচিত gateway-তে নিজের নম্বরে পরীক্ষামূলক SMS পাঠিয়ে নিন।',
    )
    test_name = forms.CharField(
        required=False,
        max_length=150,
        label='পরীক্ষামূলক SMS-এর নাম',
        help_text='পরীক্ষামূলক বার্তার সম্বোধনে এই নামটি ব্যবহার হবে।',
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        old_year_choices = list(
            Student.objects.exclude(old_student_year__isnull=True)
            .values_list('old_student_year', flat=True)
            .distinct()
            .order_by('-old_student_year')
        )
        self.fields['old_student_year'].choices = [
            ('', 'প্রথমে সাল নির্বাচন করুন'),
            *[(str(year), f'{year} সালের পুরাতন শিক্ষার্থী') for year in old_year_choices],
        ]
        self.fields['selected_students'].queryset = Student.objects.order_by(
            'current_class', 'class_roll', 'full_name'
        )
        self.fields['selected_students'].label_from_instance = (
            lambda student: f'{student.full_name} — Class {student.current_class}, '
            f'guardian number {student.mobile_num}'
        )
        self.fields['selected_teachers'].queryset = Teacher.objects.order_by('teacher_name')
        self.fields['selected_teachers'].label_from_instance = (
            lambda teacher: f'{teacher.teacher_name} — {teacher.mobile}'
        )
        self.fields['selected_office_staff'].queryset = Staff.objects.filter(
            teacher_type='STAFF',
        ).order_by('order', 'name')
        self.fields['selected_office_staff'].label_from_instance = (
            lambda staff: f'{staff.name} — {staff.phone or "নম্বর নেই"}'
        )

    def clean(self):
        cleaned_data = super().clean()
        gateway = cleaned_data.get('gateway')
        audience = cleaned_data.get('audience')
        if audience == 'old_students_year':
            old_student_year = cleaned_data.get('old_student_year')
            selected_students = cleaned_data.get('selected_students')
            if not old_student_year:
                self.add_error('old_student_year', 'পুরাতন শিক্ষার্থীদের জন্য অন্তত একটি সাল নির্বাচন করুন।')
            if not selected_students:
                self.add_error(
                    'selected_students',
                    'নির্বাচিত সনের তালিকা থেকে অন্তত একজন পুরাতন শিক্ষার্থী বাছাই করুন।',
                )
            elif old_student_year and any(
                str(student.old_student_year) != str(old_student_year)
                for student in selected_students
            ):
                self.add_error(
                    'selected_students',
                    'শুধু বাছাই করা সনের পুরাতন শিক্ষার্থীদেরই নির্বাচন করা যাবে।',
                )
        if audience == 'class_guardians':
            classes = cleaned_data.get('classes', [])
            selected_students = cleaned_data.get('selected_students')
            if not classes:
                self.add_error('classes', 'অন্তত একটি শ্রেণি নির্বাচন করুন।')
            if not selected_students:
                self.add_error(
                    'selected_students',
                    'নির্বাচিত শ্রেণির তালিকা থেকে অন্তত একজন শিক্ষার্থী বাছাই করুন।',
                )
            elif any(
                student.current_class not in classes
                or student.departure_status != 'active'
                or student.old_student_year is not None
                for student in selected_students
            ):
                self.add_error(
                    'selected_students',
                    'শুধু নির্বাচিত শ্রেণির বর্তমান শিক্ষার্থীদেরই বাছাই করা যাবে।',
                )
        elif audience == 'selected_guardians':
            selected_class = cleaned_data.get('selected_class')
            selected_students = cleaned_data.get('selected_students')
            if not selected_class:
                self.add_error('selected_class', 'প্রথমে একটি শ্রেণি নির্বাচন করুন।')
            if not selected_students:
                self.add_error('selected_students', 'অন্তত একজন শিক্ষার্থী নির্বাচন করুন।')
            elif selected_class and any(
                student.current_class != selected_class
                or student.departure_status != 'active'
                or student.old_student_year is not None
                for student in selected_students
            ):
                self.add_error(
                    'selected_students',
                    'শুধু বাছাই করা শ্রেণির বর্তমান শিক্ষার্থীদের নির্বাচন করুন।',
                )
        elif audience == 'departure_students':
            selected_students = cleaned_data.get('selected_students')
            if not selected_students:
                self.add_error(
                    'selected_students',
                    'Departure list থেকে অন্তত একজন শিক্ষার্থী বাছাই করুন।',
                )
            elif any(student.departure_status == 'active' for student in selected_students):
                self.add_error(
                    'selected_students',
                    'শুধু Departure list-এ থাকা শিক্ষার্থীদেরই বাছাই করুন।',
                )
        elif audience == 'selected_teachers' and not cleaned_data.get('selected_teachers'):
            self.add_error('selected_teachers', 'অন্তত একজন শিক্ষক নির্বাচন করুন।')
        elif audience == 'selected_office_staff' and not cleaned_data.get('selected_office_staff'):
            self.add_error('selected_office_staff', 'অন্তত একজন অফিস স্টাফ নির্বাচন করুন।')
        elif audience == 'test':
            if not cleaned_data.get('test_name', '').strip():
                self.add_error('test_name', 'পরীক্ষামূলক SMS-এর নাম লিখুন।')
            number = cleaned_data.get('test_number', '')
            try:
                cleaned_data['test_number'] = normalize_phone_number(number)
            except ValueError as exc:
                self.add_error('test_number', str(exc))
        if gateway == 'httpsms' and cleaned_data.get('scheduled_at'):
            self.add_error(
                'scheduled_at',
                'httpSMS sends immediately and does not support scheduled messages.',
            )
        elif gateway == 'bulksmsbd' and cleaned_data.get('scheduled_at'):
            self.add_error(
                'scheduled_at',
                'BulkSMSBD scheduled sending is not configured. Send this campaign immediately.',
            )
        scheduled_at = cleaned_data.get('scheduled_at')
        if scheduled_at and scheduled_at <= timezone.now():
            self.add_error('scheduled_at', 'নির্ধারিত সময় ভবিষ্যতের হতে হবে।')
        return cleaned_data
