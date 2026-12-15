import json
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APISimpleTestCase

from django.http import Http404
from django.test import SimpleTestCase, override_settings

from auth_app.models import User
from invoice_app.models import InvoiceType, PaymentMethod, PaymentStatus
from paypal_app.api.refunds import request_invoice_refund
from paypal_app.client import PayPalClient, PayPalOrderExpired


class CreateOrderDiscountTests(APISimpleTestCase):
    def setUp(self):
        """Sign in a test customer and mock database lookups and PayPal requests."""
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
        self.create_invoice.return_value.invoice_number = '#000001'
        self.on_commit = self.enterContext(patch('paypal_app.api.views.transaction.on_commit'))


    def test_sends_and_saves_the_same_discounted_gross_amount(self):
        """Check that PayPal and the invoice use the same discounted total."""
        self.discount_codes.return_value.first.return_value = SimpleNamespace(percent_value=10, expires_at=None)

        response = self.client.post(self.url, {
            'abo_choice': 'premium', 'discount_code': 'SAVE10', 'gross_amount': '1.00',
        }, format='json', secure=True)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'orderID': 'ORDER123', 'invoice_number': '#000001'})
        self.paypal.create_order.assert_called_once_with(Decimal('90.00'))
        invoice = self.create_invoice.call_args.kwargs
        self.assertEqual(invoice['gross_amount'], Decimal('90.00'))
        self.assertEqual(invoice['net_amount'], Decimal('75.63'))
        self.assertEqual(invoice['tax_amount'], Decimal('14.37'))
        self.assertEqual(invoice['discount_amount'], Decimal('10.00'))
        self.assertEqual(invoice['discount_percentage'], Decimal('10.00'))
        self.assertEqual(invoice['invoice_status'], PaymentStatus.PENDING)
        self.assertFalse(invoice['issue_immediately'])
        self.on_commit.assert_not_called()


    def test_uses_catalog_price_when_code_is_omitted(self):
        """Check that omitting a voucher skips its lookup and uses the catalog price."""
        response = self.client.post(self.url, {'abo_choice': 'premium'}, format='json', secure=True)

        self.assertEqual(response.status_code, 200)
        self.discount_codes.assert_not_called()
        self.paypal.create_order.assert_called_once_with(Decimal('100.00'))
        self.assertEqual(self.create_invoice.call_args.kwargs['discount_amount'], Decimal('0.00'))


    def test_rejects_invalid_and_expired_codes_before_creating_an_order(self):
        """Check that invalid or expired vouchers prevent order and invoice creation."""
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
        """Check that a full discount prevents a zero-amount PayPal order."""
        self.discount_codes.return_value.first.return_value = SimpleNamespace(percent_value=100, expires_at=None)

        response = self.client.post(
            self.url, {'abo_choice': 'premium', 'discount_code': 'FREE100'}, format='json', secure=True,
        )

        self.assertEqual(response.status_code, 400)
        self.paypal.create_order.assert_not_called()
        self.create_invoice.assert_not_called()


