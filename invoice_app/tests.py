from datetime import datetime, timedelta
from unittest.mock import patch

from django.core import mail
from django.http import Http404
from django.template.loader import render_to_string
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APISimpleTestCase

from auth_app.models import User
from invoice_app.credit_notes import send_credit_note_confirmation
from invoice_app.models import AboChoice, ContractWithdrawal, Invoice, InvoiceType, PaymentMethod, PaymentStatus
from invoice_app.pdf import invoice_template_name
from invoice_app.purchase_confirmation import send_purchase_confirmation
from paypal_app.client import PayPalError


class PurchaseConfirmationTests(SimpleTestCase):
    def test_sends_html_with_the_paid_invoice_as_a_pdf_attachment(self):
        invoice = Invoice(
            pk=12,
            invoice_number='#000123',
            customer=User(email='kunde@example.com'),
            user_customer_number='QW000012',
            user_customer_first_name='Erika',
            abo_choice=AboChoice.PREMIUM,
            invoice_status=PaymentStatus.PAID,
            created_at=timezone.now(),
        )
        pdf = b'%PDF-test'
        with patch('invoice_app.purchase_confirmation.render_invoice_pdf', return_value=pdf) as render_pdf:
            send_purchase_confirmation(invoice, base_url='https://testserver/')

        render_pdf.assert_called_once_with(invoice, base_url='https://testserver/')
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ['kunde@example.com'])
        self.assertEqual(message.content_subtype, 'html')
        self.assertIn('Vielen Dank für deinen Einkauf.', message.body)
        self.assertIn('Premium', message.body)
        self.assertIn('#000123', message.body)
        self.assertEqual(message.attachments, [('invoice_QW000012_#000123.pdf', pdf, 'application/pdf')])


    @override_settings(DEBUG=True)
    def test_paid_invoice_displays_the_payment_status_instead_of_payment_instructions(self):
        invoice = Invoice(invoice_status=PaymentStatus.PAID)
        html = render_to_string(invoice_template_name(invoice), {'invoice': invoice})
        self.assertIn('<title>Invoice</title>', html)
        self.assertIn('Der Rechnungsbetrag wurde bereits bezahlt.', html)
        self.assertNotIn('Bitte überweisen', html)

        invoice.invoice_status = PaymentStatus.PENDING
        html = render_to_string('templates/invoice.html', {'invoice': invoice})
        self.assertIn('Bitte überweisen', html)


    @override_settings(DEBUG=True)
    def test_invoice_uses_issue_date_and_marks_an_unissued_paypal_draft(self):
        berlin = timezone.get_default_timezone()
        invoice = Invoice(
            paypal_order_id='ORDER123',
            invoice_status=PaymentStatus.PENDING,
            created_at=datetime(2026, 12, 14, 12, tzinfo=berlin),
        )
        html = render_to_string(invoice_template_name(invoice), {'invoice': invoice})
        self.assertIn('<h2>RECHNUNGSENTWURF</h2>', html)
        self.assertNotIn('Rechnungsdatum', html)

        invoice.issue_date = datetime(2026, 12, 15, 12, tzinfo=berlin)
        invoice.invoice_status = PaymentStatus.PAID
        invoice.is_finalized = True
        html = render_to_string(invoice_template_name(invoice), {'invoice': invoice})
        self.assertIn('<h2>RECHNUNG</h2>', html)
        self.assertIn('Rechnungsdatum: 15.12.2026', html)
        self.assertNotIn('14.12.2026', html)


    @override_settings(DEBUG=True)
    def test_invoice_displays_the_saved_owner_name_below_the_company_name(self):
        invoice = Invoice(company_name='Quiz Word', company_first_name='Erika', company_last_name='Muster')

        html = render_to_string(invoice_template_name(invoice), {'invoice': invoice})

        self.assertRegex(html, r'<h1>Quiz Word</h1>\s*<p>Erika Muster</p>')

        invoice.company_last_name = ''
        html = render_to_string(invoice_template_name(invoice), {'invoice': invoice})
        self.assertNotIn('Erika', html)


    @override_settings(DEBUG=True)
    def test_credit_note_displays_the_original_invoice_number_and_refund(self):
        credit_note = Invoice(
            invoice_number='#000124',
            invoice_type=InvoiceType.CREDIT_NOTE,
            invoice_status=PaymentStatus.REFUNDED,
            related_invoice=Invoice(invoice_number='#000123'),
        )
        html = render_to_string(invoice_template_name(credit_note), {'invoice': credit_note})
        self.assertIn('<title>Gutschrift</title>', html)
        self.assertIn('Gutschrift Nr.: #000124', html)
        self.assertIn('Zur Rechnung #000123', html)
        self.assertIn('Der Rechnungsbetrag wurde über PayPal zurückerstattet.', html)
        self.assertNotIn('Bitte überweisen', html)


