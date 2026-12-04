from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User
from fleet.models import Driver
from organizations.models import Organization


class DriverNationalIdValidationTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.organization = Organization.objects.create(
            name='سازمان آزمون کد ملی',
            code='NID-ORG-01',
        )
        self.user = User.objects.create_user(
            username='driver-national-id-main',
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

    def test_national_id_is_optional_on_create(self):
        response = self.client.post('/api/drivers/', self.payload(), format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['national_id'], '')

    def test_ascii_national_id_is_accepted(self):
        response = self.client.post(
            '/api/drivers/', self.payload(national_id='0012345678'), format='json'
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['national_id'], '0012345678')

    def test_persian_digits_are_normalized_to_ascii(self):
        response = self.client.post(
            '/api/drivers/', self.payload(national_id='۰۰۱۲۳۴۵۶۷۸'), format='json'
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['national_id'], '0012345678')

    def test_arabic_indic_digits_are_normalized_to_ascii(self):
        response = self.client.post(
            '/api/drivers/', self.payload(national_id='٠٠١٢٣٤٥٦٧٨'), format='json'
        )
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['national_id'], '0012345678')

    def test_invalid_national_ids_are_rejected_on_create(self):
        for value in ('123456789', '12345678901', '12345abcde', '۱۲۳۴۵۶۷۸۹x'):
            with self.subTest(value=value):
                response = self.client.post(
                    '/api/drivers/', self.payload(national_id=value), format='json'
                )
                self.assertEqual(response.status_code, 400, response.data)
                self.assertFalse(Driver.objects.filter(mobile='09120000002').exists())

    def test_invalid_national_ids_are_rejected_on_update_without_mutation(self):
        for value in ('123456789', '12345678901', '12345abcde'):
            with self.subTest(value=value):
                response = self.client.patch(
                    f'/api/drivers/{self.driver.pk}/', {'national_id': value}, format='json'
                )
                self.assertEqual(response.status_code, 400, response.data)
                self.driver.refresh_from_db()
                self.assertEqual(self.driver.national_id, '')

    def test_persian_and_arabic_digits_are_normalized_on_update(self):
        for value in ('۰۰۱۲۳۴۵۶۷۸', '٠٠١٢٣٤٥٦٧٨'):
            with self.subTest(value=value):
                response = self.client.patch(
                    f'/api/drivers/{self.driver.pk}/', {'national_id': value}, format='json'
                )
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response.data['national_id'], '0012345678')

    def test_national_id_can_be_cleared(self):
        self.driver.national_id = '0012345678'
        self.driver.save(update_fields=['national_id'])
        response = self.client.patch(
            f'/api/drivers/{self.driver.pk}/', {'national_id': ''}, format='json'
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.driver.refresh_from_db()
        self.assertEqual(self.driver.national_id, '')

    def test_omitted_national_id_is_preserved_on_partial_update(self):
        self.driver.national_id = '0012345678'
        self.driver.save(update_fields=['national_id'])
        response = self.client.patch(
            f'/api/drivers/{self.driver.pk}/', {'mobile': '09129998877'}, format='json'
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.driver.refresh_from_db()
        self.assertEqual(self.driver.national_id, '0012345678')
