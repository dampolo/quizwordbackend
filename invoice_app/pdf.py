from pathlib import Path

from django.contrib.staticfiles import finders
from django.contrib.staticfiles.storage import staticfiles_storage
from django.http import HttpResponse
from django.template.loader import render_to_string
from django.utils.http import content_disposition_header

from invoice_app.models import InvoiceType


# Select the HTML template based on the document type stored on invoice.
def invoice_template_name(invoice):
    if invoice.invoice_type == InvoiceType.CREDIT_NOTE:
        return 'templates/credit_note.html'
    return 'templates/invoice.html'


# Render invoice as PDF bytes using the shared local stylesheet.
# invoice is a regular invoice or a credit note. base_url resolves relative URLs in the rendered HTML.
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


# Build the attachment or download filename from invoice's document type, customer number, and invoice number.
def invoice_pdf_filename(invoice):
    document_type = 'credit_note' if invoice.invoice_type == InvoiceType.CREDIT_NOTE else 'invoice'
    return f'{document_type}_{invoice.user_customer_number}_{invoice.invoice_number}.pdf'


# Return the generated PDF to the browser. request supplies the base URL and invoice supplies the document data.
# download controls whether the browser is asked to download the PDF or display it inline.
def invoice_pdf_response(request, invoice, *, download=False):
    pdf = render_invoice_pdf(invoice, base_url=request.build_absolute_uri())
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = content_disposition_header(download, invoice_pdf_filename(invoice))
    return response
