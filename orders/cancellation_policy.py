"""Customer cancellation charges and account restrictions share one ledger."""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import APIException, PermissionDenied

from vendors.permissions import is_platform_admin
from .models import Order, OrderPaymentDue


POLICY_VERSION = '2026-11-15'
POLICY_LANGUAGES = ('si', 'en', 'ta')
SUPPORT_PHONE = '0721992125'
BLOCKED_MESSAGE = (
    'Call 0721992125 and settle your outstanding payment. '
    'Until your payment is confirmed, your ordering is blocked.'
)


class CancellationPolicyError(APIException):
    status_code = 400
    default_code = 'cancellation_unavailable'

    def __init__(self, detail, code='cancellation_unavailable'):
        super().__init__({'detail': detail, 'code': code})


class AccountBlocked(APIException):
    status_code = 403
    default_code = 'account_blocked'

    def __init__(self, state):
        super().__init__({
            'detail': BLOCKED_MESSAGE,
            'code': 'account_blocked',
        })
        # Keep booleans and numeric identifiers in their JSON types; DRF's
        # ErrorDetail conversion is intended for error messages, not this state.
        self.detail['account_status'] = state


def account_status(user):
    payments = list(OrderPaymentDue.objects.filter(user=user, settled_at__isnull=True).order_by('created_at', 'pk'))
    amount = sum((payment.amount for payment in payments), Decimal('0.00'))
    return {
        'ordering_blocked': bool(payments),
        'outstanding_amount': format(amount, '.2f'),
        'currency': 'LKR',
        'support_phone': SUPPORT_PHONE,
        'message': BLOCKED_MESSAGE if payments else '',
        'outstanding_orders': [{
            'payment_id': payment.pk,
            'order_id': payment.order_id,
            'amount': format(payment.amount, '.2f'),
            'reason': payment.reason,
            'created_at': payment.created_at.isoformat(),
        } for payment in payments],
    }


def ensure_account_clear(user):
    if not user.is_authenticated:
        return
    if OrderPaymentDue.objects.filter(user=user, settled_at__isnull=True).exists():
        raise AccountBlocked(account_status(user))


def can_settle_payments(user):
    return user.is_authenticated and (
        user.is_superuser or getattr(user, 'role', '') == 'admin'
        or user.has_perm('orders.settle_orderpaymentdue')
    )


class _DeliveryAssignmentChanged(Exception):
    pass


def cancel_order(order_id, *, actor, reason='customer_cancelled', details='', expected_status=None, accept_charge=False):
    for _ in range(3):
        try:
            return _cancel_order(order_id, actor=actor, reason=reason, details=details,
                                 expected_status=expected_status, accept_charge=accept_charge)
        except _DeliveryAssignmentChanged:
            continue
    raise CancellationPolicyError('Delivery assignment changed. Please retry this cancellation.')


