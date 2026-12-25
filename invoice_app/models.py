from decimal import Decimal

from django.core.validators import MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _
from django.utils import timezone
from datetime import timedelta


from auth_app.models import User


class PaymentMethod(models.TextChoices):
    PAYPAL = 'paypal', _('PayPal')
    BANK_TRANSFER = 'bank_transfer', _('Bank Transfer')
    PAYU = 'payu', _('payU')
    STRIPE = 'stripe', _('stripe')


class AboChoice(models.TextChoices):
    PREMIUM = "premium", _("Premium")
    PRO = "pro", _("Pro")


class Subscription(models.Model):
    class Status(models.TextChoices):
        APPROVAL_PENDING = "APPROVAL_PENDING", _("Approval pending")
        APPROVED = "APPROVED", _("Approved")
        ACTIVE = "ACTIVE", _("Active")
        SUSPENDED = "SUSPENDED", _("Suspended")
        CANCELLED = "CANCELLED", _("Cancelled")
        EXPIRED = "EXPIRED", _("Expired")

    customer = models.ForeignKey(
        User,
        related_name="subscriptions",
        on_delete=models.PROTECT,
        limit_choices_to={"role": User.ProfileType.CUSTOMER},
    )
    abo_choice = models.CharField(max_length=20, choices=AboChoice.choices)
    paypal_subscription_id = models.CharField(max_length=64, unique=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.APPROVAL_PENDING,
    )
    paid_until = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.get_abo_choice_display()} ({self.paypal_subscription_id})"


class TextSnippet(models.Model):
    key = models.CharField(max_length=100, unique=True)
    text = models.TextField(blank=True)

    def __str__(self):
        return self.key


class InvoiceType(models.TextChoices):
    INVOICE = 'invoice', _('Invoice')
    CREDIT_NOTE = 'credit_note', _('Credit Note')

def get_due_date():
    return timezone.now() + timedelta(days=1)

class PaymentStatus(models.TextChoices):
    PENDING = 'pending', _('Pending')       # created but not yet due
    UNPAID = 'unpaid', _('Unpaid')         # overdue / not paid
    PAID = 'paid', _('Paid')               # payment received
    REFUNDED = 'refunded', _('Refunded')
    CANCELED = 'canceled', _('Canceled')   # invoice is canceled (storno)


