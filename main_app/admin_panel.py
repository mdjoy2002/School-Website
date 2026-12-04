from collections import OrderedDict
from functools import wraps

from django.apps import apps
from django.contrib import admin, messages
from django.contrib.admin.helpers import AdminForm
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.models import Permission
from django.contrib.auth.views import redirect_to_login
from django.contrib.admin.views.decorators import staff_member_required
from django.apps import apps
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import models, transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.text import capfirst
from django.views.decorators.http import require_POST


ADMIN_PANEL_MODEL_NAMES = {
    'notice',
    'slider',
    'entrypopupimage',
    'gallerycategory',
    'galleryimage',
    'examroutine',
    'studentcornerdata',
    'admissioninfo',
    'admissionapplication',
    'resultdata',
}
ADMIN_PANEL_ADDITIONAL_MODELS = {('students', 'student')}
ADD_ONLY_PANEL_MODELS = {('students', 'student')}
DASHBOARD_HIDDEN_MODEL_NAMES = {'galleryimage'}
MODEL_SECTIONS = {
    'notice': 'notices',
    'examroutine': 'documents',
    'studentcornerdata': 'documents',
    'admissioninfo': 'documents',
    'admissionapplication': 'admission',
    'resultdata': 'documents',
    'slider': 'media',
    'entrypopupimage': 'media',
    'gallerycategory': 'media',
    'galleryimage': 'media',
    'student': 'students',
}
SECTION_DETAILS = (
    ('notices', 'নোটিশ আপলোড', 'fa-bullhorn'),
    ('media', 'ছবি ও গ্যালারি', 'fa-images'),
    ('documents', 'PDF আপলোড', 'fa-file-pdf'),
    ('admission', 'ভর্তি ব্যবস্থাপনা', 'fa-user-graduate'),
    ('students', 'শিক্ষার্থী যোগ', 'fa-user-plus'),
)
MISSING_UPLOAD_PERMISSION_MESSAGE = (
    'এই account-এ কোনো upload permission দেওয়া হয়নি। Superuser-এর সঙ্গে যোগাযোগ করুন।'
)


def _is_admin_panel_model(model):
    return (
        (
            model._meta.app_label == 'main_app'
            and model._meta.model_name in ADMIN_PANEL_MODEL_NAMES
        )
        or (model._meta.app_label, model._meta.model_name) in ADMIN_PANEL_ADDITIONAL_MODELS
    )


def _is_add_only_panel_model(model):
    return (model._meta.app_label, model._meta.model_name) in ADD_ONLY_PANEL_MODELS


def _registered_website_content_model_admins():
    return sorted(
        (
            (model, model_admin)
            for model, model_admin in admin.site._registry.items()
            if _is_admin_panel_model(model)
        ),
        key=lambda item: str(item[0]._meta.verbose_name_plural).lower(),
    )


def _staff_or_teacher_users():
    user_model = get_user_model()
    return user_model.objects.filter(is_superuser=False).filter(
        Q(is_staff=True) | Q(teacher__isnull=False)
    ).distinct()


def _user_has_upload_permissions(user):
    if user.is_superuser:
        return True
    if _is_headmaster_user(user):
        return True
    return any(
        user.has_perm(f'{model._meta.app_label}.{action}_{model._meta.model_name}')
        for model, _ in _registered_website_content_model_admins()
        for action in ('view', 'add', 'change')
    )


def _require_superuser(request):
    if not request.user.is_superuser:
        raise PermissionDenied


def _is_headmaster_user(user):
    if user.is_superuser:
        return True
    teacher = getattr(user, 'teacher', None)
    return bool(
        teacher
        and teacher.designation in ('Headmaster', 'Assistant Headmaster')
    )


def admin_panel_required(view_func):
    @staff_member_required(login_url='website_admin_login')
    @wraps(view_func)
    def wrapped_view(request, *args, **kwargs):
        if not request.session.get('website_admin_authenticated'):
            return redirect_to_login(
                request.get_full_path(),
                reverse('website_admin_login'),
            )
        if not _user_has_upload_permissions(request.user):
            request.session.pop('website_admin_authenticated', None)
            return redirect(f'{reverse("website_admin_login")}?permission=missing')
        return view_func(request, *args, **kwargs)

    return wrapped_view


