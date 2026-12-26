from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from fleet.models import (
    Device,
    DeviceCustomerAccessPeriod,
    DeviceLifecycleEvent,
    DeviceOperation,
    Vehicle,
)
from organizations.models import Branch, Organization, Subscription, SubscriptionDevice


class DeviceSideVehicleAssignmentTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.organization = Organization.objects.create(
            name='Device Vehicle Assignment Organization',
            code='DEVICE-VEH-ASSIGN-ORG',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Device Vehicle Assignment Branch',
            code='DEVICE-VEH-ASSIGN-BR',
        )
        self.other_branch = Branch.objects.create(
            organization=self.organization,
            name='Other Device Vehicle Assignment Branch',
            code='DEVICE-VEH-ASSIGN-BR2',
        )
        self.main_user = User.objects.create_user(
            username='device_vehicle_assignment_main',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=self.organization,
        )
        self.site_admin = User.objects.create_user(
            username='device_vehicle_assignment_admin',
            password='test-password',
            role='site_admin',
        )
        self.branch_manager = User.objects.create_user(
            username='device_vehicle_assignment_branch',
            password='test-password',
            role='branch_manager',
            account_type='organization',
            organization=self.organization,
            branch=self.branch,
        )
        self.personal_user = User.objects.create_user(
            username='device_vehicle_assignment_personal',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )

    def make_org_device(self, imei, *, vehicle=None, branch=None):
        today = timezone.localdate()
        now = timezone.now()
        device = Device.objects.create(
            imei=imei,
            organization=self.organization,
            branch=branch or self.branch,
            vehicle=vehicle,
            management_status='installed',
        )
        subscription = Subscription.objects.create(
            contract_number=f'DEV-VEH-{imei}',
            customer_type='organization',
            organization=self.organization,
            start_date=today - timedelta(days=5),
            end_date=today + timedelta(days=20),
            status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=subscription,
            device=device,
            start_date=subscription.start_date,
            end_date=subscription.end_date,
            assigned_at=now - timedelta(minutes=2),
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=device,
            organization=self.organization,
            branch=branch or self.branch,
            subscription=subscription,
            started_at=now - timedelta(minutes=1),
        )
        return device

    def test_company_device_lists_only_free_vehicles_in_its_exact_branch(self):
        current = Vehicle.objects.create(
            plate='91الف901',
            organization=self.organization,
            branch=self.branch,
        )
        same_branch = Vehicle.objects.create(
            plate='92الف902',
            organization=self.organization,
            branch=self.branch,
        )
        Vehicle.objects.create(
            plate='93الف903',
            organization=self.organization,
            branch=self.other_branch,
        )
        Vehicle.objects.create(
            plate='94الف904',
            organization=self.organization,
            branch=None,
        )
        occupied = Vehicle.objects.create(
            plate='94الف905',
            organization=self.organization,
            branch=self.branch,
        )
        self.make_org_device('860000000009106', vehicle=occupied)
        device = self.make_org_device('860000000009101', vehicle=current)

        self.client.force_authenticate(user=self.main_user)
        response = self.client.get(f'/api/devices/{device.pk}/vehicle-assignment/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['current_vehicle']['id'], current.pk)
        self.assertEqual(
            [item['id'] for item in response.data['available_vehicles']],
            [same_branch.pk],
        )

    def test_company_device_transfer_requires_confirmation_and_preserves_status_and_history(self):
        current = Vehicle.objects.create(
            plate='95الف905',
            organization=self.organization,
            branch=self.branch,
        )
        target = Vehicle.objects.create(
            plate='96الف906',
            organization=self.organization,
            branch=self.branch,
        )
        device = self.make_org_device('860000000009102', vehicle=current)

        self.client.force_authenticate(user=self.main_user)
        url = f'/api/devices/{device.pk}/vehicle-assignment/'
        missing_confirmation = self.client.post(
            url, {'vehicle_id': target.pk}, format='json'
        )
        self.assertEqual(missing_confirmation.status_code, 400, missing_confirmation.data)

        response = self.client.post(
            url,
            {'vehicle_id': target.pk, 'confirm_transfer': True},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        device.refresh_from_db()
        self.assertEqual(device.vehicle_id, target.pk)
        self.assertEqual(device.branch_id, self.branch.pk)
        self.assertEqual(device.management_status, 'installed')
        self.assertEqual(
            DeviceOperation.objects.filter(
                device=device,
                operation_type='transfer_vehicle',
                target_vehicle=target,
            ).count(),
            1,
        )
        event = DeviceLifecycleEvent.objects.filter(
            device=device,
            event_type='transferred',
        ).latest('id')
        self.assertEqual(event.vehicle_id, target.pk)
        self.assertIn(current.plate, event.description)
        self.assertIn(target.plate, event.description)

    def test_personal_device_lists_only_own_branchless_vehicles(self):
        current = Vehicle.objects.create(
            plate='97الف907',
            owner_user=self.personal_user,
        )
        target = Vehicle.objects.create(
            plate='98الف908',
            owner_user=self.personal_user,
        )
        Vehicle.objects.create(
            plate='99الف909',
            organization=self.organization,
            branch=None,
        )
        today = timezone.localdate()
        now = timezone.now()
        device = Device.objects.create(
            imei='860000000009103',
            owner_user=self.personal_user,
            vehicle=current,
            management_status='installed',
        )
        subscription = Subscription.objects.create(
            contract_number='DEV-VEH-PERSONAL-001',
            customer_type='personal',
            user=self.personal_user,
            start_date=today - timedelta(days=5),
            end_date=today + timedelta(days=20),
            status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=subscription,
            device=device,
            start_date=subscription.start_date,
            end_date=subscription.end_date,
            assigned_at=now - timedelta(minutes=2),
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=device,
            user=self.personal_user,
            subscription=subscription,
            started_at=now - timedelta(minutes=1),
        )

        self.client.force_authenticate(user=self.personal_user)
        response = self.client.get(f'/api/devices/{device.pk}/vehicle-assignment/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['current_vehicle']['id'], current.pk)
        self.assertEqual(
            [item['id'] for item in response.data['available_vehicles']],
            [target.pk],
        )
        transfer = self.client.post(
            f'/api/devices/{device.pk}/vehicle-assignment/',
            {'vehicle_id': target.pk, 'confirm_transfer': True},
            format='json',
        )
        self.assertEqual(transfer.status_code, 200, transfer.data)
        device.refresh_from_db()
        self.assertEqual(device.vehicle_id, target.pk)
        self.assertEqual(device.management_status, 'installed')

    def test_branchless_company_device_lists_only_branchless_company_vehicles(self):
        target = Vehicle.objects.create(
            plate='87الف897',
            organization=self.organization,
            branch=None,
        )
        Vehicle.objects.create(
            plate='86الف896',
            organization=self.organization,
            branch=self.branch,
        )
        today = timezone.localdate()
        now = timezone.now()
        device = Device.objects.create(
            imei='860000000009107',
            organization=self.organization,
            management_status='installed',
        )
        subscription = Subscription.objects.create(
            contract_number='DEV-VEH-BRANCHLESS-001',
            customer_type='organization',
            organization=self.organization,
            start_date=today - timedelta(days=5),
            end_date=today + timedelta(days=20),
            status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=subscription,
            device=device,
            start_date=subscription.start_date,
            end_date=subscription.end_date,
            assigned_at=now - timedelta(minutes=2),
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=device,
            organization=self.organization,
            subscription=subscription,
            started_at=now - timedelta(minutes=1),
        )

        self.client.force_authenticate(user=self.main_user)
        response = self.client.get(f'/api/devices/{device.pk}/vehicle-assignment/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            [item['id'] for item in response.data['available_vehicles']],
            [target.pk],
        )

    def test_branch_manager_cannot_use_device_side_vehicle_assignment(self):
        vehicle = Vehicle.objects.create(
            plate='90الف900',
            organization=self.organization,
            branch=self.branch,
        )
        device = self.make_org_device('860000000009104', vehicle=vehicle)

        self.client.force_authenticate(user=self.branch_manager)
        response = self.client.get(f'/api/devices/{device.pk}/vehicle-assignment/')

        self.assertEqual(response.status_code, 403, response.data)

    def test_site_admin_can_read_vehicle_assignment_candidates(self):
        current = Vehicle.objects.create(
            plate='89الف899',
            organization=self.organization,
            branch=self.branch,
        )
        target = Vehicle.objects.create(
            plate='88الف898',
            organization=self.organization,
            branch=self.branch,
        )
        device = self.make_org_device('860000000009105', vehicle=current)

        self.client.force_authenticate(user=self.site_admin)
        response = self.client.get(f'/api/devices/{device.pk}/vehicle-assignment/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            [item['id'] for item in response.data['available_vehicles']],
            [target.pk],
        )