class CreditNoteConfirmationTests(SimpleTestCase):
    def test_sends_pdf_to_customer_once_after_a_failed_attempt(self):
        credit_note = Invoice(
            pk=12,
            invoice_number='#000124',
            customer=User(email='kunde@example.com'),
            user_customer_number='QW000012',
            invoice_type=InvoiceType.CREDIT_NOTE,
            invoice_status=PaymentStatus.REFUNDED,
            related_invoice=Invoice(invoice_number='#000123'),
            notes='PayPal refund: REFUND123',
        )
        pdf = b'%PDF-credit-note'
        base_url = 'https://testserver/'
        # Exercise the send and retry logic with in-memory email and a mocked invoice row.
        send = send_credit_note_confirmation.__wrapped__
        with (
            patch.object(Invoice.objects, 'select_for_update') as select_for_update,
            patch.object(credit_note, 'save') as save,
            patch('invoice_app.credit_notes.render_invoice_pdf', side_effect=[OSError, pdf]) as render,
        ):
            select_for_update.return_value.get.return_value = credit_note
            with self.assertRaises(OSError):
                send(credit_note.pk, base_url=base_url)
            save.assert_not_called()
            self.assertEqual(len(mail.outbox), 0)

            send(credit_note.pk, base_url=base_url)
            send(credit_note.pk, base_url=base_url)

        save.assert_called_once_with(update_fields=['notes', 'updated_at'])
        self.assertEqual(render.call_count, 2)
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, ['kunde@example.com'])
        self.assertEqual(message.content_subtype, 'html')
        self.assertIn('Deine Gutschrift #000124 findest du als PDF im Anhang.', message.body)
        self.assertIn('Deine Zahlung zur Rechnung #000123 wurde vollständig über PayPal zurückerstattet.', message.body)
        self.assertEqual(message.attachments, [('credit_note_QW000012_#000124.pdf', pdf, 'application/pdf')])


class ContractWithdrawalTests(APISimpleTestCase):
    def test_receipt_template_displays_the_original_withdrawal(self):
        html = render_to_string('templates/withdrawal.html', {
            'withdrawal': ContractWithdrawal(
                first_name='Erika', invoice_number='#000123', declaration='Ich widerrufe den Vertrag.',
            ),
            'received_at': '14.12.2026',
        })
        self.assertIn('<title>Eingangsbestätigung deines Widerrufs</title>', html)
        self.assertIn('Ich widerrufe den Vertrag.', html)
        self.assertNotIn('als PDF im Anhang', html)

    def test_reuses_an_existing_withdrawal_with_different_email_case(self):
        withdrawal = ContractWithdrawal(
            pk=12, first_name='Erika', last_name='Muster',
            email='Kunde@example.com', invoice_number='#000123', created_at=timezone.now(),
        )
        with (
            patch.object(Invoice.objects, 'filter') as filter_invoices,
            patch.object(ContractWithdrawal.objects, 'filter') as filter_withdrawals,
            patch.object(ContractWithdrawal.objects, 'get_or_create') as create,
            patch('invoice_app.api.views.send_withdrawal_confirmation', return_value=True) as send,
            patch('invoice_app.api.views.request_invoice_refund') as refund,
        ):
            filter_invoices.return_value.exists.return_value = True
            filter_invoices.return_value.first.return_value = Invoice()
            filter_withdrawals.return_value.order_by.return_value.first.return_value = withdrawal
            response = self.client.post(
                reverse('contract-withdrawal'),
                {'first_name': 'Erika', 'last_name': 'Muster', 'email': 'KUNDE@example.com',
                 'invoice_number': '#000123'},
                format='json', secure=True,
            )

        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(response.json()['already_received'])
        filter_invoices.assert_called_with(
            invoice_number='#000123', invoice_type=InvoiceType.INVOICE,
            customer__email__iexact='KUNDE@example.com',
        )
        filter_withdrawals.assert_called_once_with(email__iexact='kunde@example.com', invoice_number='#000123')
        create.assert_not_called()
        send.assert_called_once_with(withdrawal.pk)
        refund.assert_not_called()


    def test_returns_the_error_code_for_an_expired_withdrawal(self):
        invoice = Invoice(withdrawal_deadline_at=timezone.now() - timedelta(seconds=1))
        with (
            patch.object(Invoice.objects, 'filter') as filter_invoices,
            patch('invoice_app.api.views.record_withdrawal') as record,
        ):
            filter_invoices.return_value.exists.return_value = True
            filter_invoices.return_value.first.return_value = invoice
            response = self.client.post(
                reverse('contract-withdrawal'),
                {'first_name': 'Erika', 'last_name': 'Muster', 'email': 'kunde@example.com',
                 'invoice_number': '#000123'},
                format='json', secure=True,
            )

        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json()['code'], ['withdrawal_deadline_expired'])
        record.assert_not_called()


