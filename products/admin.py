from django.contrib import admin
from .models import Product, Featured


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    # 'category' added to display columns and the right-side filter sidebar
    list_display = ('name', 'vendor', 'meal', 'category', 'price', 'promotion',
                    'stock_quantity', 'packets_left', 'is_available', 'created_at')
    list_filter = ('vendor', 'meal', 'category', 'is_available', 'created_at')
    search_fields = ('name', 'description', 'vendor__shop_name')
    # Allows quick editing from the list view
    list_editable = ('meal', 'price', 'promotion', 'stock_quantity', 'is_available')
    readonly_fields = ('packets_left',)

    @admin.display(description='Packets left for service day')
    def packets_left(self, obj):
        if obj.pk is None:
            return 'Set the daily capacity and save this product.'
        from .inventory import stock_counts, remaining_stock
        meal = obj.meal if obj.meal != 'all' else 'dinner'
        return remaining_stock(obj, stock_counts([obj], meal))


@admin.register(Featured)
class FeaturedAdmin(admin.ModelAdmin):
    list_display = ('topic', 'is_active', 'priority', 'starts_at', 'ends_at', 'created_at')
    list_filter = ('is_active', 'created_at')
    search_fields = ('topic', 'description')
    list_editable = ('is_active',)
