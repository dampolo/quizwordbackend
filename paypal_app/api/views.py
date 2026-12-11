from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from auth_app.models import User
from company_app.models import Company
from invoice_app.models import Invoice, PaymentMethod, PaymentStatus, ServiceCatalog, Tax
from invoice_app.services import create_invoice, discount_percentage_for_code, invoice_amounts
from paypal_app.client import PAYPAL_CURRENCY, PayPalClient, PayPalError

from .serializer import CaptureOrderSerializer, CreateOrderSerializer


def get_invoice_issuer():
    # Require a business account and company details before creating a PayPal order.
    business = User.objects.filter(
        role=User.ProfileType.BUSINESS,
        is_superuser=True,
    ).first()
    if business is None or not Company.objects.exists():
        raise ValidationError(
            'Configure the invoice issuer before accepting PayPal payments.')
    return business


def verify_payment(payment, invoice):
    # Match the completed PayPal capture to the invoice's order ID, amount and currency.
    if payment.get('id') != invoice.paypal_order_id:
        raise PayPalError()
    if payment.get('status') != 'COMPLETED':
        raise ValidationError('Payment not completed.')

    try:
        units = payment['purchase_units']
        captures = units[0]['payments']['captures']
        if len(units) != 1 or len(captures) != 1:
            raise PayPalError()
        capture = captures[0]
        if capture['status'] != 'COMPLETED':
            raise ValidationError('Payment not completed.')
        amount = capture['amount']
        paid_amount = Decimal(amount['value'])
        currency = amount['currency_code']
    except (IndexError, KeyError, TypeError, InvalidOperation) as exc:
        raise PayPalError() from exc

    if not paid_amount.is_finite() or paid_amount != invoice.gross_amount or currency != PAYPAL_CURRENCY:
        raise PayPalError(
            'Captured amount or currency does not match the order.')


class CreateOrderView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        # Create the PayPal order and pending invoice using the same server-calculated total.
        if request.user.role != User.ProfileType.CUSTOMER:
            raise PermissionDenied('Only customers can place orders.')

        serializer = CreateOrderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        validated_data = serializer.validated_data
        plan = validated_data['abo_choice']
        discount_percentage = discount_percentage_for_code(
            validated_data.get('discount_code'))

        catalog = get_object_or_404(ServiceCatalog, abo_choice=plan)
        tax = Tax.objects.first()
        if tax is None:
            raise ValidationError(
                'Configure the invoice tax before accepting PayPal payments.')

        tax_percentage = tax.percent if tax.active else Decimal('0.00')
        amounts = invoice_amounts(
            catalog.amount, tax_percentage, discount_percentage=discount_percentage)
        gross_amount = amounts['gross_amount']
        if gross_amount <= 0:
            raise ValidationError('PayPal requires a positive amount.')

        business = get_invoice_issuer()

        response = PayPalClient().create_order(gross_amount)
        order_id = response.get('id')
        order_data = CaptureOrderSerializer(data={'orderID': order_id})
        if not order_data.is_valid():
            raise PayPalError()

        create_invoice(
            business=business,
            paypal_order_id=order_data.validated_data['orderID'],
            customer=request.user,
            abo_choice=plan,
            payment_method=PaymentMethod.PAYPAL,
            invoice_status=PaymentStatus.PENDING,
            **amounts,
        )
        return Response({'orderID': order_id})

# Finaly step


class CaptureOrderView(APIView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request):
        # Lock the customer's invoice, then capture or verify payment before finalizing it.
        serializer = CaptureOrderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        order_id = serializer.validated_data['orderID']
        invoice = get_object_or_404(
            Invoice.objects.select_for_update(),
            paypal_order_id=order_id,
            customer=request.user,
        )
        if invoice.is_finalized:
            return Response({'status': 'success', 'invoice_number': invoice.invoice_number})

        client = PayPalClient()
        payment = client.get_order(order_id)
        if payment.get('id') == order_id and payment.get('status') == 'APPROVED':
            payment = client.capture_order(order_id)
        verify_payment(payment, invoice)

        issued_at = timezone.now()
        invoice.invoice_status = PaymentStatus.PAID
        invoice.issue_date = issued_at
        invoice.due_date = issued_at
        invoice.paid_at = issued_at
        invoice.is_finalized = True
        invoice.save(update_fields=[
            'invoice_status', 'issue_date', 'due_date', 'paid_at', 'is_finalized', 'updated_at',
        ])
        return Response({'status': 'success', 'invoice_number': invoice.invoice_number})