@transaction.atomic
def _cancel_order(order_id, *, actor, reason, details, expected_status, accept_charge):
    """Serialize cancellation with checkout and any linked rider session."""
    from riders.models import Session, SessionOrder, JobOffer

    session_ids = list(SessionOrder.objects.filter(
        order_id=order_id, status='queued',
    ).values_list('session_id', flat=True))
    sessions = list(Session.objects.select_for_update().filter(pk__in=session_ids).order_by('pk'))
    user_id = Order.objects.values_list('user_id', flat=True).get(pk=order_id)
    get_user_model().objects.select_for_update().get(pk=user_id)
    order = Order.objects.select_for_update().get(pk=order_id)
    current_session_ids = set(SessionOrder.objects.filter(order_id=order_id, status='queued').values_list('session_id', flat=True))
    if current_session_ids != set(session_ids):
        # Roll back this savepoint and reacquire locks in session/user/order
        # order if a run was attached while cancellation was starting.
        raise _DeliveryAssignmentChanged

    admin_actor = is_platform_admin(actor)
    if not admin_actor:
        if actor.pk == order.user_id:
            if reason != 'customer_cancelled':
                raise PermissionDenied('Customers can only cancel their own order.')
        elif getattr(actor, 'role', '') == 'rider' and order.rider_id == actor.pk:
            if reason not in ('no_show', 'refused_delivery'):
                raise PermissionDenied('Choose a customer no-show or refused meal.')
            if order.status not in ('out_for_delivery', 'cancelled'):
                raise CancellationPolicyError('Confirm pickup before recording a customer no-show.')
        else:
            raise PermissionDenied('You cannot cancel this order.')

    if reason not in dict(Order.CANCELLATION_CHOICES):
        raise CancellationPolicyError('Choose a valid cancellation reason.')
    if order.status == 'delivered':
        raise CancellationPolicyError('A delivered order cannot be cancelled.')
    if order.status == 'cancelled' and order.cancellation_reason:
        if order.cancellation_reason != reason:
            raise CancellationPolicyError('This cancellation has already been recorded.')
        return order
    if order.status == 'cancelled' and not admin_actor:
        raise CancellationPolicyError('This order has already been cancelled.')
    if reason in ('no_show', 'refused_delivery') and order.status == 'pending':
        raise CancellationPolicyError('A pending order can be cancelled freely; it cannot be recorded as a no-show.')
    if order.status not in ('pending', 'preparing', 'out_for_delivery', 'cancelled'):
        raise CancellationPolicyError('This order cannot be cancelled at its current stage.')

    if not admin_actor and actor.pk == order.user_id:
        if (expected_status == 'pending' and order.status != 'pending') or (
            order.status in ('preparing', 'out_for_delivery') and not accept_charge
        ):
            error = CancellationPolicyError(
                f'Your order is now {order.status.replace("_", " ")}. Cancelling from Preparing onward requires the full Rs {order.total_amount}, including delivery. Refresh your order and confirm this payment obligation to cancel.',
                'cancellation_status_changed',
            )
            error.status_code = 409
            raise error

    chargeable = reason != 'operational' and (
        order.status in ('preparing', 'out_for_delivery')
        or (admin_actor and order.status == 'cancelled' and reason in ('no_show', 'refused_delivery'))
    )
    now = timezone.now()
    if chargeable and order.total_amount > 0:
        OrderPaymentDue.objects.get_or_create(order=order, defaults={
            'user_id': order.user_id, 'amount': order.total_amount, 'reason': reason,
            'details': details, 'recorded_by': actor, 'created_at': now,
        })
    # Only meals cancelled before preparation can be offered to another customer.
    if order.status == 'pending':
        order.stock_reserved = False
    order.status, order.cancellation_reason, order.cancelled_at = 'cancelled', reason, now
    order.save(update_fields=['status', 'cancellation_reason', 'cancelled_at', 'stock_reserved'])

    # Remove cancelled meals from delivery runs without penalizing the rider.
    links = SessionOrder.objects.select_for_update().filter(order_id=order.pk, status='queued')
    links.update(
        status='failed' if reason in ('no_show', 'refused_delivery') else 'removed',
        finished_at=now, failure_reason=details or dict(Order.CANCELLATION_CHOICES)[reason],
    )
    for session in sessions:
        if session.session_orders.filter(status='queued').exists():
            continue
        if session.status == 'in_progress':
            session.status = 'completed'
            session.completed_orders_count = session.session_orders.filter(status='delivered').count()
        elif session.status in ('planned', 'accepted'):
            session.status = 'cancelled'
            session.dispatch_enabled = False
            JobOffer.objects.filter(session=session, status='pending').update(
                status='withdrawn', responded_at=now, response_reason='All customer orders were cancelled',
            )
        else:
            continue
        session.finished_at = now
        session.save()
    return order


@transaction.atomic
def settle_payment(payment_id, *, actor, amount, note):
    if not can_settle_payments(actor):
        raise PermissionDenied('Only authorized staff can confirm payment.')
    user_id = OrderPaymentDue.objects.values_list('user_id', flat=True).get(pk=payment_id)
    get_user_model().objects.select_for_update().get(pk=user_id)
    payment = OrderPaymentDue.objects.select_for_update().get(pk=payment_id)
    if amount != payment.amount:
        raise CancellationPolicyError('Confirm the full outstanding order amount.', 'full_payment_required')
    if not note.strip():
        raise CancellationPolicyError('Record a payment reference or confirmation note.', 'payment_note_required')
    if payment.settled_at is None:
        payment.settled_at, payment.settled_by, payment.settlement_note = timezone.now(), actor, note.strip()
        payment.save(update_fields=['settled_at', 'settled_by', 'settlement_note'])
    return payment
