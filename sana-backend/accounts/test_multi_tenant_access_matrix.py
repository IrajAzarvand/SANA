from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from fleet.models import (
    Device,
    DeviceCustomerAccessPeriod,
    Driver,
    DriverVehicleAssignment,
    Vehicle,
    VehicleType,
)
from organizations.models import (
    Branch,
    Organization,
    Subscription,
    SubscriptionDevice,
    SubscriptionPayment,
)


def response_rows(response):
    payload = response.data
    if isinstance(payload, dict):
        return payload.get('results', payload)
    return payload


class OrganizationTenantQueryIsolationTests(TestCase):
    """Query filters and direct object IDs must never widen a company tenant."""

    def setUp(self):
        today = timezone.localdate()
        self.organization = Organization.objects.create(
            name='Tenant Matrix Own Organization',
            code='TENANT-MATRIX-OWN',
        )
        self.foreign_organization = Organization.objects.create(
            name='Tenant Matrix Foreign Organization',
            code='TENANT-MATRIX-FOREIGN',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Tenant Matrix Own Branch',
            code='TENANT-MATRIX-OWN-BRANCH',
        )
        self.foreign_branch = Branch.objects.create(
            organization=self.foreign_organization,
            name='Tenant Matrix Foreign Branch',
            code='TENANT-MATRIX-FOREIGN-BRANCH',
        )
        self.manager = User.objects.create_user(
            username='tenant-matrix-company-manager',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=self.organization,
        )

        own_type = VehicleType.objects.create(
            organization=self.organization,
            name='Tenant Matrix Own Type',
        )
        foreign_type = VehicleType.objects.create(
            organization=self.foreign_organization,
            name='Tenant Matrix Foreign Type',
        )
        self.vehicle = Vehicle.objects.create(
            plate='TM-OWN-001',
            vehicle_type=own_type,
            organization=self.organization,
            branch=self.branch,
        )
        self.foreign_vehicle = Vehicle.objects.create(
            plate='TM-FOR-001',
            vehicle_type=foreign_type,
            organization=self.foreign_organization,
            branch=self.foreign_branch,
        )
        self.driver = Driver.objects.create(
            first_name='Own',
            last_name='Driver',
            mobile='09120000101',
            organization=self.organization,
            branch=self.branch,
        )
        self.foreign_driver = Driver.objects.create(
            first_name='Foreign',
            last_name='Driver',
            mobile='09120000102',
            organization=self.foreign_organization,
            branch=self.foreign_branch,
        )
        self.assignment = DriverVehicleAssignment.objects.create(
            driver=self.driver,
            vehicle=self.vehicle,
            started_at=timezone.now(),
        )
        self.foreign_assignment = DriverVehicleAssignment.objects.create(
            driver=self.foreign_driver,
            vehicle=self.foreign_vehicle,
            started_at=timezone.now(),
        )

        self.subscription = Subscription.objects.create(
            contract_number='TENANT-MATRIX-OWN-CONTRACT',
            customer_type='organization',
            organization=self.organization,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=30),
            price=100000,
            status='active',
        )
        self.foreign_subscription = Subscription.objects.create(
            contract_number='TENANT-MATRIX-FOR-CONTRACT',
            customer_type='organization',
            organization=self.foreign_organization,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=30),
            price=100000,
            status='active',
        )
        self.device = Device.objects.create(
            imei='860000000009901',
            organization=self.organization,
            management_status='installed',
        )
        self.foreign_device = Device.objects.create(
            imei='860000000009902',
            organization=self.foreign_organization,
            management_status='installed',
        )
        self.subscription_device = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=self.device,
            start_date=self.subscription.start_date,
            end_date=self.subscription.end_date,
        )
        self.foreign_subscription_device = SubscriptionDevice.objects.create(
            subscription=self.foreign_subscription,
            device=self.foreign_device,
            start_date=self.foreign_subscription.start_date,
            end_date=self.foreign_subscription.end_date,
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=self.device,
            organization=self.organization,
            subscription=self.subscription,
            branch=self.branch,
            started_at=timezone.now() - timedelta(minutes=1),
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=self.foreign_device,
            organization=self.foreign_organization,
            subscription=self.foreign_subscription,
            branch=self.foreign_branch,
            started_at=timezone.now() - timedelta(minutes=1),
        )
        self.payment = SubscriptionPayment.objects.create(
            subscription=self.subscription,
            amount=25000,
            received_at=today,
            description='Own tenant receipt',
        )
        self.foreign_payment = SubscriptionPayment.objects.create(
            subscription=self.foreign_subscription,
            amount=25000,
            received_at=today,
            description='Foreign tenant receipt',
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.manager)

    def test_foreign_query_filters_return_no_rows_for_every_company_resource(self):
        cases = (
            ('/api/branches/', {'organization': self.foreign_organization.pk}),
            ('/api/subscriptions/', {'organization': self.foreign_organization.pk}),
            ('/api/subscription-devices/', {'subscription': self.foreign_subscription.pk}),
            ('/api/subscription-payments/', {'subscription': self.foreign_subscription.pk}),
            ('/api/vehicles/', {'organization': self.foreign_organization.pk}),
            ('/api/drivers/', {'branch': self.foreign_branch.pk}),
            ('/api/driver-vehicle-assignments/', {'vehicle': self.foreign_vehicle.pk}),
            ('/api/devices/', {'organization': self.foreign_organization.pk}),
        )
        for path, params in cases:
            with self.subTest(path=path, params=params):
                response = self.client.get(path, params)
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response_rows(response), [])

    def test_foreign_direct_ids_are_hidden_for_every_company_resource(self):
        cases = (
            f'/api/organizations/{self.foreign_organization.pk}/',
            f'/api/branches/{self.foreign_branch.pk}/',
            f'/api/subscriptions/{self.foreign_subscription.pk}/',
            f'/api/subscription-devices/{self.foreign_subscription_device.pk}/',
            f'/api/subscription-payments/{self.foreign_payment.pk}/',
            f'/api/vehicles/{self.foreign_vehicle.pk}/',
            f'/api/drivers/{self.foreign_driver.pk}/',
            f'/api/driver-vehicle-assignments/{self.foreign_assignment.pk}/',
            f'/api/devices/{self.foreign_device.pk}/',
        )
        for path in cases:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)

    def test_own_tenant_records_remain_visible_after_foreign_filter_attempts(self):
        organizations = self.client.get('/api/organizations/')
        self.assertEqual(organizations.status_code, 200, organizations.data)
        self.assertEqual(
            {row['id'] for row in response_rows(organizations)},
            {self.organization.pk},
        )
        self.assertEqual(
            self.client.get(f'/api/organizations/{self.organization.pk}/').status_code,
            200,
        )

        own_cases = (
            ('/api/branches/', self.branch.pk),
            ('/api/subscriptions/', self.subscription.pk),
            ('/api/subscription-devices/', self.subscription_device.pk),
            ('/api/subscription-payments/', self.payment.pk),
            ('/api/vehicles/', self.vehicle.pk),
            ('/api/drivers/', self.driver.pk),
            ('/api/driver-vehicle-assignments/', self.assignment.pk),
            ('/api/devices/', self.device.pk),
        )
        for path, object_id in own_cases:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200, response.data)
                self.assertIn(
                    object_id,
                    {row['id'] for row in response_rows(response)},
                )


