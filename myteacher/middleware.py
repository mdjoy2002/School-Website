from django.shortcuts import redirect
from django.utils.deprecation import MiddlewareMixin

from .models import StaffAccount


class StaffPortalMiddleware(MiddlewareMixin):
    def process_view(self, request, view_func, view_args, view_kwargs):
        match = request.resolver_match
        if (
            not request.user.is_authenticated
            or not match
            or match.namespace != 'myteacher'
            or match.url_name in {'staff_dashboard', 'staff_profile', 'logout'}
        ):
            return None

        if StaffAccount.objects.filter(user_id=request.user.pk).exists():
            return redirect('myteacher:staff_dashboard')
        return None