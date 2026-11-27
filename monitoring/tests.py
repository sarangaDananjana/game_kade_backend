from datetime import timedelta
from unittest.mock import patch

from django.core.management import call_command
from django.db import DatabaseError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from orders.models import OrderLocation
from users.models import CustomUser, OTP

from .models import ApiRequest


@override_settings(API_MONITORING_ENABLED=True)
class ApiMonitoringTests(TestCase):
    def setUp(self):
        self.api = APIClient()
        self.customer = CustomUser.objects.create_user('0771000052', name='Customer')

    @patch('users.views.send_otp_sms', return_value=True)
    def test_otp_outcomes_and_first_successful_login(self, send_sms):
        phone = '0771000059'
        headers = {'HTTP_X_MEALDROP_APP': 'mealdrop', 'HTTP_X_MEALDROP_VERSION': '10'}
        start = self.api.post(reverse('send-otp'), {'phone_number': phone}, format='json', **headers)
        self.assertEqual(start.status_code, 201, start.data)
        sent = self.api.post(reverse('send-otp'), {'phone_number': phone, 'name': 'New customer'}, format='json', **headers)
        self.assertEqual(sent.status_code, 200, sent.data)
        customer = CustomUser.objects.get(phone_number=phone)
        code = OTP.objects.get(user=customer).otp_code
        verified = self.api.post(reverse('verify-otp'), {'phone_number': phone, 'otp_code': code}, format='json', **headers)
        self.assertEqual(verified.status_code, 200, verified.data)
        customer.refresh_from_db()
        self.assertIsNotNone(customer.first_otp_login_at)
        row = ApiRequest.objects.get(status=200, route='api/auth/verify-otp/')
        self.assertEqual(str(row.request_id), verified['X-Request-ID'])
        self.assertEqual((row.client, row.app_version), ('mealdrop', 10))
        self.assertEqual(list(ApiRequest.objects.filter(route='api/auth/send-otp/').order_by('pk').values_list('reason', flat=True)),
                         ['account_started', 'sms_accepted'])
        self.assertNotIn(phone, repr(list(ApiRequest.objects.values())))

    def test_private_dashboard_filters_apis_and_counts_client_steps(self):
        url = reverse('api-monitoring')
        self.assertEqual(self.client.get(url).status_code, 302)
        staff = CustomUser.objects.create_user('0771000053', is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(url).status_code, 403)

        self.api.force_authenticate(self.customer)
        event_url = reverse('address-monitoring-event')
        tagged = {'HTTP_X_MEALDROP_APP': 'gamekade', 'HTTP_X_MEALDROP_VERSION': '14'}
        self.assertEqual(self.api.post(event_url, {'event': 'precise_location_disabled'}, format='json', **tagged).status_code, 204)
        self.assertEqual(self.api.post(event_url, {'event': 'private and unrecognised payload'}, format='json').status_code, 400)
        self.api.get('/api/orders/123456/', **tagged)
        self.api.get('/api/orders/654321/', HTTP_X_MEALDROP_APP='mealdrop')
        self.customer.first_otp_login_at = timezone.now()
        self.customer.save(update_fields=['first_otp_login_at'])
        OrderLocation.objects.create(user=self.customer, name='Home', lat=5.94, lng=80.58, unique_identity='Door')

        admin = CustomUser.objects.create_superuser('0771000054')
        self.client.force_login(admin)
        page = self.client.get(url, {'client': 'gamekade', 'endpoint': 'GET api/orders/<int:pk>/'})
        self.assertContains(page, 'API monitoring')
        self.assertContains(page, 'Precise permission unavailable')
        self.assertNotContains(page, '123456')
        self.assertNotContains(page, 'private and unrecognised payload')
        self.assertEqual(dict(page.context['signups'])['Address saved'], 1)
        self.assertEqual(dict(page.context['address_issues'])['Precise permission unavailable (approximate only)'], 1)
        self.assertEqual(len(page.context['failures']), 1)
        self.assertEqual(page.context['failures'][0].route, 'api/orders/<int:pk>/')

        self.api.post('/shop/locations/', {'lat': 5.94, 'lng': 80.58}, format='json', **tagged)
        page = self.client.get(url, {'client': 'gamekade', 'scope': 'address'})
        self.assertContains(page, 'Address failures')
        self.assertEqual(dict(page.context['address_issues'])['All address save API failures'], 1)
        self.assertEqual({row.reason for row in page.context['failures']}, {'precise_location_disabled', 'validation_error'})

    def test_pruning_keeps_current_requests_and_write_failures_do_not_break_api(self):
        self.api.get('/api/orders/delivery-zones/')
        ApiRequest.objects.update(created_at=timezone.now() - timedelta(days=8))
        self.api.get('/api/orders/delivery-zones/')
        call_command('prune_api_monitoring', verbosity=0)
        self.assertEqual(ApiRequest.objects.count(), 1)
        with patch('monitoring.middleware.ApiRequest.objects.create', side_effect=DatabaseError):
            with self.assertLogs('monitoring.middleware', level='WARNING'):
                response = self.api.get('/api/orders/delivery-zones/')
                self.assertEqual(response.status_code, 200)
                self.assertNotIn('X-Request-ID', response)

    def test_dashboard_lists_endpoints_with_zero_requests_and_explains_empty_filters(self):
        admin = CustomUser.objects.create_superuser('0771000055')
        self.client.force_login(admin)
        dashboard = reverse('api-monitoring')
        page = self.client.get(dashboard, {'endpoint': 'POST api/orders/locations/'})
        self.assertContains(page, 'No API requests are stored yet.')
        self.assertContains(page, 'POST /api/auth/send-otp/')
        self.assertContains(page, 'POST /shop/locations/')
        self.assertEqual(page.context['selected']['total'], 0)
        self.assertIsNone(page.context['selected']['average_ms'])

        probe = self.api.get(reverse('delivery-zones-list'))
        page = self.client.get(dashboard, {'client': 'mealdrop'})
        self.assertContains(page, 'No API requests match these filters.')
        self.assertIsNotNone(page.context['latest_api_request'])
        page = self.client.get(dashboard, {'endpoint': 'GET api/orders/delivery-zones/'})
        self.assertEqual(page.context['selected']['total'], 1)
        self.assertEqual(sum(row['path'] == '/api/orders/delivery-zones/' for row in page.context['endpoints']), 1)
        self.assertTrue(ApiRequest.objects.filter(request_id=probe['X-Request-ID'], client='other').exists())
