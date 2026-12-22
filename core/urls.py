"""
URL configuration for core project.

The urlpatterns list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.0/topics/http/urls/
"""
from django.contrib import admin
from django.urls import include, path
from main_app import views # views ইমপোর্ট করা হয়েছে
from django.conf import settings # settings ইমপোর্ট করা হয়েছে
from django.conf.urls.static import static # static ইমপোর্ট করা হয়েছে
from django.http import HttpResponse # robots.txt এবং google verification এর জন্য ইমপোর্ট করা হয়েছে
from django.contrib.auth import views as auth_views  # Auth views import korlam
from django.views.static import serve
from django.urls import re_path
from sms_management.views import webhook as sms_webhook
from myteacher.views import student_result_verification_view
from main_app.admin_panel import (
    admin_panel_dashboard,
    admin_panel_login,
    admin_panel_logout,
    admin_panel_model_delete,
    admin_panel_model_form,
    admin_panel_model_list,
    upload_permission_edit,
    upload_permission_list,
)

# সাইটম্যাপের জন্য প্রয়োজনীয় ইমপোর্ট
from django.contrib.sitemaps.views import sitemap
from main_app.sitemaps import StaticViewSitemap

# সাইটম্যাপ ডিকশনারি
sitemaps = {
    'static': StaticViewSitemap,
}

# robots.txt এর জন্য ফাংশন (Security এবং SEO এর জন্য আপডেট করা হয়েছে)
def robots_txt(request):
    content = (
        "User-agent: *\n"
        "Disallow: /knu2026/\n"  # অ্যাডমিন প্যানেল হাইড করা হয়েছে
        "Allow: /\n"           # বাকি সব পেজ ইনডেক্স করার অনুমতি দেওয়া হয়েছে
        "Sitemap: https://knuhighschool.pythonanywhere.com/sitemap.xml"
    )
    return HttpResponse(content, content_type="text/plain")

# গুগল ভেরিফিকেশন ফাইলের জন্য ফাংশন
def google_verify(request):
    return HttpResponse("google-site-verification: googlec5cbc4a5f7c18e19.html")

urlpatterns = [
    path('sms/webhook/', sms_webhook, name='httpsms_webhook'),
    path('visitor-heartbeat/', views.visitor_heartbeat, name='visitor_heartbeat'),
    path('published/student-result-online/<str:token>/', student_result_verification_view, name='public_result_card_verify'),
    path('knu2026/sms/', include('sms_management.urls')),
    path(
        'knu2026/upload-permission/',
        admin.site.admin_view(upload_permission_list),
        name='admin_upload_permission_list',
    ),
    path(
        'knu2026/upload-permission/<int:user_id>/',
        admin.site.admin_view(upload_permission_edit),
        name='admin_upload_permission_edit',
    ),
    path('knu2026/', admin.site.urls),
    path('admin-panel/login/', admin_panel_login, name='website_admin_login'),
    path('admin-panel/logout/', admin_panel_logout, name='website_admin_logout'),
    path('admin-panel/', admin_panel_dashboard, name='website_admin_panel'),
    path(
        'admin-panel/<str:app_label>/<str:model_name>/add/',
        admin_panel_model_form,
        name='website_admin_model_add',
    ),
    path(
        'admin-panel/<str:app_label>/<str:model_name>/<str:object_id>/change/',
        admin_panel_model_form,
        name='website_admin_model_change',
    ),
    path(
        'admin-panel/<str:app_label>/<str:model_name>/<str:object_id>/delete/',
        admin_panel_model_delete,
        name='website_admin_model_delete',
    ),
    path(
        'admin-panel/<str:app_label>/<str:model_name>/',
        admin_panel_model_list,
        name='website_admin_model_list',
    ),
    path('', views.home, name='home'), # হোম পেজের রুট
    
    # নোটিশ সেকশন
    path('notices/', views.all_notices_view, name='all_notices'), # সকল নোটিশ টেবিল পেজের রুট
    path('notices/<int:notice_id>/', views.notice_detail_view, name='notice_detail'),
    path('notices/<int:notice_id>/download/', views.notice_download_view, name='notice_download'),
    path('notices/<int:notice_id>/preview/', views.notice_preview_view, name='notice_preview'),
    path('pdf/exam-routine/<int:routine_id>/download/', views.exam_routine_download_view, name='exam_routine_download'),
    path('pdf/student-corner/<int:item_id>/download/', views.student_corner_pdf_download_view, name='student_corner_pdf_download'),
    path('pdf/admission/<int:item_id>/download/', views.admission_pdf_download_view, name='admission_pdf_download'),
    path('pdf/result/<int:item_id>/download/', views.result_pdf_download_view, name='result_pdf_download'),
    
    # পরীক্ষার রুটিন সেকশন
    path('exam-routine/', views.exam_routine_view, name='exam_routine'), 
    
    # শিক্ষার্থী কর্নার সেকশন (ডাইনামিক রুট)
    path('student-corner/<str:category_name>/', views.student_corner_detail, name='corner_detail'),

    # ভর্তি তথ্য সেকশন (ডাইনামিক রুট)
    path('admission/application/', views.admission_application_form, name='admission_application_form'),
    path('admission/application/print/', views.admission_application_print, name='admission_application_print'),
    path('admission/application/pdf/', views.admission_application_download_pdf, name='admission_application_download_pdf'),
    path('admission/application/photo/', views.admission_application_student_photo, name='admission_application_student_photo'),
    path('admission/application/status/', views.admission_status_lookup, name='admission_status_lookup'),
    path('admission/application/status/pdf/', views.admission_status_pdf, name='admission_status_pdf'),
    path('admission/<str:category>/', views.admission_detail, name='admission_detail'),

    # --- ফলাফল সেকশন (ডাইনামিক রুট) ---
    path('results/<str:category>/', views.result_category_view, name='result_category'),
    
    path('teachers/', views.teachers_view, name='teachers_page'), # শিক্ষকবৃন্দের পেজের রুট
    path('committee/', views.committee_view, name='committee_page'),
    path('gallery/', views.gallery_view, name='gallery'), # গ্যালারি পেজের রুট
    path('contact/', views.contact_view, name='contact'), # যোগাযোগ পেজের রুট

    # সাইটম্যাপের ইউআরএল পাথ
    path('sitemap.xml', sitemap, {'sitemaps': sitemaps}, name='django.contrib.sitemaps.views.sitemap'),

    # robots.txt পাথ
    path('robots.txt', robots_txt),

    # গুগল সার্চ কনসোল ভেরিফিকেশন পাথ
    path('googlec5cbc4a5f7c18e19.html', google_verify),
    # teacher অ্যাপের ইউআরএল অন্তর্ভুক্ত করা হয়েছে
    path('myteacher/', include('myteacher.urls')),
    path('accounts/login/', auth_views.LoginView.as_view(template_name='login.html'), name='login'),
    path('students/', include('students.urls')),
]

# ডেভেলপমেন্ট এবং প্রোডাকশনে মিডিয়া ও স্ট্যাটিক ফাইল দেখার জন্য। 
urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
urlpatterns += [
    re_path(r'^media/(?P<path>.*)$', serve, {'document_root': settings.MEDIA_ROOT}),
]