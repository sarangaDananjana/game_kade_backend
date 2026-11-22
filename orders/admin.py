from django.contrib.gis import admin
from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import path
from django.core.serializers import serialize
from django.template.response import TemplateResponse
from .models import OrderLocation, Order, OrderItem, DeliveryZone, DeliveryDistanceTier, OrderingWindow, OrderPaymentDue
from .cancellation_policy import CancellationPolicyError, cancel_order, can_settle_payments, settle_payment


@admin.register(OrderingWindow)
class OrderingWindowAdmin(admin.ModelAdmin):
    list_display = ('__str__', 'enabled', 'opens_at', 'closes_at', 'delivery_starts_at', 'delivery_ends_at')
    fields = ('meal', 'enabled', 'opens_at', 'closes_at', 'delivery_starts_at', 'delivery_ends_at')
    list_editable = ('enabled', 'opens_at', 'closes_at', 'delivery_starts_at', 'delivery_ends_at')
    save_as = False

    def has_add_permission(self, request):
        return False

    def get_readonly_fields(self, request, obj=None):
        return ('meal',) if obj else ()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(OrderLocation)
class OrderLocationAdmin(admin.ModelAdmin):
    list_display = ('name', 'user', 'district', 'unique_identity', 'is_system_defined', 'h3_index')
    list_filter = ('is_system_defined', 'district')
    search_fields = ('name', 'description', 'unique_identity',
                     'user__phone_number', 'user__name')

# This allows you to see and edit the Order Items directly inside the Order page


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    readonly_fields = ('product', 'quantity', 'price_at_purchase')

    def has_add_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class OrderAdminForm(forms.ModelForm):
    class Meta:
        model = Order
        fields = '__all__'

    def clean(self):
        data = super().clean()
        if not self.instance.pk:
            return data
        previous = Order.objects.get(pk=self.instance.pk)
        new_status = data.get('status', previous.status)
        if previous.status in ('delivered', 'cancelled') and new_status != previous.status:
            raise ValidationError('Delivered and cancelled orders cannot be reopened.')
        if previous.status != 'cancelled' and new_status == 'cancelled':
            reason = data.get('cancellation_reason')
            if not reason:
                raise ValidationError({'cancellation_reason': 'Choose who cancelled or why delivery failed.'})
            if previous.status == 'pending' and reason in ('no_show', 'refused_delivery'):
                raise ValidationError({'cancellation_reason': 'Pending orders can be cancelled freely. Choose customer or operational cancellation.'})
        if previous.status == 'cancelled' and data.get('cancellation_reason') != previous.cancellation_reason:
            raise ValidationError({'cancellation_reason': 'Use the no-show action to record a verified historical no-show. Recorded cancellations cannot be rewritten.'})
        return data


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    form = OrderAdminForm
    list_display = ('id', 'vendor', 'user', 'meal', 'service_date', 'rider', 'status', 'total_amount', 'delivery_fee', 'created_at')
    list_filter = ('vendor', 'meal', 'status', 'service_date', 'created_at')
    search_fields = ('user__phone_number', 'user__name', 'vendor__shop_name', 'delivery_code')
    readonly_fields = ('meal', 'service_date', 'stock_reserved', 'delivery_window_start', 'delivery_window_end', 'delivery_code', 'created_at', 'dispatched_at', 'cancelled_at', 'policy_version', 'policy_language', 'policy_accepted_at')
    inlines = [OrderItemInline]
    actions = ['cancel_by_customer', 'mark_customer_no_show', 'mark_refused_delivery', 'cancel_operational']

    def has_add_permission(self, request):
        # New orders use checkout, which reserves stock and snapshots current prices.
        return False

    def get_readonly_fields(self, request, obj=None):
        return self.readonly_fields + (('user', 'vendor', 'total_amount', 'delivery_fee') if obj else ())

    @transaction.atomic
    def save_model(self, request, obj, form, change):
        if change:
            previous = Order.objects.get(pk=obj.pk)
            if obj.status == 'cancelled' and previous.status != 'cancelled':
                reason = obj.cancellation_reason
                cancelled = cancel_order(obj.pk, actor=request.user, reason=reason)
                obj.status, obj.cancellation_reason, obj.cancelled_at = cancelled.status, cancelled.cancellation_reason, cancelled.cancelled_at
                obj.dispatched_at = cancelled.dispatched_at
                obj.stock_reserved = cancelled.stock_reserved
                super().save_model(request, obj, form, change)
                return
        super().save_model(request, obj, form, change)

    def _cancel_orders(self, request, queryset, reason):
        recorded = 0
        for order in queryset.order_by('pk'):
            try:
                cancel_order(order.pk, actor=request.user, reason=reason)
                recorded += 1
            except CancellationPolicyError as error:
                self.message_user(request, f'Order {order.pk}: {error.detail["detail"]}', messages.ERROR)
        if recorded:
            self.message_user(request, f'{recorded} cancellation(s) recorded. Chargeable orders appear in Customer outstanding payments.', messages.SUCCESS)

    @admin.action(description='Record customer cancellation (Pending free; Preparing onward full amount)')
    def cancel_by_customer(self, request, queryset):
        self._cancel_orders(request, queryset, 'customer_cancelled')

    @admin.action(description='Record unpaid customer no-show / unanswered calls')
    def mark_customer_no_show(self, request, queryset):
        self._cancel_orders(request, queryset, 'no_show')

    @admin.action(description='Record unpaid refused meal')
    def mark_refused_delivery(self, request, queryset):
        self._cancel_orders(request, queryset, 'refused_delivery')

    @admin.action(description='Cancel for kitchen / delivery reasons (no customer charge)')
    def cancel_operational(self, request, queryset):
        self._cancel_orders(request, queryset, 'operational')