class PersonalTenantQueryIsolationTests(TestCase):
    """Personal customers can query only their own vehicles and contracts."""

    def setUp(self):
        today = timezone.localdate()
        self.owner = User.objects.create_user(
            username='tenant-matrix-personal-owner',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        self.foreign_owner = User.objects.create_user(
            username='tenant-matrix-personal-foreign',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        self.foreign_organization = Organization.objects.create(
            name='Personal Matrix Foreign Organization',
            code='PERSONAL-MATRIX-FOREIGN-ORG',
        )
        self.foreign_company_subscription = Subscription.objects.create(
            contract_number='TENANT-MATRIX-FOREIGN-COMPANY-CONTRACT',
            customer_type='organization',
            organization=self.foreign_organization,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=30),
            price=100000,
            status='active',
        )
        self.foreign_company_device = Device.objects.create(
            imei='860000000009907',
            organization=self.foreign_organization,
            management_status='installed',
        )
        foreign_company_link = SubscriptionDevice.objects.create(
            subscription=self.foreign_company_subscription,
            device=self.foreign_company_device,
            start_date=self.foreign_company_subscription.start_date,
            end_date=self.foreign_company_subscription.end_date,
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=self.foreign_company_device,
            organization=self.foreign_organization,
            subscription=self.foreign_company_subscription,
            started_at=timezone.now() - timedelta(minutes=1),
        )
        shared_type = VehicleType.objects.create(
            organization=None,
            name='Tenant Matrix Shared Type',
        )
        self.vehicle = Vehicle.objects.create(
            plate='TMP-OWN-01',
            vehicle_type=shared_type,
            owner_user=self.owner,
        )
        self.foreign_vehicle = Vehicle.objects.create(
            plate='TMP-FOR-01',
            vehicle_type=shared_type,
            owner_user=self.foreign_owner,
        )
        self.subscription = Subscription.objects.create(
            contract_number='TENANT-MATRIX-PERSONAL-OWN',
            customer_type='personal',
            user=self.owner,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=30),
            price=100000,
            status='active',
        )
        self.foreign_subscription = Subscription.objects.create(
            contract_number='TENANT-MATRIX-PERSONAL-FOR',
            customer_type='personal',
            user=self.foreign_owner,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=30),
            price=100000,
            status='active',
        )
        self.device = Device.objects.create(
            imei='860000000009903',
            owner_user=self.owner,
            management_status='installed',
        )
        self.foreign_device = Device.objects.create(
            imei='860000000009904',
            owner_user=self.foreign_owner,
            management_status='installed',
        )
        self.subscription_device = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=self.device,
            start_date=self.subscription.start_date,
            end_date=self.subscription.end_date,
        )
        self.foreign_subscription_device = SubscriptionDevice.objects.create(
            subscription=self.foreign_subscription,
            device=self.foreign_device,
            start_date=self.foreign_subscription.start_date,
            end_date=self.foreign_subscription.end_date,
        )
        self.payment = SubscriptionPayment.objects.create(
            subscription=self.subscription,
            amount=25000,
            received_at=today,
        )
        self.foreign_payment = SubscriptionPayment.objects.create(
            subscription=self.foreign_subscription,
            amount=25000,
            received_at=today,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.owner)

    def test_foreign_user_filters_cannot_widen_personal_customer_scope(self):
        cases = (
            ('/api/subscriptions/', {'user': self.foreign_owner.pk}),
            ('/api/subscription-devices/', {'subscription': self.foreign_subscription.pk}),
            ('/api/subscription-payments/', {'subscription': self.foreign_subscription.pk}),
            ('/api/vehicles/', {'owner_user': self.foreign_owner.pk}),
            ('/api/devices/', {'organization': self.foreign_organization.pk}),
        )
        for path, params in cases:
            with self.subTest(path=path, params=params):
                response = self.client.get(path, params)
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual(response_rows(response), [])

    def test_foreign_personal_direct_ids_are_hidden(self):
        cases = (
            f'/api/subscriptions/{self.foreign_subscription.pk}/',
            f'/api/subscription-devices/{self.foreign_subscription_device.pk}/',
            f'/api/subscription-payments/{self.foreign_payment.pk}/',
            f'/api/vehicles/{self.foreign_vehicle.pk}/',
            f'/api/devices/{self.foreign_device.pk}/',
            f'/api/devices/{self.foreign_company_device.pk}/',
        )
        for path in cases:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)

    def test_own_personal_records_remain_visible(self):
        cases = (
            ('/api/subscriptions/', self.subscription.pk),
            ('/api/subscription-devices/', self.subscription_device.pk),
            ('/api/subscription-payments/', self.payment.pk),
            ('/api/vehicles/', self.vehicle.pk),
            ('/api/devices/', self.device.pk),
        )
        for path, object_id in cases:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200, response.data)
                self.assertIn(
                    object_id,
                    {row['id'] for row in response_rows(response)},
                )



