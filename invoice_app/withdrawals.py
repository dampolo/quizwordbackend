import logging

from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone

from invoice_app.models import ContractWithdrawal

logger = logging.getLogger(__name__)


# Send the withdrawal receipt and remember when it was sent for future submissions.
# withdrawal_id is the primary key of the saved withdrawal and identifies its email recipient.
@transaction.atomic
def send_withdrawal_confirmation(withdrawal_id):
    withdrawal = ContractWithdrawal.objects.select_for_update().get(pk=withdrawal_id)
    if withdrawal.confirmation_sent_at:
        return True

    received_at = timezone.localtime(
        withdrawal.created_at, timezone.get_default_timezone(),
    ).strftime("%d.%m.%Y um %H:%M:%S (%Z)")
    html_content = render_to_string(
        "templates/withdrawal.html",
        {"withdrawal": withdrawal, "received_at": received_at},
    )
    message = EmailMessage(
        subject="Eingangsbestätigung deines Widerrufs bei Quiz Word",
        body=html_content,
        from_email=f"Quiz Word <{settings.DEFAULT_FROM_EMAIL}>",
        to=[withdrawal.email],
        connection=get_connection(timeout=10),
    )
    message.content_subtype = "html"

    try:
        sent = message.send()
    except OSError as error:
        logger.warning("Withdrawal confirmation failed (%s): %s", withdrawal.pk, type(error).__name__)
        return False

    if not sent:
        logger.warning("Withdrawal confirmation was not sent (%s)", withdrawal.pk)
        return False

    withdrawal.confirmation_sent_at = timezone.now()
    withdrawal.save(update_fields=["confirmation_sent_at", "updated_at"])
    return True
