import re
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

from django.conf import settings
from rest_framework import status
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from invoice_app.credit_notes import create_paypal_credit_note, send_credit_note_confirmation
from invoice_app.models import InvoiceType, PaymentStatus
from paypal_app.client import PAYPAL_CURRENCY, PayPalClient, PayPalError, get_order_capture


PAYPAL_ID = re.compile(r'[A-Za-z0-9]{1,64}')
SIGNATURE_HEADERS = {
    'auth_algo': 'PayPal-Auth-Algo',
    'cert_url': 'PayPal-Cert-Url',
    'transmission_id': 'PayPal-Transmission-Id',
    'transmission_sig': 'PayPal-Transmission-Sig',
    'transmission_time': 'PayPal-Transmission-Time',
}


# Find the parent ID in an "up" link without making another HTTP request.
# resource is a PayPal refund or capture response. expected_path is the allowed URL path prefix.
def get_parent_id(resource, expected_path):
    """Extract the parent ID from a PayPal link without requesting that URL."""
    for link in resource.get('links') or []:
        if link.get('rel') == 'up':
            path = urlsplit(link.get('href', '')).path
            if path.startswith(expected_path):
                parent_id = path.removeprefix(expected_path)
                if PAYPAL_ID.fullmatch(parent_id):
                    return parent_id
    return None


# Read the amount as a Decimal and return it together with its currency code.
# resource is a PayPal refund or capture response containing an amount object.
def get_amount(resource):
    """Read a positive finite amount from a PayPal resource."""
    try:
        currency = resource['amount']['currency_code']
        value = Decimal(resource['amount']['value'])
    except (KeyError, TypeError, InvalidOperation) as exc:
        raise PayPalError('PayPal returned an invalid amount.') from exc
    if not value.is_finite() or value <= 0:
        raise PayPalError('PayPal returned an invalid amount.')
    return value, currency


# Look up the original PayPal capture, verify its amount and currency, and request a full refund.
# invoice is the customer's paid original invoice, which provides the PayPal order ID and gross total.
def request_invoice_refund(invoice):
    """Refund a verified invoice and let the signed webhook issue its credit note."""
    if invoice.credit_notes.filter(
        invoice_type=InvoiceType.CREDIT_NOTE, invoice_status=PaymentStatus.REFUNDED,
    ).exists():
        return 'refunded'
    if not invoice.paypal_order_id:
        return 'review'
    if not settings.PAYPAL_WEBHOOK_ID:
        raise PayPalError('The PayPal webhook ID is not configured.')

    client = PayPalClient()
    order = client.get_order(invoice.paypal_order_id)
    if order.get('id') != invoice.paypal_order_id or order.get('status') != 'COMPLETED':
        return 'review'

    capture = get_order_capture(order)
    capture_id = capture.get('id')
    if not isinstance(capture_id, str) or not PAYPAL_ID.fullmatch(capture_id):
        raise PayPalError('PayPal returned an invalid capture ID.')

    invoice_amount = (invoice.gross_amount, PAYPAL_CURRENCY)
    if get_amount(capture) != invoice_amount:
        return 'review'
    if capture.get('status') == 'REFUNDED':
        return 'processing'
    if capture.get('status') != 'COMPLETED':
        return 'review'

    refunds = order['purchase_units'][0]['payments'].get('refunds') or []
    for refund in refunds:
        if refund.get('status') in ('COMPLETED', 'PENDING'):
            return 'processing' if get_amount(refund) == invoice_amount else 'review'

    refund = client.refund_capture(capture_id)
    if refund.get('status') in ('COMPLETED', 'PENDING') and get_amount(refund) == invoice_amount:
        return 'processing'
    return 'review'


# After signature verification, look up the refund and its original payment before issuing a credit note.
# client is an authenticated PayPalClient. refund_id comes from the PayPal webhook event.
def reconcile_refund(client, refund_id):
    """Resolve a confirmed PayPal refund to its capture and QuizWord order."""
    refund = client.get_refund(refund_id)
    if refund.get('id') != refund_id:
        raise PayPalError('PayPal returned a different refund.')
    if refund.get('status') == 'PENDING':
        raise PayPalError('The PayPal refund is still pending.')
    if refund.get('status') != 'COMPLETED':
        return

    refunded_amount, refund_currency = get_amount(refund)
    if refund_currency != PAYPAL_CURRENCY:
        return

    capture_id = get_parent_id(refund, '/v2/payments/captures/')
    if capture_id is None:
        raise PayPalError('The PayPal refund is missing its original capture.')
    capture = client.get_capture(capture_id)
    if capture.get('id') != capture_id:
        raise PayPalError('PayPal returned a different capture.')

    supplementary_data = capture.get('supplementary_data') or {}
    related_ids = supplementary_data.get('related_ids') or {}
    order_id = related_ids.get('order_id')
    if not isinstance(order_id, str) or not PAYPAL_ID.fullmatch(order_id):
        order_id = get_parent_id(capture, '/v2/checkout/orders/')
    if order_id is None:
        raise PayPalError('The PayPal capture is missing its original order.')

    captured_amount, capture_currency = get_amount(capture)
    if capture_currency != refund_currency:
        raise PayPalError('The refund currency does not match the captured payment.')
    return create_paypal_credit_note(
        order_id=order_id,
        refund_id=refund_id,
        captured_amount=captured_amount,
        refunded_amount=refunded_amount,
    )


class PayPalRefundWebhookView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [JSONParser]

    # Receive the PayPal refund webhook, verify its signature, and send the resulting credit note.
    # self is this view instance. request carries the original event body and PayPal signature headers.
    def post(self, request):
        """Process a refund notification only after PayPal verifies the signature."""
        event_body = request.body
        event = request.data
        if not isinstance(event, dict):
            raise ValidationError('Expected a PayPal event object.')
        if event.get('event_type') != 'PAYMENT.CAPTURE.REFUNDED':
            return Response(status=status.HTTP_204_NO_CONTENT)

        resource = event.get('resource')
        refund_id = resource.get('id') if isinstance(resource, dict) else None
        if not isinstance(refund_id, str) or not PAYPAL_ID.fullmatch(refund_id):
            raise ValidationError('Expected a valid PayPal refund ID.')

        signature = {name: request.headers.get(header) for name, header in SIGNATURE_HEADERS.items()}
        if not all(signature.values()):
            raise PermissionDenied('Missing PayPal webhook signature.')
        if not settings.PAYPAL_WEBHOOK_ID:
            raise PayPalError('The PayPal webhook ID is not configured.')

        client = PayPalClient()
        if not client.verify_webhook_signature(event_body, signature):
            raise PermissionDenied('Invalid PayPal webhook signature.')

        credit_note = reconcile_refund(client, refund_id)
        if credit_note is not None:
            send_credit_note_confirmation(credit_note.pk, base_url=request.build_absolute_uri('/'))
        return Response(status=status.HTTP_204_NO_CONTENT)
