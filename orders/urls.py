from django.urls import path
from .views import (
    OrderLocationViewSet, OrderViewSet, RiderOrderViewSet, DeliveryZoneViewSet, DeliveryZoneAdminView,
    DailySummaryAPIView, UnassignedOrdersAPIView, BulkAssignRiderAPIView, RidersListAPIView, DailyAssignmentAdminView,
    OptimizeRouteAPIView, GetOptimizedRouteAPIView, RiderOrdersWithRankAPIView
)
from .delivery_quotes import BasketDeliveryQuoteView
from .delivery_area_views import DeliveryAreaCheckView
from .ordering_window import OrderingWindowView
from .payment_views import PaymentSettlementView

urlpatterns = [
    path('outstanding-payments/<int:pk>/settle/', PaymentSettlementView.as_view(), name='customer-payment-settle'),
    path('ordering-window/', OrderingWindowView.as_view(), name='ordering-window'),
    path('create/', OrderViewSet.as_view({'post': 'create'}), name='order-create'),
    path('delivery-quote/', BasketDeliveryQuoteView.as_view(), name='basket-delivery-quote'),
    path('delivery-area/check/', DeliveryAreaCheckView.as_view(), name='delivery-area-check'),
    # Route Optimization Endpoints
    path('routes/optimize/', OptimizeRouteAPIView.as_view(), name='optimize-route'),
    path('routes/current/', GetOptimizedRouteAPIView.as_view(), name='get-current-route'),
    path('rider/routes/optimize/', OptimizeRouteAPIView.as_view(), name='rider-optimize-route'),
    path('rider/routes/current/', GetOptimizedRouteAPIView.as_view(), name='rider-current-route'),

    # Order Locations Endpoints
    path('locations/', OrderLocationViewSet.as_view({
        'get': 'list',
        'post': 'create'
    }), name='order-location-list'),

    path('locations/<int:pk>/', OrderLocationViewSet.as_view({
        'get': 'retrieve',
        'put': 'update',
        'patch': 'partial_update',
        'delete': 'destroy'
    }), name='order-location-detail'),

    # Orders Endpoints
    path('', OrderViewSet.as_view({
        'get': 'list',
        'post': 'create'
    }), name='order-list'),

    path('<int:pk>/', OrderViewSet.as_view({
        'get': 'retrieve',
        'put': 'update',
        'patch': 'partial_update',
        'delete': 'destroy'
    }), name='order-detail'),

    ###################################################### RIDER APP ENDPOINTS ############################################################

    path('rider/orders/',
         RiderOrderViewSet.as_view({'get': 'list'}), name='rider-orders-list'),
    path('rider/orders/with-rank/',
         RiderOrdersWithRankAPIView.as_view(), name='rider-orders-with-rank'),
    path('rider/orders/<int:pk>/', RiderOrderViewSet.as_view(
        {'put': 'update', 'patch': 'update'}), name='rider-orders-detail'),

    ###################################################### DELIVERY ZONE MAP APP ############################################################
    
    path('delivery-zones/', DeliveryZoneViewSet.as_view({
        'get': 'list',
        'post': 'create'
    }), name='delivery-zones-list'),
    
    path('admin/delivery-zones/map/', DeliveryZoneAdminView.as_view(), name='delivery-zone-map-admin'),

    ###################################################### DAILY ASSIGNMENT MAP APP ############################################################
    
    path('daily-summary/', DailySummaryAPIView.as_view(), name='daily-summary'),
    path('today-unassigned/', UnassignedOrdersAPIView.as_view(), name='today-unassigned'),
    path('bulk-assign/', BulkAssignRiderAPIView.as_view(), name='bulk-assign'),
    path('riders/', RidersListAPIView.as_view(), name='riders-list'),
    path('admin/daily-assignment/map/', DailyAssignmentAdminView.as_view(), name='daily-assignment-admin'),
]