class BranchTenantQueryIsolationTests(TestCase):
    """A branch manager must not cross into a sibling branch in the same company."""

    def setUp(self):
        today = timezone.localdate()
        self.organization = Organization.objects.create(
            name='Branch Matrix Organization',
            code='BRANCH-MATRIX-ORG',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Branch Matrix Assigned',
            code='BRANCH-MATRIX-ASSIGNED',
        )
        self.sibling_branch = Branch.objects.create(
            organization=self.organization,
            name='Branch Matrix Sibling',
            code='BRANCH-MATRIX-SIBLING',
        )
        self.manager = User.objects.create_user(
            username='branch-matrix-manager',
            password='test-password',
            role='branch_manager',
            account_type='organization',
            organization=self.organization,
            branch=self.branch,
        )
        vehicle_type = VehicleType.objects.create(
            organization=self.organization,
            name='Branch Matrix Vehicle Type',
        )
        self.vehicle = Vehicle.objects.create(
            plate='BM-OWN-01',
            vehicle_type=vehicle_type,
            organization=self.organization,
            branch=self.branch,
        )
        self.sibling_vehicle = Vehicle.objects.create(
            plate='BM-SIB-01',
            vehicle_type=vehicle_type,
            organization=self.organization,
            branch=self.sibling_branch,
        )
        self.driver = Driver.objects.create(
            first_name='Assigned',
            last_name='Branch Driver',
            mobile='09120000111',
            organization=self.organization,
            branch=self.branch,
        )
        self.sibling_driver = Driver.objects.create(
            first_name='Sibling',
            last_name='Branch Driver',
            mobile='09120000112',
            organization=self.organization,
            branch=self.sibling_branch,
        )
        self.assignment = DriverVehicleAssignment.objects.create(
            driver=self.driver,
            vehicle=self.vehicle,
            started_at=timezone.now(),
        )
        self.sibling_assignment = DriverVehicleAssignment.objects.create(
            driver=self.sibling_driver,
            vehicle=self.sibling_vehicle,
            started_at=timezone.now(),
        )
        self.subscription = Subscription.objects.create(
            contract_number='BRANCH-MATRIX-CONTRACT',
            customer_type='organization',
            organization=self.organization,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=30),
            price=100000,
            status='active',
        )
        self.device = Device.objects.create(
            imei='860000000009905',
            organization=self.organization,
            management_status='installed',
        )
        self.sibling_device = Device.objects.create(
            imei='860000000009906',
            organization=self.organization,
            management_status='installed',
        )
        self.subscription_device = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=self.device,
            start_date=self.subscription.start_date,
            end_date=self.subscription.end_date,
        )
        self.sibling_subscription_device = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=self.sibling_device,
            start_date=self.subscription.start_date,
            end_date=self.subscription.end_date,
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=self.device,
            organization=self.organization,
            subscription=self.subscription,
            branch=self.branch,
            started_at=timezone.now() - timedelta(minutes=1),
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=self.sibling_device,
            organization=self.organization,
            subscription=self.subscription,
            branch=self.sibling_branch,
            started_at=timezone.now() - timedelta(minutes=1),
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.manager)

    def test_sibling_branch_direct_ids_and_filters_are_denied(self):
        direct_ids = (
            f'/api/branches/{self.sibling_branch.pk}/',
            f'/api/vehicles/{self.sibling_vehicle.pk}/',
            f'/api/drivers/{self.sibling_driver.pk}/',
            f'/api/driver-vehicle-assignments/{self.sibling_assignment.pk}/',
            f'/api/devices/{self.sibling_device.pk}/',
        )
        for path in direct_ids:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)

        filtered_lists = (
            ('/api/branches/', {'organization': self.organization.pk}),
            ('/api/vehicles/', {'branch': self.sibling_branch.pk}),
            ('/api/drivers/', {'branch': self.sibling_branch.pk}),
            ('/api/driver-vehicle-assignments/', {'vehicle': self.sibling_vehicle.pk}),
            ('/api/devices/', {'branch': self.sibling_branch.pk}),
        )
        for path, params in filtered_lists:
            with self.subTest(path=path, params=params):
                response = self.client.get(path, params)
                self.assertEqual(response.status_code, 200, response.data)
                if path == '/api/branches/':
                    self.assertEqual(
                        {row['id'] for row in response_rows(response)},
                        {self.branch.pk},
                    )
                else:
                    self.assertEqual(response_rows(response), [])

    def test_assigned_branch_records_remain_visible(self):
        own_cases = (
            ('/api/branches/', self.branch.pk),
            ('/api/vehicles/', self.vehicle.pk),
            ('/api/drivers/', self.driver.pk),
            ('/api/driver-vehicle-assignments/', self.assignment.pk),
            ('/api/devices/', self.device.pk),
        )
        for path, object_id in own_cases:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200, response.data)
                self.assertIn(
                    object_id,
                    {row['id'] for row in response_rows(response)},
                )


class InconsistentAccountBindingIsolationTests(TestCase):
    """Invalid role/tenant combinations must fail closed at the API boundary."""

    def setUp(self):
        self.organization = Organization.objects.create(
            name='Invalid Personal Binding Organization',
            code='INVALID-PERSONAL-BINDING',
        )
        # Simulate a legacy or manually-corrupted row. Normal serializers and
        # assignment validation reject this role/organization combination.
        self.personal_user = User.objects.create_user(
            username='invalid-personal-org-binding',
            password='test-password',
            role='personal_user',
            account_type='personal',
            organization=self.organization,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.personal_user)

    def test_personal_role_cannot_read_company_even_with_stale_organization_fk(self):
        list_response = self.client.get('/api/organizations/')
        detail_response = self.client.get(
            f'/api/organizations/{self.organization.pk}/'
        )

        self.assertEqual(list_response.status_code, 200, list_response.data)
        self.assertEqual(response_rows(list_response), [])
        self.assertEqual(detail_response.status_code, 404)
