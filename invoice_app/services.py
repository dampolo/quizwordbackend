from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from rest_framework.exceptions import ValidationError

from company_app.models import Company
from invoice_app.invoice_number import GenerateInvoiceNumber
from invoice_app.models import Invoice, ServiceCatalog, Tax


def invoice_amounts(gross_amount, tax_percentage, *, discount_percentage=Decimal('0.00')):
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


@transaction.atomic
def create_invoice(*, business, customer, **validated_data):
    company = Company.objects.select_for_update().first()

    if company is None:
        raise ValidationError('Bitte zuerst die Firmendaten hinterlegen.')

    invoice = Invoice.objects.create(
        **validated_data,
        business=business,
        customer=customer,
        invoice_number=GenerateInvoiceNumber.generate_invoice_number(),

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
