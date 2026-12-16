import logging

from django.conf import settings
from django.db.models import F
from django.shortcuts import get_object_or_404
from rest_framework import serializers, status
from rest_framework.exceptions import PermissionDenied
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView

from auth_app.models import User
from invoice_app.models import ContractWithdrawal, Invoice, InvoiceType, PaymentMethod, PaymentStatus
from invoice_app.withdrawals import send_withdrawal_confirmation
from paypal_app.api.refunds import request_invoice_refund
from paypal_app.client import PayPalError


logger = logging.getLogger(__name__)


class WithdrawalNamesSerializer(serializers.Serializer):
    first_name = serializers.RegexField(r"\A[^\r\n]+\Z", max_length=150)
    last_name = serializers.RegexField(r"\A[^\r\n]+\Z", max_length=150)


class ContractWithdrawalSerializer(WithdrawalNamesSerializer):
    email = serializers.EmailField(max_length=150)
    invoice_number = serializers.RegexField(r"\A[^\r\n]+\Z", max_length=50)

    def validate_invoice_number(self, value):
        if not Invoice.objects.filter(
            invoice_number=value,
            invoice_type=InvoiceType.INVOICE
        ).exists():
            raise serializers.ValidationError(
                "Die angegebene Rechnungsnummer wurde nicht gefunden."
            )

        return value

    def validate(self, attrs):
        if not Invoice.objects.filter(
            invoice_number=attrs["invoice_number"],
            invoice_type=InvoiceType.INVOICE,
            customer__email__iexact=attrs["email"]
        ).exists():
            raise serializers.ValidationError({
            "invoice_number": "Für diese Angaben wurde keine Rechnung gefunden."
        })
        return attrs



class ContractWithdrawalThrottle(AnonRateThrottle):
    scope = "contract-withdrawal"
    rate = "10/minute"


class ContractWithdrawalView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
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