def _access_permission_rows(request, target_user):
    action_labels = {
        'view': 'দেখতে পারবে',
        'add': 'আপলোড/নতুন যোগ',
        'change': 'সম্পাদনা করতে পারবে',
    }
    rows_by_section = OrderedDict((key, []) for key, _, _ in SECTION_DETAILS)
    permission_ids = set()
    delete_permission_ids = set()
    permission_ids_by_model = {}
    model_admins = {}

    for model, model_admin in _registered_website_content_model_admins():
        model_name = model._meta.model_name
        section = MODEL_SECTIONS[model._meta.model_name]
        model_admins[model_name] = model_admin
        row = {
            'label': capfirst(str(model._meta.verbose_name_plural)),
            'app_label': model._meta.app_label,
            'model_name': model_name,
            'permissions': [],
        }
        if model_name == 'gallerycategory':
            row['label'] = f"{row['label']} (ছবিসহ)"
        elif _is_add_only_panel_model(model):
            row['label'] = 'শিক্ষার্থী যোগ'
        model_permission_ids = {}
        for action in ('view', 'add', 'change', 'delete'):
            codename = f'{action}_{model._meta.model_name}'
            permission = Permission.objects.filter(
                content_type__app_label=model._meta.app_label,
                content_type__model=model._meta.model_name,
                codename=codename,
            ).first()
            if permission is None:
                continue
            permission_ids.add(permission.pk)
            model_permission_ids[action] = permission.pk
            if action == 'delete':
                if not _is_add_only_panel_model(model):
                    delete_permission_ids.add(permission.pk)
                continue
            can_assign = _has_model_permission(model_admin, request, action)
            if _is_add_only_panel_model(model) and action != 'add':
                can_assign = False
            row['permissions'].append({
                'id': permission.pk,
                'ids': [permission.pk],
                'action': action,
                'label': action_labels[action],
                'enabled': can_assign,
            })
        permission_ids_by_model[model_name] = model_permission_ids
        if row['permissions'] and model_name != 'galleryimage':
            rows_by_section[section].append(row)

    gallery_image_admin = model_admins.get('galleryimage')
    for row in rows_by_section['media']:
        if row['model_name'] != 'gallerycategory':
            continue
        for permission in row['permissions']:
            image_permission_id = permission_ids_by_model.get('galleryimage', {}).get(
                permission['action']
            )
            if image_permission_id is None:
                continue
            permission['ids'].append(image_permission_id)
            permission['enabled'] = permission['enabled'] and gallery_image_admin is not None and (
                _has_model_permission(
                    gallery_image_admin,
                    request,
                    permission['action'],
                )
            )

    direct_ids = set(
        target_user.user_permissions.filter(pk__in=permission_ids).values_list('pk', flat=True)
    )
    group_ids = set(
        Permission.objects.filter(
            group__user=target_user,
            pk__in=permission_ids,
        ).values_list('pk', flat=True).distinct()
    )
    effective_ids = direct_ids | group_ids
    for rows in rows_by_section.values():
        for row in rows:
            for permission in row['permissions']:
                permission_ids_for_row = set(permission['ids'])
                permission['checked'] = bool(permission_ids_for_row & effective_ids)
                permission['group_granted'] = bool(permission_ids_for_row & group_ids)
                if permission['group_granted']:
                    permission['enabled'] = False

    sections = []
    for key, label, icon in SECTION_DETAILS:
        if rows_by_section[key]:
            sections.append({
                'label': label,
                'icon': icon,
                'models': rows_by_section[key],
            })
    return sections, direct_ids, group_ids, delete_permission_ids


def _has_model_permission(model_admin, request, action, obj=None):
    model = model_admin.model
    app_label = model._meta.app_label
    model_name = model._meta.model_name
    if model_name == 'admissionapplication' and _is_headmaster_user(request.user):
        return True
    codenames = [f'{action}_{model_name}']
    if action == 'view':
        codenames.append(f'change_{model_name}')
    if not any(request.user.has_perm(f'{app_label}.{codename}') for codename in codenames):
        return False

    permission_check = getattr(model_admin, f'has_{action}_permission')
    return permission_check(request, obj) if obj is not None else permission_check(request)


