from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from company_app.models import Company
from invoice_app.invoice_number import GenerateInvoiceNumber
from invoice_app.models import Invoice, InvoiceType, PaymentMethod, PaymentStatus


SNAPSHOT_FIELDS = (
    'user_customer_id', 'user_customer_number', 'user_customer_first_name',
    'user_customer_last_name', 'user_customer_street', 'user_customer_street_number',
    'user_customer_postcode', 'user_customer_city', 'user_customer_country',
    'company_name', 'company_street', 'company_street_number', 'company_postcode',
    'company_city', 'company_country', 'company_tax_number', 'company_email',
    'company_bank', 'company_bank_account', 'company_swift_code', 'company_logo',
)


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
