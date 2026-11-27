from datetime import time
from decimal import Decimal

from django.conf import settings
from django.contrib.gis.db import models
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import IntegrityError, router, transaction
from django.utils import timezone

from core.locations import SpatialLocationMixin
from .services.delivery_codes import generate_delivery_code
from .services.identities import generate_location_identity
from products.meals import MEAL_CHOICES


DISTRICT_CHOICES = [('Matara', 'Matara')]


class OrderingWindow(models.Model):
    """Platform-wide daily schedule for a meal, in Sri Lankan local time."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    meal = models.CharField(max_length=10, choices=MEAL_CHOICES, default='dinner', unique=True)
    enabled = models.BooleanField(
        default=True, help_text='Uncheck to temporarily stop accepting new orders.',
    )
    opens_at = models.TimeField(
        default=time(12), null=True, blank=True, help_text='Daily opening time in Asia/Colombo (Sri Lanka).',
    )
    closes_at = models.TimeField(
        default=time(17), null=True, blank=True,
        help_text='Orders stop at this time. An earlier closing time means the following day.',
    )
    delivery_starts_at = models.TimeField(default=time(18), null=True, blank=True)
    delivery_ends_at = models.TimeField(default=time(19), null=True, blank=True)

    class Meta:
        verbose_name = 'Ordering window'
        verbose_name_plural = 'Meal ordering windows'
        constraints = [
            models.CheckConstraint(
                condition=~models.Q(opens_at=models.F('closes_at')),
                name='ordering_window_distinct_times',
            ),
            models.CheckConstraint(condition=~models.Q(delivery_starts_at=models.F('delivery_ends_at')), name='meal_delivery_distinct_times'),
            models.CheckConstraint(condition=models.Q(enabled=False) | (
                models.Q(opens_at__isnull=False, closes_at__isnull=False,
                         delivery_starts_at__isnull=False, delivery_ends_at__isnull=False)), name='enabled_meal_has_schedule'),
        ]

    def clean(self):
        super().clean()
        if self.opens_at is not None and self.opens_at == self.closes_at:
            raise ValidationError({'closes_at': 'Opening and closing times must be different.'})
        if self.delivery_starts_at is not None and self.delivery_starts_at == self.delivery_ends_at:
            raise ValidationError({'delivery_ends_at': 'Delivery start and end times must be different.'})
        if self.enabled and any(value is None for value in (self.opens_at, self.closes_at, self.delivery_starts_at, self.delivery_ends_at)):
            raise ValidationError('Configure all four times before enabling this meal.')

    def __str__(self):
        return f'{self.get_meal_display()} window (Sri Lanka)'


class DeliveryZone(models.Model):
    name = models.CharField(max_length=100)
    district = models.CharField(max_length=50, choices=DISTRICT_CHOICES, default='Matara')
    polygon = models.PolygonField(help_text='Draw the delivery zone on the map')
    is_active = models.BooleanField(default=True)
    is_primary = models.BooleanField(default=False)

    def clean(self):
        super().clean()
        polygon = self.polygon
        if polygon is not None and (polygon.empty or not polygon.valid or polygon.area == 0):
            raise ValidationError({
                'polygon': 'Draw a delivery area with a boundary that does not cross itself.'
            })

    def __str__(self):
        return self.name


class DeliveryDistanceTier(models.Model):
    grid_distance = models.PositiveIntegerField(
        unique=True, help_text='H3 grid distance (0 for same tile, 1 for adjacent, etc.)',
    )
    delivery_fee = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal('0.00'))])
    minimum_delivery_charge_per_parcel = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal('0.00'))],
        help_text='Minimum delivery charge for each individual meal delivered to this tier. Set this before enabling delivery quotes.',
    )

    def clean(self):
        super().clean()
        if (self.minimum_delivery_charge_per_parcel is not None and self.delivery_fee is not None
                and self.minimum_delivery_charge_per_parcel > self.delivery_fee):
            raise ValidationError({'minimum_delivery_charge_per_parcel': "The minimum cannot exceed this tier's delivery fee."})

    def __str__(self):
        return f'Distance {self.grid_distance} (R{self.grid_distance + 1}) - Rs {self.delivery_fee}'


class OrderLocation(SpatialLocationMixin, models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name='locations', null=True, blank=True)
    name = models.CharField(max_length=255, help_text='e.g., University Canteen, My Boarding')
    district = models.CharField(max_length=50, choices=DISTRICT_CHOICES, blank=True, null=True)
    lat = models.FloatField(help_text='Latitude coordinate')
    lng = models.FloatField(help_text='Longitude coordinate')
    location_point = models.PointField(null=True, blank=True, geography=True)
    h3_index = models.CharField(max_length=15, blank=True, null=True, help_text='H3 spatial index (Resolution 8)')
    description = models.TextField(blank=True, null=True, help_text='Landmark or additional details')
    unique_identity = models.CharField(max_length=100, help_text='Two word sentence to identify location')
    is_system_defined = models.BooleanField(default=False)

    def save(self, *args, **kwargs):
        if not self.is_system_defined and len((self.unique_identity or '').split()) != 2:
            using = kwargs.get('using') or self._state.db or 'default'
            for _ in range(100):
                identity = generate_location_identity()
                if not type(self).objects.using(using).filter(unique_identity=identity).exclude(pk=self.pk).exists():
                    self.unique_identity = identity
                    if kwargs.get('update_fields') is not None:
                        kwargs['update_fields'] = set(kwargs['update_fields']) | {'unique_identity'}
                    break
            else:
                raise ValidationError('Could not allocate a location name. Please try again.')
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.name} ({self.unique_identity}) - {'System' if self.is_system_defined else 'User'}"


class Order(models.Model):
    CANCELLATION_CHOICES = (
        ('customer_cancelled', 'Customer cancellation'),
        ('no_show', 'Customer did not answer / no-show'),
        ('refused_delivery', 'Customer refused the meal'),
        ('operational', 'Kitchen / delivery cancellation (no customer charge)'),
    )
    STATUS_CHOICES = (
        ('pending', 'Pending'),
        ('preparing', 'Preparing'),
        ('out_for_delivery', 'Out for Delivery'),
        ('delivered', 'Delivered'),
        ('cancelled', 'Cancelled'),
    )

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='orders')
    meal = models.CharField(max_length=10, choices=MEAL_CHOICES, default='dinner')
    service_date = models.DateField(null=True, blank=True, editable=False)
    stock_reserved = models.BooleanField(default=False, editable=False)
    delivery_window_start = models.DateTimeField(null=True, blank=True, editable=False)
    delivery_window_end = models.DateTimeField(null=True, blank=True, editable=False)
    vendor = models.ForeignKey('vendors.Vendor', on_delete=models.CASCADE, related_name='orders')
    location = models.ForeignKey(OrderLocation, on_delete=models.SET_NULL, null=True)
    zone = models.ForeignKey(DeliveryZone, on_delete=models.SET_NULL,
                             null=True, blank=True, related_name='orders')
    rider = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                              null=True, blank=True, related_name='assigned_deliveries')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    total_amount = models.DecimalField(max_digits=10, decimal_places=2)
    delivery_fee = models.DecimalField(max_digits=10, decimal_places=2, default=0.00)
    delivery_code = models.CharField(max_length=10, editable=False, unique=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    dispatched_at = models.DateTimeField(null=True, blank=True, editable=False)
    cancellation_reason = models.CharField(max_length=32, choices=CANCELLATION_CHOICES, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True, editable=False)
    policy_version = models.CharField(max_length=16, blank=True, editable=False)
    policy_language = models.CharField(
        max_length=2, blank=True, choices=[('si', 'Sinhala'), ('en', 'English'), ('ta', 'Tamil')],
        editable=False,
    )
    policy_accepted_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=models.Q(delivery_code__regex=r'^[0-9]{10}$'),
            name='mealdrop_delivery_code_ten_digits',
        )]

    @property
    def delivery_pin(self):
        return self.delivery_code[-4:]

    def save(self, *args, **kwargs):
        if self.status == 'out_for_delivery' and self.dispatched_at is None:
            self.dispatched_at = timezone.now()
            if kwargs.get('update_fields') is not None:
                kwargs['update_fields'] = set(kwargs['update_fields']) | {'dispatched_at'}
        if not self._state.adding or self.delivery_code:
            return super().save(*args, **kwargs)
        using = kwargs.get('using') or router.db_for_write(type(self), instance=self)
        for _ in range(32):
            self.delivery_code = generate_delivery_code(created_at=self.created_at, using=using)
            try:
                with transaction.atomic(using=using):
                    return super().save(*args, **kwargs)
            except IntegrityError:
                if not type(self).objects.using(using).filter(delivery_code=self.delivery_code).exists():
                    raise
        self.delivery_code = ''
        raise ValidationError('Could not allocate a delivery code. Please try placing the order again.')

    def __str__(self):
        return f'Order {self.id} - {self.vendor.shop_name} - {self.status}'


class OrderPaymentDue(models.Model):
    """A frozen full-order charge, cleared only when staff confirms payment."""

    order = models.OneToOneField(Order, on_delete=models.PROTECT, related_name='payment_due')
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='outstanding_payments',
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    reason = models.CharField(max_length=32, choices=Order.CANCELLATION_CHOICES)
    details = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now, editable=False)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='recorded_customer_charges', editable=False,
    )
    settled_at = models.DateTimeField(null=True, blank=True, editable=False)
    settled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='confirmed_customer_payments', editable=False,
    )
    settlement_note = models.TextField(blank=True, editable=False)

    class Meta:
        verbose_name = 'Customer outstanding payment'
        verbose_name_plural = 'Customer outstanding payments'
        permissions = [('settle_orderpaymentdue', 'Can confirm customer outstanding payments')]
        constraints = [models.CheckConstraint(
            condition=models.Q(amount__gt=0), name='customer_payment_due_positive',
        )]
        indexes = [models.Index(fields=['user', 'settled_at'], name='customer_unpaid_balance_idx')]

    def __str__(self):
        return f'Order {self.order_id} · Rs {self.amount} · {"Paid" if self.settled_at else "Outstanding"}'


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey('products.Product', on_delete=models.SET_NULL, null=True)
    quantity = models.PositiveIntegerField()
    price_at_purchase = models.DecimalField(max_digits=10, decimal_places=2)

    def clean(self):
        super().clean()
        if self.order_id and self.product_id and self.order.vendor_id != self.product.vendor_id:
            raise ValidationError({'product': "The meal must belong to the order's kitchen."})

    def __str__(self):
        return f"{self.quantity} x {self.product.name if self.product else 'Deleted Product'}"
