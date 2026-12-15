import re
from datetime import datetime

from rest_framework import serializers

from company_app.models import Company


class CompanySerializer(serializers.ModelSerializer):

    class Meta:
        model = Company
        fields = [
            'logo',
            'name',
            'street',
            'street_number',
            'postcode',
            'city',
            'country',
            'first_name',
            'last_name',
            'tax_number',
            'founding',
            'email',
            'phone',
            'bank',
            'bank_account',
            'swift_code',
        ]


    def validate_postcode(self, value):
        pattern = re.compile(r'^[0-9]{4,5}$')
        if not pattern.match(value):
            raise serializers.ValidationError(
                'Postcode must be 4 or 5 digits.'
                )
        return value


    def validate_city(self, value):
        pattern = re.compile(r'^[A-Za-zÀ-ÖØ-öø-ÿ\s-]+$')
        if not pattern.match(value):
            raise serializers.ValidationError(
            "City may contain only letters, spaces, and hyphens."
        )
        return value


    def validate_tax_number(self, value):
        pattern = re.compile(r'^DE[0-9]{9}$')
        if not pattern.match(value):
            raise serializers.ValidationError(
            "Tax number must start with 'DE' followed by 9 digits. Example: DE123456789."
        )
        return value            


    def validate_founding(self, value):
        pattern = re.compile(r'^[0-9]{4}$')
        if not pattern.match(value):
            raise serializers.ValidationError(
                "Founding year must be a 4-digit number (e.g., 1998)."
        )

        year = int(value)

        if year < 1800:
            raise serializers.ValidationError("Founding year cannot be earlier than 1800.")

        current_year = datetime.now().year

        if year > current_year:
            raise serializers.ValidationError(f"Founding year cannot be later than {current_year}.")
        
        return value


    def validate_swift_code(self, value):
        pattern = re.compile(r'^[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}(?:[A-Z0-9]{3})?$')
        if not pattern.match(value):
            raise serializers.ValidationError(
            "Invalid SWIFT/BIC format. Example: DEUTDEFF or NEDSZAJJXXX."
        )
        return value


    def validate_bank_account(self, value):
        pattern = re.compile(r'^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$')
        if not pattern.match(value):
            raise serializers.ValidationError(
            "Invalid IBAN format. Example: DE44500105175407324931"
        )
        return value


    def validate(self, attrs):
        for key, value in attrs.items():
            if key not in ('first_name', 'last_name') and isinstance(value, str) and not value.strip():
                raise serializers.ValidationError({key: 'This field cannot be empty.'})
        return attrs

    def validate_logo(self, value):
        max_size = 2 * 1024 * 1024

        if value and value.size > max_size:
            raise serializers.ValidationError(
                "Das Bild darf maximal 2 MB groß sein."
            )

        return value

    def update(self, instance, validated_data):
        logo_was_provided = "logo" in validated_data
        old_logo = instance.logo

        instance = super().update(instance, validated_data)

        if (logo_was_provided and old_logo and old_logo.name != instance.logo.name):
            old_logo.delete(save=False)

        return instance