def _model_permissions(model_admin, request):
    if _is_add_only_panel_model(model_admin.model):
        return {
            'can_add': _has_model_permission(model_admin, request, 'add'),
            'can_change': False,
            'can_view': False,
            'can_delete': False,
        }
    return {
        'can_add': _has_model_permission(model_admin, request, 'add'),
        'can_change': _has_model_permission(model_admin, request, 'change'),
        'can_view': _has_model_permission(model_admin, request, 'view'),
        'can_delete': _has_model_permission(model_admin, request, 'delete'),
    }


def _get_model_admin(request, app_label, model_name):
    try:
        model = apps.get_model(app_label, model_name)
    except LookupError as exc:
        raise Http404 from exc

    if not _is_admin_panel_model(model):
        raise Http404

    model_admin = admin.site._registry.get(model)
    if model_admin is None:
        raise Http404
    if (
        not (
            model_name == 'admissionapplication'
            and (
                _is_headmaster_user(request.user)
                or request.user.has_perm('main_app.view_admissionapplication')
                or request.user.has_perm('main_app.change_admissionapplication')
            )
        )
        and not model_admin.has_module_permission(request)
    ):
        raise PermissionDenied
    return model, model_admin


def _model_urls(model):
    params = {
        'app_label': model._meta.app_label,
        'model_name': model._meta.model_name,
    }
    return {
        'list': reverse('website_admin_model_list', kwargs=params),
        'add': reverse('website_admin_model_add', kwargs=params),
    }


def admin_panel_login(request):
    next_url = request.POST.get('next') or request.GET.get('next', '')
    form = AuthenticationForm(
        request=request,
        data=request.POST if request.method == 'POST' else None,
    )
    access_error = (
        MISSING_UPLOAD_PERMISSION_MESSAGE
        if request.method == 'GET' and request.GET.get('permission') == 'missing'
        else ''
    )
    if request.method == 'POST' and form.is_valid():
        user = form.get_user()
        if not _user_has_upload_permissions(user):
            form.add_error(None, MISSING_UPLOAD_PERMISSION_MESSAGE)
        elif not user.is_staff:
            form.add_error(None, 'এই account-এ Admin Panel access দেওয়া নেই। Superuser-এর সঙ্গে যোগাযোগ করুন।')
        else:
            login(request, user)
            request.session['website_admin_authenticated'] = True
            if next_url and url_has_allowed_host_and_scheme(
                next_url,
                allowed_hosts={request.get_host()},
                require_https=request.is_secure(),
            ):
                return redirect(next_url)
            return redirect('website_admin_panel')

    return render(request, 'main_app/admin_panel/login.html', {
        'form': form,
        'next_url': next_url,
        'access_error': access_error,
    })


@require_POST
def admin_panel_logout(request):
    request.session.pop('website_admin_authenticated', None)
    logout(request)
    return redirect('website_admin_login')


def _object_summary(obj):
    summary = []
    for field in obj._meta.concrete_fields:
        if field.primary_key or field.auto_created or field.name == 'id':
            continue
        value = getattr(obj, field.name, None)
        if value is None or value == '':
            continue
        if isinstance(field, models.BooleanField):
            display_value = 'হ্যাঁ' if value else 'না'
        elif isinstance(field, models.FileField):
            display_value = value.name.rsplit('/', 1)[-1] if value.name else ''
        else:
            display_value = str(value).strip()
        if not display_value:
            continue
        if len(display_value) > 72:
            display_value = display_value[:69] + '...'
        summary.append({
            'label': capfirst(str(field.verbose_name)),
            'value': display_value,
        })
        if len(summary) == 3:
            break
    return summary


