from django.urls import path

from .dispatch import (
    admin_dashboard_view, admin_login_view, admin_logout_view,
    admin_orders_api, admin_assign_orders_api, admin_unassign_orders_api,
)
from .session_planner import session_planner_view, planning_data_api, create_session_api, offer_session_api, reverse_acceptance_api
from riders.topup_views import rider_topup_view

urlpatterns = [
    path('', admin_dashboard_view, name='dispatch-dashboard'),
    path('login/', admin_login_view, name='dispatch-login'),
    path('logout/', admin_logout_view, name='dispatch-logout'),
    path('riders/top-up/', rider_topup_view, name='dispatch-rider-topup'),
    path('plan/', session_planner_view, name='dispatch-session-planner'),
    path('api/planning/', planning_data_api, name='dispatch-planning-data'),
    path('api/sessions/', create_session_api, name='dispatch-create-session'),
    path('api/sessions/<int:session_id>/offer/', offer_session_api, name='dispatch-offer-session'),
    path('api/sessions/<int:session_id>/offers/<int:offer_id>/reverse/', reverse_acceptance_api, name='dispatch-reverse-acceptance'),
    path('api/orders/', admin_orders_api, name='dispatch-orders'),
    path('api/assign/', admin_assign_orders_api, name='dispatch-assign'),
    path('api/unassign/', admin_unassign_orders_api, name='dispatch-unassign'),
]
