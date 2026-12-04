import base64
import mimetypes

from django.contrib.staticfiles import finders
from django.templatetags.static import static
from playwright.sync_api import sync_playwright


def render_result_card_pdf(html, student):
    html = _inline_static_assets(
        html,
        (
            ('images/logo.png', 'image/png'),
            ('images/sign.png', 'image/png'),
            ('fonts/Kalpurush-v0.258.ttf', 'font/ttf'),
        ),
    )
    html = _inline_student_photos(html, [student])
    return _render_pdf(html, {
        'top': '6mm',
        'right': '6mm',
        'bottom': '6mm',
        'left': '6mm',
    }, wait_for_qr='.js-qr' in html)


def render_result_summary_pdf(html, students):
    html = _inline_static_assets(
        html,
        (
            ('images/logo.png', 'image/png'),
            ('fonts/Kalpurush-v0.258.ttf', 'font/ttf'),
        ),
    )
    html = _inline_student_photos(html, students)
    return _render_pdf(html, {
        'top': '23mm',
        'right': '8mm',
        'bottom': '18mm',
        'left': '8mm',
    }, landscape=True)


def _data_uri(content, content_type):
    return f'data:{content_type};base64,{base64.b64encode(content).decode("ascii")}'


def _inline_static_assets(html, assets):
    for asset, content_type in assets:
        asset_path = finders.find(asset)
        if not asset_path:
            raise FileNotFoundError(f'Result PDF asset was not found: {asset}')
        with open(asset_path, 'rb') as asset_file:
            html = html.replace(
                static(asset),
                _data_uri(asset_file.read(), content_type),
            )
    return html


def _inline_student_photos(html, students):
    photo_uris = {}
    for student in students:
        if not student.photo or not student.photo.storage.exists(student.photo.name):
            continue
        photo_url = student.photo.url
        if photo_url not in photo_uris:
            with student.photo.open('rb') as photo_file:
                photo_type = mimetypes.guess_type(student.photo.name)[0] or 'image/jpeg'
                photo_uris[photo_url] = _data_uri(photo_file.read(), photo_type)
        html = html.replace(photo_url, photo_uris[photo_url])
    return html


def _render_pdf(html, margin, landscape=False, wait_for_qr=False):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.emulate_media(media='print')
            page.set_content(html, wait_until='load')
            page.evaluate('() => document.fonts.ready')
            if wait_for_qr:
                page.wait_for_selector(
                    '.js-qr img, .js-qr canvas',
                    state='attached',
                    timeout=15000,
                )
            page.wait_for_function(
                '() => Array.from(document.images).every(image => image.complete && image.naturalWidth > 0)',
                timeout=15000,
            )
            return page.pdf(
                format='A4',
                landscape=landscape,
                print_background=True,
                prefer_css_page_size=True,
                margin=margin,
            )
        finally:
            browser.close()