@override_settings(PAYPAL_AUTO_REFUND=True)
class InvoiceWithdrawalTests(APISimpleTestCase):
    def setUp(self):
        self.customer = User(pk=10, email='Kunde@example.com', role=User.ProfileType.CUSTOMER)
        self.invoice = Invoice(
            pk=12, invoice_number='#000123', customer=self.customer,
            paypal_order_id='ORDER123', payment_method=PaymentMethod.PAYPAL,
            invoice_status=PaymentStatus.PAID,
        )
        self.url = reverse('invoice-withdrawal', args=[self.invoice.pk])
        self.lookup = self.enterContext(patch('invoice_app.api.views.get_object_or_404', return_value=self.invoice))
        self.refund = self.enterContext(patch('invoice_app.api.views.request_invoice_refund', return_value='processing'))
        self.data = {'first_name': 'Erika', 'last_name': 'Muster'}

    def test_requires_an_authenticated_customer(self):
        response = self.client.post(self.url, self.data, format='json', secure=True)
        self.assertEqual(response.status_code, 401)
        self.lookup.assert_not_called()
        self.refund.assert_not_called()

    def test_scopes_the_paid_invoice_to_the_authenticated_customer(self):
        self.client.force_authenticate(user=self.customer)
        self.lookup.side_effect = Http404
        response = self.client.post(self.url, self.data, format='json', secure=True)
        self.assertEqual(response.status_code, 404)
        self.lookup.assert_called_once_with(
            Invoice, pk=self.invoice.pk, customer=self.customer,
            invoice_type=InvoiceType.INVOICE, invoice_status=PaymentStatus.PAID,
        )
        self.refund.assert_not_called()

    def test_rejects_a_non_json_browser_form_before_checking_the_invoice(self):
        self.client.force_authenticate(user=self.customer)
        response = self.client.post(self.url, self.data, format='multipart', secure=True)
        self.assertEqual(response.status_code, 415)
        self.lookup.assert_not_called()
        self.refund.assert_not_called()


    def test_returns_the_error_code_for_an_expired_withdrawal(self):
        self.client.force_authenticate(user=self.customer)
        self.invoice.withdrawal_deadline_at = timezone.now() - timedelta(seconds=1)

        with patch('invoice_app.api.views.record_withdrawal') as record:
            response = self.client.post(self.url, self.data, format='json', secure=True)

        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json(), {
            'invoice_number': ['Die gespeicherte Frist für diese Rechnung ist abgelaufen.'],
            'code': ['withdrawal_deadline_expired'],
        })
        record.assert_not_called()
        self.refund.assert_not_called()


    @override_settings(PAYPAL_AUTO_REFUND=False)
    def test_records_the_withdrawal_when_automatic_refunds_are_disabled(self):
        self.client.force_authenticate(user=self.customer)
        withdrawal = ContractWithdrawal(pk=12, created_at=timezone.now())
        with (
            patch.object(ContractWithdrawal.objects, 'filter') as lookup,
            patch('invoice_app.api.views.send_withdrawal_confirmation', return_value=True),
        ):
            lookup.return_value.order_by.return_value.first.return_value = withdrawal
            response = self.client.post(self.url, self.data, format='json', secure=True)

        self.assertEqual(response.status_code, 200, response.content)
        self.assertNotIn('refund_status', response.json())
        self.refund.assert_not_called()

    def test_records_the_withdrawal_and_retries_an_uncertain_refund(self):
        self.client.force_authenticate(user=self.customer)
        withdrawal = ContractWithdrawal(pk=12, created_at=timezone.now())
        self.refund.side_effect = [PayPalError(), 'processing']
        with (
            patch.object(ContractWithdrawal.objects, 'filter') as lookup,
            patch.object(ContractWithdrawal.objects, 'get_or_create', return_value=(withdrawal, True)) as create,
            patch('invoice_app.api.views.send_withdrawal_confirmation', return_value=True),
        ):
            lookup.return_value.order_by.return_value.first.side_effect = [None, withdrawal]
            response = self.client.post(
                self.url, {**self.data, 'email': 'andere@example.com', 'invoice_number': '#999999'},
                format='json', secure=True,
            )
            self.assertEqual(response.status_code, 201, response.content)
            self.assertEqual(response.json()['refund_status'], 'retry')
            self.assertTrue(response.json()['confirmation_sent'])

            response = self.client.post(self.url, self.data, format='json', secure=True)
            self.assertEqual(response.status_code, 200, response.content)
            self.assertTrue(response.json()['already_received'])
            self.assertEqual(response.json()['refund_status'], 'processing')

        self.assertEqual(self.refund.call_count, 2)
        self.refund.assert_called_with(self.invoice)
        create.assert_called_once_with(
            email='kunde@example.com', invoice_number=self.invoice.invoice_number,
            defaults={**self.data, 'declaration': 'Ich widerrufe den Vertrag zur angegebenen Rechnungsnummer.'},
        )
