from django.http import HttpResponse
from django.template.loader import render_to_string
from django.utils.http import content_disposition_header


def invoice_pdf_response(request, invoice, *, download=False):
    from weasyprint import HTML

    html = render_to_string("templates/invoice.html", {"invoice": invoice})
    pdf = HTML(string=html, base_url=request.build_absolute_uri()).write_pdf()

    filename = f"invoice_{invoice.pk}_{invoice.invoice_number}.pdf"
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = content_disposition_header(download, filename)
    return response