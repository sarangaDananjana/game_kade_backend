from django.contrib import admin
from django.conf import settings
from django.db.models import OuterRef, Subquery, Sum, Q, DecimalField
from django.db.models.functions import Coalesce
from decimal import Decimal
from django.utils import timezone
from .models import CustomUser, OTP, AppVersion, LegacyAppVersion


class OTPLoginFilter(admin.SimpleListFilter):
    title = 'OTP login'
    parameter_name = 'otp_login'

    def lookups(self, request, model_admin):
        return [('verified', 'Verified'), ('unrecorded', 'No recorded login')]

    def queryset(self, request, queryset):
        if self.value() == 'verified':
            return queryset.filter(first_otp_login_at__isnull=False)
        if self.value() == 'unrecorded':
            return queryset.filter(first_otp_login_at__isnull=True)
        return queryset


@admin.register(CustomUser)
class CustomUserAdmin(admin.ModelAdmin):
    list_display = ('phone_number', 'name', 'role',
                    'first_otp_login_at', 'ordering_blocked', 'outstanding_balance', 'is_active', 'is_staff', 'date_joined')
    list_filter = (OTPLoginFilter, 'role', 'is_active', 'is_staff', 'date_joined')
    search_fields = ('phone_number', 'name')
    ordering = ('-date_joined',)
    readonly_fields = ('first_otp_login_at', 'ordering_blocked', 'outstanding_balance')

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(payment_balance=Coalesce(
            Sum('outstanding_payments__amount', filter=Q(outstanding_payments__settled_at__isnull=True)),
            Decimal('0.00'), output_field=DecimalField(max_digits=14, decimal_places=2),
        ))

    @admin.display(boolean=True, description='Ordering blocked')
    def ordering_blocked(self, obj):
        return obj.payment_balance > 0

    @admin.display(description='Outstanding balance (Rs)', ordering='payment_balance')
    def outstanding_balance(self, obj):
        return obj.payment_balance


@admin.register(OTP)
class OTPAdmin(admin.ModelAdmin):
    list_display = ('user', 'otp_code', 'code_status', 'created_at', 'expires_at', 'failed_attempts')
    list_filter = ('is_used', 'created_at')
    search_fields = ('user__phone_number', 'otp_code')
    readonly_fields = ('created_at', 'expires_at', 'failed_attempts')
    ordering = ('-created_at', '-pk')

    def get_queryset(self, request):
        latest = OTP.objects.filter(user_id=OuterRef('user_id')).order_by('-created_at', '-pk')
        return super().get_queryset(request).annotate(latest_otp_id=Subquery(latest.values('pk')[:1]))

    @admin.display(description='Status')
    def code_status(self, obj):
        if obj.failed_attempts >= settings.OTP_MAX_FAILED_ATTEMPTS:
            return 'Locked'
        if obj.is_used:
            return 'Used / replaced'
        if getattr(obj, 'latest_otp_id', obj.pk) != obj.pk:
            return 'Replaced'
        if timezone.now() > obj.expires_at:
            return 'Expired'
        return 'Active'

    @admin.display(description='Expires at', ordering='created_at')
    def expires_at(self, obj):
        return obj.expires_at

@admin.register(AppVersion)
class AppVersionAdmin(admin.ModelAdmin):
    list_display = ('version_code', 'link', 'created_at')
    search_fields = ('version_code',)
    ordering = ('-created_at',)


@admin.register(LegacyAppVersion)
class LegacyAppVersionAdmin(admin.ModelAdmin):
    list_display = ('version_code', 'link', 'created_at')
    ordering = ('version_code',)