@admin_panel_required
def admin_panel_dashboard(request):
    grouped_models = OrderedDict((key, []) for key, _, _ in SECTION_DETAILS)
    admission_application_count = 0
    admission_application_model = apps.get_model('main_app', 'AdmissionApplication')
    if _is_headmaster_user(request.user) or request.user.has_perm(
        'main_app.view_admissionapplication'
    ) or request.user.has_perm('main_app.change_admissionapplication'):
        admission_application_count = admission_application_model.objects.count()

    for model, model_admin in _registered_website_content_model_admins():
        if model._meta.model_name in DASHBOARD_HIDDEN_MODEL_NAMES:
            continue
        if not model_admin.has_module_permission(request):
            continue

        permissions = _model_permissions(model_admin, request)
        can_view = permissions['can_view'] or permissions['can_change']
        if not (permissions['can_add'] or can_view):
            continue

        model_info = {
            'label': (
                'নতুন শিক্ষার্থী যোগ'
                if _is_add_only_panel_model(model)
                else capfirst(str(model._meta.verbose_name_plural))
            ),
            'app_label': model._meta.app_label,
            'model_name': model._meta.model_name,
            'count': model_admin.get_queryset(request).count() if can_view else None,
            'urls': _model_urls(model),
            **permissions,
        }
        section = MODEL_SECTIONS[model._meta.model_name]
        grouped_models[section].append(model_info)

    sections = []
    for key, label, icon in SECTION_DETAILS:
        models_in_section = sorted(grouped_models[key], key=lambda item: item['label'].lower())
        if models_in_section:
            sections.append({
                'label': label,
                'icon': icon,
                'models': models_in_section,
            })

    return render(request, 'main_app/admin_panel/dashboard.html', {
        'sections': sections,
        'model_count': sum(len(section['models']) for section in sections),
        'django_admin_url': reverse('admin:index'),
        'admission_application_count': admission_application_count,
        'can_manage_admissions': _is_headmaster_user(request.user)
        or request.user.has_perm('main_app.view_admissionapplication')
        or request.user.has_perm('main_app.change_admissionapplication'),
    })


@staff_member_required(login_url='website_admin_login')
def upload_permission_list(request):
    _require_superuser(request)
    staff_users = _staff_or_teacher_users().select_related('teacher')
    search_query = request.GET.get('q', '').strip()
    if search_query:
        staff_users = staff_users.filter(
            Q(username__icontains=search_query)
            | Q(email__icontains=search_query)
            | Q(first_name__icontains=search_query)
            | Q(last_name__icontains=search_query)
            | Q(teacher__teacher_name__icontains=search_query)
            | Q(teacher__designation__icontains=search_query)
        )

    page_obj = Paginator(staff_users.order_by('username'), 25).get_page(request.GET.get('page'))
    user_rows = []
    model_admins = _registered_website_content_model_admins()
    for user in page_obj.object_list:
        teacher = getattr(user, 'teacher', None)
        upload_sections = [
            (
                'শিক্ষার্থী যোগ'
                if _is_add_only_panel_model(model)
                else capfirst(str(model._meta.verbose_name_plural))
            )
            for model, _ in model_admins
            if any(
                user.has_perm(f'{model._meta.app_label}.{action}_{model._meta.model_name}')
                for action in ('view', 'add', 'change')
            )
        ]
        user_rows.append({
            'user': user,
            'display_name': user.get_full_name() or user.username,
            'teacher_name': teacher.teacher_name if teacher else '',
            'designation': teacher.designation if teacher else 'Staff account',
            'upload_sections': upload_sections,
            'access_url': reverse('admin_upload_permission_edit', args=(user.pk,)),
        })

    context = admin.site.each_context(request)
    context.update({
        'title': 'Upload permission',
        'user_rows': user_rows,
        'page_obj': page_obj,
        'search_query': search_query,
    })
    return render(request, 'admin/upload_permission_list.html', context)