@admin.register(OrderPaymentDue)
class OrderPaymentDueAdmin(admin.ModelAdmin):
    list_display = ('order', 'user', 'amount', 'reason', 'created_at', 'settled_at', 'settled_by')
    list_filter = ('settled_at', 'reason', 'created_at')
    search_fields = ('user__phone_number', 'user__name', 'order__delivery_code', 'settlement_note')
    readonly_fields = ('order', 'user', 'amount', 'reason', 'details', 'created_at', 'recorded_by', 'settled_at', 'settled_by', 'settlement_note')
    actions = ['confirm_full_payment']

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_settle_permission(self, request):
        return can_settle_payments(request.user)

    @admin.action(description='Confirm full payment received for selected orders', permissions=['settle'])
    def confirm_full_payment(self, request, queryset):
        count = 0
        for payment in queryset.filter(settled_at__isnull=True).order_by('pk'):
            settle_payment(payment.pk, actor=request.user, amount=payment.amount,
                           note='Full payment received and confirmed by staff in Django admin.')
            count += 1
        self.message_user(request, f'{count} full payment(s) confirmed. Accounts with no remaining balance can use the app again.', messages.SUCCESS)


@admin.register(DeliveryZone)
class DeliveryZoneAdmin(admin.GISModelAdmin):
    list_display = ('name', 'district', 'is_active', 'is_primary')
    list_filter = ('district', 'is_active', 'is_primary')
    search_fields = ('name', 'district')

    gis_widget_kwargs = {
        'attrs': {
            'default_lon': 80.5760,
            'default_lat': 5.9396,
            'default_zoom': 13,
        }
    }

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path('combined-map/', self.admin_site.admin_view(self.combined_map_view), name='orders_deliveryzone_combined_map'),
        ]
        return custom_urls + urls

    def combined_map_view(self, request):
        zones = DeliveryZone.objects.filter(is_active=True)
        geojson = serialize('geojson', zones, geometry_field='polygon', fields=('name',))
        
        context = dict(
            self.admin_site.each_context(request),
            geojson=geojson,
            title="Combined Delivery Zones",
        )
        return TemplateResponse(request, "admin/deliveryzone_combined_map.html", context)

    def change_view(self, request, object_id, form_url='', extra_context=None):
        extra_context = extra_context or {}
        zones = DeliveryZone.objects.filter(is_active=True).exclude(pk=object_id)
        extra_context['existing_zones_geojson'] = serialize('geojson', zones, geometry_field='polygon', fields=('name',))
        return super().change_view(request, object_id, form_url, extra_context=extra_context)

    def add_view(self, request, form_url='', extra_context=None):
        extra_context = extra_context or {}
        zones = DeliveryZone.objects.filter(is_active=True)
        extra_context['existing_zones_geojson'] = serialize('geojson', zones, geometry_field='polygon', fields=('name',))
        return super().add_view(request, form_url, extra_context=extra_context)


@admin.register(DeliveryDistanceTier)
class DeliveryDistanceTierAdmin(admin.ModelAdmin):
    list_display = ('grid_distance', 'delivery_fee', 'minimum_delivery_charge_per_parcel')
    list_editable = ('delivery_fee', 'minimum_delivery_charge_per_parcel')
    ordering = ('grid_distance',)
