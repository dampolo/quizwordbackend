from django.http import HttpResponse
from django.template.loader import render_to_string
from django.utils.http import content_disposition_header


def render_invoice_pdf(invoice, *, base_url):
    from weasyprint import HTML

    html = render_to_string("templates/invoice.html", {"invoice": invoice})
    return HTML(string=html, base_url=base_url).write_pdf()


def invoice_pdf_filename(invoice):
    return f"invoice_{invoice.user_customer_number}_{invoice.invoice_number}.pdf"


def invoice_pdf_response(request, invoice, *, download=False):
    pdf = render_invoice_pdf(invoice, base_url=request.build_absolute_uri())
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = content_disposition_header(download, invoice_pdf_filename(invoice))
    return response
