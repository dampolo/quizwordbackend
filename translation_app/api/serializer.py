from rest_framework import serializers


class TranslateSerializer(serializers.Serializer):
    text = serializers.CharField(max_length=1000)
    source = serializers.ChoiceField(choices=["de", "en", "es", "fr", "pl"])
    target = serializers.ChoiceField(choices=["de", "en", "es", "fr", "pl"])


class VerbConjugationSerializer(serializers.Serializer):
    language = serializers.ChoiceField(
        choices=["fr", "es", "it", "pt"]
    )
    verb = serializers.CharField(max_length=100)
