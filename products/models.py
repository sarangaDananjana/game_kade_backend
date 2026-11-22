from django.db import models
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.utils import timezone
from decimal import Decimal
from .meals import PRODUCT_MEAL_CHOICES


class Product(models.Model):
    CATEGORY_CHOICES = (
        ('kottu', 'Kottu'),
        ('fried_rice', 'Fried Rice'),
        ('rice_curry', 'Rice & Curry'),
        ('short_eats', 'Short Eats'),
        ('beverages', 'Beverages'),
        ('dessert', 'Dessert'),
        ('other', 'Other'),
    )

    vendor = models.ForeignKey('vendors.Vendor', on_delete=models.CASCADE, related_name='products')
    name = models.CharField(max_length=255)
    category = models.CharField(
        max_length=50, choices=CATEGORY_CHOICES, default='other')
    description = models.TextField(blank=True, null=True)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    meal = models.CharField(max_length=10, choices=PRODUCT_MEAL_CHOICES, default='dinner')
    promotion = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(Decimal('0.00'))],
        help_text='Discounted selling price. Leave blank for the normal price.')
    image = models.ImageField(
        upload_to='product_images/', blank=True, null=True)
    stock_quantity = models.PositiveIntegerField(default=0,
        help_text='Maximum packets per day. An All meals product shares this limit across breakfast, lunch, and dinner.')
    is_available = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def promotion_is_active(self, at=None):
        at = at or timezone.now()
        return (self.promotion is not None and Decimal('0.00') <= Decimal(self.promotion) < Decimal(self.price))

    def selling_price(self, at=None):
        return Decimal(self.promotion) if self.promotion_is_active(at) else Decimal(self.price)

    def clean(self):
        super().clean()
        if self.promotion is not None and (self.promotion < 0 or self.promotion >= self.price):
            raise ValidationError({'promotion': 'The promotion price must be nonnegative and lower than the normal price.'})

    def __str__(self):
        return f"{self.name} - {self.vendor.shop_name}"


class Featured(models.Model):
    topic = models.CharField(max_length=255)
    description = models.TextField(blank=True, null=True)
    image = models.ImageField(upload_to='featured_images/')
    is_active = models.BooleanField(default=True)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    priority = models.PositiveIntegerField(default=0, help_text='Higher priority ads appear first.')
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.topic}"