class ResumeOrderTests(APISimpleTestCase):
    def setUp(self):
        """Prepare an open invoice and mock PayPal, invoice lookup, and database locks."""
        self.customer = SimpleNamespace(pk=2, is_authenticated=True, role=User.ProfileType.CUSTOMER)
        self.client.force_authenticate(user=self.customer)
        self.url = reverse('paypal-resume-order')
        self.enterContext(patch('django.db.transaction.Atomic.__enter__'))
        self.enterContext(patch('django.db.transaction.Atomic.__exit__', return_value=False))
        self.enterContext(patch('paypal_app.api.views.User.objects.select_for_update'))
        lookup = self.enterContext(patch('paypal_app.api.views.get_object_or_404'))
        self.lookup = lookup
        self.invoice = lookup.return_value
        self.invoice.pk = 19
        self.invoice.invoice_number = '#000001'
        self.invoice.invoice_type = InvoiceType.INVOICE
        self.invoice.invoice_status = PaymentStatus.PENDING
        self.invoice.payment_method = PaymentMethod.PAYPAL
        self.invoice.paypal_order_id = 'EXISTING19'
        self.invoice.abo_choice = 'premium'
        self.invoice.gross_amount = Decimal('5.00')
        self.invoice.is_finalized = False
        self.invoice.issue_date = None
        self.invoice.paid_at = None
        self.paypal = self.enterContext(patch('paypal_app.api.views.PayPalClient')).return_value
        self.enterContext(patch('paypal_app.api.views.CheckPurchase.check_purchase', return_value=None))
        self.create_invoice = self.enterContext(patch('paypal_app.api.views.create_invoice'))
        self.on_commit = self.enterContext(patch('paypal_app.api.views.transaction.on_commit'))


    def resume(self):
        """Call the resume-order endpoint for the test invoice."""
        return self.client.post(self.url, {'invoice_id': 19}, format='json', secure=True)


    def test_returns_the_existing_order_with_the_original_amount(self):
        """Check reuse of the active PayPal order and the stored invoice total."""
        self.paypal.get_order.return_value = {'id': 'EXISTING19', 'status': 'CREATED'}
        response = self.resume()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            'status': 'approval_required', 'orderID': 'EXISTING19',
            'abo_choice': 'premium', 'gross_amount': '5.00',
        })
        self.assertEqual(self.lookup.call_args.kwargs, {'pk': 19, 'customer': self.customer})
        self.paypal.create_order.assert_not_called()
        self.create_invoice.assert_not_called()


    def test_replaces_a_voided_order_on_the_existing_invoice(self):
        """Check that replacing a voided order updates the original invoice."""
        self.paypal.get_order.return_value = {'id': 'EXISTING19', 'status': 'VOIDED'}
        self.paypal.create_order.return_value = {'id': 'REPLACEMENT19'}
        response = self.resume()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['orderID'], 'REPLACEMENT19')
        self.assertEqual(self.paypal.create_order.call_args.args, (Decimal('5.00'),))
        self.assertTrue(self.paypal.create_order.call_args.kwargs['request_id'])
        self.assertEqual(self.invoice.paypal_order_id, 'REPLACEMENT19')
        self.invoice.save.assert_called_once_with(update_fields=['paypal_order_id', 'updated_at'])
        self.create_invoice.assert_not_called()


    def test_reconciles_a_completed_capture_and_leaves_a_pending_capture_alone(self):
        """Check that only a completed capture marks the existing invoice paid."""
        order = {
            'id': 'EXISTING19',
            'status': 'COMPLETED',
            'purchase_units': [{'payments': {'captures': [{
                'status': 'PENDING', 'amount': {'value': '5.00', 'currency_code': 'EUR'},
            }]}}],
        }
        self.paypal.get_order.return_value = order

        response = self.resume()
        self.assertEqual(response.status_code, 400)
        self.invoice.save.assert_not_called()
        self.on_commit.assert_not_called()

        order['purchase_units'][0]['payments']['captures'][0]['status'] = 'COMPLETED'
        response = self.resume()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'status': 'paid', 'invoice_number': '#000001'})
        self.assertEqual(self.invoice.invoice_status, PaymentStatus.PAID)
        self.assertTrue(self.invoice.is_finalized)
        self.assertIsNotNone(self.invoice.issue_date)
        self.assertEqual(self.invoice.issue_date, self.invoice.paid_at)
        self.paypal.create_order.assert_not_called()
        self.paypal.capture_order.assert_not_called()
        self.on_commit.assert_called_once()


    def test_schedules_purchase_confirmation_only_for_the_first_successful_capture(self):
        """Schedule the receipt after commit and reuse the result on a capture retry."""
        original_issue_date = timezone.now() - timedelta(days=1)
        self.invoice.issue_date = original_issue_date
        self.paypal.get_order.return_value = {'id': 'EXISTING19', 'status': 'APPROVED'}
        self.paypal.capture_order.return_value = {
            'id': 'EXISTING19',
            'status': 'COMPLETED',
            'purchase_units': [{'payments': {'captures': [{
                'status': 'COMPLETED', 'amount': {'value': '5.00', 'currency_code': 'EUR'},
            }]}}],
        }
        send_confirmation = self.enterContext(patch('paypal_app.api.views.send_purchase_confirmation'))

        for _ in range(2):
            response = self.client.post(
                reverse('paypal-capture-order'), {'orderID': 'EXISTING19'}, format='json', secure=True,
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {'status': 'success', 'invoice_number': '#000001'})

        self.paypal.capture_order.assert_called_once_with('EXISTING19')
        self.assertEqual(self.invoice.issue_date, original_issue_date)
        self.on_commit.assert_called_once()
        self.assertTrue(self.on_commit.call_args.kwargs['robust'])
        send_confirmation.assert_not_called()
        self.on_commit.call_args.args[0]()
        send_confirmation.assert_called_once_with(self.invoice, base_url='https://testserver/')


    def test_refuses_a_missing_or_canceled_invoice(self):
        """Check that missing and canceled invoices cannot start a payment."""
        self.lookup.side_effect = Http404
        self.assertEqual(self.resume().status_code, 404)
        self.lookup.side_effect = None
        self.invoice.invoice_status = PaymentStatus.CANCELED
        self.assertEqual(self.resume().status_code, 400)
        self.paypal.get_order.assert_not_called()
        self.paypal.create_order.assert_not_called()


    def test_reuses_the_invoice_if_an_approved_order_expires_at_capture(self):
        """Check that an expired capture can use a replacement on the same invoice."""
        self.paypal.get_order.return_value = {'id': 'EXISTING19', 'status': 'APPROVED'}
        self.paypal.capture_order.side_effect = PayPalOrderExpired()
        self.paypal.create_order.return_value = {'id': 'REPLACEMENT19'}
        response = self.client.post(
            reverse('paypal-capture-order'), {'orderID': 'EXISTING19'}, format='json', secure=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'status': 'approval_required', 'orderID': 'REPLACEMENT19'})
        self.assertEqual(self.invoice.paypal_order_id, 'REPLACEMENT19')
        self.assertEqual(self.invoice.invoice_status, PaymentStatus.PENDING)
        self.create_invoice.assert_not_called()


