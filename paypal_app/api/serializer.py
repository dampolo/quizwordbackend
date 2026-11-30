from rest_framework import serializers

from invoice_app.models import AboChoice


class CreateOrderSerializer(serializers.Serializer):
    abo_choice = serializers.ChoiceField(choices=AboChoice.choices)


class CaptureOrderSerializer(serializers.Serializer):
    orderID = serializers.RegexField(r'^[A-Za-z0-9]+\Z', max_length=64)
