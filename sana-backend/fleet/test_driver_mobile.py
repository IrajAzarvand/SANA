from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User
from fleet.models import Driver
from organizations.models import Organization


class DriverMobileValidationTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.organization = Organization.objects.create(
            name='سازمان آزمون موبایل',
            code='MOB-ORG-01',
        )
        self.user = User.objects.create_user(
            username='driver-mobile-main',
            password='test-password',
            account_type='organization',
            role='main_user',
            organization=self.organization,
        )
        self.driver = Driver.objects.create(
            organization=self.organization,
            first_name='راننده',
            last_name='آزمایشی',
            mobile='09120000001',
        )
        self.client.force_authenticate(user=self.user)

    def payload(self, **overrides):
        data = {
            'first_name': 'راننده جدید',
            'last_name': 'آزمایشی',
            'mobile': '09120000002',
        }
        data.update(overrides)
        return data

    def test_valid_ascii_mobile_is_accepted_on_create(self):
        response = self.client.post(
            '/api/drivers/', self.payload(mobile='09123456789'), format='json'
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['mobile'], '09123456789')

    def test_persian_mobile_digits_are_normalized_on_create(self):
        response = self.client.post(
            '/api/drivers/', self.payload(mobile='۰۹۱۲۳۴۵۶۷۸۹'), format='json'
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['mobile'], '09123456789')

    def test_arabic_indic_mobile_digits_are_normalized_on_create(self):
        response = self.client.post(
            '/api/drivers/', self.payload(mobile='٠٩١٢٣٤٥٦٧٨٩'), format='json'
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['mobile'], '09123456789')

    def test_surrounding_whitespace_is_trimmed(self):
        response = self.client.post(
            '/api/drivers/', self.payload(mobile='  09123456789  '), format='json'
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['mobile'], '09123456789')

    def test_invalid_mobile_values_are_rejected_on_create(self):
        invalid_values = (
            '9123456789',
            '0912345678',
            '091234567890',
            '08123456789',
            '0912345678a',
            '۰۹۱۲۳۴۵۶۷۸x',
            '09 123456789',
        )
        for value in invalid_values:
            with self.subTest(value=value):
                response = self.client.post(
                    '/api/drivers/', self.payload(mobile=value), format='json'
                )
                self.assertEqual(response.status_code, 400, response.data)
                self.assertFalse(Driver.objects.filter(mobile='09123456789').exists())

    def test_missing_mobile_is_rejected_on_create(self):
        data = self.payload()
        data.pop('mobile')
        response = self.client.post('/api/drivers/', data, format='json')
        self.assertEqual(response.status_code, 400, response.data)

    def test_valid_mobile_is_normalized_on_update(self):
        for value in ('۰۹۱۲۳۴۵۶۷۸۹', '٠٩١٢٣٤٥٦٧٨٩'):
            with self.subTest(value=value):
                response = self.client.patch(
                    f'/api/drivers/{self.driver.pk}/',
                    {'mobile': value},
                    format='json',
                )
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response.data['mobile'], '09123456789')

    def test_invalid_mobile_is_rejected_on_update_without_mutation(self):
        response = self.client.patch(
            f'/api/drivers/{self.driver.pk}/',
            {'mobile': '0912345678'},
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.driver.refresh_from_db()
        self.assertEqual(self.driver.mobile, '09120000001')

    def test_omitted_mobile_is_preserved_on_partial_update(self):
        response = self.client.patch(
            f'/api/drivers/{self.driver.pk}/',
            {'personnel_code': 'P-100'},
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.driver.refresh_from_db()
        self.assertEqual(self.driver.mobile, '09120000001')

    def test_duplicate_mobile_numbers_are_allowed(self):
        response = self.client.post(
            '/api/drivers/',
            self.payload(first_name='راننده دوم', mobile='09120000001'),
            format='json',
        )
        self.assertEqual(response.status_code, 201, response.data)