@staff_member_required(login_url='website_admin_login')
def upload_permission_edit(request, user_id):
    _require_superuser(request)
    target_user = get_object_or_404(
        _staff_or_teacher_users().select_related('teacher'),
        pk=user_id,
    )
    sections, direct_ids, group_ids, delete_permission_ids = _access_permission_rows(
        request,
        target_user,
    )
    enabled_permission_ids = {
        permission_id
        for section in sections
        for model in section['models']
        for permission in model['permissions']
        if permission['enabled']
        for permission_id in permission['ids']
    }
    selectable_permission_ids = {
        permission['id']
        for section in sections
        for model in section['models']
        for permission in model['permissions']
        if permission['enabled'] and not permission['group_granted']
    }

    if request.method == 'POST':
        submitted_values = request.POST.getlist('permissions')
        try:
            selected_ids = {int(value) for value in submitted_values}
        except ValueError:
            messages.error(request, 'Permission selection was invalid. No changes were saved.')
        else:
            if not selected_ids.issubset(selectable_permission_ids):
                messages.error(request, 'Some selected permissions cannot be changed here. No changes were saved.')
            else:
                selected_checkbox_ids = set(selected_ids)
                for section in sections:
                    for model in section['models']:
                        for permission in model['permissions']:
                            if permission['id'] in selected_checkbox_ids:
                                selected_ids.update(permission['ids'])
                editable_ids = enabled_permission_ids - group_ids
                direct_editable_ids = direct_ids & editable_ids
                permissions_to_remove = (
                    (direct_editable_ids - selected_ids)
                    | (direct_ids & delete_permission_ids)
                )
                permissions_to_add = selected_ids - direct_ids
                with transaction.atomic():
                    if permissions_to_remove:
                        target_user.user_permissions.remove(
                            *Permission.objects.filter(pk__in=permissions_to_remove)
                        )
                    if permissions_to_add:
                        target_user.user_permissions.add(
                            *Permission.objects.filter(pk__in=permissions_to_add)
                        )
                    if (selected_ids or (group_ids - delete_permission_ids)) and not target_user.is_staff:
                        target_user.is_staff = True
                        target_user.save(update_fields=['is_staff'])
                messages.success(
                    request,
                    f'{target_user.get_full_name() or target_user.username}-এর upload permissions সংরক্ষণ করা হয়েছে।',
                )
                return redirect('admin_upload_permission_edit', user_id=target_user.pk)

        sections, direct_ids, group_ids, delete_permission_ids = _access_permission_rows(
            request,
            target_user,
        )

    context = admin.site.each_context(request)
    context.update({
        'title': 'Upload permission',
        'target_user': target_user,
        'display_name': target_user.get_full_name() or target_user.username,
        'teacher': getattr(target_user, 'teacher', None),
        'sections': sections,
        'has_inherited_delete_permissions': bool(group_ids & delete_permission_ids),
    })
    return render(request, 'admin/upload_permission_edit.html', context)


@admin_panel_required
def admin_panel_model_list(request, app_label, model_name):
    model, model_admin = _get_model_admin(request, app_label, model_name)
    if _is_add_only_panel_model(model):
        raise Http404
    permissions = _model_permissions(model_admin, request)
    can_view = permissions['can_view'] or permissions['can_change']
    if not can_view and not permissions['can_add']:
        raise PermissionDenied

    search_query = request.GET.get('q', '').strip()
    page_obj = None
    rows = []
    if can_view:
        queryset = model_admin.get_queryset(request)
        if search_query:
            queryset, _ = model_admin.get_search_results(request, queryset, search_query)
        page_obj = Paginator(queryset, 20).get_page(request.GET.get('page'))
        rows = [{
            'object': obj,
            'title': str(obj),
            'summary': _object_summary(obj),
            'object_id': str(obj.pk),
            'can_change': _has_model_permission(model_admin, request, 'change', obj),
            'can_delete': _has_model_permission(model_admin, request, 'delete', obj),
        } for obj in page_obj.object_list]

    return render(request, 'main_app/admin_panel/model_list.html', {
        'model_label': capfirst(str(model._meta.verbose_name_plural)),
        'model_singular': capfirst(str(model._meta.verbose_name)),
        'app_label': model._meta.app_label,
        'model_name': model._meta.model_name,
        'urls': _model_urls(model),
        'permissions': permissions,
        'page_obj': page_obj,
        'rows': rows,
        'search_query': search_query,
        'can_search': bool(model_admin.get_search_fields(request)),
        'django_admin_url': reverse(
            'admin:%s_%s_changelist' % (model._meta.app_label, model._meta.model_name)
        ),
    })


def _build_inline_formsets(model_admin, request, obj):
    inline_formsets = []
    for formset_class, inline in model_admin.get_formsets_with_inlines(request, obj):
        kwargs = {'instance': obj}
        if request.method == 'POST':
            kwargs.update({'data': request.POST, 'files': request.FILES})
        formset = formset_class(**kwargs)
        inline_title = capfirst(str(inline.verbose_name_plural))
        if inline.model._meta.model_name == 'galleryimage':
            inline_title = 'এই ইভেন্ট/ফোল্ডারের ছবি'
        inline_formsets.append({
            'formset': formset,
            'prefix': formset.prefix,
            'empty_form': formset.empty_form,
            'title': inline_title,
            'media': inline.media,
        })
    return inline_formsets


