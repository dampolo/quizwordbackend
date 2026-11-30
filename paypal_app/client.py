import logging

import requests
from django.conf import settings
from rest_framework.exceptions import APIException


logger = logging.getLogger(__name__)
PAYPAL_CURRENCY = 'EUR'


class PayPalError(APIException):
    status_code = 502
    default_detail = 'PayPal could not process this request.'


class PayPalClient:
    def __init__(self):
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

    def _request(self, method, path, **kwargs):
        try:
            response = requests.request(method, f'{self.base_url}{path}', timeout=15, **kwargs)
            response.raise_for_status()
            result = response.json()
        except (requests.RequestException, ValueError) as exc:
            logger.warning('PayPal API request failed (%s).', type(exc).__name__)
            raise PayPalError() from exc
        if not isinstance(result, dict):
            raise PayPalError()
        return result

    def create_order(self, amount):
        return self._request(
            'POST', '/v2/checkout/orders', headers=self.headers,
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

    def get_order(self, order_id):
        return self._request('GET', f'/v2/checkout/orders/{order_id}', headers=self.headers)

    def capture_order(self, order_id):
        return self._request(
            'POST', f'/v2/checkout/orders/{order_id}/capture',
            headers={**self.headers, 'PayPal-Request-Id': f'capture-{order_id}'},
            json={},
        )
