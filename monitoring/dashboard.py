from datetime import timedelta

from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.db.models import Avg, Count, Exists, OuterRef, Q
from django.shortcuts import render
from django.urls import resolve
from django.utils import timezone

from orders.models import Order, OrderLocation
from users.models import CustomUser

from .events import ADDRESS_ISSUE_LABELS, ADDRESS_STEP_LABELS
from .models import ApiRequest


PERIODS = {'1': 'Last hour', '24': 'Last 24 hours', '168': 'Last 7 days'}
KEY_ENDPOINTS = (
    ('POST', '/api/auth/send-otp/'),
    ('POST', '/api/auth/verify-otp/'),
    ('POST', '/api/auth/token/refresh/'),
    ('GET', '/api/orders/delivery-zones/'),
    ('POST', '/api/orders/delivery-area/check/'),
    ('GET', '/api/orders/locations/'),
    ('POST', '/api/orders/locations/'),
    ('POST', '/shop/locations/'),
    ('GET', '/api/vendors/'),
    ('GET', '/api/products/'),
    ('GET', '/api/orders/ordering-window/'),
    ('POST', '/api/orders/delivery-quote/'),
    ('GET', '/api/orders/'),
    ('POST', '/api/orders/create/'),
    ('POST', '/api/orders/'),
    ('POST', '/shop/orders/create/'),
    ('GET', '/api/riders/jobs/'),
    ('GET', '/api/riders/sessions/'),
)
ADDRESS_EVENT_ROUTE = 'api/monitoring/address-event/'
ADDRESS_CHECK = Q(route='api/orders/delivery-area/check/', method='POST')
ADDRESS_SAVE = (
    Q(route__startswith='api/orders/locations/') | Q(route__startswith='shop/locations')
) & Q(method__in=('POST', 'PUT', 'PATCH'))
OTP_REASONS = {
    'account_started': 'Account created, name needed', 'name_required': 'Name still needed',
    'sms_accepted': 'SMS accepted by provider', 'sms_unconfirmed': 'SMS status unconfirmed',
    'sms_failed': 'SMS sending failed', 'admin_code': 'Admin-only OTP issued',
}


def signup_counts(since):
    customers = CustomUser.objects.filter(role='customer', date_joined__gte=since).annotate(
        has_address=Exists(OrderLocation.objects.filter(user_id=OuterRef('pk'), is_system_defined=False)),
        has_order=Exists(Order.objects.filter(user_id=OuterRef('pk'))),
    )
    verified = Q(first_otp_login_at__isnull=False)
    counts = customers.aggregate(
        opened=Count('pk'), named=Count('pk', filter=Q(name__isnull=False) & ~Q(name='')),
        verified=Count('pk', filter=verified),
        saved_address=Count('pk', filter=verified & Q(has_address=True)),
        ordered=Count('pk', filter=verified & Q(has_address=True, has_order=True)),
    )
    return zip(('Account created', 'Name entered', 'OTP verified', 'Address saved', 'Saved an address and ordered'), counts.values())


def endpoint_rows(requests):
    endpoints = {(method, resolve(path).route): path for method, path in KEY_ENDPOINTS}
    rows = list(requests.values('method', 'route').annotate(
        total=Count('pk'), client_errors=Count('pk', filter=Q(status__range=(400, 499))),
        server_errors=Count('pk', filter=Q(status__gte=500)), average_ms=Avg('duration_ms'),
    ).order_by('-server_errors', '-client_errors', 'route', 'method'))
    has_traffic = bool(rows)
    for row in rows:
        row['path'] = endpoints.pop((row['method'], row['route']), '/' + row['route'])
    rows.extend(
        {'method': method, 'route': route, 'path': path, 'total': 0, 'client_errors': 0,
         'server_errors': 0, 'average_ms': None}
        for (method, route), path in endpoints.items()
    )
    return rows, has_traffic


