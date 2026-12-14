from unittest.mock import patch

from django.core import mail
from django.template.loader import render_to_string
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from auth_app.models import User
from invoice_app.models import AboChoice, Invoice, InvoiceType, PaymentStatus
from invoice_app.purchase_confirmation import send_purchase_confirmation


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
        html = render_to_string('templates/invoice.html', {'invoice': invoice})
        self.assertIn('Der Rechnungsbetrag wurde bereits bezahlt.', html)
        self.assertNotIn('Bitte überweisen', html)

        invoice.invoice_status = PaymentStatus.PENDING
        html = render_to_string('templates/invoice.html', {'invoice': invoice})
        self.assertIn('Bitte überweisen', html)


    @override_settings(DEBUG=True)
    def test_credit_note_displays_the_original_invoice_number_and_refund(self):
        credit_note = Invoice(
            invoice_number='#000124',
            invoice_type=InvoiceType.CREDIT_NOTE,
            invoice_status=PaymentStatus.REFUNDED,
            related_invoice=Invoice(invoice_number='#000123'),
        )
        html = render_to_string('templates/invoice.html', {'invoice': credit_note})
        self.assertIn('Stornorechnung Nr.: #000124', html)
        self.assertIn('Zur Rechnung #000123', html)
        self.assertIn('Der Rechnungsbetrag wurde über PayPal zurückerstattet.', html)
        self.assertNotIn('Bitte überweisen', html)
