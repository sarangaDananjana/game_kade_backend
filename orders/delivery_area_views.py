from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from users.permissions import CustomerAccountIsClear

from .serializers import ZoneCoordinateSerializer
from .service_area import DeliveryAreaError, MAX_LOCATION_ACCURACY_METERS, check_delivery_area


class DeliveryAreaCheckInput(ZoneCoordinateSerializer):
    accuracy_meters = serializers.FloatField(min_value=0.01, max_value=MAX_LOCATION_ACCURACY_METERS)


class DeliveryAreaCheckView(APIView):
    permission_classes = [IsAuthenticated, CustomerAccountIsClear]

    def post(self, request):
        payload = DeliveryAreaCheckInput(data=request.data)
        payload.is_valid(raise_exception=True)
        try:
            zone = check_delivery_area(**payload.validated_data)
        except DeliveryAreaError as exc:
            status = 503 if exc.code == 'delivery_area_unavailable' else 422
            return Response({'detail': str(exc), 'code': exc.code}, status=status)
        return Response({'district': zone.district})