@admin_panel_required
def admin_panel_model_form(request, app_label, model_name, object_id=None):
    model, model_admin = _get_model_admin(request, app_label, model_name)
    is_change = object_id is not None
    if _is_add_only_panel_model(model) and is_change:
        raise Http404
    if is_change:
        obj = get_object_or_404(model_admin.get_queryset(request), pk=object_id)
        if not _has_model_permission(model_admin, request, 'change', obj):
            raise PermissionDenied
    else:
        if not _has_model_permission(model_admin, request, 'add'):
            raise PermissionDenied
        obj = model()

    form_class = model_admin.get_form(request, obj=obj, change=is_change)
    form_kwargs = {'instance': obj}
    if request.method == 'POST':
        form_kwargs.update({'data': request.POST, 'files': request.FILES})
    form = form_class(**form_kwargs)
    admin_form = AdminForm(
        form,
        model_admin.get_fieldsets(request, obj),
        model_admin.get_prepopulated_fields(request, obj),
        model_admin.get_readonly_fields(request, obj),
        model_admin,
    )
    inline_formsets = _build_inline_formsets(model_admin, request, obj)

    if request.method == 'POST':
        form_is_valid = form.is_valid()
        formsets_are_valid = [entry['formset'].is_valid() for entry in inline_formsets]
        if form_is_valid and all(formsets_are_valid):
            with transaction.atomic():
                obj = form.save(commit=False)
                model_admin.save_model(request, obj, form, is_change)
                model_admin.save_related(
                    request,
                    form,
                    [entry['formset'] for entry in inline_formsets],
                    is_change,
                )
            messages.success(request, f'{model._meta.verbose_name} সফলভাবে সংরক্ষণ করা হয়েছে।')
            if _is_add_only_panel_model(model):
                return redirect('website_admin_panel')
            return redirect(_model_urls(model)['list'])

    media = model_admin.media + admin_form.media
    for entry in inline_formsets:
        media += entry['formset'].media + entry['media']

    return render(request, 'main_app/admin_panel/model_form.html', {
        'model_label': capfirst(str(model._meta.verbose_name)),
        'is_change': is_change,
        'form': form,
        'admin_form': admin_form,
        'inline_formsets': inline_formsets,
        'media': media,
        'list_url': (
            reverse('website_admin_panel')
            if _is_add_only_panel_model(model)
            else _model_urls(model)['list']
        ),
        'can_delete': is_change and _has_model_permission(model_admin, request, 'delete', obj),
        'delete_url': reverse('website_admin_model_delete', kwargs={
            'app_label': model._meta.app_label,
            'model_name': model._meta.model_name,
            'object_id': obj.pk,
        }) if is_change and _has_model_permission(model_admin, request, 'delete', obj) else None,
        'django_admin_url': reverse(
            'admin:%s_%s_changelist' % (model._meta.app_label, model._meta.model_name)
        ),
    })


@admin_panel_required
def admin_panel_model_delete(request, app_label, model_name, object_id):
    model, model_admin = _get_model_admin(request, app_label, model_name)
    if _is_add_only_panel_model(model):
        raise Http404
    if not _has_model_permission(model_admin, request, 'delete'):
        raise PermissionDenied
    obj = get_object_or_404(model_admin.get_queryset(request), pk=object_id)
    if not _has_model_permission(model_admin, request, 'delete', obj):
        raise PermissionDenied

    if request.method == 'POST':
        with transaction.atomic():
            model_admin.delete_model(request, obj)
        messages.success(request, f'{model._meta.verbose_name} মুছে ফেলা হয়েছে।')
        return redirect(_model_urls(model)['list'])

    return render(request, 'main_app/admin_panel/model_delete.html', {
        'model_label': capfirst(str(model._meta.verbose_name)),
        'object_title': str(obj),
        'list_url': _model_urls(model)['list'],
        'django_admin_url': reverse(
            'admin:%s_%s_changelist' % (model._meta.app_label, model._meta.model_name)
        ),
    })
