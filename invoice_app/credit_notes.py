from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from company_app.models import Company
from invoice_app.invoice_number import GenerateInvoiceNumber
from invoice_app.models import Invoice, InvoiceType, PaymentMethod, PaymentStatus
from invoice_app.pdf import invoice_pdf_filename, render_invoice_pdf


SNAPSHOT_FIELDS = (
    'user_customer_id', 'user_customer_number', 'user_customer_first_name',
    'user_customer_last_name', 'user_customer_street', 'user_customer_street_number',
    'user_customer_postcode', 'user_customer_city', 'user_customer_country',
    'company_name', 'company_street', 'company_street_number', 'company_postcode',
    'company_city', 'company_country', 'company_tax_number', 'company_email',
    'company_bank', 'company_bank_account', 'company_swift_code', 'company_logo',
)
EMAIL_SENT_NOTE_PREFIX = 'Credit note emailed at: '


class EmailService:
    # Render the credit note as a PDF and attach it to the email sent to the customer's account address.
    # credit_note is the saved Invoice record. base_url resolves relative URLs used during PDF rendering.
    @staticmethod
    def send_credit_note(credit_note, *, base_url):
        subject = f'Deine Stornorechnung {credit_note.invoice_number} von Quiz Word'
        html_content = render_to_string('templates/withdrawal.html', {
            'credit_note': credit_note,
            'email_title': subject,
        })
        email_message = EmailMessage(
            subject=subject,
            body=html_content,
            from_email=f'Quiz Word <{settings.DEFAULT_FROM_EMAIL}>',
            to=[credit_note.customer.email],
            connection=get_connection(timeout=10),
        )
        email_message.content_subtype = 'html'
        email_message.attach(
            invoice_pdf_filename(credit_note),
            render_invoice_pdf(credit_note, base_url=base_url),
            'application/pdf',
        )
        if not email_message.send():
            raise RuntimeError(f'Credit note email for invoice {credit_note.pk} was not sent.')


# Create a credit note for a confirmed full refund, or return the existing note on a repeated webhook.
# order_id identifies the PayPal order linked to the original invoice. refund_id identifies the refund.
# captured_amount is the amount originally collected. refunded_amount is the amount PayPal returned.
@transaction.atomic
def create_paypal_credit_note(*, order_id, refund_id, captured_amount, refunded_amount):
    """Create a single credit note for a confirmed full PayPal refund."""
    original = Invoice.objects.select_for_update().filter(
        paypal_order_id=order_id,
        payment_method=PaymentMethod.PAYPAL,
        invoice_type=InvoiceType.INVOICE,
    ).first()
    if original is None:
        return None

    if captured_amount != original.gross_amount or refunded_amount > original.gross_amount:
        raise ValidationError('The PayPal amounts do not match the original invoice.')
    if refunded_amount < original.gross_amount:
        return None

    existing = original.credit_notes.filter(
        invoice_type=InvoiceType.CREDIT_NOTE, invoice_status=PaymentStatus.REFUNDED,
    ).first()
    if existing is not None:
        return existing
    if original.invoice_status != PaymentStatus.PAID:
        raise ValidationError('The original invoice has not been recorded as paid.')

    # Share the invoice-number lock used when creating regular invoices.
    if Company.objects.select_for_update().first() is None:
        raise ValidationError('Configure the invoice issuer before issuing credit notes.')

    snapshot = {field: getattr(original, field) for field in SNAPSHOT_FIELDS}
    issued_at = timezone.now()
    return Invoice.objects.create(
        invoice_type=InvoiceType.CREDIT_NOTE,
        related_invoice=original,
        invoice_number=GenerateInvoiceNumber.generate_invoice_number(),
        invoice_status=PaymentStatus.REFUNDED,
        issue_date=issued_at,
        due_date=issued_at,
        is_finalized=True,
        customer_id=original.customer_id,
        business_id=original.business_id,
        abo_choice=original.abo_choice,
        payment_method=original.payment_method,
        base_net_amount=-original.base_net_amount,
        net_amount=-original.net_amount,
        tax_amount=-original.tax_amount,
        gross_amount=-original.gross_amount,
        tax_percentage=original.tax_percentage,
        discount_amount=-original.discount_amount,
        discount_percentage=original.discount_percentage,
        notes=f'PayPal refund: {refund_id}',
        **snapshot,
    )


# Lock the credit note while sending its email and record a successful send to prevent repeat sends.
# credit_note_id is the saved credit note's primary key. base_url is passed to the PDF renderer.
@transaction.atomic
def send_credit_note_confirmation(credit_note_id, *, base_url):
    credit_note = Invoice.objects.select_for_update().get(
        pk=credit_note_id, invoice_type=InvoiceType.CREDIT_NOTE,
        invoice_status=PaymentStatus.REFUNDED,
    )
    # Keep a durable send record with the existing refund note.
    if any(line.startswith(EMAIL_SENT_NOTE_PREFIX) for line in credit_note.notes.splitlines()):
        return

    EmailService.send_credit_note(credit_note, base_url=base_url)
    credit_note.notes = f'{credit_note.notes}\n{EMAIL_SENT_NOTE_PREFIX}{timezone.now().isoformat()}'
    credit_note.save(update_fields=['notes', 'updated_at'])
