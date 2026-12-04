import base64
import mimetypes
import os
from html import escape
from io import BytesIO
from threading import Lock
from uuid import uuid4

from django.contrib.staticfiles import finders
from django.core.files.base import ContentFile
from django.templatetags.static import static
from django.urls import reverse
from django.utils.text import slugify
from playwright.sync_api import sync_playwright
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    Image,
    KeepTogether,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .models import AdmissionApplySettings

_font_registration_lock = Lock()
_english_font_name = 'Times-Roman'


def admission_pdf_download_filename(application):
    application_data = application.application_data or {}
    student_name = (
        application_data.get('student_name_en')
        or application_data.get('student_name_bn')
        or f'application-{application.pk}'
    )
    safe_student_name = slugify(student_name, allow_unicode=True) or f'application-{application.pk}'
    class_number = next(
        (
            index
            for index, (class_name, _) in enumerate(
                application.ADMISSION_CLASS_CHOICES,
                start=6,
            )
            if class_name == application.admission_class
        ),
        None,
    )
    safe_class = f'class-{class_number}' if class_number else (
        slugify(application.admission_class, allow_unicode=True) or 'class'
    )
    return f'{safe_student_name}-{safe_class}-{application.academic_year}.pdf'


def render_admission_print_pdf(html, application):
    logo_path = finders.find('images/logo.png')
    font_path = finders.find('fonts/Kalpurush-v0.258.ttf')
    if not logo_path or not font_path:
        raise FileNotFoundError('Admission print PDF requires the school logo and Bengali font.')

    def data_uri(content, content_type):
        return f'data:{content_type};base64,{base64.b64encode(content).decode("ascii")}'

    with open(logo_path, 'rb') as logo_file:
        html = html.replace(
            static('images/logo.png'),
            data_uri(logo_file.read(), 'image/png'),
        )
    with open(font_path, 'rb') as font_file:
        html = html.replace(
            static('fonts/Kalpurush-v0.258.ttf'),
            data_uri(font_file.read(), 'font/ttf'),
        )
    if (
        application.student_photo
        and application.student_photo.storage.exists(application.student_photo.name)
    ):
        with application.student_photo.open('rb') as photo_file:
            photo_type = mimetypes.guess_type(application.student_photo.name)[0] or 'image/jpeg'
            html = html.replace(
                reverse('admission_application_student_photo'),
                data_uri(photo_file.read(), photo_type),
            )

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.emulate_media(media='print')
            page.set_content(html, wait_until='load')
            page.evaluate('() => document.fonts.ready')
            return page.pdf(
                format='A4',
                print_background=True,
                prefer_css_page_size=True,
                margin={'top': '0', 'right': '0', 'bottom': '0', 'left': '0'},
            )
        finally:
            browser.close()


def _register_kalpurush_font():
    global _english_font_name
    with _font_registration_lock:
        if 'Kalpurush' not in pdfmetrics.getRegisteredFontNames():
            font_path = finders.find('fonts/Kalpurush-v0.258.ttf')
            if not font_path:
                raise FileNotFoundError('Kalpurush font file was not found in static files.')
            pdfmetrics.registerFont(TTFont('Kalpurush', font_path))
        pdfmetrics.registerFontFamily(
            'Kalpurush',
            normal='Kalpurush',
            bold='Kalpurush',
            italic='Kalpurush',
            boldItalic='Kalpurush',
        )
        windows_dir = os.environ.get('WINDIR', r'C:\Windows')
        english_font_path = os.path.join(windows_dir, 'Fonts', 'times.ttf')
        if os.path.isfile(english_font_path):
            if 'TimesNewRoman' not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont('TimesNewRoman', english_font_path))
            pdfmetrics.registerFontFamily(
                'TimesNewRoman',
                normal='TimesNewRoman',
                bold='TimesNewRoman',
                italic='TimesNewRoman',
                boldItalic='TimesNewRoman',
            )
            _english_font_name = 'TimesNewRoman'


def _paragraph(value, style):
    text = str(value or '-')
    selected_style = style
    if (
        not any('\u0980' <= character <= '\u09ff' for character in text)
        and getattr(style, 'fontName', '') == 'Kalpurush'
    ):
        selected_style = style.clone(
            f'{style.name}English',
            fontName=_english_font_name,
            shaping=False,
        )
    escaped = escape(text).replace('\n', '<br/>')
    return Paragraph(escaped, selected_style)