@override_settings(PAYPAL_WEBHOOK_ID='WEBHOOK123')
class PayPalRefundRequestTests(SimpleTestCase):
    def setUp(self):
        self.invoice = SimpleNamespace(
            paypal_order_id='ORDER123', gross_amount=Decimal('5.00'), credit_notes=Mock(),
        )
        self.invoice.credit_notes.filter.return_value.exists.return_value = False
        self.amount = {'value': '5.00', 'currency_code': 'EUR'}
        self.capture = {'id': 'CAPTURE123', 'status': 'COMPLETED', 'amount': self.amount}
        self.payments = {'captures': [self.capture]}
        self.client = self.enterContext(patch('paypal_app.api.refunds.PayPalClient')).return_value
        self.client.get_order.return_value = {
            'id': 'ORDER123', 'status': 'COMPLETED', 'purchase_units': [{'payments': self.payments}],
        }

    def test_requests_full_refund_and_reuses_an_existing_pending_refund(self):
        pending = {'id': 'REFUND123', 'status': 'PENDING', 'amount': self.amount}
        self.client.refund_capture.return_value = pending
        self.assertEqual(request_invoice_refund(self.invoice), 'processing')

        self.payments['refunds'] = [pending]
        self.assertEqual(request_invoice_refund(self.invoice), 'processing')
        self.client.refund_capture.assert_called_once_with('CAPTURE123')

    def test_does_not_refund_a_mismatched_or_partially_refunded_payment(self):
        with patch.object(self.invoice, 'gross_amount', Decimal('6.00')):
            self.assertEqual(request_invoice_refund(self.invoice), 'review')
        self.capture['status'] = 'PARTIALLY_REFUNDED'
        self.assertEqual(request_invoice_refund(self.invoice), 'review')
        self.client.refund_capture.assert_not_called()

    def test_uses_the_same_request_id_for_each_attempt_on_a_capture(self):
        client = PayPalClient.__new__(PayPalClient)
        client.headers = {'Authorization': 'Bearer test'}
        with patch.object(client, '_request') as request:
            client.refund_capture('CAPTURE123')
            client.refund_capture('CAPTURE123')

        first, retry = request.call_args_list
        self.assertEqual(first, retry)
        self.assertEqual(first.args, ('POST', '/v2/payments/captures/CAPTURE123/refund'))
        self.assertEqual(first.kwargs['json'], {})
        self.assertTrue(first.kwargs['headers']['PayPal-Request-Id'])


