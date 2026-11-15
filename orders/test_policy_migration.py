from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from .models import Order, OrderItem, OrderPaymentDue
from .test_fixtures import ORDER_TIME


class OrderPolicyMigrationTests(TransactionTestCase):
    before = [('orders', '0009_ordering_window')]

    def setUp(self):
        executor = MigrationExecutor(connection)
        self.latest = executor.loader.graph.leaf_nodes()
        executor.migrate(self.before)
        historical = executor.loader.project_state(self.before).apps
        User = historical.get_model('users', 'CustomUser')
        self.user = User.objects.create(phone_number='0778100001', name='Existing customer')
        owner = User.objects.create(phone_number='0778100002', role='owner')
        vendor = historical.get_model('vendors', 'Vendor').objects.create(owner=owner, shop_name='Existing kitchen', lat=5.94, lng=80.58)
        product = historical.get_model('products', 'Product').objects.create(vendor=vendor, name='Existing meal', price='320.00', stock_quantity=50)
        self.order = historical.get_model('orders', 'Order').objects.create(
            user=self.user, vendor=vendor, status='preparing', total_amount='350.00', delivery_fee='30.00',
            delivery_code='2611010042', created_at=ORDER_TIME,
        )
        historical.get_model('orders', 'OrderItem').objects.create(order=self.order, product=product, quantity=1, price_at_purchase='320.00')
        self.cancelled = historical.get_model('orders', 'Order').objects.create(
            user=self.user, vendor=vendor, status='cancelled', total_amount='350.00', delivery_fee='30.00',
            delivery_code='2611010043', created_at=ORDER_TIME,
        )
        with connection.cursor() as cursor:
            self.existing_indexes = {
                name for name, details in connection.introspection.get_constraints(cursor, 'orders_order').items()
                if details['index']
            }
        MigrationExecutor(connection).migrate(self.latest)

    def tearDown(self):
        MigrationExecutor(connection).migrate(self.latest)

    def test_policy_migration_preserves_orders_items_prices_codes_and_existing_cancellations(self):
        order = Order.objects.get(pk=self.order.pk)
        self.assertEqual(order.total_amount, Decimal('350.00'))
        self.assertEqual(order.delivery_fee, Decimal('30.00'))
        self.assertEqual(order.delivery_code, '2611010042')
        self.assertEqual(order.created_at, ORDER_TIME)
        self.assertEqual(order.status, 'preparing')
        self.assertEqual(OrderItem.objects.get(order=order).price_at_purchase, Decimal('320.00'))
        self.assertEqual(order.policy_version, '')
        self.assertIsNone(order.policy_accepted_at)
        self.assertEqual(Order.objects.get(pk=self.cancelled.pk).status, 'cancelled')
        self.assertFalse(OrderPaymentDue.objects.exists())
        with connection.cursor() as cursor:
            current_indexes = connection.introspection.get_constraints(cursor, 'orders_order')
        self.assertTrue(self.existing_indexes.issubset(current_indexes))

    def test_rollback_cannot_erase_customer_payment_records(self):
        due = OrderPaymentDue.objects.create(order_id=self.order.pk, user_id=self.user.pk, amount='350.00', reason='customer_cancelled')
        with self.assertRaisesMessage(RuntimeError, 'Customer payment records exist'):
            MigrationExecutor(connection).migrate(self.before)
        self.assertEqual(OrderPaymentDue.objects.get(pk=due.pk).amount, Decimal('350.00'))
        self.assertIsNone(OrderPaymentDue.objects.get(pk=due.pk).settled_at)
