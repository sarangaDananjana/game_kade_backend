"""The primary map polygon is authoritative for customer delivery coverage."""

from math import isfinite

from django.contrib.gis.geos import Point

from .models import DeliveryZone


DELIVERY_DISTRICT = 'Matara'
MAX_LOCATION_ACCURACY_METERS = 30
OUTSIDE_DELIVERY_MESSAGE = (
    'We deliver only within the marked area in Matara District. '
    'This location is outside it. Choose an entrance inside the marked area to get delivery.'
)
AREA_UNAVAILABLE_MESSAGE = 'The Matara delivery area could not be checked. Please try again before saving an address or ordering.'
_UNSET = object()


class DeliveryAreaError(ValueError):
    def __init__(self, message, code):
        super().__init__(message)
        self.code = code


def primary_delivery_zone():
    return DeliveryZone.objects.filter(is_active=True, is_primary=True, district=DELIVERY_DISTRICT).order_by('pk').first()


def check_delivery_area(lat, lng, *, zone=_UNSET, accuracy_meters=None):
    try:
        latitude, longitude = float(lat), float(lng)
        if not isfinite(latitude) or not isfinite(longitude) or not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
            raise ValueError
    except (TypeError, ValueError, OverflowError) as exc:
        raise DeliveryAreaError('Choose a valid delivery location.', 'invalid_delivery_location') from exc
    if zone is _UNSET:
        zone = primary_delivery_zone()
    if zone is None or zone.polygon.empty or not zone.polygon.valid:
        raise DeliveryAreaError(AREA_UNAVAILABLE_MESSAGE, 'delivery_area_unavailable')
    # Include the boundary itself; holes in the actual polygon remain excluded.
    point = Point(longitude, latitude, srid=4326)
    if not zone.polygon.covers(point):
        # A WGS84 degree in Matara is at least 110 km. Use that lower bound
        # for a conservative uncertainty check, only when previewing a fix.
        if accuracy_meters is not None and zone.polygon.distance(point) * 110_000 <= accuracy_meters:
            raise DeliveryAreaError('The pin is near the delivery boundary. Try again at your entrance.', 'delivery_location_uncertain')
        raise DeliveryAreaError(OUTSIDE_DELIVERY_MESSAGE, 'out_of_delivery_area')
    return zone