@override_settings(PAYPAL_WEBHOOK_ID='WEBHOOK123')
class PayPalRefundWebhookTests(APISimpleTestCase):
    def setUp(self):
        self.url = reverse('paypal-webhook')
        self.body = b'{"event_type": "PAYMENT.CAPTURE.REFUNDED",\n "resource": { "id": "REFUND123" }}'
        self.headers = {
            'PayPal-Auth-Algo': 'SHA256withRSA',
            'PayPal-Cert-Url': 'https://api.sandbox.paypal.com/v1/notifications/certs/CERT-123',
            'PayPal-Transmission-Id': 'transmission',
            'PayPal-Transmission-Sig': 'signature',
            'PayPal-Transmission-Time': '2026-12-14T10:00:00Z',
        }
        self.paypal_class = self.enterContext(patch('paypal_app.api.refunds.PayPalClient'))
        self.paypal = self.paypal_class.return_value
        self.paypal.verify_webhook_signature.return_value = True
        self.paypal.get_refund.return_value = {
            'id': 'REFUND123', 'status': 'COMPLETED',
            'amount': {'value': '29.90', 'currency_code': 'EUR'},
            'links': [{'rel': 'up', 'href': 'https://api.paypal.com/v2/payments/captures/CAPTURE123'}],
        }
        self.paypal.get_capture.return_value = {
            'id': 'CAPTURE123',
            'amount': {'value': '29.90', 'currency_code': 'EUR'},
            'supplementary_data': {'related_ids': {'order_id': 'ORDER123'}},
        }
        self.create_credit_note = self.enterContext(patch('paypal_app.api.refunds.create_paypal_credit_note'))
        self.send_credit_note = self.enterContext(patch('paypal_app.api.refunds.send_credit_note_confirmation'))


    def post_refund(self):
        return self.client.post(self.url, self.body, content_type='application/json', headers=self.headers, secure=True)


    def test_verifies_the_original_body_and_resolves_the_capture_order(self):
        response = self.post_refund()
        self.assertEqual(response.status_code, 204, response.content)
        self.assertEqual(self.paypal.verify_webhook_signature.call_args.args[0], self.body)
        self.paypal.get_refund.assert_called_once_with('REFUND123')
        self.paypal.get_capture.assert_called_once_with('CAPTURE123')
        self.create_credit_note.assert_called_once_with(
            order_id='ORDER123', refund_id='REFUND123',
            captured_amount=Decimal('29.90'), refunded_amount=Decimal('29.90'),
        )
        self.send_credit_note.assert_called_once_with(
            self.create_credit_note.return_value.pk, base_url='https://testserver/',
        )


    def test_does_not_send_email_when_no_credit_note_was_created(self):
        self.create_credit_note.return_value = None
        self.assertEqual(self.post_refund().status_code, 204)
        self.send_credit_note.assert_not_called()


    def test_rejects_an_invalid_signature(self):
        self.paypal.verify_webhook_signature.return_value = False
        self.assertEqual(self.post_refund().status_code, 403)
        self.paypal.get_refund.assert_not_called()
        self.create_credit_note.assert_not_called()


    def test_rejects_missing_signature_headers_before_contacting_paypal(self):
        self.headers.pop('PayPal-Transmission-Sig')
        self.assertEqual(self.post_refund().status_code, 403)
        self.paypal_class.assert_not_called()


    def test_retries_a_pending_refund_and_acknowledges_a_failed_refund(self):
        for refund_status, response_status in (('PENDING', 502), ('FAILED', 204)):
            with self.subTest(refund_status=refund_status):
                self.paypal.get_refund.return_value['status'] = refund_status
                self.assertEqual(self.post_refund().status_code, response_status)
        self.paypal.get_capture.assert_not_called()
        self.create_credit_note.assert_not_called()


    @override_settings(PAYPAL_CLIENT_ID='client', PAYPAL_CLIENT_SECRET='secret')
    def test_verification_request_preserves_webhook_json_formatting(self):
        with patch.object(PayPalClient, '_request', side_effect=[
            {'access_token': 'token'}, {'verification_status': 'SUCCESS'},
        ]) as request:
            client = PayPalClient()
            self.assertTrue(client.verify_webhook_signature(self.body, {'transmission_id': 'transmission'}))

        method, path = request.call_args.args
        data = request.call_args.kwargs['data']
        self.assertEqual((method, path), ('POST', '/v1/notifications/verify-webhook-signature'))
        self.assertIn(self.body, data)
        self.assertEqual(json.loads(data)['webhook_id'], 'WEBHOOK123')