def generate_admission_pdf(application):
    _register_kalpurush_font()
    school_data = {
        'school_name_bangla': 'খন্দকার নাসের উদ্দীন মাধ্যমিক বিদ্যালয়',
        'school_name_english': 'Khondoker Naser Uddin High School',
        'school_code': '৩৫৭৪',
        'eiin': '117407',
    }
    data = {
        **school_data,
        **application.application_data,
        'application_id': application.application_id,
        'class_roll_number': f'{application.class_roll_number:02d}' if application.class_roll_number else '-',
        'assigned_section': application.get_assigned_section_display() or '-',
    }
    attached_documents = data.get('attached_documents', [])
    if isinstance(attached_documents, str):
        attached_documents = [
            item.strip() for item in attached_documents.split(',') if item.strip()
        ]
    fee_charge_items = data.get('fee_charge_items', [])
    if 'fee_charge_items' not in data:
        admission_settings = AdmissionApplySettings.objects.filter(is_active=True).first()
        fee_charge_items = admission_settings.fee_charge_list() if admission_settings else []
    if isinstance(fee_charge_items, str):
        fee_charge_items = fee_charge_items.splitlines()
    fee_charge_items = [
        item.strip() for item in fee_charge_items if isinstance(item, str) and item.strip()
    ]

    normal = ParagraphStyle(
        'AdmissionNormal',
        fontName='Kalpurush',
        fontSize=8.5,
        leading=11,
        textColor=colors.HexColor('#172638'),
        shaping=True,
    )
    label = ParagraphStyle(
        'AdmissionLabel',
        parent=normal,
        fontName='Kalpurush',
        textColor=colors.HexColor('#103d75'),
    )
    heading = ParagraphStyle(
        'AdmissionSection',
        parent=normal,
        fontSize=9.5,
        leading=13,
        textColor=colors.white,
        borderPadding=5,
        shaping=True,
    )
    school_title = ParagraphStyle(
        'AdmissionSchoolTitle',
        parent=normal,
        fontSize=17,
        leading=22,
        alignment=TA_CENTER,
        textColor=colors.HexColor('#103d75'),
    )
    school_english = ParagraphStyle(
        'AdmissionSchoolEnglish',
        parent=normal,
        fontName=_english_font_name,
        fontSize=10,
        leading=14,
        alignment=TA_CENTER,
        shaping=True,
    )
    english_field = ParagraphStyle(
        'AdmissionEnglishField',
        parent=school_english,
        alignment=TA_LEFT,
    )
    school_address = ParagraphStyle(
        'AdmissionSchoolAddress',
        parent=normal,
        alignment=TA_CENTER,
    )
    school_english_address = ParagraphStyle(
        'AdmissionSchoolEnglishAddress',
        parent=school_english,
        alignment=TA_CENTER,
    )
    footer_style = ParagraphStyle(
        'AdmissionFooter',
        parent=normal,
        fontSize=9,
        leading=12,
        alignment=TA_CENTER,
        textColor=colors.HexColor('#103d75'),
        shaping=True,
    )
    title = ParagraphStyle(
        'AdmissionTitle',
        parent=school_title,
        fontSize=11,
        leading=14,
    )

    width, page_height = A4
    content_width = width - 32 * mm
    label_width = 48 * mm

    def table_for(rows, widths=None):
        table = Table(
            [
                [
                    _paragraph(name, label),
                    value if isinstance(value, Paragraph) else _paragraph(value, normal),
                ]
                for name, value in rows
            ],
            colWidths=widths or [label_width, content_width - label_width],
            repeatRows=0,
            hAlign='LEFT',
        )
        table.setStyle(TableStyle([
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
            ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#eaf2fc')),
            ('ROWBACKGROUNDS', (1, 0), (-1, -1), [
                colors.white,
                colors.HexColor('#f6faff'),
            ]),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 4),
            ('RIGHTPADDING', (0, 0), (-1, -1), 4),
            ('TOPPADDING', (0, 0), (-1, -1), 2),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
        ]))
        return table

    sections = [
        ('১. শিক্ষার্থীর ব্যক্তিগত তথ্য', [
            ('লিঙ্গ / ধর্ম / রক্তের গ্রুপ', ' / '.join(
                data.get(key, '') or '-' for key in ('gender', 'religion', 'blood_group')
            )),
            ('জাতীয়তা / বিশেষ শিক্ষাসহায়তা', f"{data.get('nationality') or '-' } / {data.get('special_support_info') or '-'}"),
        ]),
        ('২. ভর্তি-সংক্রান্ত তথ্য', [
            ('শ্রেণি / শিক্ষাবর্ষ / শাখা', f"{data.get('admission_class') or '-'} / {data.get('academic_year') or '-'} / {data.get('assigned_section') or '-'}"),
            ('নির্ধারিত রোল / গ্রুপ / শিফট / ভর্তির তারিখ ও ধরন',
             f"{application.assigned_roll or '-'} / "
             + ' / '.join(data.get(key, '') or '-' for key in ('group', 'shift'))
             + f" / {data.get('admission_date') or '-'} / {data.get('admission_type') or '-'}"),
        ]),
        ('৩. পিতা-মাতা ও অভিভাবকের তথ্য', [
            ('পিতা', f"{data.get('father_name_bn') or data.get('father_name') or '-'} / {data.get('father_name_en') or '-'}"),
            ('পিতা / মাতার পেশা ও মোবাইল', f"{data.get('father_occupation') or '-'} / {data.get('father_mobile') or '-'} / {data.get('mother_occupation') or '-'} / {data.get('mother_mobile') or '-'}"),
            ('মাতা', f"{data.get('mother_name_bn') or data.get('mother_name') or '-'} / {data.get('mother_name_en') or '-'}"),
            ('পিতা-মাতার NID', f"Father: {data.get('father_nid') or '-'} / Mother: {data.get('mother_nid') or '-'}"),
            ('অভিভাবক ও যোগাযোগ', f"{data.get('guardian_name') or '-'} / {data.get('guardian_relation') or '-'} / Mobile: {data.get('guardian_mobile') or '-'} / Emergency: {data.get('emergency_contact') or '-'} / NID: {data.get('parent_nid') or '-'}"),
        ]),
        ('৪. ঠিকানা', [
            ('বর্তমান / স্থায়ী ঠিকানা', f"{data.get('present_address') or '-'} / {data.get('permanent_address') or '-'}"),
            ('স্থায়ী ঠিকানা', ' / '.join(
                data.get(key, '') or data.get(fallback, '') or '-'
                for key, fallback in (
                    ('permanent_village', 'village'),
                    ('permanent_post_office', 'post_office'),
                    ('permanent_upazila', 'upazila'),
                    ('permanent_district', 'district'),
                    ('permanent_postcode', 'postcode'),
                    ('permanent_division', ''),
                )
            )),
            ('বর্তমান ঠিকানা', ' / '.join(
                data.get(key, '') or data.get(fallback, '') or '-'
                for key, fallback in (
                    ('present_village', 'permanent_village'),
                    ('present_post_office', 'permanent_post_office'),
                    ('present_upazila', 'permanent_upazila'),
                    ('present_district', 'permanent_district'),
                    ('present_postcode', 'permanent_postcode'),
                    ('present_division', 'permanent_division'),
                )
            )),
            ('বর্তমান ও স্থায়ী ঠিকানা একই', data.get('same_as_permanent')),
        ]),
        ('৫. পূর্ববর্তী শিক্ষাপ্রতিষ্ঠানের তথ্য', [
            ('পূর্ববর্তী স্কুল / ঠিকানা', f"{data.get('previous_school_name') or '-'} / {data.get('previous_school_address') or '-'}"),
            ('সর্বশেষ শ্রেণি / ফলাফল / রোল / বোর্ড / TC', ' / '.join(
                data.get(key, '') or '-'
                for key in ('last_study_class', 'last_exam_result', 'previous_roll')
            ) + f" / {data.get('board_exam_info') or '-'} / {data.get('tc_reference') or '-'}"),
        ]),
        ('৬. প্রয়োজনীয় কাগজপত্র', [
            (
                'আবেদনকারীর নির্বাচিত কাগজপত্র',
                '\n'.join(f'[x] {item}' for item in attached_documents)
                or 'কোনো কাগজপত্রের পাশে টিক দেওয়া হয়নি।',
            ),
        ]),
        ('৭. আবেদন ফি ও পেমেন্ট', [
            ('আবেদন ফি', f"৳ {data.get('application_fee', '0.00')}"),
            ('পেমেন্টের মাধ্যম', data.get('payment_method_display')),
            ('Transaction ID / রেফারেন্স', data.get('payment_reference')),
            ('পেমেন্টের অবস্থা', application.get_payment_status_display()),
            ('আবেদনকারীর ইমেইল', _paragraph(data.get('email'), english_field)),
        ]),
    ]
    if application.status == 'APPROVED':
        sections.append(('৮. স্কুল অফিসের ব্যবহারের জন্য', [
            ('Admission ID / আবেদনের অবস্থা / পেমেন্ট', ' / '.join((
                application.application_id or '-',
                application.get_status_display(),
                application.get_payment_status_display(),
            ))),
            ('নির্ধারিত শ্রেণি / শাখা / রোল', ' / '.join((
                application.get_assigned_class_display() or '-',
                application.get_assigned_section_display() or '-',
                f'{application.assigned_roll:02d}' if application.assigned_roll else '-',
            ))),
            ('অনুমোদনকারীর নাম / ভর্তি নিশ্চিতের তারিখ', ' / '.join((
                application.approver_name or '-',
                application.admission_confirmed_at.strftime('%d-%m-%Y') if application.admission_confirmed_at else '-',
            ))),
            ('মন্তব্য', application.office_comment),
        ]))

    school_logo_path = finders.find('images/logo.png')
    school_logo = (
        Image(school_logo_path, width=20 * mm, height=20 * mm, kind='proportional')
        if school_logo_path else ''
    )
    school_details = Table(
        [
            [_paragraph(data['school_name_bangla'], school_title)],
            [_paragraph(data['school_name_english'], school_english)],
            [_paragraph('হাজী ফয়েজ উদ্দীন ক্রস রোড · পোস্টঃ জিপিও-৯০০০, জেলাঃ খুলনা', school_address)],
            [_paragraph(f"মোবাঃ ০১৩০৯১১৭৪০৭ · কোডঃ {data['school_code']} · EIIN: {escape(data['eiin'])}", school_address)],
        ],
        colWidths=[content_width - (48 * mm if school_logo_path else 0)],
        hAlign='CENTER',
    )
    school_header = Table(
        [[school_logo, school_details, '']] if school_logo_path else [[school_details]],
        colWidths=[24 * mm, content_width - 48 * mm, 24 * mm] if school_logo_path else [content_width],
        style=TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#f3f8ff')),
            ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#c5d9ef')),
            ('LINEBELOW', (0, 0), (-1, -1), 3, colors.HexColor('#d6a32a')),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('LEFTPADDING', (0, 0), (-1, -1), 3),
            ('RIGHTPADDING', (0, 0), (-1, -1), 3),
            ('TOPPADDING', (0, 0), (-1, -1), 2),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
        ]),
    )

    story = [
        school_header,
        Spacer(1, 1 * mm),
        _paragraph(
            f"ভর্তি আবেদন ফরম — Application ID: {application.application_id or '-'}"
            + (f" — নির্ধারিত রোল: {application.assigned_roll:02d}" if application.status == 'APPROVED' and application.assigned_roll else ""),
            title,
        ),
        Spacer(1, 1 * mm),
    ]
    if application.student_photo and application.student_photo.storage.exists(application.student_photo.name):
        with application.student_photo.open('rb') as photo_file:
            photo_bytes = photo_file.read()
        photo = Image(BytesIO(photo_bytes), width=23 * mm, height=27 * mm)
    else:
        photo = _paragraph('ছবি পাওয়া যায়নি', normal)
    student_rows = [
        [_paragraph('আবেদনের তারিখ', label), _paragraph(application.submitted_at.strftime('%d-%m-%Y %H:%M'), normal), '', photo],
        [_paragraph('শিক্ষার্থীর পূর্ণ নাম (বাংলা)', label), _paragraph(data.get('student_name_bn'), normal), '', ''],
        [_paragraph('শিক্ষার্থীর নাম (ইংরেজি)', label), _paragraph(data.get('student_name_en'), english_field), '', ''],
        [_paragraph('জন্মতারিখ / জন্মনিবন্ধন', label), _paragraph(
            f"{data.get('date_of_birth') or '-'} / {data.get('birth_reg_no') or '-'}", normal
        ), '', ''],
    ]
    student_table = Table(
        student_rows,
        colWidths=[label_width, content_width - label_width - 25 * mm, 0, 25 * mm],
        hAlign='LEFT',
    )
    student_table.setStyle(TableStyle([
        ('SPAN', (1, 0), (2, 0)),
        ('SPAN', (1, 1), (2, 1)),
        ('SPAN', (1, 2), (2, 2)),
        ('SPAN', (1, 3), (2, 3)),
        ('SPAN', (3, 0), (3, 3)),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cbd5e1')),
        ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#eaf2fc')),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('ALIGN', (3, 0), (3, 3), 'CENTER'),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
        ('TOPPADDING', (0, 0), (-1, -1), 2),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
    ]))
    story.append(student_table)

    signature_table = Table(
        [[
            _paragraph('আবেদনকারীর স্বাক্ষর', normal),
            _paragraph('অভিভাবকের স্বাক্ষর', normal),
            _paragraph('প্রধান শিক্ষকের স্বাক্ষর', normal),
        ]],
        colWidths=[content_width / 3] * 3,
        hAlign='LEFT',
        style=TableStyle([
            ('LINEABOVE', (0, 0), (0, 0), 0.8, colors.HexColor('#52657a')),
            ('LINEABOVE', (1, 0), (1, 0), 0.8, colors.HexColor('#52657a')),
            ('LINEABOVE', (2, 0), (2, 0), 0.8, colors.HexColor('#52657a')),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('TOPPADDING', (0, 0), (-1, -1), 2),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]),
    )

    office_added_with_signature = False
    for section_title, rows in sections:
        section_heading = Table(
                [[_paragraph(section_title, heading)]],
                colWidths=[content_width],
                style=TableStyle([
                    ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#176fb7')),
                    ('BOX', (0, 0), (-1, -1), 0.5, colors.HexColor('#123f70')),
                    ('LINEBELOW', (0, 0), (-1, -1), 2, colors.HexColor('#d6a32a')),
                    ('LEFTPADDING', (0, 0), (-1, -1), 5),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 5),
                    ('TOPPADDING', (0, 0), (-1, -1), 2),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                ]),
            )
        section_table = table_for(rows)
        if application.status == 'APPROVED' and section_title.startswith('৮.'):
            story.append(KeepTogether([
                Spacer(1, 1 * mm),
                section_heading,
                section_table,
                Spacer(1, 3 * mm),
                signature_table,
            ]))
            office_added_with_signature = True
        else:
            story.extend([Spacer(1, 1 * mm), section_heading, section_table])

    if not office_added_with_signature:
        story.extend([Spacer(1, 5 * mm), signature_table])

    payment_method = data.get('payment_method_display') or '-'
    payment_reference = data.get('payment_reference') or (
        'স্কুলে পরিশোধ / অফিসে প্রদর্শন করতে হবে'
        if data.get('payment_method') == 'in_school' else '-'
    )
    slip_rows = [
        ('Application ID', application.application_id or '-'),
        ('শিক্ষার্থীর নাম', data.get('student_name_bn') or '-'),
        ('শ্রেণি / শিক্ষাবর্ষ', f"{application.admission_class or '-'} / {application.academic_year or '-'}"),
        ('আবেদনকারীর মোবাইল', data.get('guardian_mobile') or '-'),
        ('পেমেন্টের মাধ্যম', payment_method),
        ('Transaction ID / রেফারেন্স', payment_reference),
        ('মোট প্রদেয় আবেদন ফি', f"৳ {application.application_fee or '0.00'}"),
    ]
    if fee_charge_items:
        slip_rows.append(('ফিতে অন্তর্ভুক্ত চার্জ', ', '.join(fee_charge_items)))
    slip_rows.append(('পেমেন্টের অবস্থা', application.get_payment_status_display()))
    fee_label_style = ParagraphStyle(
        'AdmissionSlipFeeLabel',
        parent=label,
        fontSize=10,
        leading=12,
    )
    fee_value_style = ParagraphStyle(
        'AdmissionSlipFeeValue',
        parent=normal,
        fontSize=11,
        leading=13,
        textColor=colors.HexColor('#0c4f3c'),
    )
    slip_heading_style = ParagraphStyle(
        'AdmissionSlipCopyHeading',
        parent=heading,
        textColor=colors.HexColor('#0c4f3c'),
    )

    def payment_copy(copy_name):
        copy_heading = Table(
            [[_paragraph(f'আবেদন ফি পেমেন্ট স্লিপ — {copy_name}', slip_heading_style)]],
            colWidths=[content_width - 2 * mm],
            style=TableStyle([
                ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#dce9e1')),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('LINEBELOW', (0, 0), (-1, -1), 1, colors.HexColor('#9eafa3')),
                ('LEFTPADDING', (0, 0), (-1, -1), 5),
                ('RIGHTPADDING', (0, 0), (-1, -1), 5),
                ('TOPPADDING', (0, 0), (-1, -1), 4),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
            ]),
        )
        copy_info_rows = []
        fee_row = None
        status_row = None
        for label_text, value in slip_rows:
            row_index = len(copy_info_rows)
            if label_text == 'মোট প্রদেয় আবেদন ফি':
                fee_row = row_index
                label_style = fee_label_style
                value_style = fee_value_style
            elif label_text == 'পেমেন্টের অবস্থা':
                status_row = row_index
                label_style = label
                value_style = label
            else:
                label_style = label
                value_style = english_field if label_text in ('Application ID', 'Transaction ID / রেফারেন্স') else normal
            copy_info_rows.append([
                _paragraph(label_text, label_style),
                _paragraph(value, value_style),
            ])
        copy_info = Table(
            copy_info_rows,
            colWidths=[48 * mm, content_width - 50 * mm],
            style=TableStyle([
                ('GRID', (0, 0), (-1, -1), 0.55, colors.HexColor('#b9cbc2')),
                ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#eef5f1')),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('LEFTPADDING', (0, 0), (-1, -1), 5),
                ('RIGHTPADDING', (0, 0), (-1, -1), 5),
                ('TOPPADDING', (0, 0), (-1, -1), 4),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                *(
                    [
                        ('BACKGROUND', (0, fee_row), (-1, fee_row), colors.HexColor('#fff8e3')),
                        ('LINEABOVE', (0, fee_row), (-1, fee_row), 1.2, colors.HexColor('#b8932f')),
                    ]
                    if fee_row is not None else []
                ),
                *(
                    [('BACKGROUND', (0, status_row), (-1, status_row), colors.HexColor('#f6faf8'))]
                    if status_row is not None else []
                ),
            ]),
        )
        return Table(
            [[copy_heading], [copy_info], [_paragraph('স্বাক্ষর: ____________________', normal)]],
            colWidths=[content_width],
            style=TableStyle([
                ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#52675d')),
                ('LINEBELOW', (0, 0), (-1, 0), 1, colors.HexColor('#b8932f')),
                ('ALIGN', (0, -1), (-1, -1), 'RIGHT'),
                ('LEFTPADDING', (0, 0), (-1, -1), 4),
                ('RIGHTPADDING', (0, 0), (-1, -1), 4),
                ('TOPPADDING', (0, 0), (-1, -1), 4),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
            ]),
        )

    story.extend([
        PageBreak(),
        _paragraph('পেমেন্ট স্লিপ', title),
        Spacer(1, 3 * mm),
        payment_copy('শিক্ষার্থী কপি'),
        Spacer(1, 8 * mm),
        _paragraph('✂', normal),
        Spacer(1, 8 * mm),
        payment_copy('স্কুল কপি'),
    ])

    output = BytesIO()
    def draw_page_number(canvas, document):
        canvas.saveState()
        if school_logo_path:
            watermark_size = 82 * mm
            canvas.saveState()
            canvas.setFillAlpha(0.055)
            canvas.drawImage(
                school_logo_path,
                (width - watermark_size) / 2,
                (page_height - watermark_size) / 2,
                width=watermark_size,
                height=watermark_size,
                preserveAspectRatio=True,
                mask='auto',
            )
            canvas.restoreState()
        footer = Paragraph('শিক্ষাই জাতির মেরুদন্ড', footer_style)
        footer_width, _ = footer.wrapOn(canvas, content_width, 14 * mm)
        footer.drawOn(canvas, (width - footer_width) / 2, 4 * mm)
        canvas.setFont(_english_font_name, 8)
        canvas.setFillColor(colors.HexColor('#65758b'))
        canvas.drawRightString(width - 16 * mm, 7 * mm, f'Page {document.page}')
        canvas.restoreState()

    document = SimpleDocTemplate(
        output,
        pagesize=A4,
        rightMargin=16 * mm,
        leftMargin=16 * mm,
        topMargin=6 * mm,
        bottomMargin=9 * mm,
        title=f"Admission Application {application.pk}",
    )
    document.build(story, onFirstPage=draw_page_number, onLaterPages=draw_page_number)
    application.pdf_file.save(
        f'admission-application-v16-{uuid4().hex}.pdf',
        ContentFile(output.getvalue()),
        save=True,
    )


def ensure_admission_pdf(application):
    current_pdf = (
        application.pdf_file
        and application.pdf_file.name.rsplit('/', 1)[-1].startswith('admission-application-v16-')
        and application.pdf_file.storage.exists(application.pdf_file.name)
    )
    if not current_pdf:
        generate_admission_pdf(application)

    if not application.pdf_file or not application.pdf_file.storage.exists(application.pdf_file.name):
        raise FileNotFoundError(f'Could not generate PDF for admission application {application.pk}.')
