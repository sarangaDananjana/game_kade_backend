from decimal import Decimal

from rest_framework import serializers

from .models import Featured, Product
from vendors.permissions import is_platform_admin
from django.utils import timezone
from .meals import validate_meal
from .inventory import stock_counts, remaining_stock


class ProductListSerializer(serializers.ListSerializer):
    def to_representation(self, data):
        products = list(data.all() if hasattr(data, 'all') else data)
        self.context['stock_counts'] = stock_counts(products, self.child.selected_meal())
        return super().to_representation(products)


class ProductSerializer(serializers.ModelSerializer):
    price = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal('0.00'))
    daily_capacity = serializers.IntegerField(source='stock_quantity', read_only=True)
    effective_price = serializers.SerializerMethodField()
    promotion_active = serializers.SerializerMethodField()
    promotion_savings = serializers.SerializerMethodField()

    class Meta:
        model = Product
        fields = ['id', 'vendor', 'name', 'category', 'description', 'price', 'image',
                  'stock_quantity', 'daily_capacity', 'meal', 'promotion', 'effective_price', 'promotion_active', 'promotion_savings',
                  'is_available', 'created_at']
        read_only_fields = ['created_at']
        list_serializer_class = ProductListSerializer

    def selected_meal(self):
        request = self.context.get('request')
        return validate_meal(self.context.get('meal') or (request.query_params.get('meal', 'dinner') if request else 'dinner'))

    def pricing_at(self):
        return self.context.setdefault('pricing_at', timezone.now())

    def get_effective_price(self, obj):
        return format(obj.selling_price(self.pricing_at()), '.2f')

    def get_promotion_active(self, obj):
        return obj.promotion_is_active(self.pricing_at())

    def get_promotion_savings(self, obj):
        return format(Decimal(obj.price) - obj.selling_price(self.pricing_at()), '.2f')

    def to_representation(self, obj):
        data = super().to_representation(obj)
        counts = self.context.get('stock_counts')
        if counts is None:
            counts = stock_counts([obj], self.selected_meal())
        data['stock_quantity'] = remaining_stock(obj, counts)
        return data

    def validate(self, attrs):
        price = Decimal(attrs.get('price', getattr(self.instance, 'price', Decimal('0.00'))))
        promotion = attrs.get('promotion', getattr(self.instance, 'promotion', None))
        if promotion is not None and (promotion < 0 or promotion >= price):
            raise serializers.ValidationError({'promotion': 'The promotion price must be nonnegative and lower than the normal price.'})
        return attrs

    def validate_vendor(self, vendor):
        request = self.context.get('request')
        if request and request.method not in ('GET', 'HEAD', 'OPTIONS'):
            if not is_platform_admin(request.user) and vendor.owner_id != request.user.pk:
                raise serializers.ValidationError('You can manage meals only for your own kitchen.')
        return vendor


class FeaturedSerializer(serializers.ModelSerializer):
    class Meta:
        model = Featured
        fields = '__all__'
