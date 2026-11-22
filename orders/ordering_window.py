"""Meal ordering and delivery hours, always evaluated in Sri Lankan time."""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo
from django.utils import timezone
from rest_framework import permissions
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView
from .models import OrderingWindow
from products.meals import MEAL_CHOICES, validate_meal
from users.permissions import CustomerAccountIsClear

ORDERING_TIME_ZONE = ZoneInfo('Asia/Colombo')
DEFAULTS = {
    'breakfast': (time(20), time(5), time(6), time(7)),
    'lunch': (time(9), time(13), time(14), time(15)),
    'dinner': (time(12), time(17), time(18), time(19)),
}


def display_time(value):
    if value is None:
        return ''
    return f'{value.hour % 12 or 12}:{value.minute:02d}' + (
        f':{value.second:02d}' if value.second else ''
    ) + (' AM' if value.hour < 12 else ' PM')


def get_window(meal):
    validate_meal(meal)
    window = OrderingWindow.objects.filter(meal=meal).first()
    if window is None:
        opens, closes, delivery_start, delivery_end = DEFAULTS[meal]
        window = OrderingWindow(meal=meal, opens_at=opens, closes_at=closes,
                                delivery_starts_at=delivery_start, delivery_ends_at=delivery_end)
    return window


def schedule_dates(window, local_now):
    """The date identifies delivery day, including breakfast booked the night before."""
    cycle = local_now.date()
    if window.opens_at and window.closes_at and window.closes_at < window.opens_at and local_now.time() < window.opens_at:
        cycle -= timedelta(days=1)
    if window.opens_at is None or window.delivery_starts_at is None or window.delivery_ends_at is None:
        return cycle, None, None
    delivery_day = cycle + timedelta(days=1 if window.delivery_starts_at < window.opens_at else 0)
    start = datetime.combine(delivery_day, window.delivery_starts_at, ORDERING_TIME_ZONE)
    end_day = delivery_day + timedelta(days=1 if window.delivery_ends_at < window.delivery_starts_at else 0)
    end = datetime.combine(end_day, window.delivery_ends_at, ORDERING_TIME_ZONE)
    return delivery_day, start, end


def meal_service_date(meal='dinner', at=None):
    local_now = (at or timezone.now()).astimezone(ORDERING_TIME_ZONE)
    return schedule_dates(get_window(meal), local_now)[0]


def current_ordering_window(at=None, meal='dinner'):
    window = get_window(meal)
    local_now = (at or timezone.now()).astimezone(ORDERING_TIME_ZONE)
    local_time = local_now.time()
    configured = all(value is not None for value in (window.opens_at, window.closes_at, window.delivery_starts_at, window.delivery_ends_at))
    overnight = configured and window.closes_at < window.opens_at
    within_hours = configured and (
        (local_time >= window.opens_at or local_time < window.closes_at)
        if overnight else configured and window.opens_at <= local_time < window.closes_at
    )
    is_open = window.enabled and within_hours
    opens_display, closes_display = display_time(window.opens_at), display_time(window.closes_at)
    hours_display = (f'{opens_display} to {closes_display}' + (' next day' if overnight else '')) if configured else 'Time window unavailable'
    delivery_display = f'{display_time(window.delivery_starts_at)} to {display_time(window.delivery_ends_at)}' if configured else 'Time window unavailable'
    label = dict(MEAL_CHOICES)[meal]
    if not configured or not window.enabled:
        message = f'{label} ordering is temporarily paused. Please try again later.'
    elif is_open:
        message = f'Orders are accepted daily from {hours_display} (Sri Lanka time).'
    else:
        message = f'{label} ordering is closed right now. Orders are accepted daily from {hours_display} (Sri Lanka time).'
    service_date, delivery_start, delivery_end = schedule_dates(window, local_now)
    return {
        'meal': meal, 'enabled': window.enabled and configured, 'is_open': bool(is_open),
        'opens_at': window.opens_at.isoformat() if window.opens_at else None,
        'closes_at': window.closes_at.isoformat() if window.closes_at else None,
        'opens_at_display': opens_display, 'closes_at_display': closes_display,
        'hours_display': hours_display, 'delivery_hours_display': delivery_display,
        'delivery_starts_at_display': display_time(window.delivery_starts_at),
        'delivery_ends_at_display': display_time(window.delivery_ends_at),
        'delivery_starts_at': window.delivery_starts_at.isoformat() if window.delivery_starts_at else None,
        'delivery_ends_at': window.delivery_ends_at.isoformat() if window.delivery_ends_at else None,
        'service_date': service_date.isoformat(),
        'delivery_window_start': delivery_start.isoformat() if delivery_start else None,
        'delivery_window_end': delivery_end.isoformat() if delivery_end else None,
        'overnight_ordering': bool(overnight),
        'timezone': str(ORDERING_TIME_ZONE), 'server_time': local_now.isoformat(), 'message': message,
    }


def ensure_ordering_open(meal='dinner'):
    window = current_ordering_window(meal=meal)
    if not window['is_open']:
        raise ValidationError({'detail': window['message'], 'code': 'ordering_closed', 'meal': meal})
    return window


class OrderingWindowView(APIView):
    permission_classes = [permissions.AllowAny, CustomerAccountIsClear]

    def get(self, request):
        at = timezone.now()
        selected = validate_meal(request.query_params.get('meal', 'dinner'))
        window = current_ordering_window(at, selected)
        window['meals'] = [current_ordering_window(at, meal) for meal, _ in MEAL_CHOICES]
        return Response(window, headers={'Cache-Control': 'no-store'})