def dashboard(request):
    if not request.user.is_superuser:
        raise PermissionDenied
    period = request.GET.get('period', '24')
    if period not in PERIODS:
        period = '24'
    client = request.GET.get('client', '')
    if client not in ApiRequest.Client.values:
        client = ''
    since = timezone.now() - timedelta(hours=int(period))
    requests = ApiRequest.objects.filter(created_at__gte=since)
    if client:
        requests = requests.filter(client=client)

    address_events = requests.filter(route=ADDRESS_EVENT_ROUTE, status=204)
    events = dict(address_events.values('reason').annotate(total=Count('pk')).values_list('reason', 'total'))
    requests = requests.exclude(route=ADDRESS_EVENT_ROUTE)
    address_requests = requests.filter(ADDRESS_CHECK | ADDRESS_SAVE)
    address_totals = address_requests.aggregate(
        covered=Count('pk', filter=ADDRESS_CHECK & Q(status=200)),
        outside=Count('pk', filter=ADDRESS_CHECK & Q(reason='out_of_delivery_area')),
        uncertain=Count('pk', filter=ADDRESS_CHECK & Q(reason='delivery_location_uncertain')),
        check_failed=Count('pk', filter=ADDRESS_CHECK & Q(status__gte=400)
                           & ~Q(reason__in=('out_of_delivery_area', 'delivery_location_uncertain'))),
        saved=Count('pk', filter=ADDRESS_SAVE & Q(status__range=(200, 299))),
        save_failed=Count('pk', filter=ADDRESS_SAVE & Q(status__gte=400)),
        outside_at_save=Count('pk', filter=ADDRESS_SAVE & Q(reason='out_of_delivery_area')),
    )
    address_steps = [(label, events.get(code, 0)) for code, label in ADDRESS_STEP_LABELS.items()]
    address_steps += [
        ('Inside the delivery area', address_totals['covered']),
        ('Address saves or updates accepted', address_totals['saved']),
    ]
    address_issues = [(label, events.get(code, 0)) for code, label in ADDRESS_ISSUE_LABELS.items()]
    address_issues += [
        ('Outside the marked delivery area', address_totals['outside']),
        ('Too close to the boundary to confirm', address_totals['uncertain']),
        ('Other delivery coverage API failures', address_totals['check_failed']),
        ('Address save rejected as outside the area', address_totals['outside_at_save']),
        ('All address save API failures', address_totals['save_failed']),
    ]
    otp = dict(requests.filter(route='api/auth/send-otp/', reason__in=OTP_REASONS)
               .values('reason').annotate(total=Count('pk')).values_list('reason', 'total'))
    endpoints, has_traffic = endpoint_rows(requests)
    latest_api_request = None
    if not has_traffic:
        latest_api_request = (ApiRequest.objects.exclude(route=ADDRESS_EVENT_ROUTE)
                              .order_by('-created_at').values_list('created_at', flat=True).first())
    failures = requests.filter(status__gte=400)
    address_only = request.GET.get('scope') == 'address'
    if address_only:
        device_issues = address_events.filter(reason__in=ADDRESS_ISSUE_LABELS)
        failures = address_requests.filter(status__gte=400) | device_issues
    route_filter = request.GET.get('endpoint', '')
    selected = next((row for row in endpoints if f"{row['method']} {row['route']}" == route_filter), None) if not address_only else None
    if selected:
        failures = failures.filter(method=selected['method'], route=selected['route'])
    reasons = failures.values('reason', 'status').annotate(total=Count('pk')).order_by('-total', 'status', 'reason')[:12]
    return render(request, 'admin/api_monitoring.html', {
        **admin.site.each_context(request),
        'title': 'API monitoring', 'period': period, 'periods': PERIODS.items(),
        'client': client, 'clients': ApiRequest.Client.choices,
        'signups': list(signup_counts(since)),
        'address_steps': address_steps, 'address_issues': address_issues,
        'address_only': address_only,
        'otp': [(label, otp.get(code, 0)) for code, label in OTP_REASONS.items()],
        'endpoints': endpoints, 'selected': selected, 'reasons': reasons,
        'has_traffic': has_traffic, 'latest_api_request': latest_api_request,
        'failures': failures.order_by('-created_at', '-pk')[:30],
    })
