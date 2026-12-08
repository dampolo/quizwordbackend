from rest_framework import serializers

from invoice_app.models import AboChoice


class CreateOrderSerializer(serializers.Serializer):
    abo_choice = serializers.ChoiceField(choices=AboChoice.choices)
    discount_code = serializers.CharField(max_length=50, required=False, write_only=True)


class CaptureOrderSerializer(serializers.Serializer):
    orderID = serializers.RegexField(r'^[A-Za-z0-9]+\Z', max_length=64)
