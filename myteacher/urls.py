from django.urls import path
from . import views

app_name = "myteacher"

urlpatterns = [
    path('', views.home, name='home'),
    path('dashboard/', views.dashboard_view, name='dashboard'), # নতুন ড্যাশবোর্ড পাথ
    path('teacher-details/', views.teacher_directory_view, name='teacher_directory'),
    path('logout/', views.teacher_logout_view, name='logout'),
    path('mark-entry/', views.mark_entry_view, name='mark_entry'),
    path('headmaster-mark-control/', views.headmaster_mark_control_view, name='headmaster_mark_control'),
    path('mark-entry/history/', views.mark_entry_history_view, name='mark_entry_history'),
    path('profile/', views.teacher_profile, name='profile'),

    path('manage-routine/', views.manage_routine_view, name='manage_routine'),
    path('view-routine/', views.view_routine, name='view_routine'),
    path('student-corner/', views.student_corner_view, name='student_corner'),
    path('old-students/', views.old_student_details_view, name='old_student_details'),
    path('student-list-report/', views.student_list_report_view, name='student_list_report'),
    path('student-promotion/', views.student_promotion_view, name='student_promotion'),
    path('id-cards/', views.id_cards_view, name='id_cards'),
    path('seat-plan/', views.seat_plan_view, name='seat_plan'),
    path('seat-plan/generate/', views.generate_seat_plan, name='generate_seat_plan'),
    path('manual-asr/', views.manual_asr_view, name='manual_asr'),
    path('manual-asr/saved/', views.manual_asr_saved_view, name='manual_asr_saved'),
    path('manual-asr/saved/<int:batch_id>/edit/', views.manual_asr_saved_edit_view, name='manual_asr_saved_edit'),
    path('manual-asr/saved/<int:batch_id>/print/', views.manual_asr_saved_print_view, name='manual_asr_saved_print'),
    path('manual-asr/saved/<int:batch_id>/print/<int:student_id>/', views.manual_asr_saved_print_view, name='manual_asr_saved_student_print'),
    path('student-results/', views.student_results_view, name='student_results'),
    path('student-results/subject-mark-report/', views.student_subject_mark_report_view, name='student_subject_mark_report'),
    path('student-results/summary-pdf/', views.student_results_summary_pdf_view, name='student_results_summary_pdf'),
    path('student-results/pdf/<int:student_id>/', views.student_results_pdf_view, name='student_result_pdf'),
    path('jsc-certificates/', views.jsc_certificate_view, name='jsc_certificate'),
    path('jsc-certificates/<int:student_id>/', views.jsc_certificate_print_view, name='jsc_certificate_print'),
    path('published/student-result-online/<str:token>/', views.student_result_verification_legacy_redirect, name='result_card_verify_prefixed_legacy'),
    path('student-results/verify/<str:token>/', views.student_result_verification_legacy_redirect, name='result_card_verify_legacy'),
    path('testimonial/', views.testimonial_view, name='testimonial'),
    path('testimonial/blank/<str:status>/', views.testimonial_blank_print_view, name='testimonial_blank'),
    path('testimonial/blank-pdf/<str:status>/', views.testimonial_blank_print_view, name='testimonial_blank_pdf'),
    path('testimonial/pdf/', views.testimonial_pdf_view, name='testimonial_pdf'),
    path('testimonial/pdf-page/<str:token>/', views.testimonial_pdf_page, name='testimonial_pdf_page'),
    path('delete-routine/<int:id>/', views.delete_routine, name='delete_routine'),
    path('copy-routine/<int:from_id>/<str:target_class>/', views.copy_routine, name='copy_routine'),
    path('generate-admit/', views.generate_admit_card, name='generate_admit_card'),
    path('clear-student-records/', views.clear_student_records_view, name='clear_student_records'),
    path('students/', views.student_list_view, name='student_list'),
]