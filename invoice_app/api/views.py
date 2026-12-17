import logging

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.shortcuts import render
from django.utils import timezone
from rest_framework import mixins, permissions, status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.generics import GenericAPIView
from rest_framework.parsers import JSONParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView
from rest_framework.viewsets import GenericViewSet, ModelViewSet

from auth_app.models import User
from invoice_app.models import (
    AboChoice, ContractWithdrawal, DiscountCode, Invoice, InvoiceType, PaymentMethod,
    PaymentStatus, ServiceCatalog, Tax,
)
from invoice_app.pdf import invoice_pdf_response, invoice_template_name
from invoice_app.withdrawals import send_withdrawal_confirmation
from paypal_app.api.refunds import request_invoice_refund
from paypal_app.client import PayPalError

from .serializer import (
    ContractWithdrawalSerializer, DiscountCodeSerializer, InvoiceAmountsSerializer,
    InvoiceSerializer, ServiceCatalogSerializer, TaxSerializer, WithdrawalNamesSerializer,
    validate_withdrawal_deadline,
)
from django.utils.translation import gettext_lazy as _

from auth_app.permissions import DiscountCodePermission, TaxPermission, ServiceCatalogPermission
from django.shortcuts import get_object_or_404
from invoice_app.services import CheckPurchase
from customer_app.services import IsProfileComplete


logger = logging.getLogger(__name__)


class InvoiceAmountsView(GenericAPIView):
    serializer_class = InvoiceAmountsSerializer
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(serializer.data)


