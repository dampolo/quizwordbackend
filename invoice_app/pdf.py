from pathlib import Path

from django.contrib.staticfiles import finders
from django.contrib.staticfiles.storage import staticfiles_storage
from django.http import HttpResponse
from django.template.loader import render_to_string
from django.utils.http import content_disposition_header

from invoice_app.models import InvoiceType


def invoice_template_name(invoice):
    if invoice.invoice_type == InvoiceType.CREDIT_NOTE:
        return 'templates/credit_note.html'
    return 'templates/invoice.html'


def render_invoice_pdf(invoice, *, base_url):
    from weasyprint import HTML

    # Webhook requests may arrive through a tunnel that only exposes the webhook route.
    stylesheet_name = 'styles/style.css'
    stylesheet_path = finders.find(stylesheet_name) or staticfiles_storage.path(stylesheet_name)
    html = render_to_string(invoice_template_name(invoice), {
        'invoice': invoice,
        'stylesheet_url': Path(stylesheet_path).resolve(strict=True).as_uri(),
    })
    return HTML(string=html, base_url=base_url).write_pdf()


def invoice_pdf_filename(invoice):
    document_type = 'credit_note' if invoice.invoice_type == InvoiceType.CREDIT_NOTE else 'invoice'
    return f'{document_type}_{invoice.user_customer_number}_{invoice.invoice_number}.pdf'


def invoice_pdf_response(request, invoice, *, download=False):
    pdf = render_invoice_pdf(invoice, base_url=request.build_absolute_uri())
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = content_disposition_header(download, invoice_pdf_filename(invoice))
    return response
