from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from users.permissions import CanSettleCustomerPayments
from .cancellation_policy import account_status, settle_payment
from .models import OrderPaymentDue


class AccountStatusView(APIView):
    # A blocked customer must be able to see the balance and check for payment.
    permission_classes = [IsAuthenticated]

    def get(self, request):
        response = Response(account_status(request.user))
        response['Cache-Control'] = 'no-store'
        return response


class PaymentSettlementView(APIView):
    permission_classes = [IsAuthenticated, CanSettleCustomerPayments]

    def post(self, request, pk):
        class Input(serializers.Serializer):
            amount = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=0)
            note = serializers.CharField(max_length=1000, allow_blank=False)

        payload = Input(data=request.data)
        payload.is_valid(raise_exception=True)
        payment = get_object_or_404(OrderPaymentDue, pk=pk)
        payment = settle_payment(payment.pk, actor=request.user, **payload.validated_data)
        return Response({
            'payment_id': payment.pk, 'order_id': payment.order_id,
            'amount': format(payment.amount, '.2f'), 'settled_at': payment.settled_at.isoformat(),
            'account_status': account_status(payment.user),
        })
