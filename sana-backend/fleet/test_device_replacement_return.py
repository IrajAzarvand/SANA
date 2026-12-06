from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from fleet.device_operations import execute_device_operation
from fleet.models import (
    Device,
    DeviceCustomerAccessPeriod,
    DeviceLifecycleEvent,
    DeviceOperation,
    DeviceReplacementRelation,
    Vehicle,
)
from organizations.models import Branch, Organization, Subscription, SubscriptionDevice


class TemporaryReplacementReturnApiTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name='Temporary Replacement Return Organization',
            code='TEMP-REPLACEMENT-RETURN-ORG',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Temporary Replacement Return Branch',
            code='TEMP-REPLACEMENT-RETURN-BRANCH',
            status='active',
        )
        self.vehicle = Vehicle.objects.create(
            organization=self.organization,
            branch=self.branch,
            plate='77ب777',
        )
        self.admin = User.objects.create_user(
            username='temporary-replacement-return-admin',
            password='test-password',
            role='site_admin',
            account_type='admin',
            is_staff=True,
            is_superuser=True,
        )
        today = timezone.localdate()
        self.subscription = Subscription.objects.create(
            contract_number='TEMP-REPLACEMENT-RETURN-CONTRACT',
            customer_type='organization',
            organization=self.organization,
            start_date=today - timedelta(days=10),
            end_date=today + timedelta(days=20),
            status='active',
        )
        self.source = Device.objects.create(
            imei='860000000009101',
            organization=self.organization,
            current_holder_organization=self.organization,
            branch=self.branch,
            vehicle=self.vehicle,
            management_status='installed',
        )
        self.source_link = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=self.source,
            start_date=self.subscription.start_date,
            end_date=self.subscription.end_date,
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=self.source,
            organization=self.organization,
            subscription=self.subscription,
            branch=self.branch,
            started_at=timezone.now(),
            reason='initial_assignment',
        )
        self.replacement = Device.objects.create(
            imei='860000000009102',
            management_status='warehouse',
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def start_temporary_replacement(self):
        return execute_device_operation(
            device=self.source,
            operation_type='return_for_repair',
            performed_by=self.admin,
            replacement_device=self.replacement,
            subscription=self.subscription,
            replacement_type='temporary_repair',
            reason='repair',
        )

    def return_replacement(self):
        return self.client.post(
            '/api/device-operations/',
            {
                'device': self.source.pk,
                'replacement_device': self.replacement.pk,
                'operation_type': 'return_replacement',
                'replacement_type': 'temporary_repair',
                'reason': 'repair',
                'description': 'تعمیر دستگاه اصلی تکمیل شد.',
            },
            format='json',
        )

    def test_returning_temporary_replacement_restores_source_and_closes_replacement(self):
        self.start_temporary_replacement()
        self.source.refresh_from_db()
        self.replacement.refresh_from_db()
        self.assertEqual(self.source.management_status, 'in_repair')
        self.assertEqual(self.replacement.management_status, 'installed')

        response = self.return_replacement()

        self.assertEqual(response.status_code, 201, response.data)
        self.source.refresh_from_db()
        self.replacement.refresh_from_db()
        self.source_link.refresh_from_db()

        self.assertEqual(self.source.management_status, 'installed')
        self.assertEqual(self.source.vehicle_id, self.vehicle.pk)
        self.assertEqual(self.source.branch_id, self.branch.pk)
        self.assertEqual(self.source.current_holder_organization_id, self.organization.pk)
        self.assertIsNone(self.source.current_holder_user_id)
        self.assertEqual(self.replacement.management_status, 'warehouse')
        self.assertIsNone(self.replacement.vehicle_id)
        self.assertIsNone(self.replacement.branch_id)
        self.assertIsNone(self.replacement.current_holder_organization_id)
        self.assertIsNone(self.replacement.current_holder_user_id)

        replacement_link = SubscriptionDevice.objects.get(
            subscription=self.subscription,
            device=self.replacement,
        )
        self.assertIsNotNone(replacement_link.unassigned_at)
        self.assertIsNone(self.source_link.unassigned_at)
        self.assertTrue(DeviceCustomerAccessPeriod.objects.filter(
            device=self.source,
            subscription=self.subscription,
            branch=self.branch,
            ended_at__isnull=True,
        ).exists())
        self.assertFalse(DeviceCustomerAccessPeriod.objects.filter(
            device=self.replacement,
            ended_at__isnull=True,
        ).exists())

        relation = DeviceReplacementRelation.objects.get(
            source_device=self.source,
            replacement_device=self.replacement,
        )
        self.assertIsNotNone(relation.returned_at)
        self.assertEqual(relation.returned_by_id, self.admin.pk)
        operation = DeviceOperation.objects.get(
            device=self.source,
            operation_type='return_replacement',
        )
        self.assertEqual(relation.return_operation_id, operation.pk)
        self.assertEqual(relation.returned_at, operation.performed_at)
        self.assertEqual(response.data['id'], operation.pk)
        self.assertEqual(operation.new_status, 'installed')
        self.assertEqual(operation.replacement_type, 'temporary_repair')

        relation_response = self.client.get(
            '/api/device-replacement-relations/',
            {'device': self.source.pk},
        )
        self.assertEqual(relation_response.status_code, 200, relation_response.data)
        relation_rows = (
            relation_response.data['results']
            if isinstance(relation_response.data, dict) and 'results' in relation_response.data
            else relation_response.data
        )
        serialized_relation = next(item for item in relation_rows if item['id'] == relation.pk)
        self.assertIsNotNone(serialized_relation['returned_at'])
        self.assertEqual(serialized_relation['returned_by'], self.admin.pk)
        self.assertEqual(serialized_relation['returned_by_name'], self.admin.full_name or self.admin.username)
        self.assertEqual(serialized_relation['return_operation'], operation.pk)

        repaired_event = DeviceLifecycleEvent.objects.get(
            device=self.source,
            device_operation=operation,
            event_type='repaired',
        )
        returned_event = DeviceLifecycleEvent.objects.get(
            device=self.replacement,
            device_operation=operation,
            event_type='returned',
        )
        self.assertEqual(repaired_event.previous_status, 'in_repair')
        self.assertEqual(repaired_event.new_status, 'installed')
        self.assertEqual(returned_event.new_status, 'warehouse')
        self.assertEqual(repaired_event.event_date, returned_event.event_date)

        self.assertEqual(
            DeviceCustomerAccessPeriod.objects.filter(device=self.source).count(),
            2,
            'Repair return should create one new access period, not a transient pre-validation period.',
        )

    def test_personal_customer_replacement_returns_to_the_original_personal_vehicle(self):
        today = timezone.localdate()
        personal_user = User.objects.create_user(
            username='temporary-replacement-personal-customer',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        personal_vehicle = Vehicle.objects.create(
            owner_user=personal_user,
            plate='88ج888',
        )
        personal_subscription = Subscription.objects.create(
            contract_number='TEMP-REPLACEMENT-PERSONAL-CONTRACT',
            customer_type='personal',
            user=personal_user,
            start_date=today - timedelta(days=10),
            end_date=today + timedelta(days=20),
            status='active',
        )
        personal_source = Device.objects.create(
            imei='860000000009105',
            owner_user=personal_user,
            current_holder_user=personal_user,
            vehicle=personal_vehicle,
            management_status='installed',
        )
        personal_source_link = SubscriptionDevice.objects.create(
            subscription=personal_subscription,
            device=personal_source,
            start_date=personal_subscription.start_date,
            end_date=personal_subscription.end_date,
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=personal_source,
            user=personal_user,
            subscription=personal_subscription,
            started_at=timezone.now(),
            reason='initial_assignment',
        )
        personal_replacement = Device.objects.create(
            imei='860000000009106',
            management_status='warehouse',
        )

        execute_device_operation(
            device=personal_source,
            operation_type='return_for_repair',
            performed_by=self.admin,
            replacement_device=personal_replacement,
            subscription=personal_subscription,
            replacement_type='temporary_repair',
            reason='repair',
        )

        response = self.client.post(
            '/api/device-operations/',
            {
                'device': personal_source.pk,
                'replacement_device': personal_replacement.pk,
                'operation_type': 'return_replacement',
                'replacement_type': 'temporary_repair',
                'reason': 'repair',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        personal_source.refresh_from_db()
        personal_replacement.refresh_from_db()
        personal_source_link.refresh_from_db()
        self.assertEqual(personal_source.management_status, 'installed')
        self.assertEqual(personal_source.vehicle_id, personal_vehicle.pk)
        self.assertEqual(personal_source.current_holder_user_id, personal_user.pk)
        self.assertIsNone(personal_source.current_holder_organization_id)
        self.assertEqual(personal_replacement.management_status, 'warehouse')
        self.assertIsNone(personal_replacement.vehicle_id)
        self.assertIsNone(personal_source_link.unassigned_at)
        self.assertTrue(DeviceCustomerAccessPeriod.objects.filter(
            device=personal_source,
            user=personal_user,
            subscription=personal_subscription,
            ended_at__isnull=True,
        ).exists())
        self.assertIsNotNone(DeviceReplacementRelation.objects.get(
            source_device=personal_source,
            replacement_device=personal_replacement,
        ).returned_at)

    def test_expired_contract_returns_both_devices_to_warehouse_without_reopening_access(self):
        self.start_temporary_replacement()
        Subscription.objects.filter(pk=self.subscription.pk).update(
            end_date=timezone.localdate() - timedelta(days=1),
        )

        response = self.return_replacement()

        self.assertEqual(response.status_code, 201, response.data)
        self.source.refresh_from_db()
        self.replacement.refresh_from_db()
        self.source_link.refresh_from_db()
        replacement_link = SubscriptionDevice.objects.get(
            subscription=self.subscription,
            device=self.replacement,
        )
        relation = DeviceReplacementRelation.objects.get(
            source_device=self.source,
            replacement_device=self.replacement,
        )
        self.assertEqual(self.source.management_status, 'warehouse')
        self.assertEqual(self.replacement.management_status, 'warehouse')
        self.assertIsNone(self.source.vehicle_id)
        self.assertIsNone(self.source.branch_id)
        self.assertIsNone(self.source.current_holder_organization_id)
        self.assertIsNotNone(self.source_link.unassigned_at)
        self.assertIsNotNone(replacement_link.unassigned_at)
        self.assertFalse(DeviceCustomerAccessPeriod.objects.filter(
            device_id__in=(self.source.pk, self.replacement.pk),
            ended_at__isnull=True,
        ).exists())
        self.assertIsNotNone(relation.returned_at)

    def test_replacement_cannot_be_returned_directly_to_warehouse_while_relation_is_open(self):
        self.start_temporary_replacement()
        before_operations = DeviceOperation.objects.count()

        response = self.client.post(
            '/api/device-operations/',
            {
                'device': self.replacement.pk,
                'operation_type': 'return_to_warehouse',
                'reason': 'other',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.replacement.refresh_from_db()
        self.assertEqual(self.replacement.management_status, 'installed')
        self.assertEqual(DeviceOperation.objects.count(), before_operations)

        repair_response = self.client.post(
            '/api/device-operations/',
            {
                'device': self.replacement.pk,
                'operation_type': 'return_for_repair',
                'reason': 'repair',
            },
            format='json',
        )
        self.assertEqual(repair_response.status_code, 400, repair_response.data)
        self.assertEqual(DeviceOperation.objects.count(), before_operations)

        for pending_device in (self.source, self.replacement):
            lost_response = self.client.post(
                '/api/device-operations/',
                {
                    'device': pending_device.pk,
                    'operation_type': 'lost',
                    'reason': 'other',
                },
                format='json',
            )
            self.assertEqual(lost_response.status_code, 400, lost_response.data)
        self.assertEqual(DeviceOperation.objects.count(), before_operations)

    def test_occupied_original_vehicle_returns_both_devices_to_warehouse(self):
        self.start_temporary_replacement()
        competing_device = Device.objects.create(
            imei='860000000009103',
            organization=self.organization,
            current_holder_organization=self.organization,
            vehicle=self.vehicle,
            management_status='installed',
        )

        response = self.return_replacement()

        self.assertEqual(response.status_code, 201, response.data)
        self.source.refresh_from_db()
        self.replacement.refresh_from_db()
        self.assertEqual(self.source.management_status, 'warehouse')
        self.assertEqual(self.replacement.management_status, 'warehouse')
        self.assertIsNone(self.source.vehicle_id)
        self.assertIsNone(self.replacement.vehicle_id)
        self.assertEqual(competing_device.vehicle_id, self.vehicle.pk)
        self.assertIsNotNone(DeviceReplacementRelation.objects.get(
            source_device=self.source,
            replacement_device=self.replacement,
        ).returned_at)

    def test_return_operation_rejects_non_temporary_replacement_type(self):
        self.start_temporary_replacement()
        before_operations = DeviceOperation.objects.count()
        before_events = DeviceLifecycleEvent.objects.count()

        response = self.client.post(
            '/api/device-operations/',
            {
                'device': self.source.pk,
                'replacement_device': self.replacement.pk,
                'operation_type': 'return_replacement',
                'replacement_type': 'permanent_replacement',
                'reason': 'repair',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(DeviceOperation.objects.count(), before_operations)
        self.assertEqual(DeviceLifecycleEvent.objects.count(), before_events)
        self.assertIsNone(DeviceReplacementRelation.objects.get(
            source_device=self.source,
            replacement_device=self.replacement,
        ).returned_at)

    def test_multiple_pending_temporary_replacements_require_manual_review(self):
        self.start_temporary_replacement()
        second_replacement = Device.objects.create(
            imei='860000000009104',
            management_status='warehouse',
        )
        DeviceReplacementRelation.objects.create(
            source_device=self.source,
            replacement_device=second_replacement,
            replacement_type='temporary_repair',
        )
        before_operations = DeviceOperation.objects.count()
        before_events = DeviceLifecycleEvent.objects.count()

        response = self.return_replacement()

        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(DeviceOperation.objects.count(), before_operations)
        self.assertEqual(DeviceLifecycleEvent.objects.count(), before_events)
        self.assertIsNone(DeviceReplacementRelation.objects.get(
            source_device=self.source,
            replacement_device=self.replacement,
        ).returned_at)

    def test_already_returned_replacement_cannot_be_returned_twice(self):
        self.start_temporary_replacement()
        first_response = self.return_replacement()
        self.assertEqual(first_response.status_code, 201, first_response.data)
        before_operations = DeviceOperation.objects.count()
        before_events = DeviceLifecycleEvent.objects.count()

        second_response = self.return_replacement()

        self.assertEqual(second_response.status_code, 400, second_response.data)
        self.assertEqual(DeviceOperation.objects.count(), before_operations)
        self.assertEqual(DeviceLifecycleEvent.objects.count(), before_events)
