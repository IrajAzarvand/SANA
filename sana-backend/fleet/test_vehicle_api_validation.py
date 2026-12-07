from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User
from fleet.models import Device, Vehicle
from organizations.models import Organization, Branch


class VehicleApiValidationTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name='Vehicle API Validation Organization',
            code='VEH-API-VALIDATION',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Vehicle API Validation Branch',
            code='VEH-API-VALIDATION-BR',
        )
        self.admin = User.objects.create_user(
            username='vehicle-api-validation-admin',
            password='test-password',
            role='site_admin',
            account_type='admin',
        )
        self.vehicle = Vehicle.objects.create(
            organization=self.organization,
            branch=self.branch,
            plate='API-VAL-001',
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def test_vehicle_identifier_filters_reject_malformed_values(self):
        for parameter in ('branch', 'organization', 'owner_user', 'vehicle_type'):
            with self.subTest(parameter=parameter):
                response = self.client.get('/api/vehicles/', {parameter: 'not-an-id'})
                self.assertEqual(response.status_code, 400, response.data)
                self.assertIn(parameter, response.data)

    def test_vehicle_identifier_filters_reject_non_positive_and_fractional_values(self):
        for parameter in ('branch', 'organization', 'owner_user', 'vehicle_type'):
            for value in ('0', '-1', '1.5'):
                with self.subTest(parameter=parameter, value=value):
                    response = self.client.get('/api/vehicles/', {parameter: value})
                    self.assertEqual(response.status_code, 400, response.data)

    def test_vehicle_branch_cannot_be_cleared_while_device_is_attached(self):
        device = Device.objects.create(
            imei='359710000000099',
            organization=self.organization,
            branch=self.branch,
            vehicle=self.vehicle,
            management_status='active',
        )

        response = self.client.patch(
            f'/api/vehicles/{self.vehicle.pk}/',
            {'branch': None},
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.vehicle.refresh_from_db()
        device.refresh_from_db()
        self.assertEqual(self.vehicle.branch_id, self.branch.pk)
        self.assertEqual(device.branch_id, self.branch.pk)
        self.assertEqual(device.vehicle_id, self.vehicle.pk)

    def test_vehicle_branch_can_be_cleared_after_attached_device_is_released(self):
        device = Device.objects.create(
            imei='359710000000098',
            organization=self.organization,
            branch=self.branch,
            vehicle=self.vehicle,
            management_status='active',
        )
        device.vehicle = None
        device.save(update_fields=['vehicle', 'updated_at'])

        response = self.client.patch(
            f'/api/vehicles/{self.vehicle.pk}/',
            {'branch': None},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.vehicle.refresh_from_db()
        self.assertIsNone(self.vehicle.branch_id)
