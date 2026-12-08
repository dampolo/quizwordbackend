from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APISimpleTestCase

from auth_app.models import User


class CreateOrderDiscountTests(APISimpleTestCase):
    def setUp(self):
        # Sign in a test customer and mock the database lookups and PayPal client.
        customer = SimpleNamespace(is_authenticated=True, role=User.ProfileType.CUSTOMER)
        self.client.force_authenticate(user=customer)
        self.url = reverse('paypal-create-order')

        catalog = self.enterContext(patch('paypal_app.api.views.get_object_or_404'))
        catalog.return_value.amount = Decimal('100.00')
        tax = self.enterContext(patch('paypal_app.api.views.Tax.objects.first'))
        tax.return_value = SimpleNamespace(active=True, percent=Decimal('19.00'))
        self.enterContext(patch('paypal_app.api.views.get_invoice_issuer'))
        self.discount_codes = self.enterContext(patch('invoice_app.services.DiscountCode.objects.filter'))
        self.paypal = self.enterContext(patch('paypal_app.api.views.PayPalClient')).return_value
        self.paypal.create_order.return_value = {'id': 'ORDER123'}
        self.create_invoice = self.enterContext(patch('paypal_app.api.views.create_invoice'))


    def test_sends_and_saves_the_same_discounted_gross_amount(self):
        # Confirm both PayPal and the invoice use the server's discounted total.
        self.discount_codes.return_value.first.return_value = SimpleNamespace(percent_value=10, expires_at=None)

        response = self.client.post(self.url, {
            'abo_choice': 'premium', 'discount_code': 'SAVE10', 'gross_amount': '1.00',
        }, format='json', secure=True)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'orderID': 'ORDER123'})
        self.paypal.create_order.assert_called_once_with(Decimal('90.00'))
        invoice = self.create_invoice.call_args.kwargs
        self.assertEqual(invoice['gross_amount'], Decimal('90.00'))
        self.assertEqual(invoice['net_amount'], Decimal('75.63'))
        self.assertEqual(invoice['tax_amount'], Decimal('14.37'))
        self.assertEqual(invoice['discount_amount'], Decimal('10.00'))
        self.assertEqual(invoice['discount_percentage'], Decimal('10.00'))


    def test_uses_catalog_price_when_code_is_omitted(self):
        # Confirm a request without a code skips the discount lookup and uses the full price.
        response = self.client.post(self.url, {'abo_choice': 'premium'}, format='json', secure=True)

        self.assertEqual(response.status_code, 200)
        self.discount_codes.assert_not_called()
        self.paypal.create_order.assert_called_once_with(Decimal('100.00'))
        self.assertEqual(self.create_invoice.call_args.kwargs['discount_amount'], Decimal('0.00'))


    def test_rejects_invalid_and_expired_codes_before_creating_an_order(self):
        # Check that invalid codes return a field error before any order or invoice is created.
        expired = SimpleNamespace(percent_value=10, expires_at=timezone.now() - timedelta(days=1))
        for discount in (None, expired):
            with self.subTest(discount=discount):
                self.discount_codes.return_value.first.return_value = discount
                response = self.client.post(
                    self.url, {'abo_choice': 'premium', 'discount_code': 'SAVE10'}, format='json', secure=True,
                )

                self.assertEqual(response.status_code, 400)
                self.assertIn('discount_code', response.json())
                self.paypal.create_order.assert_not_called()
                self.create_invoice.assert_not_called()


    def test_rejects_a_zero_payment_total_before_creating_an_order(self):
        # Check that a full discount never sends a zero-amount order to PayPal.
        self.discount_codes.return_value.first.return_value = SimpleNamespace(percent_value=100, expires_at=None)

        response = self.client.post(
            self.url, {'abo_choice': 'premium', 'discount_code': 'FREE100'}, format='json', secure=True,
        )

        self.assertEqual(response.status_code, 400)
        self.paypal.create_order.assert_not_called()
        self.create_invoice.assert_not_called()
