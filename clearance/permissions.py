from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

from .models import Role


def role_required(*roles):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapper(request, *args, **kwargs):
            user = request.user
            if user.role not in roles:
                raise PermissionDenied("Your account cannot open this workspace.")
            if user.role == Role.STAFF and not user.assigned_unit:
                raise PermissionDenied("No unit is assigned to your account. Contact ICT support.")
            return view(request, *args, **kwargs)
        return wrapper
    return decorator


student_required = role_required(Role.STUDENT)
staff_required = role_required(Role.STAFF)
management_required = role_required(Role.MANAGEMENT)
