"""TOTP two-factor checks with replay protection and lock-out."""
import hmac
import time
from datetime import timedelta

import pyotp
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

MAX_ATTEMPTS = 5
LOCK_MINUTES = 5
STEP = 30


def verify_code(user, code):
    """Return (ok, error_message). Each time-step can be used once."""
    User = get_user_model()
    with transaction.atomic():
        locked = User.objects.select_for_update().get(pk=user.pk)
        now = timezone.now()
        if not locked.totp_secret:
            return False, "Two-factor authentication is not set up for this account."
        if locked.totp_locked_until and locked.totp_locked_until > now:
            return False, "Too many incorrect codes. Try again in a few minutes."

        totp = pyotp.TOTP(locked.totp_secret)
        current = int(time.time()) // STEP
        matched = None
        for step in (current - 1, current, current + 1):  # tolerate phone clock drift
            if hmac.compare_digest(totp.at(step * STEP), str(code)):
                matched = step

        if matched is None or matched <= locked.totp_last_step:
            locked.totp_failed_attempts += 1
            if locked.totp_failed_attempts >= MAX_ATTEMPTS:
                locked.totp_locked_until = now + timedelta(minutes=LOCK_MINUTES)
                locked.totp_failed_attempts = 0
            locked.save(update_fields=["totp_failed_attempts", "totp_locked_until"])
            return False, "That code is incorrect or already used. Wait for the next code."

        locked.totp_last_step = matched
        locked.totp_failed_attempts = 0
        locked.totp_locked_until = None
        locked.save(update_fields=["totp_last_step", "totp_failed_attempts", "totp_locked_until"])
    return True, ""


def provisioning_uri(user):
    return pyotp.TOTP(user.totp_secret).provisioning_uri(
        name=user.email, issuer_name="Kisii University ASCMS"
    )


def new_secret():
    return pyotp.random_base32()
