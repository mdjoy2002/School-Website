from django import template

register = template.Library()


@register.filter
def visitor_admin_model_order(app_list):
    if not isinstance(app_list, (list, tuple)):
        return app_list

    main_app_model_order = {
        'dailyvisitor': 0,
        'blockedip': 1,
        'admissionapplication': 2,
        'admissionapplysettings': 3,
    }
    ordered_apps = []
    for app in app_list:
        app = dict(app)
        if app.get('app_label') == 'main_app':
            app['models'] = sorted(
                app.get('models', []),
                key=lambda model: (
                    main_app_model_order.get(model.get('object_name', '').lower(), 4),
                    model.get('name', '').casefold(),
                ),
            )
        ordered_apps.append(app)
    return ordered_apps
