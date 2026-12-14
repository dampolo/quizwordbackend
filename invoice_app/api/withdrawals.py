from django.db.models import F
from rest_framework import serializers, status
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView

from invoice_app.models import ContractWithdrawal
from invoice_app.withdrawals import send_withdrawal_confirmation


class ContractWithdrawalSerializer(serializers.Serializer):
    first_name = serializers.RegexField(r"\A[^\r\n]+\Z", max_length=150)
    last_name = serializers.RegexField(r"\A[^\r\n]+\Z", max_length=150)
    email = serializers.EmailField(max_length=150)
    invoice_number = serializers.RegexField(r"\A[^\r\n]+\Z", max_length=50)


class ContractWithdrawalThrottle(AnonRateThrottle):
    scope = "contract-withdrawal"
    rate = "10/minute"


class ContractWithdrawalView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [JSONParser]
    throttle_classes = [ContractWithdrawalThrottle]

    def post(self, request):
        serializer = ContractWithdrawalSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        fields = dict(serializer.validated_data)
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
        if not created and any(getattr(withdrawal, field) != value for field, value in fields.items()):
            return Response(
                {"detail": "Diese Anfrage wurde bereits mit anderen Angaben erfasst."},
                status=status.HTTP_409_CONFLICT,
            )

        confirmation_sent = send_withdrawal_confirmation(withdrawal.pk)
        return Response(
            {
                "received_at": withdrawal.created_at,
                "confirmation_sent": confirmation_sent,
                "already_received": not created,
            },
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )
