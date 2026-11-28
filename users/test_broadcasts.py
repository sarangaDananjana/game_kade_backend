import os
from datetime import timedelta
from unittest.mock import Mock, patch

import requests
from django.contrib.auth.models import Permission
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .broadcasts import Status, broadcast_counts, process_next_recipient
from .models import CustomUser, SMSBroadcast


class SMSBroadcastTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = CustomUser.objects.create_superuser('0700000000')
        cls.verified = CustomUser.objects.create_user('0721992125', first_otp_login_at=timezone.now())
        cls.other = CustomUser.objects.create_user('0779358172', role='rider')
        CustomUser.objects.create_user('+94721992125')
        CustomUser.objects.create_user('01111111111')
        CustomUser.objects.create_user('0771234567')
        CustomUser.objects.create_user('0777777777')
        CustomUser.objects.create_user('0779358171', is_active=False)

    def setUp(self):
        self.client.force_login(self.admin)
        self.home = reverse('admin-sms-broadcasts')
        key = patch.dict(os.environ, {'TEXT_LK_API_KEY': 'test-key'})
        key.start()
        self.addCleanup(key.stop)

    def preview(self, audience='all'):
        result = self.client.post(self.home, {'audience': audience, 'message': 'Hello from Meal Drop!'})
        campaign = SMSBroadcast.objects.latest('pk')
        report = reverse('admin-sms-broadcast-report', args=[campaign.pk])
        self.assertRedirects(result, report)
        return campaign, report

    @patch('users.utils.requests.post')
    def test_preview_send_and_return_to_report_without_duplicate_submissions(self, post):
        campaign, report = self.preview()
        counts = broadcast_counts(campaign)
        self.assertEqual((counts['total'], counts['pending'], counts['blocked']), (8, 2, 6))
        self.assertFalse(process_next_recipient('key'))
        self.assertContains(self.client.get(report), 'Send to 2 numbers')
        self.client.post(report)
        self.client.post(report)
        post.assert_not_called()

        accepted, blocked = Mock(status_code=200), Mock(status_code=200)
        accepted.json.return_value = {'status': 'success', 'data': {'uid': 'message-ref'}}
        blocked.json.return_value = {'status': 'error', 'message': 'Recipient is blacklisted'}
        post.side_effect = [accepted, blocked]
        self.assertTrue(process_next_recipient('key'))
        self.assertTrue(process_next_recipient('key'))
        self.client.post(report)
        self.assertFalse(process_next_recipient('key'))
        self.assertEqual(post.call_count, 2)
        self.assertEqual(post.call_args_list[0].kwargs['json']['recipient'], '94721992125')
        self.assertEqual(post.call_args.kwargs['json']['message'], 'Hello from Meal Drop!')
        self.assertEqual(campaign.recipients.get(user=self.verified).provider_reference, 'message-ref')
        page = self.client.get(report, {'status': 'blocked'})
        self.assertContains(page, 'Processing complete')
        self.assertContains(page, 'Blocked by Text.lk')
        self.assertNotContains(page, self.verified.phone_number)
        self.assertEqual(page.context['counts']['blocked'], 7)
        self.assertEqual(page.context['counts']['sent'], 1)
        self.assertContains(self.client.get(self.home), 'Hello from Meal Drop!')

    @patch('users.utils.requests.post')
    def test_verified_audience_rechecks_changed_destinations(self, post):
        campaign, report = self.preview('verified')
        self.assertEqual(campaign.recipients.count(), 1)
        self.client.post(report)
        CustomUser.objects.filter(pk=self.verified.pk).update(phone_number='0779548172')
        self.assertTrue(process_next_recipient('key'))
        self.assertEqual(campaign.recipients.get().status, Status.BLOCKED)
        post.assert_not_called()

    @patch('users.utils.requests.post', side_effect=requests.ReadTimeout)
    def test_lost_response_and_interrupted_worker_are_never_resent(self, post):
        campaign, report = self.preview()
        self.client.post(report)
        campaign.recipients.filter(user=self.other).update(status=Status.SENDING,
            attempted_at=timezone.now() - timedelta(hours=1))
        self.assertTrue(process_next_recipient('key'))
        self.assertFalse(process_next_recipient('key'))
        self.assertEqual(broadcast_counts(campaign)['unknown'], 2)
        post.assert_called_once()

    @patch('users.utils.requests.post')
    def test_explicit_gateway_failure_and_disabled_account(self, post):
        campaign, report = self.preview()
        self.client.post(report)
        CustomUser.objects.filter(pk=self.other.pk).update(is_active=False)
        post.return_value = Mock(status_code=401)
        self.assertTrue(process_next_recipient('key'))
        self.assertTrue(process_next_recipient('key'))
        self.assertEqual(campaign.recipients.get(user=self.verified).status, Status.FAILED)
        self.assertEqual(campaign.recipients.get(user=self.other).status, Status.BLOCKED)
        post.assert_called_once()

    def test_permission_csrf_and_configuration_boundaries(self):
        campaign, report = self.preview()
        with patch.dict(os.environ, {'TEXT_LK_API_KEY': ''}):
            self.assertContains(self.client.post(report, follow=True), 'Set TEXT_LK_API_KEY')
        self.assertIsNone(SMSBroadcast.objects.get(pk=campaign.pk).queued_at)
        protected = Client(enforce_csrf_checks=True)
        protected.force_login(self.admin)
        self.assertEqual(protected.post(report).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(self.home).status_code, 302)
        staff = CustomUser.objects.create_user('0779358173', is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(report).status_code, 403)
        staff.user_permissions.add(Permission.objects.get(codename='view_smsbroadcast'))
        self.assertContains(self.client.get(reverse('admin:index')), 'SMS broadcasts')
        self.assertEqual(self.client.get(report).status_code, 200)
        self.assertEqual(self.client.post(report).status_code, 403)
        self.assertEqual(self.client.post(self.home).status_code, 403)
        self.assertIsNone(SMSBroadcast.objects.get(pk=campaign.pk).queued_at)
