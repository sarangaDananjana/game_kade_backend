from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from orders.cancellation_policy import cancel_order
from orders.models import Order
from orders.test_fixtures import OrderFixtures
from .admin_services import reverse_acceptance, update_session_from_admin
from .models import JobOffer, RiderCancellation, RiderInfo, RiderTopUp, RiderWalletEntry, Session, SessionOrder
from .services import RiderActionError, accept_offer, create_session, dispatch_due, offer_session, start_session
from .wallet import review_topup


class RefundedOfferMigrationTests(TransactionTestCase):
    def test_preexisting_refunds_release_only_their_original_offers(self):
        rider = get_user_model().objects.create_user('0771000003', role='rider')
        executor = MigrationExecutor(connection)
        latest = executor.loader.graph.leaf_nodes()
        self.addCleanup(lambda: MigrationExecutor(connection).migrate(latest))
        previous = [('riders', '0007_reverse_rider_acceptance')]
        executor.migrate(previous)
        old = executor.loader.project_state(previous).apps
        wallet = old.get_model('riders', 'RiderWalletEntry').objects
        session = old.get_model('riders', 'Session').objects.create(assigned_rider_id=rider.pk, status='accepted')
        offers = old.get_model('riders', 'JobOffer').objects

        def charge_for(status):
            offer = offers.create(session=session, rider_id=rider.pk, rider_reference=rider.pk, status=status,
                                  acceptance_window=60, expires_at=timezone.now() + timedelta(minutes=1))
            return wallet.create(kind='job_fee', offer=offer, rider_id=rider.rider_info.pk, amount=-5,
                                 balance_after=0, session_reference=session.pk)

        refunded = charge_for('reversed')
        refund = wallet.create(kind='fee_refund', reversal_of=refunded, amount=5, balance_after=5,
                               rider_id=rider.rider_info.pk, session_reference=session.pk)
        active = charge_for('accepted')
        MigrationExecutor(connection).migrate(latest)
        JobOffer.objects.filter(pk=refunded.offer_id).delete()
        debit = RiderWalletEntry.objects.get(pk=refunded.pk)
        self.assertEqual(debit.refunded_offer_reference, refunded.offer_id)
        self.assertIsNone(debit.offer_id)
        self.assertEqual(debit.refund.pk, refund.pk)
        self.assertIsNone(RiderWalletEntry.objects.get(pk=active.pk).refunded_offer_reference)


