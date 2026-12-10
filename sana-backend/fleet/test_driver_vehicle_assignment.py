from datetime import timedelta

from django.db import IntegrityError, transaction

from django.core.exceptions import ValidationError as DjangoValidationError
from django.test import TestCase
from django.utils.dateparse import parse_datetime
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from fleet.models import Device, Driver, DriverVehicleAssignment, Vehicle
from organizations.models import Branch, Organization


class DriverVehicleAssignmentApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.organization = Organization.objects.create(
            name='سازمان تخصیص راننده',
            code='DRV-ASG-A',
        )
        self.other_organization = Organization.objects.create(
            name='سازمان دیگر تخصیص',
            code='DRV-ASG-B',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='شعبه اول تخصیص',
            code='DRV-ASG-BR1',
        )
        self.other_branch = Branch.objects.create(
            organization=self.organization,
            name='شعبه دوم تخصیص',
            code='DRV-ASG-BR2',
        )
        self.main_user = User.objects.create_user(
            username='driver-assignment-main',
            password='test-password',
            account_type='organization',
            role='main_user',
            organization=self.organization,
        )
        self.branch_manager = User.objects.create_user(
            username='driver-assignment-branch',
            password='test-password',
            account_type='organization',
            role='branch_manager',
            organization=self.organization,
            branch=self.branch,
        )
        self.personal_user = User.objects.create_user(
            username='driver-assignment-personal',
            password='test-password',
            account_type='personal',
            role='personal_user',
        )
        self.site_admin = User.objects.create_user(
            username='driver-assignment-admin',
            password='test-password',
            account_type='admin',
            role='site_admin',
        )
        self.driver = Driver.objects.create(
            organization=self.organization,
            branch=self.branch,
            first_name='راننده',
            last_name='آزمایشی',
            mobile='09120000321',
        )
        self.vehicle = Vehicle.objects.create(
            organization=self.organization,
            branch=self.branch,
            plate='۲۱الف۳۲۱',
        )

    def assignment_payload(self, **overrides):
        payload = {
            'driver': self.driver.pk,
            'vehicle': self.vehicle.pk,
            'started_at': (timezone.now() - timedelta(hours=1)).isoformat(),
        }
        payload.update(overrides)
        return payload

    def test_main_user_can_assign_own_organization_driver_to_vehicle(self):
        self.client.force_authenticate(user=self.main_user)

        response = self.client.post(
            '/api/driver-vehicle-assignments/',
            self.assignment_payload(),
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        assignment = DriverVehicleAssignment.objects.get()
        self.assertEqual(assignment.driver_id, self.driver.pk)
        self.assertEqual(assignment.vehicle_id, self.vehicle.pk)
        self.assertIsNone(assignment.ended_at)

    def test_site_admin_can_assign_driver_across_organizations(self):
        foreign_branch = Branch.objects.create(
            organization=self.other_organization,
            name='شعبه سازمان دوم',
            code='DRV-ASG-FOREIGN-BR',
        )
        foreign_driver = Driver.objects.create(
            organization=self.other_organization,
            branch=foreign_branch,
            first_name='راننده',
            last_name='سازمان دوم',
            mobile='09120000322',
        )
        foreign_vehicle = Vehicle.objects.create(
            organization=self.other_organization,
            branch=foreign_branch,
            plate='۲۲ب۳۲۲',
        )
        self.client.force_authenticate(user=self.site_admin)

        response = self.client.post(
            '/api/driver-vehicle-assignments/',
            self.assignment_payload(
                driver=foreign_driver.pk,
                vehicle=foreign_vehicle.pk,
            ),
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        assignment = DriverVehicleAssignment.objects.get()
        self.assertEqual(assignment.driver_id, foreign_driver.pk)
        self.assertEqual(assignment.vehicle_id, foreign_vehicle.pk)

    def test_main_user_cannot_assign_foreign_organization_driver_or_vehicle(self):
        foreign_driver = Driver.objects.create(
            organization=self.other_organization,
            first_name='راننده',
            last_name='خارجی',
            mobile='09120000323',
        )
        foreign_vehicle = Vehicle.objects.create(
            organization=self.other_organization,
            plate='۲۳ب۳۲۳',
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.client.post(
            '/api/driver-vehicle-assignments/',
            self.assignment_payload(
                driver=foreign_driver.pk,
                vehicle=foreign_vehicle.pk,
            ),
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(DriverVehicleAssignment.objects.exists())

    def test_assignment_rejects_driver_and_vehicle_from_different_organizations(self):
        foreign_vehicle = Vehicle.objects.create(
            organization=self.other_organization,
            plate='۲۴ب۳۲۴',
        )
        self.client.force_authenticate(user=self.site_admin)

        response = self.client.post(
            '/api/driver-vehicle-assignments/',
            self.assignment_payload(vehicle=foreign_vehicle.pk),
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(DriverVehicleAssignment.objects.exists())

    def test_assignment_rejects_incompatible_nonempty_branches(self):
        other_branch_vehicle = Vehicle.objects.create(
            organization=self.organization,
            branch=self.other_branch,
            plate='۲۵الف۳۲۵',
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.client.post(
            '/api/driver-vehicle-assignments/',
            self.assignment_payload(vehicle=other_branch_vehicle.pk),
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(DriverVehicleAssignment.objects.exists())

    def test_archived_vehicle_cannot_receive_assignment(self):
        self.vehicle.is_archived = True
        self.vehicle.archived_at = timezone.now()
        self.vehicle.save(update_fields=['is_archived', 'archived_at'])
        self.client.force_authenticate(user=self.main_user)

        response = self.client.post(
            '/api/driver-vehicle-assignments/',
            self.assignment_payload(),
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(DriverVehicleAssignment.objects.exists())

    def test_assignment_rejects_end_time_not_after_start_time(self):
        started_at = timezone.now() - timedelta(hours=1)
        self.client.force_authenticate(user=self.main_user)

        response = self.client.post(
            '/api/driver-vehicle-assignments/',
            self.assignment_payload(
                started_at=started_at.isoformat(),
                ended_at=started_at.isoformat(),
            ),
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(DriverVehicleAssignment.objects.exists())

    def test_new_assignment_cannot_be_created_with_an_ended_at_timestamp(self):
        self.client.force_authenticate(user=self.main_user)
        response = self.client.post(
            '/api/driver-vehicle-assignments/',
            self.assignment_payload(
                ended_at=(timezone.now() + timedelta(hours=1)).isoformat(),
            ),
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('ended_at', response.data)
        self.assertFalse(DriverVehicleAssignment.objects.exists())

    def test_assignment_rejects_overlapping_period_for_same_vehicle(self):
        started_at = timezone.now() - timedelta(hours=2)
        DriverVehicleAssignment.objects.create(
            driver=self.driver,
            vehicle=self.vehicle,
            started_at=started_at,
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.client.post(
            '/api/driver-vehicle-assignments/',
            self.assignment_payload(started_at=(started_at + timedelta(minutes=30)).isoformat()),
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(DriverVehicleAssignment.objects.count(), 1)

    def test_database_rejects_a_second_open_assignment_for_one_driver(self):
        other_vehicle = Vehicle.objects.create(
            organization=self.organization,
            branch=self.branch,
            plate='۲۸الف۳۲۸',
        )
        DriverVehicleAssignment.objects.create(
            driver=self.driver,
            vehicle=self.vehicle,
            started_at=timezone.now() - timedelta(hours=2),
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                DriverVehicleAssignment.objects.create(
                    driver=self.driver,
                    vehicle=other_vehicle,
                    started_at=timezone.now() - timedelta(hours=1),
                )

    def test_database_rejects_a_second_open_assignment_for_one_vehicle(self):
        other_driver = Driver.objects.create(
            organization=self.organization,
            branch=self.branch,
            first_name='راننده دوم',
            last_name='آزمایشی',
            mobile='09120000326',
        )
        DriverVehicleAssignment.objects.create(
            driver=self.driver,
            vehicle=self.vehicle,
            started_at=timezone.now() - timedelta(hours=2),
        )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                DriverVehicleAssignment.objects.create(
                    driver=other_driver,
                    vehicle=self.vehicle,
                    started_at=timezone.now() - timedelta(hours=1),
                )

    def test_driver_cannot_have_overlapping_assignments_to_different_vehicles(self):
        other_vehicle = Vehicle.objects.create(
            organization=self.organization,
            branch=self.branch,
            plate='۲۹الف۳۲۹',
        )
        started_at = timezone.now() - timedelta(hours=2)
        DriverVehicleAssignment.objects.create(
            driver=self.driver,
            vehicle=self.vehicle,
            started_at=started_at,
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.client.post(
            '/api/driver-vehicle-assignments/',
            self.assignment_payload(
                vehicle=other_vehicle.pk,
                started_at=(started_at + timedelta(minutes=30)).isoformat(),
            ),
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('driver', response.data)
        self.assertEqual(DriverVehicleAssignment.objects.count(), 1)

    def test_driver_can_receive_sequential_non_overlapping_assignments(self):
        other_vehicle = Vehicle.objects.create(
            organization=self.organization,
            branch=self.branch,
            plate='۳۰الف۳۳۰',
        )
        started_at = timezone.now() - timedelta(hours=2)
        ended_at = started_at + timedelta(minutes=45)
        DriverVehicleAssignment.objects.create(
            driver=self.driver,
            vehicle=self.vehicle,
            started_at=started_at,
            ended_at=ended_at,
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.client.post(
            '/api/driver-vehicle-assignments/',
            self.assignment_payload(
                vehicle=other_vehicle.pk,
                started_at=ended_at.isoformat(),
            ),
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(DriverVehicleAssignment.objects.count(), 2)

    def test_branch_manager_and_personal_user_cannot_create_assignments(self):
        for user in (self.branch_manager, self.personal_user):
            self.client.force_authenticate(user=user)
            response = self.client.post(
                '/api/driver-vehicle-assignments/',
                self.assignment_payload(),
                format='json',
            )
            self.assertEqual(response.status_code, 403, response.data)
        self.assertFalse(DriverVehicleAssignment.objects.exists())

    def test_branch_manager_history_is_limited_to_own_branch(self):
        own_assignment = DriverVehicleAssignment.objects.create(
            driver=self.driver,
            vehicle=self.vehicle,
            started_at=timezone.now() - timedelta(hours=2),
        )
        other_branch_driver = Driver.objects.create(
            organization=self.organization,
            branch=self.other_branch,
            first_name='راننده',
            last_name='شعبه دوم',
            mobile='09120000324',
        )
        other_branch_vehicle = Vehicle.objects.create(
            organization=self.organization,
            branch=self.other_branch,
            plate='۲۶الف۳۲۶',
        )
        other_assignment = DriverVehicleAssignment.objects.create(
            driver=other_branch_driver,
            vehicle=other_branch_vehicle,
            started_at=timezone.now() - timedelta(hours=2),
        )
        self.client.force_authenticate(user=self.branch_manager)

        response = self.client.get('/api/driver-vehicle-assignments/')

        self.assertEqual(response.status_code, 200, response.data)
        results = response.data.get('results', response.data)
        ids = {item['id'] for item in results}
        self.assertIn(own_assignment.pk, ids)
        self.assertNotIn(other_assignment.pk, ids)


    def test_branch_manager_keeps_history_after_driver_moves_to_another_branch(self):
        assignment = DriverVehicleAssignment.objects.create(
            driver=self.driver,
            vehicle=self.vehicle,
            started_at=timezone.now() - timedelta(hours=2),
        )

        self.client.force_authenticate(user=self.main_user)
        transfer = self.client.patch(
            f'/api/drivers/{self.driver.pk}/',
            {
                'branch': self.other_branch.pk,
                'release_active_assignment': True,
            },
            format='json',
        )
        self.assertEqual(transfer.status_code, 200, transfer.data)

        assignment.refresh_from_db()
        self.assertIsNotNone(assignment.ended_at)
        self.assertEqual(assignment.branch_id, self.branch.pk)

        self.client.force_authenticate(user=self.branch_manager)
        response = self.client.get('/api/driver-vehicle-assignments/')
        self.assertEqual(response.status_code, 200, response.data)
        results = response.data.get('results', response.data)
        item = next((row for row in results if row['id'] == assignment.pk), None)
        self.assertIsNotNone(item)
        self.assertEqual(item['branch'], self.branch.pk)
        self.assertEqual(item['branch_name'], self.branch.name)

    def test_assignment_history_includes_vehicle_and_full_datetime_fields(self):
        started_at = (timezone.now() - timedelta(days=2, hours=3)).replace(microsecond=0)
        ended_at = (timezone.now() - timedelta(days=1, hours=2)).replace(microsecond=0)
        assignment = DriverVehicleAssignment.objects.create(
            driver=self.driver,
            vehicle=self.vehicle,
            started_at=started_at,
            ended_at=ended_at,
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.client.get(
            '/api/driver-vehicle-assignments/',
            {'driver': self.driver.pk},
        )

        self.assertEqual(response.status_code, 200, response.data)
        results = response.data.get('results', response.data)
        self.assertEqual(len(results), 1)
        item = results[0]
        self.assertEqual(item['id'], assignment.pk)
        self.assertEqual(item['vehicle_plate'], self.vehicle.plate)
        # Compare instants rather than serialized offsets: the API emits the
        # configured local timezone (+03:30), not necessarily UTC with a Z suffix.
        self.assertEqual(parse_datetime(item['started_at']), started_at)
        self.assertEqual(parse_datetime(item['ended_at']), ended_at)

    def test_personal_user_cannot_view_any_assignment_history(self):
        DriverVehicleAssignment.objects.create(
            driver=self.driver,
            vehicle=self.vehicle,
            started_at=timezone.now() - timedelta(hours=2),
        )
        self.client.force_authenticate(user=self.personal_user)

        response = self.client.get(
            '/api/driver-vehicle-assignments/',
            {'driver': self.driver.pk},
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data.get('results', response.data), [])

    def test_branch_manager_cannot_bypass_branch_scope_with_driver_filter(self):
        other_branch_driver = Driver.objects.create(
            organization=self.organization,
            branch=self.other_branch,
            first_name='راننده',
            last_name='شعبه دیگر',
            mobile='09120000325',
        )
        other_branch_vehicle = Vehicle.objects.create(
            organization=self.organization,
            branch=self.other_branch,
            plate='۲۷الف۳۲۷',
        )
        DriverVehicleAssignment.objects.create(
            driver=other_branch_driver,
            vehicle=other_branch_vehicle,
            started_at=timezone.now() - timedelta(hours=2),
        )
        self.client.force_authenticate(user=self.branch_manager)

        response = self.client.get(
            '/api/driver-vehicle-assignments/',
            {'driver': other_branch_driver.pk},
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data.get('results', response.data), [])

    def test_assignment_history_identity_fields_cannot_be_modified(self):
        assignment = DriverVehicleAssignment.objects.create(
            driver=self.driver,
            vehicle=self.vehicle,
            started_at=timezone.now() - timedelta(hours=2),
        )
        other_driver = Driver.objects.create(
            organization=self.organization,
            branch=self.branch,
            first_name='راننده',
            last_name='دوم',
            mobile='09120000326',
        )
        other_vehicle = Vehicle.objects.create(
            organization=self.organization,
            branch=self.branch,
            plate='۲۸الف۳۲۸',
        )
        self.client.force_authenticate(user=self.main_user)

        attempts = (
            {'driver': other_driver.pk},
            {'vehicle': other_vehicle.pk},
            {'started_at': (assignment.started_at + timedelta(minutes=5)).isoformat()},
        )
        for payload in attempts:
            response = self.client.patch(
                f'/api/driver-vehicle-assignments/{assignment.pk}/',
                payload,
                format='json',
            )
            self.assertEqual(response.status_code, 400, response.data)

        assignment.refresh_from_db()
        self.assertEqual(assignment.driver_id, self.driver.pk)
        self.assertEqual(assignment.vehicle_id, self.vehicle.pk)

    def test_ended_assignment_cannot_be_reopened_or_retimed(self):
        original_end = timezone.now() - timedelta(minutes=30)
        assignment = DriverVehicleAssignment.objects.create(
            driver=self.driver,
            vehicle=self.vehicle,
            started_at=timezone.now() - timedelta(hours=2),
            ended_at=original_end,
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.client.patch(
            f'/api/driver-vehicle-assignments/{assignment.pk}/',
            {'ended_at': None},
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        assignment.refresh_from_db()
        self.assertEqual(assignment.ended_at, original_end)

        response = self.client.patch(
            f'/api/driver-vehicle-assignments/{assignment.pk}/',
            {'ended_at': (original_end + timedelta(minutes=5)).isoformat()},
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        assignment.refresh_from_db()
        self.assertEqual(assignment.ended_at, original_end)

    def test_assignment_records_cannot_be_hard_deleted(self):
        assignment = DriverVehicleAssignment.objects.create(
            driver=self.driver,
            vehicle=self.vehicle,
            started_at=timezone.now() - timedelta(hours=2),
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.client.delete(
            f'/api/driver-vehicle-assignments/{assignment.pk}/',
        )

        self.assertEqual(response.status_code, 405)
        self.assertTrue(DriverVehicleAssignment.objects.filter(pk=assignment.pk).exists())

    def test_vehicle_cannot_be_hard_deleted_while_assignment_history_exists(self):
        assignment = DriverVehicleAssignment.objects.create(
            driver=self.driver,
            vehicle=self.vehicle,
            started_at=timezone.now() - timedelta(hours=2),
            ended_at=timezone.now() - timedelta(hours=1),
        )

        with self.assertRaises(DjangoValidationError):
            self.vehicle.delete()

        self.assertTrue(Vehicle.objects.filter(pk=self.vehicle.pk).exists())
        self.assertTrue(DriverVehicleAssignment.objects.filter(pk=assignment.pk).exists())

    def test_main_user_can_end_assignment_without_losing_history(self):
        assignment = DriverVehicleAssignment.objects.create(
            driver=self.driver,
            vehicle=self.vehicle,
            started_at=timezone.now() - timedelta(hours=2),
        )
        ended_at = timezone.now()
        self.client.force_authenticate(user=self.main_user)

        response = self.client.patch(
            f'/api/driver-vehicle-assignments/{assignment.pk}/',
            {'ended_at': ended_at.isoformat()},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        assignment.refresh_from_db()
        self.assertEqual(assignment.ended_at, ended_at)
        self.assertTrue(DriverVehicleAssignment.objects.filter(pk=assignment.pk).exists())

    def test_assignment_rejects_branchless_vehicle_for_branched_driver(self):
        branchless_vehicle = Vehicle.objects.create(
            organization=self.organization,
            plate='۳۱الف۳۳۱',
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.client.post(
            '/api/driver-vehicle-assignments/',
            self.assignment_payload(vehicle=branchless_vehicle.pk),
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('vehicle', response.data)
        self.assertFalse(DriverVehicleAssignment.objects.exists())

    def test_assignment_rejects_branchless_driver_for_branched_vehicle(self):
        branchless_driver = Driver.objects.create(
            organization=self.organization,
            first_name='راننده',
            last_name='بدون شعبه',
            mobile='09120000327',
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.client.post(
            '/api/driver-vehicle-assignments/',
            self.assignment_payload(driver=branchless_driver.pk),
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('vehicle', response.data)
        self.assertFalse(DriverVehicleAssignment.objects.exists())

    def test_driver_branch_transfer_requires_release_and_preserves_assignment(self):
        assignment = DriverVehicleAssignment.objects.create(
            driver=self.driver,
            vehicle=self.vehicle,
            started_at=timezone.now() - timedelta(hours=2),
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.client.patch(
            f'/api/drivers/{self.driver.pk}/',
            {'branch': self.other_branch.pk},
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        assignment.refresh_from_db()
        self.driver.refresh_from_db()
        self.assertIsNone(assignment.ended_at)
        self.assertEqual(self.driver.branch_id, self.branch.pk)

        response = self.client.patch(
            f'/api/drivers/{self.driver.pk}/',
            {
                'branch': self.other_branch.pk,
                'release_active_assignment': True,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        assignment.refresh_from_db()
        self.driver.refresh_from_db()
        self.assertIsNotNone(assignment.ended_at)
        self.assertEqual(self.driver.branch_id, self.other_branch.pk)
        self.assertTrue(DriverVehicleAssignment.objects.filter(pk=assignment.pk).exists())

    def test_vehicle_branch_transfer_requires_release_and_preserves_assignment(self):
        assignment = DriverVehicleAssignment.objects.create(
            driver=self.driver,
            vehicle=self.vehicle,
            started_at=timezone.now() - timedelta(hours=2),
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.client.patch(
            f'/api/vehicles/{self.vehicle.pk}/',
            {'branch': self.other_branch.pk},
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        assignment.refresh_from_db()
        self.vehicle.refresh_from_db()
        self.assertIsNone(assignment.ended_at)
        self.assertEqual(self.vehicle.branch_id, self.branch.pk)

        response = self.client.patch(
            f'/api/vehicles/{self.vehicle.pk}/',
            {
                'branch': self.other_branch.pk,
                'release_active_assignment': True,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        assignment.refresh_from_db()
        self.vehicle.refresh_from_db()
        self.assertIsNotNone(assignment.ended_at)
        self.assertEqual(self.vehicle.branch_id, self.other_branch.pk)
        self.assertTrue(DriverVehicleAssignment.objects.filter(pk=assignment.pk).exists())

    def test_assignment_rejects_two_branchless_entities(self):
        branchless_driver = Driver.objects.create(
            organization=self.organization,
            first_name='راننده',
            last_name='بدون شعبه',
            mobile='09120000328',
        )
        branchless_vehicle = Vehicle.objects.create(
            organization=self.organization,
            plate='۳۲الف۳۳۲',
        )
        self.client.force_authenticate(user=self.site_admin)

        response = self.client.post(
            '/api/driver-vehicle-assignments/',
            self.assignment_payload(
                driver=branchless_driver.pk,
                vehicle=branchless_vehicle.pk,
            ),
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(DriverVehicleAssignment.objects.exists())

    def test_vehicle_transfer_is_blocked_while_attached_device_is_in_old_branch(self):
        device = Device.objects.create(
            imei='359710000000099',
            vehicle=self.vehicle,
            branch=self.branch,
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.client.patch(
            f'/api/vehicles/{self.vehicle.pk}/',
            {'branch': self.other_branch.pk},
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('branch', response.data)
        self.vehicle.refresh_from_db()
        device.refresh_from_db()
        self.assertEqual(self.vehicle.branch_id, self.branch.pk)
        self.assertEqual(device.branch_id, self.branch.pk)

    def test_legacy_branchless_active_assignment_can_still_be_closed(self):
        branchless_driver = Driver.objects.create(
            organization=self.organization,
            first_name='راننده',
            last_name='قدیمی',
            mobile='09120000329',
        )
        branchless_vehicle = Vehicle.objects.create(
            organization=self.organization,
            plate='۳۳الف۳۳۳',
        )
        assignment = DriverVehicleAssignment.objects.create(
            driver=branchless_driver,
            vehicle=branchless_vehicle,
            started_at=timezone.now() - timedelta(hours=2),
        )
        ended_at = timezone.now()
        self.client.force_authenticate(user=self.main_user)

        response = self.client.patch(
            f'/api/driver-vehicle-assignments/{assignment.pk}/',
            {'ended_at': ended_at.isoformat()},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        assignment.refresh_from_db()
        self.assertEqual(assignment.ended_at, ended_at)
