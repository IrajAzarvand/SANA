from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from fleet.models import Device, DeviceCustomerAccessPeriod, Vehicle
from organizations.models import Branch, Organization, Subscription, SubscriptionDevice


class VehicleDeviceServiceStatusTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.organization = Organization.objects.create(
            name='Vehicle Service Status Organization',
            code='VEH-SERVICE-STATUS-ORG',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Vehicle Service Status Branch',
            code='VEH-SERVICE-STATUS-BR',
        )
        self.main_user = User.objects.create_user(
            username='vehicle_service_status_main',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=self.organization,
        )
        self.branch_manager = User.objects.create_user(
            username='vehicle_service_status_branch',
            password='test-password',
            role='branch_manager',
            account_type='organization',
            organization=self.organization,
            branch=self.branch,
        )
        self.personal_user = User.objects.create_user(
            username='vehicle_service_status_personal',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )

    def make_vehicle(self, plate, *, organization=None, branch=None, owner_user=None):
        return Vehicle.objects.create(
            plate=plate,
            organization=organization,
            branch=branch,
            owner_user=owner_user,
        )

    def attach_organization_device(
        self, vehicle, imei, *, management_status='installed', contract_status='active',
    ):
        today = timezone.localdate()
        now = timezone.now()
        device = Device.objects.create(
            imei=imei,
            organization=self.organization,
            branch=self.branch,
            vehicle=vehicle,
            management_status=management_status,
        )
        subscription = Subscription.objects.create(
            contract_number=f'VEH-SERVICE-{imei}',
            customer_type='organization',
            organization=self.organization,
            start_date=today - timedelta(days=5),
            end_date=today + timedelta(days=20),
            status=contract_status,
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
            branch=self.branch,
            subscription=subscription,
            started_at=now - timedelta(minutes=1),
        )
        return device

    def vehicle_list_row(self, user, vehicle):
        self.client.force_authenticate(user=user)
        response = self.client.get('/api/vehicles/')
        self.assertEqual(response.status_code, 200, response.data)
        rows = response.data.get('results', response.data) if isinstance(response.data, dict) else response.data
        return next(item for item in rows if item['id'] == vehicle.pk)

    def vehicle_status(self, user, vehicle):
        return self.vehicle_list_row(user, vehicle)['device_status']

    def test_active_device_is_reported_active_even_if_newer_faulty_device_is_attached(self):
        vehicle = self.make_vehicle(
            '71الف701', organization=self.organization, branch=self.branch,
        )
        self.attach_organization_device(vehicle, '860000000007101')
        # This second record is newer but cannot provide a GPS service.
        self.attach_organization_device(
            vehicle, '860000000007102', management_status='faulty',
        )

        self.assertEqual(
            self.vehicle_status(self.main_user, vehicle),
            'active',
        )

    def test_device_without_valid_customer_access_remains_hidden(self):
        vehicle = self.make_vehicle(
            '72الف702', organization=self.organization, branch=self.branch,
        )
        self.attach_organization_device(
            vehicle,
            '860000000007103',
            contract_status='suspended',
        )

        self.assertEqual(
            self.vehicle_status(self.main_user, vehicle),
            'none',
        )

    def test_authorized_but_faulty_device_is_reported_as_inactive(self):
        vehicle = self.make_vehicle(
            '72الف704', organization=self.organization, branch=self.branch,
        )
        self.attach_organization_device(
            vehicle,
            '860000000007106',
            management_status='faulty',
        )

        self.assertEqual(
            self.vehicle_status(self.main_user, vehicle),
            'offline',
        )

    def test_branch_manager_sees_service_status_only_for_own_branch_vehicle(self):
        vehicle = self.make_vehicle(
            '73الف703', organization=self.organization, branch=self.branch,
        )
        self.attach_organization_device(vehicle, '860000000007104')

        row = self.vehicle_list_row(self.branch_manager, vehicle)
        self.assertEqual(row['device_status'], 'active')
        self.assertEqual(row['device_imei'], '860000000007104')

    def test_personal_customer_sees_service_status_from_own_active_contract(self):
        today = timezone.localdate()
        vehicle = self.make_vehicle(
            '74الف704',
            owner_user=self.personal_user,
        )
        device = Device.objects.create(
            imei='860000000007105',
            owner_user=self.personal_user,
            vehicle=vehicle,
            management_status='installed',
        )
        subscription = Subscription.objects.create(
            contract_number='VEH-SERVICE-PERSONAL-001',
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
        )

        self.assertEqual(
            self.vehicle_status(self.personal_user, vehicle),
            'active',
        )

    def test_vehicle_list_shows_installed_device_imei_for_organization_customer(self):
        vehicle = self.make_vehicle(
            '76الف716', organization=self.organization, branch=self.branch,
        )
        device = self.attach_organization_device(vehicle, '860000000007116')

        row = self.vehicle_list_row(self.main_user, vehicle)

        self.assertEqual(row['device_imei'], device.imei)

    def test_vehicle_list_shows_installed_device_imei_for_personal_customer(self):
        today = timezone.localdate()
        vehicle = self.make_vehicle('77الف717', owner_user=self.personal_user)
        device = Device.objects.create(
            imei='860000000007117',
            owner_user=self.personal_user,
            vehicle=vehicle,
            management_status='installed',
        )
        subscription = Subscription.objects.create(
            contract_number='VEH-SERVICE-PERSONAL-LIST-003',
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
            assigned_at=timezone.now() - timedelta(minutes=2),
        )

        row = self.vehicle_list_row(self.personal_user, vehicle)

        self.assertEqual(row['device_imei'], device.imei)

    def test_vehicle_list_hides_imei_when_device_is_not_authorized(self):
        vehicle = self.make_vehicle(
            '78الف718', organization=self.organization, branch=self.branch,
        )
        self.attach_organization_device(
            vehicle,
            '860000000007118',
            contract_status='suspended',
        )

        row = self.vehicle_list_row(self.main_user, vehicle)

        self.assertIsNone(row['device_imei'])

    def test_vehicle_detail_shows_installed_device_imei_for_organization_customer(self):
        vehicle = self.make_vehicle(
            '76الف706', organization=self.organization, branch=self.branch,
        )
        device = self.attach_organization_device(vehicle, '860000000007107')

        self.client.force_authenticate(user=self.main_user)
        response = self.client.get(f'/api/vehicles/{vehicle.pk}/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['device_imei'], device.imei)

    def test_vehicle_detail_shows_installed_device_imei_for_personal_customer(self):
        today = timezone.localdate()
        vehicle = self.make_vehicle('77الف707', owner_user=self.personal_user)
        device = Device.objects.create(
            imei='860000000007108',
            owner_user=self.personal_user,
            vehicle=vehicle,
            management_status='installed',
        )
        subscription = Subscription.objects.create(
            contract_number='VEH-SERVICE-PERSONAL-002',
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
            assigned_at=timezone.now() - timedelta(minutes=2),
        )

        self.client.force_authenticate(user=self.personal_user)
        response = self.client.get(f'/api/vehicles/{vehicle.pk}/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['device_imei'], device.imei)

    def test_vehicle_detail_does_not_show_archived_attached_device_imei(self):
        vehicle = self.make_vehicle(
            '78الف708', organization=self.organization, branch=self.branch,
        )
        device = self.attach_organization_device(vehicle, '860000000007109')
        device.is_archived = True
        device.save(update_fields=['is_archived'])

        self.client.force_authenticate(user=self.main_user)
        response = self.client.get(f'/api/vehicles/{vehicle.pk}/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertIsNone(response.data['device_imei'])

    def test_vehicle_without_any_attached_device_is_reported_as_none(self):
        vehicle = self.make_vehicle(
            '75الف705', organization=self.organization, branch=self.branch,
        )

        self.assertEqual(
            self.vehicle_status(self.main_user, vehicle),
            'none',
        )
