"""Single sign-in with Student Reg No., Staff ID, university email or username."""
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.db.models import Q


class InstitutionalIDBackend(ModelBackend):
    def authenticate(self, request, username=None, password=None, **kwargs):
        User = get_user_model()
        identifier = (username or kwargs.get(User.USERNAME_FIELD) or "").strip()
        if not identifier or password is None:
            return None
        matches = list(
            User.objects.filter(
                Q(reg_or_staff_id__iexact=identifier)
                | Q(email__iexact=identifier)
                | Q(username__iexact=identifier)
            )[:2]
        )
        if len(matches) != 1:
            User().set_password(password)  # keep timing similar for unknown accounts
            return None
        user = matches[0]
        if user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
