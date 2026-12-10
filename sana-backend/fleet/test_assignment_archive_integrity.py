from datetime import timedelta

from django.db import IntegrityError, transaction
from django.core.exceptions import ValidationError as DjangoValidationError
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from fleet.models import Device, DeviceLifecycleEvent, DeviceOperation, DeviceReplacementRelation, Driver, DriverVehicleAssignment, Vehicle
from organizations.models import Branch, Organization, Subscription, SubscriptionDevice


class FleetAssignmentIntegrityTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Fleet Integrity Org', code='FLEET-INT-ORG')
        self.branch_a = Branch.objects.create(organization=self.org, name='Branch A', code='FLEET-INT-A')
        self.branch_b = Branch.objects.create(organization=self.org, name='Branch B', code='FLEET-INT-B')
        self.driver = Driver.objects.create(organization=self.org, branch=self.branch_a, first_name='Test', last_name='Driver', mobile='09121110001')
        self.vehicle = Vehicle.objects.create(organization=self.org, branch=self.branch_a, plate='11الف111')
        self.vehicle_2 = Vehicle.objects.create(organization=self.org, branch=self.branch_a, plate='22ب222')
        self.main_user = User.objects.create_user(username='fleet-integrity-main', password='test-password', account_type='organization', role='main_user', organization=self.org)
        self.client = APIClient()
        self.client.force_authenticate(self.main_user)

    def assignment(self, *, driver=None, vehicle=None, started_at=None, ended_at=None):
        return DriverVehicleAssignment(driver=driver or self.driver, vehicle=vehicle or self.vehicle, started_at=started_at or timezone.now() - timedelta(hours=1), ended_at=ended_at)


    def test_site_admin_can_create_driver_for_selected_active_organization(self):
        admin = User.objects.create_user(
            username='fleet-integrity-site-admin', password='test-password',
            account_type='admin', role='site_admin', is_staff=True, is_superuser=True,
        )
        self.client.force_authenticate(admin)
        response = self.client.post('/api/drivers/', {
            'organization': self.org.pk,
            'branch': self.branch_a.pk,
            'first_name': 'Admin',
            'last_name': 'Created',
            'mobile': '09121110003',
        }, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        created = Driver.objects.get(pk=response.data['id'])
        self.assertEqual(created.organization_id, self.org.pk)
        self.assertEqual(created.branch_id, self.branch_a.pk)

    def test_driver_and_vehicle_must_have_exactly_the_same_branch(self):
        self.driver.branch = None
        self.driver.save(update_fields=['branch'])
        with self.assertRaises(DjangoValidationError):
            self.assignment().full_clean()

    def test_one_driver_cannot_have_two_open_assignments(self):
        self.assignment().save()
        with self.assertRaises(DjangoValidationError):
            self.assignment(vehicle=self.vehicle_2).full_clean()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                DriverVehicleAssignment.objects.create(driver=self.driver, vehicle=self.vehicle_2, started_at=timezone.now() - timedelta(minutes=10))

    def test_one_vehicle_cannot_have_two_open_drivers(self):
        self.assignment().save()
        other = Driver.objects.create(organization=self.org, branch=self.branch_a, first_name='Other', last_name='Driver', mobile='09121110002')
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                DriverVehicleAssignment.objects.create(driver=other, vehicle=self.vehicle, started_at=timezone.now() - timedelta(minutes=5))

    def test_driver_branch_transfer_closes_assignment_and_preserves_history(self):
        assignment = self.assignment()
        assignment.save()
        response = self.client.patch(f'/api/drivers/{self.driver.pk}/', {'branch': self.branch_b.pk}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        assignment.refresh_from_db()
        self.driver.refresh_from_db()
        self.assertIsNotNone(assignment.ended_at)
        self.assertEqual(self.driver.branch_id, self.branch_b.pk)
        self.assertEqual(assignment.branch_id, self.branch_a.pk)
        self.assertEqual(DriverVehicleAssignment.objects.count(), 1)

    def test_vehicle_branch_transfer_is_blocked_until_attached_device_moves(self):
        Device.objects.create(imei='860000000009991', organization=self.org, branch=self.branch_a, vehicle=self.vehicle, management_status='installed')
        response = self.client.patch(f'/api/vehicles/{self.vehicle.pk}/', {'branch': self.branch_b.pk}, format='json')
        self.assertEqual(response.status_code, 400, response.data)
        self.vehicle.refresh_from_db()
        self.assertEqual(self.vehicle.branch_id, self.branch_a.pk)

    def test_archiving_driver_closes_assignment_without_deleting_it(self):
        assignment = self.assignment()
        assignment.save()
        response = self.client.delete(f'/api/drivers/{self.driver.pk}/')
        self.assertEqual(response.status_code, 204, response.data)
        self.driver.refresh_from_db()
        assignment.refresh_from_db()
        self.assertTrue(self.driver.is_archived)
        self.assertIsNotNone(assignment.ended_at)
        self.assertEqual(DriverVehicleAssignment.objects.count(), 1)
        self.assertTrue(Driver.objects.filter(pk=self.driver.pk).exists())
        self.assertFalse(Driver.objects.filter(pk=self.driver.pk, is_archived=False).exists())
        listed = self.client.get('/api/drivers/')
        self.assertEqual(listed.status_code, 200)


    def test_archiving_installed_device_preserves_history_and_closes_contract(self):
        admin = User.objects.create_user(
            username='fleet-integrity-device-admin', password='test-password',
            account_type='admin', role='site_admin', is_staff=True, is_superuser=True,
        )
        today = timezone.localdate()
        subscription = Subscription.objects.create(
            contract_number='FLEET-ARCHIVE-DEVICE-CONTRACT',
            customer_type='organization', organization=self.org,
            start_date=today - timedelta(days=1), end_date=today + timedelta(days=30),
            status='active',
        )
        device = Device.objects.create(
            imei='860000000009993', organization=self.org,
            current_holder_organization=self.org, branch=self.branch_a,
            management_status='installed',
        )
        link = SubscriptionDevice.objects.create(
            subscription=subscription, device=device,
            start_date=subscription.start_date, end_date=subscription.end_date,
        )
        self.client.force_authenticate(admin)
        response = self.client.delete(
            f'/api/devices/{device.pk}/',
            {'confirm_imei': device.imei},
            format='json',
        )
        self.assertEqual(response.status_code, 204, response.data)
        device.refresh_from_db()
        link.refresh_from_db()
        self.assertTrue(device.is_archived)
        self.assertEqual(device.management_status, 'unusable')
        self.assertIsNone(device.branch_id)
        self.assertIsNone(device.vehicle_id)
        self.assertIsNotNone(link.unassigned_at)
        self.assertTrue(DeviceOperation.objects.filter(device=device, operation_type='retire').exists())
        self.assertTrue(DeviceLifecycleEvent.objects.filter(device=device, event_type='retired').exists())
        self.assertTrue(Device.objects.filter(pk=device.pk).exists())


    def test_device_archive_is_blocked_while_replacement_relation_is_open(self):
        admin = User.objects.create_user(
            username='fleet-integrity-replacement-admin', password='test-password',
            account_type='admin', role='site_admin', is_staff=True, is_superuser=True,
        )
        source = Device.objects.create(
            imei='860000000009996', organization=self.org,
            management_status='in_repair',
        )
        loaner = Device.objects.create(
            imei='860000000009997', organization=self.org,
            management_status='installed',
        )
        DeviceReplacementRelation.objects.create(
            source_device=source, replacement_device=loaner,
            replacement_type='temporary_repair',
        )
        self.client.force_authenticate(admin)
        response = self.client.delete(
            f'/api/devices/{source.pk}/',
            {'confirm_imei': source.imei},
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        source.refresh_from_db()
        self.assertFalse(source.is_archived)

    def test_archiving_vehicle_is_blocked_while_a_device_is_attached(self):
        Device.objects.create(imei='860000000009992', organization=self.org, branch=self.branch_a, vehicle=self.vehicle, management_status='installed')
        response = self.client.delete(f'/api/vehicles/{self.vehicle.pk}/')
        self.assertEqual(response.status_code, 400, response.data)
        self.vehicle.refresh_from_db()
        self.assertFalse(self.vehicle.is_archived)
