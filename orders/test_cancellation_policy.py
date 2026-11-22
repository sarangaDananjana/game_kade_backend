from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth.models import Permission
from django.db.models.deletion import ProtectedError
from django.test import RequestFactory
from rest_framework.test import APIClient

from users.models import CustomUser, OTP
from .cancellation_policy import (
    AccountBlocked, POLICY_VERSION, account_status, cancel_order, settle_payment,
)
from .models import Order, OrderPaymentDue
from .serializers import OrderSerializer
from .test_fixtures import OrderFixtures
from .test_fixtures import ORDER_TIME


class CancellationPolicyTests(OrderFixtures):
    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.customer)
        self.staff = CustomUser.objects.create_user('0771000010', role='admin', is_staff=True)
        self.vendor.is_pickup_only = True
        self.vendor.save(update_fields=['is_pickup_only'])

    def payload(self, language='si'):
        return {
            'vendor': self.vendor.pk, 'items': [{'product': self.product.pk, 'quantity': 1}],
            'policy_version': POLICY_VERSION, 'policy_language': language,
        }

    def checkout(self, payload=None, path='/api/orders/create/'):
        with patch('orders.ordering_window.timezone.now', return_value=ORDER_TIME):
            return self.client.post(path, self.payload() if payload is None else payload, format='json')

    def charge(self, **changes):
        order = self.make_order(status='preparing', **changes)
        return cancel_order(order.pk, actor=self.customer, accept_charge=True)

    def test_pending_cancellation_is_free_on_both_api_paths_and_customer_can_order_again(self):
        for path in ['/api/orders/', '/shop/orders/']:
            order = self.make_order(status='pending')
            response = self.client.patch(f'{path}{order.pk}/', {'status': 'cancelled'}, format='json')
            self.assertEqual(response.status_code, 200, response.data)
            self.assertIs(response.data['account_status']['ordering_blocked'], False)
            self.assertEqual(response.data['account_status']['outstanding_amount'], '0.00')
            self.assertFalse(OrderPaymentDue.objects.exists())
        self.assertEqual(self.checkout().status_code, 201)

    def test_preparing_and_out_for_delivery_cancellations_charge_full_frozen_total(self):
        for stage in ['preparing', 'out_for_delivery']:
            order = self.make_order(status=stage)
            response = self.client.patch(f'/api/orders/{order.pk}/', {
                'status': 'cancelled', 'total_amount': '1.00', 'delivery_fee': '0.00',
                'expected_status': stage, 'accept_charge': True,
            }, format='json')
            self.assertEqual(response.status_code, 200, response.data)
            state = response.data['account_status']
            self.assertIs(state['ordering_blocked'], True)
            self.assertEqual(state['outstanding_amount'], '350.00')
            self.assertEqual(state['outstanding_orders'][0]['order_id'], order.pk)
            self.assertEqual(state['support_phone'], '0721992125')
            due = OrderPaymentDue.objects.get(order=order)
            self.assertEqual(due.amount, Decimal('350.00'))
            self.assertEqual(due.user_id, self.customer.pk)
            settle_payment(due.pk, actor=self.staff, amount=due.amount, note='Cash received')

    def test_no_show_and_refused_meal_are_recorded_only_by_the_assigned_rider(self):
        for reason in ['no_show', 'refused_delivery']:
            order = self.make_order(status='out_for_delivery')
            url = f'/shop/rider/orders/{order.pk}/'
            self.client.force_authenticate(self.other_rider)
            self.assertEqual(self.client.patch(url, {'status': 'cancelled', 'reason': reason}, format='json').status_code, 404)
            self.client.force_authenticate(self.rider)
            response = self.client.patch(url, {'status': 'cancelled', 'reason': reason, 'details': 'Called three times at the entrance'}, format='json')
            self.assertEqual(response.status_code, 200, response.data)
            repeated = self.client.patch(url, {'status': 'cancelled', 'reason': reason}, format='json')
            self.assertEqual(repeated.status_code, 200, repeated.data)
            due = OrderPaymentDue.objects.get(order=order)
            self.assertEqual(due.reason, reason)
            self.assertEqual(due.recorded_by_id, self.rider.pk)
            self.assertEqual(due.details, 'Called three times at the entrance')
        self.assertEqual(OrderPaymentDue.objects.count(), 2)

    def test_rider_cannot_charge_a_pending_order_or_cancel_a_delivered_order(self):
        self.client.force_authenticate(self.rider)
        for stage in ['pending', 'delivered']:
            order = self.make_order(status=stage)
            response = self.client.patch(f'/api/orders/rider/orders/{order.pk}/', {'status': 'cancelled', 'reason': 'no_show'}, format='json')
            self.assertEqual(response.status_code, 400, response.data)
            order.refresh_from_db()
            self.assertEqual(order.status, stage)
        self.assertFalse(OrderPaymentDue.objects.exists())

    def test_operational_cancellation_does_not_charge_the_customer(self):
        order = self.make_order(status='out_for_delivery')
        cancel_order(order.pk, actor=self.staff, reason='operational')
        self.assertFalse(account_status(self.customer)['ordering_blocked'])
        self.assertFalse(OrderPaymentDue.objects.exists())

    def test_blocked_customer_cannot_use_app_apis_or_erase_the_debt(self):
        order = self.charge()
        for path in [
            '/api/orders/', '/shop/orders/', '/api/vendors/', '/shop/vendors/',
            '/api/products/', '/api/orders/locations/', '/shop/locations/',
            '/api/orders/ordering-window/', '/api/orders/delivery-zones/',
        ]:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 403, response.data)
                self.assertEqual(response.data['code'], 'account_blocked')
                self.assertIs(response.data['account_status']['ordering_blocked'], True)
        for path in ['/api/orders/', '/api/orders/create/', '/shop/orders/create/']:
            response = self.checkout(path=path)
            self.assertEqual(response.status_code, 403, response.data)
        self.assertEqual(self.client.post('/api/orders/delivery-quote/', {}, format='json').status_code, 403)
        self.assertEqual(self.client.put('/api/auth/profile/', {'name': 'Bypass'}, format='json').status_code, 403)
        self.assertEqual(self.client.delete('/api/auth/delete-account/').status_code, 403)
        self.assertEqual(self.client.delete(f'/api/orders/{order.pk}/').status_code, 403)
        self.assertEqual(self.client.get('/api/auth/profile/').status_code, 200)
        state = self.client.get('/api/auth/account-status/')
        self.assertEqual(state.status_code, 200)
        self.assertEqual(state['Cache-Control'], 'no-store')
        self.assertEqual(state.data['outstanding_amount'], '350.00')
        self.assertEqual(Order.objects.count(), 1)
        self.assertTrue(CustomUser.objects.filter(pk=self.customer.pk).exists())

    def test_blocked_customer_can_log_in_again_and_get_the_same_restriction(self):
        self.charge()
        self.client.force_authenticate(None)
        OTP.objects.create(user=self.customer, otp_code='123456')
        response = self.client.post('/api/auth/verify-otp/', {'phone_number': self.customer.phone_number, 'otp_code': '123456'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data['account_status']['ordering_blocked'])
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {response.data["access"]}')
        self.assertEqual(self.checkout().status_code, 403)

    def test_changing_account_role_does_not_bypass_an_outstanding_balance(self):
        self.charge()
        self.customer.role = 'owner'
        self.customer.save(update_fields=['role'])
        response = self.checkout()
        self.assertEqual(response.status_code, 403, response.data)
        self.assertEqual(response.data['account_status']['outstanding_amount'], '350.00')
        self.assertEqual(Order.objects.count(), 1)

    def test_only_authorized_staff_can_confirm_the_full_payment(self):
        order = self.charge()
        due = order.payment_due
        url = f'/api/orders/outstanding-payments/{due.pk}/settle/'
        ordinary_staff = CustomUser.objects.create_user('0771000011', is_staff=True)
        for user in [self.customer, self.rider, ordinary_staff]:
            self.client.force_authenticate(user)
            self.assertEqual(self.client.post(url, {'amount': '350.00', 'note': 'Paid'}, format='json').status_code, 403)
        self.client.force_authenticate(self.staff)
        partial = self.client.post(url, {'amount': '100.00', 'note': 'Part payment'}, format='json')
        self.assertEqual(partial.status_code, 400)
        self.assertEqual(partial.data['code'], 'full_payment_required')
        self.assertEqual(self.client.post(url, {'amount': '350.00', 'note': ' '}, format='json').status_code, 400)
        self.assertTrue(account_status(self.customer)['ordering_blocked'])
        response = self.client.post(url, {'amount': '350.00', 'note': 'Receipt 1042, cash received'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(response.data['account_status']['ordering_blocked'])
        settled_at = response.data['settled_at']
        repeated = self.client.post(url, {'amount': '350.00', 'note': 'Retried request'}, format='json')
        self.assertEqual(repeated.data['settled_at'], settled_at)
        due.refresh_from_db()
        self.assertEqual(due.settlement_note, 'Receipt 1042, cash received')
        self.assertEqual(due.settled_by_id, self.staff.pk)
        self.client.force_authenticate(self.customer)
        self.assertEqual(self.checkout().status_code, 201)

    def test_staff_with_the_specific_payment_permission_can_settle(self):
        order = self.charge()
        user = CustomUser.objects.create_user('0771000012', is_staff=True)
        user.user_permissions.add(Permission.objects.get(codename='settle_orderpaymentdue'))
        self.client.force_authenticate(user)
        response = self.client.post(f'/api/orders/outstanding-payments/{order.payment_due.pk}/settle/', {'amount': '350.00', 'note': 'Cash received'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)

    def test_all_outstanding_orders_must_be_paid_and_replays_do_not_recharge(self):
        first, second = self.charge(), self.charge()
        self.assertEqual(account_status(self.customer)['outstanding_amount'], '700.00')
        settle_payment(first.payment_due.pk, actor=self.staff, amount=Decimal('350.00'), note='First order paid')
        self.assertTrue(account_status(self.customer)['ordering_blocked'])
        self.assertEqual(account_status(self.customer)['outstanding_amount'], '350.00')
        settle_payment(second.payment_due.pk, actor=self.staff, amount=Decimal('350.00'), note='Second order paid')
        cancel_order(first.pk, actor=self.customer)
        self.assertFalse(account_status(self.customer)['ordering_blocked'])
        self.assertEqual(OrderPaymentDue.objects.count(), 2)

    def test_payment_history_is_protected_from_order_and_account_deletion(self):
        order = self.charge()
        with self.assertRaises(ProtectedError):
            order.delete()
        with self.assertRaises(ProtectedError):
            self.customer.delete()

    def test_customers_cannot_delete_even_free_orders(self):
        order = self.make_order(status='pending')
        self.assertEqual(self.client.delete(f'/api/orders/{order.pk}/').status_code, 405)
        self.assertTrue(Order.objects.filter(pk=order.pk).exists())

    def test_every_checkout_requires_current_policy_and_a_supported_language(self):
        missing = self.payload()
        missing.pop('policy_version')
        self.assertEqual(self.checkout(missing).data['code'], 'policy_acceptance_required')
        for field, value in [('policy_version', 'old'), ('policy_language', 'de')]:
            payload = self.payload()
            payload[field] = value
            self.assertEqual(self.checkout(payload).status_code, 400)
        self.assertFalse(Order.objects.exists())
        for language in ['si', 'en', 'ta']:
            payload = self.payload(language)
            payload['policy_accepted_at'] = '2000-01-01T00:00:00Z'
            response = self.checkout(payload)
            self.assertEqual(response.status_code, 201, response.data)
            order = Order.objects.get(pk=response.data['id'])
            self.assertEqual(order.policy_version, POLICY_VERSION)
            self.assertEqual(order.policy_language, language)
            self.assertGreater(order.policy_accepted_at.year, 2000)

    def test_charge_created_after_validation_still_blocks_serializer_save(self):
        serializer = OrderSerializer(data=self.payload(), context={'request': SimpleNamespace(user=self.customer)})
        serializer.is_valid(raise_exception=True)
        self.charge()
        with self.assertRaises(AccountBlocked):
            serializer.save(user=self.customer)
        self.assertEqual(Order.objects.count(), 1)

    def test_charge_write_failure_rolls_back_cancellation(self):
        order = self.make_order(status='preparing')
        with patch('orders.cancellation_policy.OrderPaymentDue.objects.get_or_create', side_effect=RuntimeError('database write failed')):
            with self.assertRaises(RuntimeError):
                cancel_order(order.pk, actor=self.customer, accept_charge=True)
        order.refresh_from_db()
        self.assertEqual(order.status, 'preparing')
        self.assertIsNone(order.cancelled_at)
        self.assertFalse(OrderPaymentDue.objects.exists())

    def test_historical_cancellations_need_a_verified_staff_reason_before_charging(self):
        order = self.make_order(status='cancelled')
        self.assertFalse(account_status(self.customer)['ordering_blocked'])
        cancel_order(order.pk, actor=self.staff, reason='no_show', details='Verified unpaid historical no-show')
        self.assertEqual(account_status(self.customer)['outstanding_amount'], '350.00')

    def test_admin_payment_action_restrictions_and_order_form_reason(self):
        from .admin import OrderAdminForm
        order = self.make_order(status='preparing')
        form = OrderAdminForm(instance=order, data={'status': 'cancelled'})
        self.assertFalse(form.is_valid())
        self.assertIn('cancellation_reason', form.errors)
        payment_admin = admin.site._registry[OrderPaymentDue]
        request = RequestFactory().get('/admin/orders/orderpaymentdue/')
        request.user = self.staff
        self.assertFalse(payment_admin.has_add_permission(request))
        self.assertFalse(payment_admin.has_delete_permission(request))
        self.assertTrue(payment_admin.has_settle_permission(request))

    def test_staff_can_record_cancellation_and_confirm_payment_through_django_admin(self):
        self.staff.is_superuser = True
        self.staff.save(update_fields=['is_superuser'])
        self.client.force_login(self.staff)
        order = self.make_order(status='preparing')
        response = self.client.post(f'/admin/orders/order/{order.pk}/change/', {
            'status': 'cancelled', 'cancellation_reason': 'customer_cancelled',
            'location': self.location.pk, 'zone': '', 'rider': self.rider.pk, '_save': 'Save',
            'items-TOTAL_FORMS': '0', 'items-INITIAL_FORMS': '0', 'items-MIN_NUM_FORMS': '0', 'items-MAX_NUM_FORMS': '1000',
        })
        self.assertEqual(response.status_code, 302, response.context_data['errors'] if response.status_code == 200 else None)
        order.refresh_from_db()
        self.assertEqual(order.status, 'cancelled')
        due = order.payment_due
        self.assertTrue(account_status(self.customer)['ordering_blocked'])
        action = self.client.post('/admin/orders/orderpaymentdue/', {
            'action': 'confirm_full_payment', '_selected_action': [due.pk], 'index': '0',
        })
        self.assertEqual(action.status_code, 302)
        due.refresh_from_db()
        self.assertIsNotNone(due.settled_at)
        self.assertEqual(due.settled_by_id, self.staff.pk)
        self.assertFalse(account_status(self.customer)['ordering_blocked'])

    def test_a_stale_free_cancellation_needs_fresh_confirmation_before_a_charge(self):
        order = self.make_order(status='preparing')
        response = self.client.patch(f'/api/orders/{order.pk}/', {
            'status': 'cancelled', 'expected_status': 'pending', 'accept_charge': False,
        }, format='json')
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual(response.data['code'], 'cancellation_status_changed')
        self.assertFalse(OrderPaymentDue.objects.exists())
        order.refresh_from_db()
        self.assertEqual(order.status, 'preparing')
        unconfirmed = self.client.patch(f'/api/orders/{order.pk}/', {'status': 'cancelled'}, format='json')
        self.assertEqual(unconfirmed.status_code, 409)
        self.assertFalse(OrderPaymentDue.objects.exists())
        confirmed = self.client.patch(f'/api/orders/{order.pk}/', {
            'status': 'cancelled', 'expected_status': 'preparing', 'accept_charge': True,
        }, format='json')
        self.assertEqual(confirmed.status_code, 200)
        self.assertEqual(OrderPaymentDue.objects.get(order=order).amount, Decimal('350.00'))
