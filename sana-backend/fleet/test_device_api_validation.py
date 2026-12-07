from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User
from fleet.models import Device
from organizations.models import Branch, Organization


MAX_DATABASE_ID = (2 ** 63) - 1


class DeviceApiValidationTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username='device-api-validation-admin',
            password='test-password',
            role='site_admin',
            account_type='admin',
            is_staff=True,
            is_superuser=True,
        )
        self.personal_owner = User.objects.create_user(
            username='device-api-validation-personal',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        self.organization = Organization.objects.create(
            name='Device API Validation Organization',
            code='DEVICE-API-VALIDATION-ORG',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Device API Validation Branch',
            code='DEVICE-API-VALIDATION-BRANCH',
            status='active',
        )
        self.device = Device.objects.create(
            imei='860000000008701',
            organization=self.organization,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    @patch('fleet.views.traccar_devices', return_value=[])
    def test_device_list_rejects_malformed_branch_and_organization_filters(self, _traccar):
        invalid_values = (
            'abc',
            '0',
            '-1',
            '1.5',
            ' 1 ',
            str(MAX_DATABASE_ID + 1),
        )
        for parameter in ('branch', 'organization'):
            for value in invalid_values:
                with self.subTest(parameter=parameter, value=value):
                    response = self.client.get('/api/devices/', {parameter: value})
                    self.assertEqual(response.status_code, 400, response.data)

    @patch('fleet.views.traccar_devices', return_value=[])
    def test_device_list_accepts_valid_branch_and_organization_filters(self, _traccar):
        self.device.branch = self.branch
        self.device.save(update_fields=['branch', 'updated_at'])

        branch_response = self.client.get('/api/devices/', {'branch': str(self.branch.pk)})
        organization_response = self.client.get(
            '/api/devices/', {'organization': str(self.organization.pk)}
        )

        self.assertEqual(branch_response.status_code, 200, branch_response.data)
        self.assertEqual(organization_response.status_code, 200, organization_response.data)
        self.assertEqual(
            [row['id'] for row in branch_response.data['results']],
            [self.device.pk],
        )
        self.assertEqual(
            [row['id'] for row in organization_response.data['results']],
            [self.device.pk],
        )

    def test_device_history_endpoints_reject_malformed_and_oversized_device_filters(self):
        endpoints = (
            '/api/device-lifecycle-events/',
            '/api/device-replacement-relations/',
            '/api/device-operations/',
            '/api/device-ownership-history/',
            '/api/device-customer-access-history/',
        )
        invalid_values = ('abc', ' 1 ', '0', str(MAX_DATABASE_ID + 1))
        for endpoint in endpoints:
            for value in invalid_values:
                with self.subTest(endpoint=endpoint, value=value):
                    response = self.client.get(endpoint, {'device': value})
                    self.assertEqual(response.status_code, 400, response.data)

    def test_report_history_rejects_oversized_and_noncanonical_device_ids(self):
        for value in (str(MAX_DATABASE_ID + 1), ' 1 ', '1.5', 'abc'):
            with self.subTest(value=value):
                response = self.client.get(
                    '/api/devices/report-history/', {'device_id': value}
                )
                self.assertEqual(response.status_code, 400, response.data)

    def test_branch_assignment_actions_reject_invalid_database_ids(self):
        invalid_values = ('abc', ' 1 ', '', '0', str(MAX_DATABASE_ID + 1))
        for action in ('assign-branch', 'change-branch'):
            for value in invalid_values:
                with self.subTest(action=action, value=value):
                    response = self.client.post(
                        f'/api/devices/{self.device.pk}/{action}/',
                        {'branch_id': value},
                        format='json',
                    )
                    self.assertEqual(response.status_code, 400, response.data)

    def test_device_and_operation_detail_routes_reject_oversized_ids(self):
        oversized_id = str(MAX_DATABASE_ID + 1)
        for url in (
            f'/api/devices/{oversized_id}/',
            f'/api/device-operations/{oversized_id}/',
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 400, response.data)

    def test_device_creation_rejects_two_legal_owner_types(self):
        response = self.client.post(
            '/api/devices/',
            {
                'imei': '860000000008702',
                'organization': self.organization.pk,
                'owner_user': self.personal_owner.pk,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('owner_user', response.data)
        self.assertFalse(Device.objects.filter(imei='860000000008702').exists())

    def test_device_creation_rejects_nonwarehouse_initial_management_status(self):
        response = self.client.post(
            '/api/devices/',
            {
                'imei': '860000000008703',
                'management_status': 'active',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('management_status', response.data)
        self.assertFalse(Device.objects.filter(imei='860000000008703').exists())

    def test_device_update_cannot_bypass_operation_history_to_change_status(self):
        response = self.client.patch(
            f'/api/devices/{self.device.pk}/',
            {'management_status': 'faulty'},
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('management_status', response.data)
        self.device.refresh_from_db()
        self.assertEqual(self.device.management_status, 'warehouse')
