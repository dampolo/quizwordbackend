from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import permissions, views
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from auth_app.models import User
from company_app.models import Company
from invoice_app.models import PaymentMethod, PaymentStatus, ServiceCatalog, Tax
from invoice_app.services import create_invoice, invoice_amounts
from paypal_app.client import PAYPAL_CURRENCY, PayPalClient, PayPalError
from paypal_app.models import PayPalOrder

from .serializer import CaptureOrderSerializer, CreateOrderSerializer


def get_invoice_issuer():
    business = User.objects.filter(role=User.ProfileType.BUSINESS).first()
    if business is None or not Company.objects.exists():
        raise ValidationError('Configure the invoice issuer before accepting PayPal payments.')
    return business


def verify_payment(payment, order):
    if payment.get('id') != order.order_id:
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

    if not paid_amount.is_finite() or paid_amount != order.gross_amount or currency != PAYPAL_CURRENCY:
        raise PayPalError('Captured amount or currency does not match the order.')


class CreateOrderView(views.APIView):
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        if request.user.role != User.ProfileType.CUSTOMER:
            raise PermissionDenied('Only customers can place orders.')

        serializer = CreateOrderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        plan = serializer.validated_data['abo_choice']
        catalog = get_object_or_404(ServiceCatalog, abo_choice=plan)
        if catalog.amount <= 0:
            raise ValidationError('PayPal requires a positive amount.')
        tax = Tax.objects.first()
        if tax is None:
            raise ValidationError('Configure the invoice tax before accepting PayPal payments.')
        get_invoice_issuer()

        response = PayPalClient().create_order(catalog.amount)
        order_id = response.get('id')
        order_data = CaptureOrderSerializer(data={'orderID': order_id})
        if not order_data.is_valid():
            raise PayPalError()

        PayPalOrder.objects.create(
            order_id=order_data.validated_data['orderID'],
            customer=request.user,
            abo_choice=plan,
            gross_amount=catalog.amount,
            tax_percentage=tax.percent if tax.active else Decimal('0.00'),
        )
        return Response({'orderID': order_id})


class CaptureOrderView(views.APIView):
    permission_classes = [permissions.IsAuthenticated]

    @transaction.atomic
    def post(self, request):
        serializer = CaptureOrderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        order = get_object_or_404(
            PayPalOrder.objects.select_for_update(),
            order_id=serializer.validated_data['orderID'],
            customer=request.user,
        )
        if order.invoice_id is not None:
            return Response({'status': 'success', 'invoice_id': order.invoice_id})

        business = get_invoice_issuer()
        client = PayPalClient()
        payment = client.get_order(order.order_id)
        if payment.get('id') == order.order_id and payment.get('status') == 'APPROVED':
            payment = client.capture_order(order.order_id)
        verify_payment(payment, order)

        issued_at = timezone.now()
        invoice = create_invoice(
            business=business,
            customer=request.user,
            abo_choice=order.abo_choice,
            payment_method=PaymentMethod.PAYPAL,
            invoice_status=PaymentStatus.PAID,
            issue_date=issued_at,
            due_date=issued_at,
            paid_at=issued_at,
            is_finalized=True,
            **invoice_amounts(order.gross_amount, order.tax_percentage),
        )
        order.invoice = invoice
        order.save(update_fields=['invoice'])
        return Response({'status': 'success', 'invoice_id': invoice.pk})
