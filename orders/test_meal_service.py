from datetime import datetime, time
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo
from rest_framework.test import APIClient
from .test_fixtures import OrderFixtures
from .models import Order, OrderItem, OrderingWindow
from .ordering_window import current_ordering_window
from .cancellation_policy import POLICY_VERSION, cancel_order
from products.models import Product, Featured
from products.serializers import ProductSerializer


def clock(day, hour, minute=0):
    return datetime(2026, 11, day, hour, minute, tzinfo=ZoneInfo('Asia/Colombo'))


class MealServiceTests(OrderFixtures):
    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.customer)
        self.vendor.is_pickup_only = True
        self.vendor.save(update_fields=['is_pickup_only'])
        self.product.meal = 'all'
        self.product.stock_quantity = 5
        self.product.save()

    def place(self, meal, at, quantity=1, **extra):
        with patch('orders.ordering_window.timezone.now', return_value=at):
            return self.client.post('/api/orders/create/', {
                'meal': meal, 'vendor': self.vendor.pk,
                'items': [{'product': self.product.pk, 'quantity': quantity}],
                'policy_version': POLICY_VERSION, 'policy_language': 'en', **extra,
            }, format='json')

    def remaining(self, meal, at):
        with patch('orders.ordering_window.timezone.now', return_value=at):
            return ProductSerializer(self.product, context={'meal': meal}).data['stock_quantity']

    def test_breakfast_orders_before_and_after_midnight_share_delivery_day(self):
        for at in [clock(21, 20), clock(22, 4)]:
            response = self.place('breakfast', at, 2)
            self.assertEqual(response.status_code, 201, response.data)
            self.assertEqual(response.data['service_date'], '2026-11-22')
            self.assertIn('2026-11-22T06:00:00', response.data['delivery_window_start'])
        self.assertEqual(self.remaining('breakfast', clock(22, 4)), 1)
        self.assertEqual(self.place('breakfast', clock(22, 4), 2).status_code, 400)
        self.assertEqual(Order.objects.count(), 2)

    def test_all_meals_share_one_limit_across_the_delivery_day(self):
        self.assertEqual(self.place('breakfast', clock(21, 21), 3).status_code, 201)
        self.assertEqual(self.remaining('lunch', clock(22, 10)), 2)
        self.assertEqual(self.place('lunch', clock(22, 10), 2).status_code, 201)
        self.assertEqual(self.remaining('dinner', clock(22, 14)), 0)
        self.assertEqual(self.place('dinner', clock(22, 14)).status_code, 400)
        self.assertEqual(self.remaining('breakfast', clock(22, 21)), 5)

    def test_specific_meals_and_all_meals_appear_in_their_catalogue_only(self):
        breakfast = Product.objects.create(vendor=self.vendor, name='Breakfast only', price=100, meal='breakfast', stock_quantity=3)
        for meal in ['breakfast', 'lunch', 'dinner']:
            response = self.client.get(f'/api/vendors/{self.vendor.pk}/?meal={meal}')
            ids = [product['id'] for product in response.data['products']]
            self.assertIn(self.product.pk, ids)
            self.assertEqual(breakfast.pk in ids, meal == 'breakfast')
        self.product.meal = 'breakfast'
        self.product.save()
        self.assertEqual(self.place('lunch', clock(22, 10)).status_code, 400)
        self.assertFalse(Order.objects.exists())

    def test_each_meal_has_its_own_editable_window_and_cutoff(self):
        for meal, at in [('breakfast', clock(22, 5)), ('lunch', clock(22, 13)), ('dinner', clock(22, 17))]:
            response = self.place(meal, at)
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.data['code'], 'ordering_closed')
        OrderingWindow.objects.filter(meal='lunch').update(closes_at=time(15), delivery_starts_at=time(16), delivery_ends_at=time(17))
        response = self.place('lunch', clock(22, 14))
        self.assertEqual(response.status_code, 201, response.data)
        self.assertIn('T16:00:00', response.data['delivery_window_start'])
        OrderingWindow.objects.filter(meal='lunch').update(delivery_starts_at=time(18))
        order = Order.objects.get(pk=response.data['id'])
        self.assertEqual(order.delivery_window_start.hour, 10)  # UTC storage: 16:00 Sri Lanka

    def test_pausing_breakfast_does_not_pause_lunch(self):
        OrderingWindow.objects.filter(meal='breakfast').update(enabled=False)
        self.assertEqual(self.place('breakfast', clock(22, 4)).status_code, 400)
        self.assertEqual(self.place('lunch', clock(22, 10)).status_code, 201)

    def test_pending_cancellation_restores_capacity_but_prepared_food_does_not(self):
        response = self.place('lunch', clock(22, 10), 5)
        order = Order.objects.get(pk=response.data['id'])
        self.assertEqual(self.remaining('lunch', clock(22, 10)), 0)
        cancel_order(order.pk, actor=self.customer)
        self.assertEqual(self.remaining('lunch', clock(22, 10)), 5)
        response = self.place('lunch', clock(22, 10), 5)
        order = Order.objects.get(pk=response.data['id'])
        order.status = 'preparing'
        order.save()
        cancel_order(order.pk, actor=self.customer, accept_charge=True)
        self.assertEqual(self.remaining('lunch', clock(22, 10)), 0)

    def test_duplicate_product_lines_cannot_bypass_daily_capacity(self):
        with patch('orders.ordering_window.timezone.now', return_value=clock(22, 10)):
            response = self.client.post('/api/orders/create/', {'meal': 'lunch', 'vendor': self.vendor.pk,
                'items': [{'product': self.product.pk, 'quantity': 3}] * 2,
                'policy_version': POLICY_VERSION, 'policy_language': 'en'}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Order.objects.exists())
        self.assertFalse(OrderItem.objects.exists())

    def test_discounted_price_is_used_in_quote_order_and_purchase_snapshot(self):
        self.product.promotion = Decimal('250.00')
        self.product.save()
        with patch('orders.ordering_window.timezone.now', return_value=clock(22, 10)):
            response = self.client.post('/api/orders/delivery-quote/', {'meal': 'lunch',
                'orders': [{'vendor': self.vendor.pk, 'items': [{'product': self.product.pk, 'quantity': 2}]}]}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['subtotal'], '500.00')
        product = response.data['quotes'][0]['items'][0]['product']
        self.assertEqual(product['promotion_savings'], '70.00')
        self.assertTrue(product['promotion_active'])
        response = self.place('lunch', clock(22, 10), 2, expected_total_amount='500.00')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(OrderItem.objects.get(order_id=response.data['id']).price_at_purchase, Decimal('250.00'))
        self.product.promotion = None
        self.product.save()
        self.assertFalse(ProductSerializer(self.product).data['promotion_active'])
        response = self.place('lunch', clock(22, 10), expected_total_amount='250.00')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Order.objects.count(), 1)

    def test_bad_promotions_are_rejected_and_zero_price_is_supported(self):
        for price in ['320.00', '400.00', '-1.00']:
            serializer = ProductSerializer(self.product, data={'promotion': price}, partial=True)
            self.assertFalse(serializer.is_valid(), price)
        serializer = ProductSerializer(self.product, data={'promotion': '0.00'}, partial=True)
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_promotion_filter_and_featured_activity(self):
        self.product.promotion = Decimal('250.00')
        self.product.save()
        response = self.client.get('/api/products/?meal=lunch&promotions=true')
        self.assertEqual([item['id'] for item in response.data], [self.product.pk])
        Featured.objects.create(topic='Active launch offer', image='featured_images/test.png')
        Featured.objects.create(topic='Disabled ad', image='featured_images/test.png', is_active=False)
        response = self.client.get('/api/products/featured/')
        self.assertEqual([item['topic'] for item in response.data], ['Active launch offer'])

    def test_old_delivery_day_and_invalid_meal_are_rejected_without_reservations(self):
        response = self.place('lunch', clock(22, 10), expected_service_date='2026-11-21')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], 'service_date_changed')
        self.assertEqual(self.client.get('/api/orders/ordering-window/?meal=invalid').status_code, 400)
        self.assertFalse(Order.objects.exists())

    def test_public_schedule_includes_all_meals_and_previous_evening_label(self):
        with patch('orders.ordering_window.timezone.now', return_value=clock(21, 21)):
            response = self.client.get('/api/orders/ordering-window/?meal=breakfast')
        self.assertEqual(response.data['meal'], 'breakfast')
        self.assertEqual(len(response.data['meals']), 3)
        self.assertTrue(response.data['overnight_ordering'])
        self.assertEqual(response.data['service_date'], '2026-11-22')
