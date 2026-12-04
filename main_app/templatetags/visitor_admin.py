from django import template

register = template.Library()


@register.filter
def visitor_admin_model_order(app_list):
    if not isinstance(app_list, (list, tuple)):
        return app_list

    security_model_order = {
        'dailyvisitor': 0,
        'blockedip': 1,
    }
    ordered_apps = []
    for app in app_list:
        app = dict(app)
        if app.get('app_label') == 'main_app':
            app['models'] = sorted(
                app.get('models', []),
                key=lambda model: (
                    security_model_order.get(model.get('object_name', '').lower(), 2),
                    model.get('name', '').casefold(),
                ),
            )
        ordered_apps.append(app)
    return ordered_apps
