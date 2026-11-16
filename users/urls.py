from django.urls import path
from .views import SendOTPView, VerifyOTPView, DeleteAccountView, AppVersionView, LegacyAppVersionView, ProfileView, RateLimitedTokenRefreshView
from orders.payment_views import AccountStatusView

urlpatterns = [
    path('account-status/', AccountStatusView.as_view(), name='account-status'),
    path('send-otp/', SendOTPView.as_view(), name='send-otp'),
    path('verify-otp/', VerifyOTPView.as_view(), name='verify-otp'),
    path('token/refresh/', RateLimitedTokenRefreshView.as_view(), name='token_refresh'),
    path('delete-account/', DeleteAccountView.as_view(), name='delete-account-api'),
    path('app-version/', AppVersionView.as_view(), name='app-version'),
    path('legacy-app-version/', LegacyAppVersionView.as_view(), name='legacy-app-version'),
    path('profile/', ProfileView.as_view(), name='profile'),
]
