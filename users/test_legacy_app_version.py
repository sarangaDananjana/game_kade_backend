from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.test import APIClient

from .models import AppVersion, LegacyAppVersion


class LegacyAppVersionTests(TestCase):
    url = '/api/auth/legacy-app-version/'
    new_app_link = 'https://play.google.com/store/apps/details?id=com.oneMind.mealdrop'

    def setUp(self):
        self.client = APIClient()

    def test_no_configuration_explicitly_allows_the_app(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b'')
        self.assertEqual(response['Cache-Control'], 'no-store')

    def test_retiring_notice_returns_the_new_apps_exact_link(self):
        LegacyAppVersion.objects.create(version_code=1, link=self.new_app_link)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'version_code': 1, 'link': self.new_app_link})

    def test_decommissioned_notice_is_public_even_with_an_expired_token(self):
        LegacyAppVersion.objects.create(version_code=0, link=self.new_app_link)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer expired-or-invalid-token')
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'version_code': 0, 'link': self.new_app_link})
        self.assertEqual(response['Cache-Control'], 'no-store')

    def test_zero_takes_precedence_even_when_one_was_created_later(self):
        LegacyAppVersion.objects.create(version_code=0, link=self.new_app_link)
        LegacyAppVersion.objects.create(version_code=1, link='https://mealdrop.shop/new-app.apk')
        response = self.client.get(self.url)
        self.assertEqual(response.json(), {'version_code': 0, 'link': self.new_app_link})

    def test_zero_takes_precedence_when_it_was_created_later(self):
        LegacyAppVersion.objects.create(version_code=1, link='https://mealdrop.shop/new-app.apk')
        LegacyAppVersion.objects.create(version_code=0, link=self.new_app_link)
        self.assertEqual(self.client.get(self.url).json()['version_code'], 0)

    def test_a_record_without_a_valid_download_link_cannot_block_access(self):
        for link in ('', '   ', 'javascript:alert(1)', 'ftp://mealdrop.shop/new-app.apk'):
            with self.subTest(link=link):
                LegacyAppVersion.objects.update_or_create(version_code=0, defaults={'link': link})
                self.assertEqual(self.client.get(self.url).status_code, 204)

    def test_invalid_zero_does_not_hide_a_valid_one(self):
        LegacyAppVersion.objects.create(version_code=0, link='')
        LegacyAppVersion.objects.create(version_code=1, link=self.new_app_link)
        self.assertEqual(self.client.get(self.url).json(), {'version_code': 1, 'link': self.new_app_link})

    def test_normal_version_checks_are_independent(self):
        AppVersion.objects.create(version_code=99, link='https://mealdrop.shop/legacy-update.apk')
        LegacyAppVersion.objects.create(version_code=0, link=self.new_app_link)
        response = self.client.get('/api/auth/app-version/')
        self.assertEqual(response.json(), {'version_code': 99, 'link': 'https://mealdrop.shop/legacy-update.apk'})

    def test_database_rejects_unknown_or_duplicate_guard_codes(self):
        LegacyAppVersion.objects.create(version_code=0, link=self.new_app_link)
        for code in (0, 2):
            with self.subTest(code=code), self.assertRaises(IntegrityError), transaction.atomic():
                LegacyAppVersion.objects.create(version_code=code, link=self.new_app_link)

    def test_admin_model_validation_requires_a_download_link(self):
        for link in ('', 'javascript:alert(1)', 'ftp://mealdrop.shop/new-app.apk'):
            with self.subTest(link=link), self.assertRaises(ValidationError):
                LegacyAppVersion(version_code=1, link=link).full_clean()
