from rest_framework.permissions import BasePermission


class CustomerAccountIsClear(BasePermission):
    """Block customer app APIs while preserving login and balance recovery."""

    def has_permission(self, request, view):
        from orders.cancellation_policy import ensure_account_clear
        ensure_account_clear(request.user)
        return True


class CanSettleCustomerPayments(BasePermission):
    def has_permission(self, request, view):
        from orders.cancellation_policy import can_settle_payments
        return can_settle_payments(request.user)
