import logging
from collections.abc import Mapping
from time import monotonic
from uuid import uuid4

from django.conf import settings
from django.db import DatabaseError

from .models import ApiRequest


logger = logging.getLogger(__name__)
API_PREFIXES = ('/api/', '/dispatch/api/', '/shop/vendors', '/shop/orders', '/shop/locations',
                '/shop/rider/', '/shop/admin/api/')
METHODS = {'GET', 'POST', 'PUT', 'PATCH', 'DELETE'}
REASONS = {
    'account_blocked', 'account_payment_due', 'cancellation_unavailable', 'delivery_area_unavailable',
    'delivery_location_uncertain', 'delivery_unavailable', 'invalid_delivery_location',
    'invalid_product', 'invalid_request', 'location_missing', 'location_not_allowed', 'location_unavailable',
    'not_authenticated', 'ordering_closed', 'otp_account_unavailable', 'otp_expired', 'otp_invalid',
    'otp_locked', 'otp_unavailable', 'out_of_delivery_area', 'payment_history_retained',
    'policy_acceptance_required', 'price_changed', 'order_quantity_invalid', 'stock_unavailable',
    'rate_limited', 'request_too_large', 'security_unavailable', 'service_date_changed',
    'sms_failed', 'token_not_valid', 'too_many_parcels', 'vendor_unavailable',
}


def response_reason(response, route):
    if hasattr(response, 'monitoring_reason'):
        return response.monitoring_reason
    data = getattr(response, 'data', None)
    if isinstance(data, Mapping):
        if route == 'api/auth/send-otp/' and response.status_code < 300:
            if data.get('is_new_user') is True:
                return 'account_started' if response.status_code == 201 else 'name_required'
            if data.get('delivery_pending') is True:
                return 'sms_unconfirmed'
            if data.get('delivery_method') == 'admin':
                return 'admin_code'
            if data.get('delivery_method') == 'sms':
                return 'sms_accepted'
        code = data.get('code')
        if isinstance(code, list) and code:
            code = code[0]
        if isinstance(code, str) and code in REASONS:
            return code
        if response.status_code == 400:
            for errors in data.values():
                if isinstance(errors, list) and errors:
                    code = getattr(errors[0], 'code', None)
                    if code in REASONS:
                        return code
            return 'validation_error'
    return {401: 'not_authenticated', 403: 'forbidden', 404: 'not_found',
            429: 'rate_limited'}.get(response.status_code, 'server_error' if response.status_code >= 500 else '')


def app_version(request):
    value = request.headers.get('X-MealDrop-Version', '')
    if value.isascii() and value.isdecimal() and len(value) <= 9:
        return int(value)
    return None


class ApiMonitoringMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.last_write_warning = None

    def __call__(self, request):
        if (not getattr(settings, 'API_MONITORING_ENABLED', True) or request.method not in METHODS
                or not request.path_info.startswith(API_PREFIXES)):
            return self.get_response(request)

        started = monotonic()
        response = self.get_response(request)
        match = request.resolver_match
        if not match:
            return response

        request_id = uuid4()
        client = request.headers.get('X-MealDrop-App')
        if client not in (ApiRequest.Client.MEALDROP, ApiRequest.Client.GAMEKADE):
            client = ApiRequest.Client.OTHER
        try:
            ApiRequest.objects.create(
                request_id=request_id, method=request.method, route=match.route,
                status=response.status_code, duration_ms=round((monotonic() - started) * 1000),
                client=client, app_version=app_version(request) if client != ApiRequest.Client.OTHER else None,
                reason=response_reason(response, match.route),
            )
        except DatabaseError:
            if self.last_write_warning is None or started - self.last_write_warning >= 60:
                self.last_write_warning = started
                logger.warning('API monitoring could not record a request.', exc_info=True)
        else:
            response['X-Request-ID'] = str(request_id)
        return response