class AcceptanceReversalTests(OrderFixtures):
    def setUp(self):
        self.owner.is_staff = self.owner.is_superuser = True
        self.owner.save(update_fields=['is_staff', 'is_superuser'])
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.owner)
        self.client.get(reverse('dispatch-session-planner'))
        self.csrf = {'HTTP_X_CSRFTOKEN': self.client.cookies['csrftoken'].value}
        self.pending = self.make_order(rider=None, status='pending')
        self.preparing = self.make_order(rider=None, status='preparing')
        self.session = create_session(self.vendor.pk, [self.pending.pk, self.preparing.pk],
            rider_cut=Decimal('90'), fuel_surge_addition=Decimal('10'), dispatch_enabled=True, offer_to_rider=self.rider.pk)
        self.offer = self.session.job_offers.get()
        self.url = reverse('dispatch-reverse-acceptance', args=[self.session.pk, self.offer.pk])
        self.credit(self.rider, '50.00')

    def credit(self, rider, amount):
        payment = RiderTopUp.objects.create(rider=rider.rider_info, amount=Decimal(amount))
        review_topup(payment.pk, self.owner, True)

    def test_admin_can_delete_a_reversed_offer_and_preserve_the_wallet(self):
        accept_offer(self.rider, self.offer.pk)
        reverse_acceptance(self.session.pk, self.offer.pk, actor=self.owner)
        charge = RiderWalletEntry.objects.get(offer=self.offer)
        entries = RiderWalletEntry.objects.order_by('pk').values_list(
            'pk', 'kind', 'amount', 'balance_after', 'session_reference', 'reversal_of_id', 'created_at')
        before = list(entries)
        delete_url = reverse('admin:riders_joboffer_delete', args=[self.offer.pk])
        preview = self.client.get(delete_url)
        self.assertEqual(preview.context['protected'], [])
        self.assertEqual(self.client.post(delete_url, {'post': 'yes'}, **self.csrf).status_code, 302)
        self.assertFalse(JobOffer.objects.filter(pk=self.offer.pk).exists())
        charge.refresh_from_db()
        self.assertIsNone(charge.offer_id)
        self.assertEqual(charge.refunded_offer_reference, self.offer.pk)
        self.assertEqual(list(entries.all()), before)
        self.assertEqual(RiderInfo.objects.get(user=self.rider).topup_balance, Decimal('50'))
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, 'planned')
        self.assertEqual(self.session.session_orders.filter(status='queued').count(), 2)

    def test_bulk_delete_removes_the_reversed_offer_and_protects_a_new_charge(self):
        accept_offer(self.rider, self.offer.pk)
        reverse_acceptance(self.session.pk, self.offer.pk, actor=self.owner)
        _, fresh = offer_session(self.session.pk, rider_id=self.rider.pk)
        accept_offer(self.rider, fresh.pk)
        url = reverse('admin:riders_joboffer_changelist')
        action = {'action': 'delete_selected', 'post': 'yes', '_selected_action': [self.offer.pk, fresh.pk]}
        refused = self.client.post(url, action, **self.csrf)
        self.assertTrue(refused.context['protected'])
        self.assertEqual(self.session.job_offers.count(), 2)
        action['_selected_action'] = [self.offer.pk]
        self.assertEqual(self.client.post(url, action, **self.csrf).status_code, 302)
        self.assertEqual(self.session.job_offers.get().pk, fresh.pk)
        self.assertEqual(RiderWalletEntry.objects.get(offer=fresh).amount, Decimal('-20'))
        self.assertEqual(RiderInfo.objects.get(user=self.rider).topup_balance, Decimal('30'))
        with self.assertRaises(IntegrityError), transaction.atomic():
            RiderWalletEntry.objects.filter(offer=fresh).update(offer=None)

    def test_planner_refunds_original_debit_and_can_offer_the_whole_session_again(self):
        accept_offer(self.rider, self.offer.pk)
        self.offer.refresh_from_db()
        accepted_at = self.offer.responded_at
        links = list(self.session.session_orders.values_list('pk', 'order_id', 'assigned_at', 'delivery_fee'))
        self.credit(self.rider, '15.50')
        Session.objects.filter(pk=self.session.pk).update(rider_cut=Decimal('110'))
        planned = self.client.get(reverse('dispatch-planning-data')).json()['sessions'][0]
        self.assertEqual(planned['reverse_acceptance_url'], self.url)
        self.assertEqual(self.client.post(self.url, **self.csrf).json(), {'reversed': True})

        self.session.refresh_from_db()
        self.offer.refresh_from_db()
        self.assertEqual(self.session.status, 'planned')
        self.assertIsNone(self.session.assigned_rider_id)
        self.assertIsNone(self.session.rider_reference)
        self.assertFalse(self.session.dispatch_enabled)
        self.assertEqual(self.session.rider_cut, Decimal('110'))
        self.assertEqual(list(self.session.session_orders.filter(status='queued').values_list(
            'pk', 'order_id', 'assigned_at', 'delivery_fee')), links)
        self.assertEqual(list(Order.objects.order_by('pk').values_list('status', 'rider_id')),
                         [('pending', None), ('preparing', None)])
        self.assertEqual(self.offer.status, 'reversed')
        self.assertEqual(self.offer.responded_at, accepted_at)
        self.assertEqual(self.offer.reversed_by, self.owner)
        self.assertIsNotNone(self.offer.reversed_at)
        debit = RiderWalletEntry.objects.get(offer=self.offer)
        self.assertEqual(debit.refund.amount, Decimal('20.00'))
        self.assertEqual(debit.refund.balance_after, Decimal('65.50'))
        profile = RiderInfo.objects.get(user=self.rider)
        self.assertEqual(profile.topup_balance, debit.refund.balance_after)
        self.assertEqual(profile.cancelled_sessions_count, 0)
        self.assertFalse(RiderCancellation.objects.exists())
        self.assertEqual(dispatch_due(), 0)
        self.assertFalse(self.session.job_offers.filter(status='pending').exists())
        with self.assertRaises(RiderActionError):
            accept_offer(self.rider, self.offer.pk)
        with self.assertRaises(RiderActionError):
            start_session(self.rider, self.session.pk)

        planned = self.client.get(reverse('dispatch-planning-data')).json()['sessions'][0]
        self.assertTrue(planned['can_offer'])
        self.assertIsNone(planned['reverse_acceptance_url'])
        self.credit(self.other_rider, '30')
        offer_url = reverse('dispatch-offer-session', args=[self.session.pk])
        fresh = self.client.post(offer_url, {'rider_id': self.other_rider.pk}, content_type='application/json', **self.csrf)
        self.assertEqual(fresh.status_code, 201, fresh.content)
        accept_offer(self.other_rider, fresh.json()['session']['offer']['id'])
        self.assertEqual(self.client.post(self.url, **self.csrf).json(), {'reversed': False})
        self.session.refresh_from_db()
        self.assertEqual(self.session.assigned_rider_id, self.other_rider.pk)
        self.assertEqual(RiderWalletEntry.objects.filter(kind='fee_refund').count(), 1)
        self.assertEqual(RiderInfo.objects.get(user=self.other_rider).topup_balance, Decimal('6.00'))

    def test_restores_preexisting_assignments_and_keeps_a_later_customer_cancellation(self):
        Session.objects.filter(pk=self.session.pk).update(rider_reference=self.other_rider.pk)
        Order.objects.filter(pk=self.preparing.pk).update(rider=self.other_rider)
        accept_offer(self.rider, self.offer.pk)
        cancel_order(self.pending.pk, actor=self.customer)
        self.assertEqual(self.client.post(self.url, **self.csrf).status_code, 200)
        self.pending.refresh_from_db()
        self.preparing.refresh_from_db()
        self.session.refresh_from_db()
        self.assertEqual(self.pending.status, 'cancelled')
        self.assertIsNone(self.pending.rider_id)
        self.assertEqual(self.session.session_orders.get(order=self.pending).status, 'removed')
        self.assertEqual(self.preparing.rider_id, self.other_rider.pk)
        self.assertEqual(self.session.rider_reference, self.other_rider.pk)

    def test_legacy_offer_without_a_snapshot_or_wallet_debit_can_be_undone_from_django_admin(self):
        # Construct an acceptance as it was recorded before prepaid wallets.
        update_session_from_admin(self.session.pk, rider_id=self.rider.pk, status='accepted', finance_status='draft')
        JobOffer.objects.filter(pk=self.offer.pk).update(status='accepted')
        url = reverse('admin:riders_joboffer_changelist')
        response = self.client.post(url, {'action': 'undo_acceptance', '_selected_action': [self.offer.pk]}, **self.csrf)
        self.assertEqual(response.status_code, 302, response.content)
        self.session.refresh_from_db()
        self.pending.refresh_from_db()
        self.assertIsNone(self.session.rider_reference)
        self.assertIsNone(self.pending.rider_id)
        self.assertEqual(self.session.status, 'planned')
        self.assertFalse(RiderWalletEntry.objects.filter(kind='fee_refund').exists())
        self.assertEqual(RiderInfo.objects.get(user=self.rider).topup_balance, Decimal('50'))

    def test_legacy_paid_acceptance_refunds_the_recorded_fee(self):
        accept_offer(self.rider, self.offer.pk)
        JobOffer.objects.filter(pk=self.offer.pk).update(assignment_before_acceptance=None)
        cancel_order(self.pending.pk, actor=self.customer)
        self.assertTrue(reverse_acceptance(self.session.pk, self.offer.pk, actor=self.owner))
        self.assertEqual(RiderWalletEntry.objects.get(kind='fee_refund').amount, Decimal('20'))
        self.assertFalse(Order.objects.filter(rider=self.rider).exists())
        self.assertEqual(self.session.session_orders.get(order=self.pending).status, 'removed')

    def test_detached_orders_are_restored_unless_another_run_now_owns_them(self):
        third = self.make_order(rider=None)
        SessionOrder.objects.create(session=self.session, order=third)
        accept_offer(self.rider, self.offer.pk)
        self.session.session_orders.filter(order__in=[self.pending, self.preparing]).delete()
        other_session = Session.objects.create(vendor=self.vendor, assigned_rider=self.rider)
        SessionOrder.objects.create(session=other_session, order=self.preparing)
        self.assertTrue(reverse_acceptance(self.session.pk, self.offer.pk, actor=self.owner))
        self.pending.refresh_from_db()
        self.preparing.refresh_from_db()
        self.assertIsNone(self.pending.rider_id)
        self.assertEqual(self.preparing.rider_id, self.rider.pk)

    def test_failed_reversal_rolls_back_orders_session_balance_and_refund(self):
        accept_offer(self.rider, self.offer.pk)
        with patch.object(JobOffer, 'save', side_effect=RuntimeError('save failed')):
            with self.assertRaises(RuntimeError):
                reverse_acceptance(self.session.pk, self.offer.pk, actor=self.owner)
        self.session.refresh_from_db()
        self.offer.refresh_from_db()
        self.pending.refresh_from_db()
        self.assertEqual(self.session.status, 'accepted')
        self.assertEqual(self.offer.status, 'accepted')
        self.assertEqual(self.pending.rider_id, self.rider.pk)
        self.assertEqual(RiderInfo.objects.get(user=self.rider).topup_balance, Decimal('30'))
        self.assertFalse(RiderWalletEntry.objects.filter(kind='fee_refund').exists())
        self.assertTrue(reverse_acceptance(self.session.pk, self.offer.pk, actor=self.owner))

    def test_pickup_or_delivery_progress_blocks_reversal_and_keeps_the_debit(self):
        accept_offer(self.rider, self.offer.pk)
        Order.objects.filter(pk=self.pending.pk).update(status='out_for_delivery')
        self.assertEqual(self.client.post(self.url, **self.csrf).status_code, 409)
        start_session(self.rider, self.session.pk)
        self.assertEqual(self.client.post(self.url, **self.csrf).status_code, 409)
        self.assertFalse(RiderWalletEntry.objects.filter(kind='fee_refund').exists())
        self.assertEqual(RiderInfo.objects.get(user=self.rider).topup_balance, Decimal('30'))

    def test_admin_cannot_bypass_refund_by_editing_a_rider_accepted_session(self):
        session = accept_offer(self.rider, self.offer.pk)
        session.status, session.assigned_rider = 'planned', None
        with self.assertRaisesMessage(ValidationError, 'Undo the rider acceptance'):
            session.save()
        with self.assertRaisesMessage(ValidationError, 'Undo the rider acceptance'):
            update_session_from_admin(session.pk, rider_id=self.other_rider.pk, status='accepted', finance_status='draft')
        self.pending.refresh_from_db()
        self.assertEqual(self.pending.rider_id, self.rider.pk)

    def test_reversal_requires_an_admin_post_with_csrf(self):
        accept_offer(self.rider, self.offer.pk)
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.assertEqual(self.client.post(self.url).status_code, 403)
        other = Client()
        for user in [None, self.customer, self.rider]:
            if user is not None:
                other.force_login(user)
            self.assertEqual(other.post(self.url).status_code, 403)
        self.offer.refresh_from_db()
        self.assertEqual(self.offer.status, 'accepted')
        self.assertFalse(RiderWalletEntry.objects.filter(kind='fee_refund').exists())
