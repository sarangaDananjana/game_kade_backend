from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core.throttling import enforce_limits
from users.permissions import CustomerAccountIsClear


ADDRESS_STEP_LABELS = {
    'address_opened': 'New address opened',
    'address_check_started': 'Reached the location check',
    'location_lookup_started': 'Tapped Find my location',
    'address_details_opened': 'Address details opened',
}
ADDRESS_ISSUE_LABELS = {
    'location_permission_denied': 'Location permission denied',
    'precise_location_disabled': 'Precise permission unavailable (approximate only)',
    'location_services_disabled': 'Location services disabled',
    'location_signal_timeout': 'Location search timed out without a reading',
    'location_low_accuracy': 'Location search timed out with a weak reading',
    'location_read_failed': 'Location reading failed',
    'delivery_check_network_error': 'Delivery area request did not reach the server',
    'entrance_changed': 'Moved away from the checked entrance',
    'address_save_network_error': 'Address save interrupted by a network error',
}


class AddressEventInput(serializers.Serializer):
    event = serializers.ChoiceField(choices={**ADDRESS_STEP_LABELS, **ADDRESS_ISSUE_LABELS})


class AddressEventView(APIView):
    # These best-effort diagnostics have their own budget so they can't exhaust
    # the write budget needed to save an address or place an order.
    permission_classes = [IsAuthenticated, CustomerAccountIsClear]
    throttle_classes = []

    def post(self, request):
        enforce_limits([('address_event', str(request.user.pk))])
        payload = AddressEventInput(data=request.data)
        payload.is_valid(raise_exception=True)
        response = Response(status=204)
        response.monitoring_reason = payload.validated_data['event']
        return response
