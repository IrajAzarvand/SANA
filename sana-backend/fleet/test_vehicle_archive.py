from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from fleet.models import Device, Driver, DriverVehicleAssignment, Vehicle
from organizations.models import Organization


class VehicleArchiveApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.organization = Organization.objects.create(
            name='Vehicle Archive Organization',
            code='VEH-ARCHIVE-ORG',
        )
        self.other_organization = Organization.objects.create(
            name='Other Vehicle Archive Organization',
            code='VEH-ARCHIVE-OTHER',
        )
        self.main_user = User.objects.create_user(
            username='vehicle-archive-manager',
            password='test-password',
            account_type='organization',
            role='main_user',
            organization=self.organization,
        )
        self.other_main_user = User.objects.create_user(
            username='vehicle-archive-other-manager',
            password='test-password',
            account_type='organization',
            role='main_user',
            organization=self.other_organization,
        )
        self.site_admin = User.objects.create_user(
            username='vehicle-archive-admin',
            password='test-password',
            account_type='admin',
            role='site_admin',
        )
        self.vehicle = Vehicle.objects.create(
            organization=self.organization,
            plate='12الف345',
        )

    def test_main_user_can_archive_own_vehicle_after_exact_plate_confirmation(self):
        self.client.force_authenticate(user=self.main_user)

        response = self.client.post(
            f'/api/vehicles/{self.vehicle.pk}/archive/',
            {'confirm_plate': '12الف345'},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.vehicle.refresh_from_db()
        self.assertTrue(self.vehicle.is_archived)
        self.assertEqual(self.vehicle.archived_by_id, self.main_user.pk)
        self.assertIsNotNone(self.vehicle.archived_at)

    def test_archive_requires_exact_plate_confirmation(self):
        self.client.force_authenticate(user=self.main_user)

        response = self.client.post(
            f'/api/vehicles/{self.vehicle.pk}/archive/',
            {'confirm_plate': 'wrong-plate'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.vehicle.refresh_from_db()
        self.assertFalse(self.vehicle.is_archived)

    def test_main_user_cannot_archive_vehicle_from_another_organization(self):
        other_vehicle = Vehicle.objects.create(
            organization=self.other_organization,
            plate='22ب456',
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.client.post(
            f'/api/vehicles/{other_vehicle.pk}/archive/',
            {'confirm_plate': other_vehicle.plate},
            format='json',
        )

        self.assertEqual(response.status_code, 404)
        other_vehicle.refresh_from_db()
        self.assertFalse(other_vehicle.is_archived)

    def test_archive_is_blocked_while_a_device_is_attached(self):
        Device.objects.create(imei='359710000000001', vehicle=self.vehicle)
        self.client.force_authenticate(user=self.main_user)

        response = self.client.post(
            f'/api/vehicles/{self.vehicle.pk}/archive/',
            {'confirm_plate': self.vehicle.plate},
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Vehicle.objects.get(pk=self.vehicle.pk).is_archived)

    def test_archive_is_blocked_while_a_driver_assignment_is_active(self):
        driver = Driver.objects.create(
            organization=self.organization,
            first_name='Archive',
            last_name='Driver',
            mobile='09120000000',
        )
        DriverVehicleAssignment.objects.create(
            driver=driver,
            vehicle=self.vehicle,
            started_at=timezone.now() - timedelta(days=1),
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.client.post(
            f'/api/vehicles/{self.vehicle.pk}/archive/',
            {'confirm_plate': self.vehicle.plate},
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Vehicle.objects.get(pk=self.vehicle.pk).is_archived)

    def test_archived_vehicle_is_hidden_from_normal_lists_and_visible_only_to_admin_archive_filter(self):
        self.vehicle.is_archived = True
        self.vehicle.archived_at = timezone.now()
        self.vehicle.save(update_fields=['is_archived', 'archived_at'])

        self.client.force_authenticate(user=self.main_user)
        normal_response = self.client.get('/api/vehicles/')
        self.assertEqual(normal_response.status_code, 200)
        normal_results = normal_response.data.get('results', normal_response.data)
        self.assertFalse(any(item['id'] == self.vehicle.pk for item in normal_results))

        self.client.force_authenticate(user=self.site_admin)
        archived_response = self.client.get('/api/vehicles/?include_archived=true')
        self.assertEqual(archived_response.status_code, 200)
        archived_results = archived_response.data.get('results', archived_response.data)
        archived_item = next(item for item in archived_results if item['id'] == self.vehicle.pk)
        self.assertTrue(archived_item['is_archived'])

    def test_completed_driver_assignment_history_is_preserved_when_vehicle_is_archived(self):
        driver = Driver.objects.create(
            organization=self.organization,
            first_name='Historical',
            last_name='Driver',
            mobile='09120000001',
        )
        assignment = DriverVehicleAssignment.objects.create(
            driver=driver,
            vehicle=self.vehicle,
            started_at=timezone.now() - timedelta(days=3),
            ended_at=timezone.now() - timedelta(days=1),
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.client.post(
            f'/api/vehicles/{self.vehicle.pk}/archive/',
            {'confirm_plate': self.vehicle.plate},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(DriverVehicleAssignment.objects.filter(pk=assignment.pk, vehicle=self.vehicle).exists())

    def test_only_site_admin_can_restore_and_hard_delete_is_disabled(self):
        self.client.force_authenticate(user=self.main_user)
        archived = self.client.post(
            f'/api/vehicles/{self.vehicle.pk}/archive/',
            {'confirm_plate': self.vehicle.plate},
            format='json',
        )
        self.assertEqual(archived.status_code, 200, archived.data)

        denied = self.client.post(f'/api/vehicles/{self.vehicle.pk}/restore/')
        self.assertEqual(denied.status_code, 403)

        self.client.force_authenticate(user=self.site_admin)
        restored = self.client.post(f'/api/vehicles/{self.vehicle.pk}/restore/')
        self.assertEqual(restored.status_code, 200, restored.data)
        self.vehicle.refresh_from_db()
        self.assertFalse(self.vehicle.is_archived)
        self.assertEqual(self.vehicle.restored_by_id, self.site_admin.pk)
        self.assertIsNotNone(self.vehicle.restored_at)
        self.assertIsNotNone(self.vehicle.archived_at)
        self.assertEqual(self.vehicle.archived_by_id, self.main_user.pk)

        deleted = self.client.delete(f'/api/vehicles/{self.vehicle.pk}/')
        self.assertEqual(deleted.status_code, 405)
        self.assertTrue(Vehicle.objects.filter(pk=self.vehicle.pk).exists())
