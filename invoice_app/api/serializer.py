from decimal import Decimal

from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from rest_framework import serializers

from auth_app.models import User
from invoice_app.models import AboChoice, Invoice, ServiceCatalog, Tax, DiscountCode
from invoice_app.services import create_invoice, invoice_amounts_for_plan


class InvoiceAmountsSerializer(serializers.Serializer):
    abo_choice = serializers.ChoiceField(choices=AboChoice.choices, write_only=True)
    discount_code = serializers.CharField(max_length=50, required=False, write_only=True)
    tax_percentage = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    tax_amount = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    gross_amount = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    net_amount = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    discount_amount = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)
    discount_percentage = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)

    def validate_discount_code(self, code):
        discount = DiscountCode.objects.filter(code=code, active=True, percent_value__lte=100).first()
        if discount is None:
            raise serializers.ValidationError(_('Invalid discount code.'))
        if discount.expires_at and discount.expires_at < timezone.now():
            raise serializers.ValidationError(_('Discount code expired.'))
        return discount


    def validate(self, attrs):
        discount = attrs.get('discount_code')
        discount_percentage = Decimal(discount.percent_value) if discount else Decimal('0.00')
        attrs.update(invoice_amounts_for_plan(attrs['abo_choice'], discount_percentage=discount_percentage))
        return attrs


class InvoiceSerializer(serializers.ModelSerializer):
    abo_choice = serializers.ChoiceField(choices=AboChoice.choices)
    customer = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.filter(role=User.ProfileType.CUSTOMER),
        write_only=True,
    )

    class Meta:
        model = Invoice
        fields = [
            'id', 'invoice_type', 'invoice_number', 'invoice_status',
            'related_invoice',

            # customer snapshot
            'user_customer_id', 'user_customer_number',
            'user_customer_first_name', 'user_customer_last_name', 'user_customer_street',
            'user_customer_street_number', 'user_customer_postcode', 'user_customer_city', 'user_customer_country',


            # company snapshot
            'company_name', 'company_street', 'company_street_number', 'company_postcode',
            'company_city', 'company_country', 'company_tax_number', 'company_email', 'company_bank',
            'company_bank_account', 'company_swift_code', 'company_logo',

            # invoice totals
            'discount_percentage', 'discount_amount',

            'base_net_amount', 'net_amount', 'tax_percentage',
            'tax_amount', 'gross_amount',

            # relations
            'customer', 'business',

            # system fields
            'created_at', 'updated_at', 'is_finalized',
            'issue_date', 'due_date', 'paid_at',

            'payment_method',
            'abo_choice',

        ]

        # Read-only fields: CANNOT be set by frontend
        read_only_fields = [
            'id',
            'base_net_amount', 'net_amount', 'tax_percentage',
            'tax_amount', 'gross_amount',
            'business',
            'invoice_status',
            'invoice_number',
            'created_at',
            'updated_at',
            'paid_at',
            'is_finalized',

            # Customer snapshot
            'user_customer_id', 'user_customer_number',
            'user_customer_first_name', 'user_customer_last_name', 'user_customer_street',
            'user_customer_street_number', 'user_customer_postcode', 'user_customer_city', 'user_customer_country',


            # Company snapshot
            'company_name',
            'company_street',
            'company_street_number',
            'company_postcode',
            'company_city',
            'company_country',
            'company_tax_number',
            'company_email',
            'company_bank',
            'company_bank_account',
            'company_swift_code',
            'company_logo',

            # invoice totals
            'discount_percentage', 'discount_amount',

        ]

    def validate(self, attrs):
        attrs.update(invoice_amounts_for_plan(attrs['abo_choice']))
        return attrs


    def create(self, validated_data):
        request = self.context['request']
        current_user = request.user  # BUSINESS

        customer = validated_data.pop('customer')

        if current_user.role != User.ProfileType.BUSINESS:
            raise serializers.ValidationError(
                "Only business users can create invoices.")

        return create_invoice(business=current_user, customer=customer, **validated_data)


class ServiceCatalogSerializer(serializers.ModelSerializer):
    class Meta:
        model = ServiceCatalog
        fields = ['id', 'abo_choice', 'amount']


class TaxSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tax
        fields = ['id', 'name', 'percent', 'active']
        read_only_fields = ['id']

# Customer can see all his invoices.
class CustomerInvoiceSerializer(serializers.ModelSerializer):
    service_name = serializers.SerializerMethodField()

    class Meta:
        model = Invoice
        fields = [
            'id', 'invoice_number', 'service_name', 'invoice_status', 'abo_choice',
            'created_at', 'issue_date', 'due_date', 'paid_at',
        ]
        read_only_fields = fields

    def get_service_name(self, obj):
        return obj.get_abo_choice_display()

class DiscountCodeSerializer(serializers.ModelSerializer):
    # is_valid exists only in the API response
    is_valid = serializers.SerializerMethodField()

    class Meta:
        model = DiscountCode
        fields = [
            'id',
            'code',
            'percent_value',
            'active',
            'expires_at',
            'is_valid',
            'created_at',
            'updated_at'
        ]
        read_only_fields = ['created_at', 'updated_at']

    def get_is_valid(self, obj):
        if not obj.active:
            return False
        if obj.expires_at and obj.expires_at < timezone.now():
            return False
        return True
