import json
import logging
from uuid import NAMESPACE_URL, uuid5

import requests
from django.conf import settings
from rest_framework.exceptions import APIException


logger = logging.getLogger(__name__)
PAYPAL_CURRENCY = 'EUR'


class PayPalError(APIException):
    status_code = 502
    default_detail = 'PayPal could not process this request.'


class PayPalOrderExpired(PayPalError):
    pass


# Extract the single capture, which represents the collected payment in a PayPal order.
# payment is the full PayPal order response, including its purchase units.
def get_order_capture(payment):
    """Return the single capture or raise PayPalError for a malformed order."""
    try:
        units = payment['purchase_units']
        captures = units[0]['payments']['captures']
        if len(units) != 1 or len(captures) != 1 or not isinstance(captures[0], dict):
            raise PayPalError()
        return captures[0]
    except (IndexError, KeyError, TypeError) as exc:
        raise PayPalError() from exc


class PayPalClient:
    # Initialize this client instance (self), select Sandbox or Live, and obtain an OAuth access token.
    def __init__(self):
        """Select the PayPal environment and obtain an access token."""
        if not settings.PAYPAL_CLIENT_ID or not settings.PAYPAL_CLIENT_SECRET:
            raise PayPalError('PayPal credentials are missing.')

        self.base_url = (
            'https://api-m.paypal.com' if settings.PAYPAL_LIVE
            else 'https://api-m.sandbox.paypal.com'
        )
        token = self._request(
            'POST', '/v1/oauth2/token',
            auth=(settings.PAYPAL_CLIENT_ID, settings.PAYPAL_CLIENT_SECRET),
            data={'grant_type': 'client_credentials'},
        ).get('access_token')
        if not token:
            raise PayPalError()
        self.headers = {'Authorization': f'Bearer {token}'}

    # Send an API request using this client instance (self).
    # method is the HTTP verb and path is the endpoint relative to the configured PayPal base URL.
    # kwargs carries request options such as headers, authentication, query parameters, or the body.
    def _request(self, method, path, **kwargs):
        """Send an API request and translate PayPal failures, including expired orders."""
        try:
            response = requests.request(method, f'{self.base_url}{path}', timeout=15, **kwargs)
            response.raise_for_status()
            result = response.json()
        except (requests.RequestException, ValueError) as exc:
            if (
                isinstance(exc, requests.HTTPError)
                and exc.response is not None
                and exc.response.status_code == 422
            ):
                try:
                    details = exc.response.json().get('details', [])
                except (ValueError, AttributeError):
                    details = []
                if isinstance(details, list) and any(
                    isinstance(detail, dict) and detail.get('issue') == 'ORDER_EXPIRED'
                    for detail in details
                ):
                    raise PayPalOrderExpired() from exc
            logger.warning('PayPal API request failed (%s).', type(exc).__name__)
            raise PayPalError() from exc
        if not isinstance(result, dict):
            raise PayPalError()
        return result

    # Create an order through this PayPal client (self).
    # amount is the gross total in euros. request_id is an optional ID reused when retrying the same request.
    def create_order(self, amount, *, request_id=None):
        """Create a EUR order with an optional request ID for safe retries."""
        headers = self.headers
        if request_id is not None:
            headers = {**headers, 'PayPal-Request-Id': request_id}
        return self._request(
            'POST', '/v2/checkout/orders', headers=headers,
            json={
                'intent': 'CAPTURE',
                'purchase_units': [{
                    'amount': {'currency_code': PAYPAL_CURRENCY, 'value': f'{amount:.2f}'},
                }],
                'payment_source': {'paypal': {'experience_context': {
                    'shipping_preference': 'NO_SHIPPING',
                }}},
            },
        )

    # Read order details using this PayPal client (self).
    # order_id is PayPal's identifier for the order and is stored on the original invoice.
    def get_order(self, order_id):
        """Fetch a PayPal order and its current status by ID."""
        return self._request('GET', f'/v2/checkout/orders/{order_id}', headers=self.headers)

    # Collect payment for an approved order using this PayPal client (self).
    # order_id identifies the order that the buyer approved.
    def capture_order(self, order_id):
        """Capture an approved order with a request ID tied to that order."""
        return self._request(
            'POST', f'/v2/checkout/orders/{order_id}/capture',
            headers={**self.headers, 'PayPal-Request-Id': f'capture-{order_id}'},
            json={},
        )


    # Ask PayPal to verify the notification using this authenticated client (self).
    # event_body contains the raw HTTP body bytes. signature contains values from the PayPal headers.
    def verify_webhook_signature(self, event_body, signature):
        """Verify a webhook against the listener ID registered with PayPal."""
        metadata = json.dumps({**signature, 'webhook_id': settings.PAYPAL_WEBHOOK_ID}).encode()
        # PayPal verifies the original bytes of the event, including its JSON formatting.
        body = metadata[:-1] + b', "webhook_event": ' + event_body + b'}'
        result = self._request(
            'POST', '/v1/notifications/verify-webhook-signature',
            headers={**self.headers, 'Content-Type': 'application/json'},
            data=body,
        )
        return result.get('verification_status') == 'SUCCESS'


    # Fetch the current refund details using this PayPal client (self).
    # refund_id identifies the refund to check, including its status and amount.
    def get_refund(self, refund_id):
        """Fetch the current status and amount of an existing refund."""
        return self._request('GET', f'/v2/payments/refunds/{refund_id}', headers=self.headers)


    # Fetch the original collected payment using this PayPal client (self).
    # capture_id identifies the captured payment that the refund refers to.
    def get_capture(self, capture_id):
        """Fetch a capture and its association with the original order."""
        return self._request('GET', f'/v2/payments/captures/{capture_id}', headers=self.headers)


    # Request a full refund using this PayPal client (self). Retries reuse the same request ID.
    # capture_id identifies the original collected payment to refund.
    def refund_capture(self, capture_id):
        """Request a full refund using the same PayPal request ID on retries."""
        request_id = str(uuid5(NAMESPACE_URL, f'quizword/paypal/full-refund/{capture_id}'))
        return self._request(
            'POST', f'/v2/payments/captures/{capture_id}/refund',
            headers={**self.headers, 'PayPal-Request-Id': request_id, 'Prefer': 'return=representation'},
            json={},
        )
