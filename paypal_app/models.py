from django.conf import settings
from django.db import models

from invoice_app.models import AboChoice


class PayPalOrder(models.Model):
    order_id = models.CharField(max_length=64, unique=True)
    customer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    abo_choice = models.CharField(max_length=20, choices=AboChoice.choices)
    gross_amount = models.DecimalField(max_digits=10, decimal_places=2)
    tax_percentage = models.DecimalField(max_digits=5, decimal_places=2)
    invoice = models.OneToOneField(
        'invoice_app.Invoice', on_delete=models.PROTECT, null=True, blank=True,
    )
