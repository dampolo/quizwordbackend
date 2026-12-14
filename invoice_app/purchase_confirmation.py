from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.template.loader import render_to_string

from invoice_app.pdf import invoice_pdf_filename, render_invoice_pdf


def send_purchase_confirmation(invoice, *, base_url):
    html_content = render_to_string(
        "templates/purchase_confirmation.html", {"invoice": invoice},
    )
    message = EmailMessage(
        subject="Vielen Dank für deinen Einkauf bei Quiz Word",
        body=html_content,
        from_email=f"Quiz Word <{settings.DEFAULT_FROM_EMAIL}>",
        to=[invoice.customer.email],
        connection=get_connection(timeout=10),
    )
    message.content_subtype = "html"
    message.attach(
        invoice_pdf_filename(invoice),
        render_invoice_pdf(invoice, base_url=base_url),
        "application/pdf",
    )
    if not message.send():
        raise RuntimeError(f"Purchase confirmation for invoice {invoice.pk} was not sent.")