class Invoice(models.Model):

    invoice_number = models.CharField(max_length=50, unique=True)
    paypal_order_id = models.CharField(max_length=64, unique=True, null=True, blank=True)

    invoice_type = models.CharField(
        max_length=20,
        choices=InvoiceType.choices,
        default=InvoiceType.INVOICE
    )

    related_invoice = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="credit_notes",
    )

    invoice_status = models.CharField(
        max_length=20,
        choices=PaymentStatus.choices,
        default=PaymentStatus.UNPAID
    )

    payment_method = models.CharField(
        max_length=20,
        choices=PaymentMethod.choices,
        default=PaymentMethod.PAYPAL
    )

    abo_choice = models.CharField(
        max_length=20,
        choices=AboChoice.choices,
        default=AboChoice.PREMIUM
    )

    # create the invocie
    business = models.ForeignKey(
        User,
        related_name="issued_invoices",
        on_delete=models.PROTECT,
        limit_choices_to={'role': User.ProfileType.BUSINESS}
    )

    # Receive the invoice
    customer = models.ForeignKey(
        User,
        related_name="received_invoices",
        on_delete=models.PROTECT,
        limit_choices_to={'role': User.ProfileType.CUSTOMER}
    )

    # --- CUSTOMER SNAPSHOT ---
    user_customer_id = models.IntegerField()
    user_customer_number = models.CharField(max_length=10)
    user_customer_first_name = models.CharField(max_length=100)
    user_customer_last_name = models.CharField(max_length=100)
    user_customer_street = models.CharField(max_length=200)
    user_customer_street_number = models.CharField(max_length=10)
    user_customer_postcode = models.CharField(max_length=20)
    user_customer_city = models.CharField(max_length=100)
    user_customer_country = models.CharField(max_length=20)

    # --- COMPANY SNAPSHOT ---
    company_name = models.CharField(max_length=255)
    company_first_name = models.CharField(max_length=150, blank=True)
    company_last_name = models.CharField(max_length=150, blank=True)
    company_street = models.CharField(max_length=255)
    company_street_number = models.CharField(max_length=20)
    company_postcode = models.CharField(max_length=10)
    company_city = models.CharField(max_length=100)
    company_country = models.CharField(max_length=100)
    company_tax_number = models.CharField(max_length=50)
    company_email = models.EmailField()
    company_bank = models.CharField(max_length=100)
    company_bank_account = models.CharField(max_length=34)
    company_swift_code = models.CharField(max_length=20)
    company_logo = models.ImageField(
        upload_to='invoice_company_logos/', null=True, blank=True)

    # --- STATUS INFO ---
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    issue_date = models.DateTimeField(null=True, blank=True)
    due_date = models.DateTimeField(default=get_due_date)

    paid_at = models.DateTimeField(null=True, blank=True)

    withdrawal_deadline_at = models.DateTimeField(null=True, blank= True)

    is_finalized = models.BooleanField(default=False)

    # --- INVOICE TOTALS ---
    
    # Discount
    discount_amount = models.DecimalField(
        decimal_places=2, max_digits=10, default=0)  # Gross discount in euros
    
    discount_percentage = models.DecimalField(
        decimal_places=2, max_digits=10, default=0)  # %
    
    # Amount
    # Copy of the price 
    base_net_amount = models.DecimalField(decimal_places=2, max_digits=10)

    # Net total after discount
    net_amount = models.DecimalField(decimal_places=2, max_digits=10)

    tax_percentage = models.DecimalField(decimal_places=2, max_digits=10)
    tax_amount = models.DecimalField(decimal_places=2, max_digits=10)

    gross_amount = models.DecimalField(decimal_places=2, max_digits=10)

    notes = models.TextField(blank=True)

    def __str__(self):
        return f"Invoice {self.invoice_number}"


class ContractWithdrawal(models.Model):
    first_name = models.CharField(max_length=150)
    last_name = models.CharField(max_length=150)
    email = models.EmailField(max_length=150)
    invoice_number = models.CharField(max_length=50)
    declaration = models.TextField()

    # --- STATUS INFO ---
    confirmation_sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["email", "invoice_number"],
                name="withdrawal_email_invoice_uniq",
            ),
        ]

    def __str__(self):
        return f"{self.invoice_number}: {self.email} €"


# Service for user, Premium or Pro
class ServiceCatalog(models.Model):
    abo_choice = models.CharField(
        max_length=20,
        choices=AboChoice.choices,
        unique=True,
    )

    # PRICE for this line item
    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0"))],
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(abo_choice__in=["premium", "pro"]),
                name="service_catalog_valid_choice",
            ),
            models.CheckConstraint(
                condition=models.Q(amount__gte=0),
                name="service_catalog_nonnegative",
            ),
        ]

    def __str__(self):
        return f"{self.get_abo_choice_display()}: {self.amount} €"


class Tax(models.Model):
    id = models.PositiveSmallIntegerField(
        primary_key=True,
        default=1,
        editable=False
    )

    name = models.CharField(max_length=20, default="MwSt")
    percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=19.00)
    active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        # Erzwingt immer nur ID = 1
        self.pk = 1
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.percent}%)"


# -------------------------
# Bonus
# -------------------------
class DiscountCode(models.Model):
    code = models.CharField(max_length=50, unique=True)
    percent_value = models.PositiveIntegerField(help_text="Rabatt % Wert")
    active = models.BooleanField(default=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.code} ({self.percent_value}%)"
