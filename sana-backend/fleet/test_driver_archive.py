from datetime import timedelta

from django.core.exceptions import ValidationError as DjangoValidationError
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from fleet.models import Driver, DriverVehicleAssignment, Vehicle
from organizations.models import Branch, Organization


class DriverArchiveApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.organization = Organization.objects.create(
            name='Driver Archive Organization',
            code='DRV-ARCHIVE-ORG',
        )
        self.other_organization = Organization.objects.create(
            name='Other Driver Archive Organization',
            code='DRV-ARCHIVE-OTHER',
        )
        self.main_user = User.objects.create_user(
            username='driver-archive-manager',
            password='test-password',
            account_type='organization',
            role='main_user',
            organization=self.organization,
        )
        self.other_main_user = User.objects.create_user(
            username='driver-archive-other-manager',
            password='test-password',
            account_type='organization',
            role='main_user',
            organization=self.other_organization,
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='شعبه بایگانی',
            code='DRV-ARCHIVE-BR',
        )
        self.branch_manager = User.objects.create_user(
            username='driver-archive-branch-manager',
            password='test-password',
            account_type='organization',
            role='branch_manager',
            organization=self.organization,
            branch=self.branch,
        )
        self.personal_user = User.objects.create_user(
            username='driver-archive-personal',
            password='test-password',
            account_type='personal',
            role='personal_user',
        )
        self.site_admin = User.objects.create_user(
            username='driver-archive-admin',
            password='test-password',
            account_type='admin',
            role='site_admin',
        )
        self.driver = Driver.objects.create(
            organization=self.organization,
            first_name='آزمایشی',
            last_name='راننده',
            mobile='09120000111',
        )
        self.vehicle = Vehicle.objects.create(
            organization=self.organization,
            plate='12الف345',
        )

    def archive(self, driver=None, name='آزمایشی راننده'):
        driver = driver or self.driver
        return self.client.post(
            f'/api/drivers/{driver.pk}/archive/',
            {'confirm_name': name},
            format='json',
        )

    def test_main_user_can_archive_own_driver_with_exact_name_confirmation(self):
        self.client.force_authenticate(user=self.main_user)

        response = self.archive()

        self.assertEqual(response.status_code, 200, response.data)
        self.driver.refresh_from_db()
        self.assertTrue(self.driver.is_archived)
        self.assertEqual(self.driver.archived_by_id, self.main_user.pk)
        self.assertIsNotNone(self.driver.archived_at)

    def test_wrong_name_confirmation_does_not_archive_driver(self):
        self.client.force_authenticate(user=self.main_user)

        response = self.archive(name='نام اشتباه')

        self.assertEqual(response.status_code, 400)
        self.driver.refresh_from_db()
        self.assertFalse(self.driver.is_archived)

    def test_driver_with_active_vehicle_assignment_cannot_be_archived(self):
        DriverVehicleAssignment.objects.create(
            driver=self.driver,
            vehicle=self.vehicle,
            started_at=timezone.now() - timedelta(hours=2),
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.archive()

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Driver.objects.get(pk=self.driver.pk).is_archived)

    def test_completed_assignment_history_is_preserved_after_archive(self):
        assignment = DriverVehicleAssignment.objects.create(
            driver=self.driver,
            vehicle=self.vehicle,
            started_at=timezone.now() - timedelta(days=3),
            ended_at=timezone.now() - timedelta(days=1),
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.archive()

        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(DriverVehicleAssignment.objects.filter(pk=assignment.pk, driver=self.driver).exists())

    def test_archived_driver_is_hidden_by_default_and_visible_only_to_admin_filter(self):
        self.driver.is_archived = True
        self.driver.archived_at = timezone.now()
        self.driver.save(update_fields=['is_archived', 'archived_at'])

        self.client.force_authenticate(user=self.main_user)
        normal = self.client.get('/api/drivers/')
        self.assertEqual(normal.status_code, 200)
        normal_results = normal.data.get('results', normal.data)
        self.assertFalse(any(item['id'] == self.driver.pk for item in normal_results))

        self.client.force_authenticate(user=self.site_admin)
        archived = self.client.get('/api/drivers/?include_archived=true')
        self.assertEqual(archived.status_code, 200)
        archived_results = archived.data.get('results', archived.data)
        item = next(item for item in archived_results if item['id'] == self.driver.pk)
        self.assertTrue(item['is_archived'])

    def test_only_site_admin_can_restore_driver(self):
        self.client.force_authenticate(user=self.main_user)
        archived = self.archive()
        self.assertEqual(archived.status_code, 200, archived.data)

        denied = self.client.post(f'/api/drivers/{self.driver.pk}/restore/')
        self.assertEqual(denied.status_code, 403)

        self.client.force_authenticate(user=self.site_admin)
        restored = self.client.post(f'/api/drivers/{self.driver.pk}/restore/')
        self.assertEqual(restored.status_code, 200, restored.data)
        self.driver.refresh_from_db()
        self.assertFalse(self.driver.is_archived)
        self.assertEqual(self.driver.restored_by_id, self.site_admin.pk)
        self.assertIsNotNone(self.driver.restored_at)
        self.assertEqual(self.driver.archived_by_id, self.main_user.pk)

    def test_hard_delete_is_disabled_and_assignment_history_is_protected(self):
        assignment = DriverVehicleAssignment.objects.create(
            driver=self.driver,
            vehicle=self.vehicle,
            started_at=timezone.now() - timedelta(days=2),
            ended_at=timezone.now() - timedelta(days=1),
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.client.delete(f'/api/drivers/{self.driver.pk}/')

        self.assertEqual(response.status_code, 405)
        self.assertTrue(Driver.objects.filter(pk=self.driver.pk).exists())
        self.assertTrue(DriverVehicleAssignment.objects.filter(pk=assignment.pk).exists())
        with self.assertRaises(DjangoValidationError):
            self.driver.delete()

    def test_archived_driver_cannot_receive_new_vehicle_assignment(self):
        self.driver.is_archived = True
        self.driver.archived_at = timezone.now()
        self.driver.save(update_fields=['is_archived', 'archived_at'])
        self.client.force_authenticate(user=self.main_user)

        response = self.client.post(
            '/api/driver-vehicle-assignments/',
            {
                'driver': self.driver.pk,
                'vehicle': self.vehicle.pk,
                'started_at': timezone.now().isoformat(),
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(DriverVehicleAssignment.objects.filter(driver=self.driver).exists())

    def test_main_user_cannot_archive_driver_from_another_organization(self):
        foreign_driver = Driver.objects.create(
            organization=self.other_organization,
            first_name='خارجی',
            last_name='راننده',
            mobile='09120000112',
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.archive(driver=foreign_driver, name='خارجی راننده')

        self.assertEqual(response.status_code, 404)
        foreign_driver.refresh_from_db()
        self.assertFalse(foreign_driver.is_archived)

    def test_site_admin_can_archive_driver_from_another_organization(self):
        foreign_driver = Driver.objects.create(
            organization=self.other_organization,
            first_name='ادمین',
            last_name='راننده',
            mobile='09120000113',
        )
        self.client.force_authenticate(user=self.site_admin)

        response = self.archive(driver=foreign_driver, name='ادمین راننده')

        self.assertEqual(response.status_code, 200, response.data)
        foreign_driver.refresh_from_db()
        self.assertTrue(foreign_driver.is_archived)
        self.assertEqual(foreign_driver.archived_by_id, self.site_admin.pk)

    def test_branch_manager_and_personal_user_cannot_archive_driver(self):
        for user in (self.branch_manager, self.personal_user):
            self.client.force_authenticate(user=user)
            response = self.archive()
            self.assertEqual(response.status_code, 403)
        self.driver.refresh_from_db()
        self.assertFalse(self.driver.is_archived)

    def test_main_user_cannot_include_archived_drivers(self):
        self.driver.is_archived = True
        self.driver.archived_at = timezone.now()
        self.driver.save(update_fields=['is_archived', 'archived_at'])
        self.client.force_authenticate(user=self.main_user)

        response = self.client.get('/api/drivers/?include_archived=true')

        self.assertEqual(response.status_code, 200)
        results = response.data.get('results', response.data)
        self.assertFalse(any(item['id'] == self.driver.pk for item in results))