class InvoiceView(
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    GenericViewSet,
):
    queryset = Invoice.objects.all()
    serializer_class = InvoiceSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.action == 'update_status':
            queryset = queryset.select_for_update()
        if self.request.user.role == User.ProfileType.BUSINESS:
            return queryset
        return queryset.filter(customer=self.request.user)

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def update_status(self, request, pk=None):
        if request.user.role != User.ProfileType.BUSINESS:
            raise PermissionDenied()
        invoice = self.get_object()
        new_status = request.data.get("invoice_status")
        if PaymentStatus.REFUNDED in (invoice.invoice_status, new_status):
            return Response(
                {"error": "Refund status is set by the payment provider."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if invoice.paypal_order_id and not invoice.is_finalized:
            return Response(
                {"error": "Complete PayPal checkout to finalize this invoice."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Validate input
        valid_statuses = [value for value in PaymentStatus.values if value != PaymentStatus.REFUNDED]
        if new_status not in valid_statuses:
            return Response(
                {"error": f"Invalid payment_status. Allowed: {list(valid_statuses)}"},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Update status
        invoice.invoice_status = new_status
        update_fields = ['invoice_status', 'updated_at']
        if new_status == PaymentStatus.PAID and invoice.paid_at is None:
            invoice.paid_at = timezone.now()
            update_fields.append('paid_at')
        invoice.save(update_fields=update_fields)

        return Response(
            {"status": f"Payment status updated to: {new_status}"},
            status=status.HTTP_200_OK
        )

    @action(detail=True, methods=['get'])
    def preview(self, request, pk=None):
        invoice = self.get_object()

        return render(request, invoice_template_name(invoice), {
            "invoice": invoice
        })

    @action(detail=True, methods=["get"])
    def pdf(self, request, pk=None):
        invoice = self.get_object()

        # check the option
        # /api/invoices/12/pdf/?download=true ---> download the invoice automaticly
        # /api/invoices/12/pdf/ ---> only view the invoice
        return invoice_pdf_response(
            request,
            invoice,
            download=bool(request.query_params.get("download")),
        )

# Service will be added to invoice


class ServiceCatalogView(ModelViewSet):
    queryset = ServiceCatalog.objects.all()
    serializer_class = ServiceCatalogSerializer
    permission_classes = [ServiceCatalogPermission]


class TaxAPIView(APIView):
    permission_classes = [TaxPermission]

    def get(self, request):
        tax = get_object_or_404(Tax, pk=1)
        serializer = TaxSerializer(tax)
        return Response(serializer.data)

    def post(self, request):
        tax, created = Tax.objects.get_or_create(pk=1)

        serializer = TaxSerializer(
            tax,
            data=request.data,
            partial=True
        )

        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)

        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class DiscountCodeViewSet(ModelViewSet):
    queryset = DiscountCode.objects.all()
    serializer_class = DiscountCodeSerializer
    permission_classes = [DiscountCodePermission]

    @action(detail=False, methods=['post'])
    def validate_code(self, request):

        code = request.data.get('code')

        amounts_data = {"abo_choice": request.data.get("abo_choice")}

        if code is not None:
            amounts_data.update({"discount_code": code})

        amounts_serializer = InvoiceAmountsSerializer(data=amounts_data)

        discount_data = None

        if code is not None:
            try:
                discount = DiscountCode.objects.get(code=code, active=True)
            except DiscountCode.DoesNotExist:
                return Response(
                    {'message': _('Invalid discount code.')},
                    status=status.HTTP_404_NOT_FOUND
                )
            # If the code has an expiration date AND that date is already in the past
            if discount.expires_at and discount.expires_at < timezone.now():
                return Response(
                    {'message': _('Discount code expired.')},
                    status=status.HTTP_406_NOT_ACCEPTABLE
                )
            serializer = self.get_serializer(discount)

            discount_data = serializer.data
        amounts_serializer.is_valid(raise_exception=True)
        return Response({
            "amounts": amounts_serializer.data,
            "discount": discount_data,
        })


class CheckCustomerView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, abo_choice):
        if abo_choice not in AboChoice.values:
            return Response(
                {
                    'message': _('This Abo is not valid.'),
                },
                status=status.HTTP_404_NOT_FOUND
            )

        check_purchase = CheckPurchase.check_purchase(
            request.user,
            abo_choice
        )

        if check_purchase:
            return check_purchase

        customer_data = IsProfileComplete.is_profile_complete(
            request.user
        )

        if customer_data:
            return customer_data

        return Response(
            status=status.HTTP_200_OK
        )


class ContractWithdrawalThrottle(AnonRateThrottle):
    scope = "contract-withdrawal"
    rate = "10/minute"


class ContractWithdrawalView(APIView):
    authentication_classes = []
    permission_classes = [permissions.AllowAny]
    parser_classes = [JSONParser]
    throttle_classes = [ContractWithdrawalThrottle]

    # Handle a submission from the public withdrawal form.
    # self is this view instance. request contains the submitted names, email, and invoice number.
    def post(self, request):
        serializer = ContractWithdrawalSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return record_withdrawal(dict(serializer.validated_data))


class InvoiceWithdrawalView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [JSONParser]

    # Handle a withdrawal started from the customer's invoice list.
    # self is this view instance. request contains the signed-in customer and submitted names.
    # invoice_id is the database ID from the URL. The invoice must be paid and belong to this customer.
    def post(self, request, invoice_id):
        if request.user.role != User.ProfileType.CUSTOMER:
            raise PermissionDenied()
        serializer = WithdrawalNamesSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        invoice = get_object_or_404(
            Invoice, pk=invoice_id, customer=request.user, invoice_type=InvoiceType.INVOICE,
            invoice_status=PaymentStatus.PAID,
        )
        validate_withdrawal_deadline(invoice)
        return record_withdrawal({
            **serializer.validated_data,
            "email": request.user.email,
            "invoice_number": invoice.invoice_number,
        }, invoice=invoice)


# Record the withdrawal, send the receipt email, and request a PayPal refund when eligible.
# fields contains the customer's first name, last name, email, and invoice number.
# invoice is the verified paid invoice for a signed-in submission, or None for the public form.
def record_withdrawal(fields, *, invoice=None):
    email = fields.pop("email").lower()
    invoice_number = fields.pop("invoice_number")
    withdrawal = ContractWithdrawal.objects.filter(
        email__iexact=email,
        invoice_number=invoice_number,
    ).order_by(F("confirmation_sent_at").asc(nulls_last=True), "created_at", "pk").first()
    created = False
    if withdrawal is None:
        withdrawal, created = ContractWithdrawal.objects.get_or_create(
            email=email,
            invoice_number=invoice_number,
            defaults={
                **fields,
                "declaration": "Ich widerrufe den Vertrag zur angegebenen Rechnungsnummer.",
            },
        )
    if invoice is None and not created and any(getattr(withdrawal, field) != value for field, value in fields.items()):
        return Response(
            {"detail": "Diese Anfrage wurde bereits mit anderen Angaben erfasst."},
            status=status.HTTP_409_CONFLICT,
        )

    receipt = {
        "received_at": withdrawal.created_at,
        "confirmation_sent": send_withdrawal_confirmation(withdrawal.pk),
        "already_received": not created,
    }
    if invoice is not None and settings.PAYPAL_AUTO_REFUND and invoice.payment_method == PaymentMethod.PAYPAL:
        try:
            receipt["refund_status"] = request_invoice_refund(invoice)
        except PayPalError:
            logger.warning("Could not confirm the PayPal refund request for invoice %s.", invoice.pk)
            receipt["refund_status"] = "retry"

    return Response(receipt, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)
