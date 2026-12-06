"""Simulated SMS and email. Swap `_send_sms` for a real gateway (e.g. Africa's Talking)."""
import logging

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction

from .models import Notification

logger = logging.getLogger("clearance")


def _send_sms(phone, message):
    logger.info("SIMULATED SMS to ...%s: %s", phone[-4:], message)


def _deliver(notification_id):
    note = Notification.objects.select_related("recipient").get(pk=notification_id)
    try:
        if note.channel == Notification.Channel.EMAIL:
            send_mail("Kisii University clearance update", note.message,
                      settings.DEFAULT_FROM_EMAIL, [note.recipient.email])
        else:
            _send_sms(note.recipient.phone_number, note.message)
    except Exception:  # a gateway outage must never undo a signed decision
        logger.exception("Notification %s failed", notification_id)
        return
    Notification.objects.filter(pk=notification_id).update(delivered=True)


def notify(user, message):
    """Queue messages on the user's chosen channels; send only after the data commits."""
    channels = []
    if user.notify_email and user.email:
        channels.append(Notification.Channel.EMAIL)
    if user.notify_sms and user.phone_number:
        channels.append(Notification.Channel.SMS)
    for channel in channels:
        note = Notification.objects.create(recipient=user, channel=channel, message=message[:400])
        transaction.on_commit(lambda pk=note.pk: _deliver(pk))
