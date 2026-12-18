from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from company_app.models import Company
from invoice_app.invoice_number import GenerateInvoiceNumber
from invoice_app.models import AboChoice, DiscountCode, Invoice, InvoiceType, PaymentStatus, ServiceCatalog, Tax


def invoice_amounts(gross_amount, tax_percentage, *, discount_percentage=Decimal('0.00')):
    # Apply the discount to the tax-inclusive price, then split the result into net and tax.
    tax_divisor = Decimal('1') + tax_percentage / Decimal('100')
    base_net_amount = (gross_amount / tax_divisor).quantize(
        Decimal('0.01'), rounding=ROUND_HALF_UP,
    )
    discount_amount = (gross_amount * discount_percentage / Decimal('100')).quantize(
        Decimal('0.01'), rounding=ROUND_HALF_UP,
    )
    discounted_gross_amount = gross_amount - discount_amount
    net_amount = (discounted_gross_amount / tax_divisor).quantize(
        Decimal('0.01'), rounding=ROUND_HALF_UP,
    )

    return {
        'base_net_amount': base_net_amount,
        'net_amount': net_amount,
        'tax_percentage': tax_percentage,
        'tax_amount': discounted_gross_amount - net_amount,
        'gross_amount': discounted_gross_amount,
        'discount_amount': discount_amount,
        'discount_percentage': discount_percentage,
    }


def invoice_amounts_for_plan(abo_choice, *, discount_percentage=Decimal('0.00')):
    # Calculate totals from the plan price and tax settings stored in the database.
    try:
        catalog = ServiceCatalog.objects.get(abo_choice=abo_choice)
    except ServiceCatalog.DoesNotExist as exc:
        raise ValidationError({
            'abo_choice': 'Bitte zuerst einen Preis fuer diesen Tarif hinterlegen.'
        }) from exc

    tax = Tax.objects.first()
    if tax is None:
        raise ValidationError('Bitte zuerst die Steuerdaten hinterlegen.')

    tax_percentage = tax.percent if tax.active else Decimal('0.00')
    return invoice_amounts(catalog.amount, tax_percentage, discount_percentage=discount_percentage)


def discount_percentage_for_code(code):
    # Use zero when no code is supplied and validate supplied codes against the database.
    if code is None:
        return Decimal('0.00')

    discount = DiscountCode.objects.filter(
        code=code, active=True, percent_value__lte=100).first()
    if discount is None:
        raise ValidationError({'discount_code': [_('Invalid discount code.')]})
    if discount.expires_at and discount.expires_at < timezone.now():
        raise ValidationError({'discount_code': [_('Discount code expired.')]})
    return Decimal(discount.percent_value)


@transaction.atomic
def create_invoice(*, business, customer, issue_immediately=True, **validated_data):
    # Assign the invoice number and save a snapshot of the customer and company details.
    company = Company.objects.select_for_update().first()

    if company is None:
        raise ValidationError('Bitte zuerst die Firmendaten hinterlegen.')

    invoice = Invoice.objects.create(
        **validated_data,
        business=business,
        customer=customer,
        invoice_number=GenerateInvoiceNumber.generate_invoice_number(),

        issue_date=timezone.now() if issue_immediately else None,

        # CUSTOMER SNAPSHOT
        user_customer_id=customer.id,
        user_customer_number=customer.customer_number,
        user_customer_first_name=customer.first_name,
        user_customer_last_name=customer.last_name,
        user_customer_street=customer.street,
        user_customer_street_number=customer.street_number,
        user_customer_postcode=customer.postcode,
        user_customer_city=customer.city,
        user_customer_country=customer.country,

        # COMPANY SNAPSHOT
        company_name=company.name,
        company_first_name=company.first_name,
        company_last_name=company.last_name,
        company_street=company.street,
        company_street_number=company.street_number,
        company_postcode=company.postcode,
        company_city=company.city,
        company_country=company.country,
        company_tax_number=company.tax_number,
        company_email=company.email,
        company_bank=company.bank,
        company_bank_account=company.bank_account,
        company_swift_code=company.swift_code,
        company_logo=company.logo,
    )

    return invoice

class GetActivePackages:
    @staticmethod
    def get_active_packages(customer):
        refunded_credit_notes = Invoice.objects.filter(
            related_invoice_id=OuterRef("pk"),
            invoice_type=InvoiceType.CREDIT_NOTE,
            invoice_status=PaymentStatus.REFUNDED,
        )

        paid_invoices = Invoice.objects.filter(
            customer=customer,
            invoice_type=InvoiceType.INVOICE,
            invoice_status=PaymentStatus.PAID,
        )

        active_packages = set(
            paid_invoices.filter(~Exists(refunded_credit_notes))
            .values_list("abo_choice", flat=True)
        )

        if not active_packages and paid_invoices.filter(
            Exists(refunded_credit_notes),
            abo_choice=AboChoice.PRO,
        ).exists():
            active_packages.add(AboChoice.PREMIUM.value)

        return active_packages

# This method check if the customer already bought a curse
# The customer can only once buy a curse.
class CheckPurchase:
    @staticmethod
    def check_purchase(customer, abo_choice):

        purchase = Invoice.objects.filter(
            customer=customer,
            abo_choice=abo_choice,
            invoice_status=PaymentStatus.PAID,
        )

        if purchase:
            return Response(
                {
                    'code': 'already_purchased',
                    'message': _('You already purchased this course.'),
                },
                status=status.HTTP_409_CONFLICT
            )

        if abo_choice == AboChoice.PREMIUM:
            has_paid_pro = Invoice.objects.filter(
                customer=customer,
                abo_choice=AboChoice.PRO,
                invoice_status=PaymentStatus.PAID,
            ).exists()

            if has_paid_pro:
                return Response(
                    {
                        "code": "premium_blocked_by_pro",
                        "message": _("You already purchased Pro. You cannot purchase Premium"),
                    },
                    status=status.HTTP_409_CONFLICT,
                )
