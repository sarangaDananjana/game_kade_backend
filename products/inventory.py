"""Daily capacity is reserved by orders, under the product row lock at checkout.

GET requests never reset or mutate stock. A new meal service date automatically
has its full capacity; all-meal products share capacity across the delivery day.
"""

from django.db.models import Sum, Q


def stock_counts(products, meal='dinner', service_date=None):
    from orders.models import OrderItem
    from orders.ordering_window import meal_service_date
    service_date = service_date or meal_service_date(meal)
    all_meal_ids = [product.pk for product in products if product.meal == 'all']
    return dict(OrderItem.objects.filter(
        product_id__in=[product.pk for product in products],
        order__service_date=service_date, order__stock_reserved=True,
    ).filter(Q(product_id__in=all_meal_ids) | Q(order__meal=meal)
    ).values('product_id').annotate(count=Sum('quantity')).values_list('product_id', 'count'))


def remaining_stock(product, counts):
    return max(0, product.stock_quantity - counts.get(product.pk, 0))
