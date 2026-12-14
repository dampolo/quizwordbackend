from decimal import Decimal, InvalidOperation
from uuid import NAMESPACE_URL, uuid5

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from auth_app.models import User
from company_app.models import Company
from invoice_app.models import Invoice, InvoiceType, PaymentMethod, PaymentStatus, ServiceCatalog, Tax
from invoice_app.purchase_confirmation import send_purchase_confirmation
from invoice_app.services import CheckPurchase, create_invoice, discount_percentage_for_code, invoice_amounts
from paypal_app.client import PAYPAL_CURRENCY, PayPalClient, PayPalError, PayPalOrderExpired

from .serializer import CaptureOrderSerializer, CreateOrderSerializer, ResumeOrderSerializer


def get_invoice_issuer():
    """Return the configured business user after checking that company details exist."""
    business = User.objects.filter(
        role=User.ProfileType.BUSINESS,
        is_superuser=True,
    ).first()
    if business is None or not Company.objects.exists():
        raise ValidationError(
            'Configure the invoice issuer before accepting PayPal payments.')
    return business


def get_order_capture(payment):
    """Return the single capture or raise PayPalError for a malformed order."""
    try:
        units = payment['purchase_units']
        captures = units[0]['payments']['captures']
        if len(units) != 1 or len(captures) != 1 or not isinstance(captures[0], dict):
            raise PayPalError()
        return captures[0]
    except (IndexError, KeyError, TypeError) as exc:
        raise PayPalError() from exc


def verify_payment(payment, invoice):
    """Verify that a completed capture matches the invoice order, amount, and currency."""
    if payment.get('id') != invoice.paypal_order_id:
        raise PayPalError()
    if payment.get('status') != 'COMPLETED':
        raise ValidationError('Payment not completed.')

    capture = get_order_capture(payment)
    try:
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


def finalize_invoice_payment(invoice, payment, *, base_url):
    """Verify the capture and send a purchase receipt after the payment commits."""
    verify_payment(payment, invoice)
    issued_at = timezone.now()
    invoice.invoice_status = PaymentStatus.PAID
    invoice.issue_date = invoice.issue_date or issued_at
    if not invoice.is_finalized:
        invoice.due_date = issued_at
    invoice.paid_at = issued_at
    invoice.is_finalized = True
    invoice.save(update_fields=[
        'invoice_status', 'issue_date', 'due_date', 'paid_at', 'is_finalized', 'updated_at',
    ])
    transaction.on_commit(
        lambda: send_purchase_confirmation(invoice, base_url=base_url),
        robust=True,
    )


def validate_payable_invoice(invoice):
    """Raise ValidationError unless the invoice is open and payable via PayPal."""
    if (
        invoice.invoice_type != InvoiceType.INVOICE
        or invoice.payment_method != PaymentMethod.PAYPAL
        or invoice.invoice_status not in (PaymentStatus.PENDING, PaymentStatus.UNPAID)
        or invoice.gross_amount <= 0
    ):
        raise ValidationError('This invoice cannot be paid with PayPal.')


def create_replacement_order(client, invoice):
    """Create a replacement PayPal order and store its ID on the existing invoice."""
    # Reuse the same request ID when PayPal times out while creating this replacement.
    request_id = str(uuid5(
        NAMESPACE_URL, f'quizword/paypal/resume/{invoice.pk}/{invoice.paypal_order_id}',
    ))
    order = client.create_order(invoice.gross_amount, request_id=request_id)
    order_data = CaptureOrderSerializer(data={'orderID': order.get('id')})
    if not order_data.is_valid():
        raise PayPalError()

    invoice.paypal_order_id = order_data.validated_data['orderID']
    invoice.save(update_fields=['paypal_order_id', 'updated_at'])
    return invoice.paypal_order_id


class CreateOrderView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        """Create a PayPal order and a pending invoice with the same server-calculated total."""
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

        invoice = create_invoice(
            business=business,
            paypal_order_id=order_data.validated_data['orderID'],
            customer=request.user,
            abo_choice=plan,
            payment_method=PaymentMethod.PAYPAL,
            invoice_status=PaymentStatus.PENDING,
            **amounts,
        )
        return Response({'orderID': order_id, 'invoice_number': invoice.invoice_number})

# Finaly step


class CaptureOrderView(APIView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request):
        """Lock the customer's invoice, capture or verify payment, and finalize it."""
        serializer = CaptureOrderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        order_id = serializer.validated_data['orderID']
        # Serialize captures for the same customer before checking past purchases.
        User.objects.select_for_update().get(pk=request.user.pk)
        invoice = get_object_or_404(
            Invoice.objects.select_for_update(),
            paypal_order_id=order_id,
            customer=request.user,
        )
        if invoice.invoice_status == PaymentStatus.PAID:
            return Response({'status': 'success', 'invoice_number': invoice.invoice_number})

        validate_payable_invoice(invoice)
        client = PayPalClient()
        try:
            payment = client.get_order(order_id)
            if payment.get('id') == order_id and payment.get('status') == 'APPROVED':
                conflict = CheckPurchase.check_purchase(request.user, invoice.abo_choice)
                if conflict is not None:
                    return conflict
                payment = client.capture_order(order_id)
        except PayPalOrderExpired:
            conflict = CheckPurchase.check_purchase(request.user, invoice.abo_choice)
            if conflict is not None:
                return conflict
            replacement_id = create_replacement_order(client, invoice)
            return Response({'status': 'approval_required', 'orderID': replacement_id})

        finalize_invoice_payment(invoice, payment, base_url=request.build_absolute_uri('/'))
        return Response({'status': 'success', 'invoice_number': invoice.invoice_number})


class ResumeOrderView(APIView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request):
        """Prepare or reconcile the customer's existing PayPal invoice."""
        serializer = ResumeOrderSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        invoice = get_object_or_404(
            Invoice.objects.select_for_update(),
            pk=serializer.validated_data['invoice_id'],
            customer=request.user,
        )
        if invoice.invoice_status == PaymentStatus.PAID:
            return Response({'status': 'paid', 'invoice_number': invoice.invoice_number})

        validate_payable_invoice(invoice)
        checkout = {
            'abo_choice': invoice.abo_choice,
            'gross_amount': f'{invoice.gross_amount:.2f}',
        }
        client = PayPalClient()
        order_id = invoice.paypal_order_id

        order_status = None
        capture_status = None
        if order_id:
            try:
                order = client.get_order(order_id)
            except PayPalOrderExpired:
                order = {'id': order_id, 'status': 'VOIDED'}
            if order.get('id') != order_id:
                raise PayPalError()

            order_status = order.get('status')
            if order_status == 'COMPLETED':
                capture_status = get_order_capture(order).get('status')
                if capture_status == 'COMPLETED':
                    finalize_invoice_payment(invoice, order, base_url=request.build_absolute_uri('/'))
                    return Response({'status': 'paid', 'invoice_number': invoice.invoice_number})

        conflict = CheckPurchase.check_purchase(request.user, invoice.abo_choice)
        if conflict is not None:
            return conflict
        if order_status == 'APPROVED':
            return Response({**checkout, 'status': 'capture_required', 'orderID': order_id})
        if order_status in ('CREATED', 'PAYER_ACTION_REQUIRED'):
            return Response({**checkout, 'status': 'approval_required', 'orderID': order_id})
        if order_id and order_status != 'VOIDED' and capture_status not in ('DECLINED', 'FAILED'):
            raise ValidationError('The current PayPal payment cannot be retried yet.')

        order_id = create_replacement_order(client, invoice)
        return Response({**checkout, 'status': 'approval_required', 'orderID': order_id})
