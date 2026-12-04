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
    DeviceOwnershipHistory,
    Vehicle,
)
from organizations.models import Branch, Organization, Subscription, SubscriptionDevice


class ComprehensiveDeviceTransferTests(TestCase):
    """End-to-end API coverage for successful and rejected customer transfers."""

    def setUp(self):
        self.source_organization = Organization.objects.create(
            name='Comprehensive Transfer Source',
            code='COMP-TRANSFER-SOURCE',
        )
        self.target_organization = Organization.objects.create(
            name='Comprehensive Transfer Target',
            code='COMP-TRANSFER-TARGET',
        )
        self.source_branch = Branch.objects.create(
            organization=self.source_organization,
            name='Source Branch',
            code='COMP-TRANSFER-SOURCE-BR',
            status='active',
        )
        self.source_vehicle = Vehicle.objects.create(
            organization=self.source_organization,
            branch=self.source_branch,
            plate='44الف444',
        )
        self.target_vehicle = Vehicle.objects.create(
            organization=self.target_organization,
            branch=None,
            plate='55ب555',
        )

        today = timezone.localdate()
        self.source_subscription = Subscription.objects.create(
            contract_number='COMP-TRANSFER-SOURCE-CONTRACT',
            customer_type='organization',
            organization=self.source_organization,
            start_date=today - timedelta(days=5),
            end_date=today + timedelta(days=30),
            status='active',
        )
        self.target_subscription = Subscription.objects.create(
            contract_number='COMP-TRANSFER-TARGET-CONTRACT',
            customer_type='organization',
            organization=self.target_organization,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=30),
            status='active',
        )

        self.device = Device.objects.create(
            imei='860000000007779',
            organization=self.source_organization,
            current_holder_organization=self.source_organization,
            branch=self.source_branch,
            vehicle=self.source_vehicle,
            management_status='installed',
        )
        assigned_at = timezone.now() - timedelta(minutes=5)
        self.source_link = SubscriptionDevice.objects.create(
            subscription=self.source_subscription,
            device=self.device,
            start_date=self.source_subscription.start_date,
            end_date=self.source_subscription.end_date,
        )
        SubscriptionDevice.objects.filter(pk=self.source_link.pk).update(
            assigned_at=assigned_at,
        )
        self.source_access = DeviceCustomerAccessPeriod.objects.create(
            device=self.device,
            organization=self.source_organization,
            subscription=self.source_subscription,
            branch=self.source_branch,
            started_at=assigned_at,
        )

        admin = User.objects.create_user(
            username='comprehensive-device-transfer-admin',
            password='test-password',
            role='site_admin',
            account_type='admin',
            is_staff=True,
            is_superuser=True,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=admin)

    def _direct_transfer_payload(self, **overrides):
        return {
            'device': self.device.pk,
            'operation_type': 'transfer_customer',
            'target_organization': self.target_organization.pk,
            'target_subscription': self.target_subscription.pk,
            'target_vehicle': self.target_vehicle.pk,
            'reason': 'other',
            **overrides,
        }

    def _assert_rejected_without_mutation(self, payload):
        initial_device_state = {
            'organization_id': self.device.organization_id,
            'owner_user_id': self.device.owner_user_id,
            'current_holder_organization_id': self.device.current_holder_organization_id,
            'current_holder_user_id': self.device.current_holder_user_id,
            'branch_id': self.device.branch_id,
            'vehicle_id': self.device.vehicle_id,
            'management_status': self.device.management_status,
        }
        initial_operation_ids = list(
            DeviceOperation.objects.filter(device=self.device)
            .order_by('pk')
            .values_list('pk', flat=True)
        )
        initial_event_ids = list(
            DeviceLifecycleEvent.objects.filter(device=self.device)
            .order_by('pk')
            .values_list('pk', flat=True)
        )
        initial_ownership_ids = list(
            DeviceOwnershipHistory.objects.filter(device=self.device)
            .order_by('pk')
            .values_list('pk', flat=True)
        )
        initial_access_ids = list(
            DeviceCustomerAccessPeriod.objects.filter(device=self.device)
            .order_by('pk')
            .values_list('pk', flat=True)
        )

        response = self.client.post(
            '/api/device-operations/',
            payload,
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.device.refresh_from_db()
        for field, expected in initial_device_state.items():
            self.assertEqual(getattr(self.device, field), expected, field)

        self.source_link.refresh_from_db()
        self.source_access.refresh_from_db()
        self.assertIsNone(self.source_link.unassigned_at)
        self.assertIsNone(self.source_access.ended_at)
        self.assertEqual(
            list(
                DeviceOperation.objects.filter(device=self.device)
                .order_by('pk')
                .values_list('pk', flat=True)
            ),
            initial_operation_ids,
        )
        self.assertEqual(
            list(
                DeviceLifecycleEvent.objects.filter(device=self.device)
                .order_by('pk')
                .values_list('pk', flat=True)
            ),
            initial_event_ids,
        )
        self.assertEqual(
            list(
                DeviceOwnershipHistory.objects.filter(device=self.device)
                .order_by('pk')
                .values_list('pk', flat=True)
            ),
            initial_ownership_ids,
        )
        self.assertEqual(
            list(
                DeviceCustomerAccessPeriod.objects.filter(device=self.device)
                .order_by('pk')
                .values_list('pk', flat=True)
            ),
            initial_access_ids,
        )
        self.assertFalse(
            SubscriptionDevice.objects.filter(
                device=self.device,
                subscription=self.target_subscription,
                unassigned_at__isnull=True,
            ).exists()
        )

    def _assert_successful_transfer_history(self, operation, event_type):
        self.device.refresh_from_db()
        self.source_link.refresh_from_db()
        self.source_access.refresh_from_db()

        self.assertEqual(self.device.organization_id, self.target_organization.pk)
        self.assertEqual(
            self.device.current_holder_organization_id,
            self.target_organization.pk,
        )
        self.assertIsNone(self.device.owner_user_id)
        self.assertIsNone(self.device.current_holder_user_id)
        self.assertIsNone(self.device.branch_id)
        self.assertEqual(self.device.vehicle_id, self.target_vehicle.pk)
        self.assertEqual(self.device.management_status, 'installed')

        self.assertIsNotNone(self.source_link.unassigned_at)
        self.assertIsNotNone(self.source_access.ended_at)
        target_link = SubscriptionDevice.objects.get(
            device=self.device,
            subscription=self.target_subscription,
            unassigned_at__isnull=True,
        )
        self.assertEqual(target_link.start_date, self.target_subscription.start_date)

        target_access = DeviceCustomerAccessPeriod.objects.get(
            device=self.device,
            subscription=self.target_subscription,
            organization=self.target_organization,
            branch__isnull=True,
            ended_at__isnull=True,
        )
        self.assertIsNotNone(target_access)

        ownership_periods = list(
            DeviceOwnershipHistory.objects.filter(device=self.device).order_by('started_at', 'pk')
        )
        self.assertEqual(len(ownership_periods), 2)
        self.assertEqual(ownership_periods[0].organization_id, self.source_organization.pk)
        self.assertIsNotNone(ownership_periods[0].ended_at)
        self.assertEqual(ownership_periods[1].organization_id, self.target_organization.pk)
        self.assertIsNone(ownership_periods[1].owner_user_id)
        self.assertIsNone(ownership_periods[1].ended_at)

        self.assertEqual(operation.target_subscription_id, self.target_subscription.pk)
        self.assertEqual(operation.target_organization_id, self.target_organization.pk)
        event = DeviceLifecycleEvent.objects.get(
            device_operation=operation,
            event_type=event_type,
        )
        self.assertEqual(event.subscription_id, self.target_subscription.pk)
        self.assertEqual(event.organization_id, self.target_organization.pk)
        self.assertEqual(event.vehicle_id, self.target_vehicle.pk)
        self.assertIsNone(event.branch_id)

    def test_direct_transfer_closes_source_and_opens_destination_history(self):
        response = self.client.post(
            '/api/device-operations/',
            self._direct_transfer_payload(),
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        operation = DeviceOperation.objects.get(
            device=self.device,
            operation_type='transfer_customer',
        )
        self._assert_successful_transfer_history(operation, 'transferred')

    def test_transfer_rejects_personal_customer_with_another_users_contract(self):
        target_user = User.objects.create_user(
            username='comprehensive-transfer-target-personal',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        other_user = User.objects.create_user(
            username='comprehensive-transfer-other-personal',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        today = timezone.localdate()
        mismatched_contract = Subscription.objects.create(
            contract_number='COMP-TRANSFER-WRONG-PERSONAL',
            customer_type='personal',
            user=other_user,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=30),
            status='active',
        )

        self._assert_rejected_without_mutation(
            self._direct_transfer_payload(
                target_organization=None,
                target_user=target_user.pk,
                target_subscription=mismatched_contract.pk,
                target_vehicle=None,
            )
        )

    def test_transfer_rejects_vehicle_owned_by_another_organization(self):
        foreign_organization = Organization.objects.create(
            name='Comprehensive Transfer Foreign',
            code='COMP-TRANSFER-FOREIGN',
        )
        foreign_vehicle = Vehicle.objects.create(
            organization=foreign_organization,
            branch=None,
            plate='66ج666',
        )

        self._assert_rejected_without_mutation(
            self._direct_transfer_payload(target_vehicle=foreign_vehicle.pk)
        )


    def test_device_ownership_and_customer_access_history_are_separately_readable(self):
        DeviceOwnershipHistory.objects.create(
            device=self.device,
            organization=self.source_organization,
            started_at=timezone.now() - timedelta(days=10),
            ended_at=timezone.now() - timedelta(days=5),
            reason='initial',
        )
        DeviceOwnershipHistory.objects.create(
            device=self.device,
            organization=self.target_organization,
            started_at=timezone.now() - timedelta(days=5),
            reason='transfer',
        )
        DeviceCustomerAccessPeriod.objects.filter(pk=self.source_access.pk).update(
            ended_at=timezone.now() - timedelta(days=1),
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=self.device,
            organization=self.target_organization,
            subscription=self.target_subscription,
            started_at=timezone.now() - timedelta(days=1),
            reason='transfer',
        )

        ownership_response = self.client.get(
            '/api/device-ownership-history/',
            {'device': self.device.pk},
        )
        access_response = self.client.get(
            '/api/device-customer-access-history/',
            {'device': self.device.pk},
        )

        self.assertEqual(ownership_response.status_code, 200, ownership_response.data)
        self.assertEqual(access_response.status_code, 200, access_response.data)
        ownership_rows = ownership_response.data.get('results', ownership_response.data)
        access_rows = access_response.data.get('results', access_response.data)
        self.assertEqual(len(ownership_rows), 2)
        self.assertEqual(len(access_rows), 2)
        self.assertEqual(
            {row['organization'] for row in ownership_rows},
            {self.source_organization.pk, self.target_organization.pk},
        )
        self.assertEqual(
            {row['organization'] for row in access_rows},
            {self.source_organization.pk, self.target_organization.pk},
        )
        self.assertTrue(all(row['device'] == self.device.pk for row in ownership_rows))
        self.assertTrue(all(row['device'] == self.device.pk for row in access_rows))
        self.assertTrue(all('started_at' in row and 'ended_at' in row for row in ownership_rows))
        self.assertTrue(all('subscription_number' in row for row in access_rows))

    def test_device_history_endpoints_are_scoped_to_requested_device(self):
        other_device = Device.objects.create(
            imei='860000000007778',
            organization=self.source_organization,
        )
        DeviceOwnershipHistory.objects.create(
            device=other_device,
            organization=self.source_organization,
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=other_device,
            organization=self.source_organization,
        )

        ownership_response = self.client.get(
            '/api/device-ownership-history/',
            {'device': self.device.pk},
        )
        access_response = self.client.get(
            '/api/device-customer-access-history/',
            {'device': self.device.pk},
        )

        ownership_rows = ownership_response.data.get('results', ownership_response.data)
        access_rows = access_response.data.get('results', access_response.data)
        self.assertEqual(ownership_rows, [])
        self.assertEqual(len(access_rows), 1)
        self.assertTrue(all(row['device'] == self.device.pk for row in access_rows))
        self.assertNotIn(other_device.pk, {row['device'] for row in ownership_rows + access_rows})

    def test_device_history_endpoints_reject_non_site_admin_users(self):
        customer_user = User.objects.create_user(
            username='comprehensive-device-history-customer',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=self.source_organization,
        )
        self.client.force_authenticate(user=customer_user)

        for endpoint in (
            '/api/device-ownership-history/',
            '/api/device-customer-access-history/',
        ):
            with self.subTest(endpoint=endpoint):
                response = self.client.get(endpoint, {'device': self.device.pk})
                self.assertEqual(response.status_code, 403, response.data)

    def test_device_history_endpoints_are_read_only(self):
        for endpoint in (
            '/api/device-ownership-history/',
            '/api/device-customer-access-history/',
        ):
            with self.subTest(endpoint=endpoint):
                response = self.client.post(endpoint, {}, format='json')
                self.assertEqual(response.status_code, 405, response.data)
