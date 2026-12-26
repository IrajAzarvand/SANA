import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch

from django.db import close_old_connections, connection
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from accounts.models import User
from fleet import device_operations
from fleet.models import (
    Device,
    DeviceCustomerAccessPeriod,
    DeviceLifecycleEvent,
    DeviceOperation,
    DeviceOwnershipHistory,
    Vehicle,
)
from organizations.models import Branch, Organization, Subscription, SubscriptionDevice


class VehicleOccupancyConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.organization = Organization.objects.create(
            name='Vehicle Lock Organization',
            code='VEHICLE-LOCK-ORG',
        )
        today = timezone.localdate()
        self.subscription = Subscription.objects.create(
            contract_number='VEHICLE-LOCK-CONTRACT',
            customer_type='organization',
            organization=self.organization,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=30),
            status='active',
        )
        self.admin = User.objects.create_user(
            username='vehicle-lock-admin',
            password='test-password',
            role='site_admin',
            account_type='admin',
            is_staff=True,
            is_superuser=True,
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Vehicle Lock Branch',
            code='VEH-LOCK-BR',
        )
        self.vehicle = Vehicle.objects.create(
            organization=self.organization,
            branch=self.branch,
            plate='33ج333',
        )
        self.devices = []
        for index in (1, 2):
            device = Device.objects.create(
                imei=f'86000000000800{index}',
                organization=self.organization,
                current_holder_organization=self.organization,
                management_status='installed',
            )
            SubscriptionDevice.objects.create(
                subscription=self.subscription,
                device=device,
                start_date=self.subscription.start_date,
                end_date=self.subscription.end_date,
            )
            self.devices.append(device)

    def test_transfer_rejects_an_already_occupied_vehicle_without_mutation(self):
        source_device, occupying_device = self.devices
        occupying_device.vehicle = self.vehicle
        occupying_device.save(update_fields=['vehicle', 'updated_at'])

        access_period = DeviceCustomerAccessPeriod.objects.create(
            device=source_device,
            organization=self.organization,
            subscription=self.subscription,
            started_at=timezone.now() - timedelta(minutes=5),
        )
        initial_device_state = {
            'organization_id': source_device.organization_id,
            'owner_user_id': source_device.owner_user_id,
            'current_holder_organization_id': source_device.current_holder_organization_id,
            'current_holder_user_id': source_device.current_holder_user_id,
            'branch_id': source_device.branch_id,
            'vehicle_id': source_device.vehicle_id,
            'management_status': source_device.management_status,
        }
        initial_operation_count = DeviceOperation.objects.count()
        initial_event_count = DeviceLifecycleEvent.objects.count()
        initial_ownership_history_ids = list(
            DeviceOwnershipHistory.objects.filter(device=source_device)
            .order_by('pk')
            .values_list('pk', flat=True)
        )
        initial_access_period_ids = list(
            DeviceCustomerAccessPeriod.objects.filter(device=source_device)
            .order_by('pk')
            .values_list('pk', flat=True)
        )

        with self.assertRaises(ValidationError):
            device_operations.execute_device_operation(
                device=source_device,
                operation_type='transfer_vehicle',
                performed_by=self.admin,
                subscription=self.subscription,
                target_vehicle=self.vehicle,
                reason='other',
            )

        source_device.refresh_from_db()
        occupying_device.refresh_from_db()
        access_period.refresh_from_db()

        for field, expected in initial_device_state.items():
            self.assertEqual(getattr(source_device, field), expected, field)
        self.assertEqual(occupying_device.vehicle_id, self.vehicle.pk)
        self.assertEqual(
            list(
                DeviceOwnershipHistory.objects.filter(device=source_device)
                .order_by('pk')
                .values_list('pk', flat=True)
            ),
            initial_ownership_history_ids,
        )
        self.assertEqual(
            list(
                DeviceCustomerAccessPeriod.objects.filter(device=source_device)
                .order_by('pk')
                .values_list('pk', flat=True)
            ),
            initial_access_period_ids,
        )
        self.assertIsNone(access_period.ended_at)
        self.assertTrue(
            SubscriptionDevice.objects.filter(
                device=source_device,
                subscription=self.subscription,
                unassigned_at__isnull=True,
            ).exists()
        )
        self.assertEqual(DeviceOperation.objects.count(), initial_operation_count)
        self.assertEqual(DeviceLifecycleEvent.objects.count(), initial_event_count)

    def test_vehicle_device_assignment_rejects_archived_vehicle(self):
        incoming_device = self.devices[0]
        self.vehicle.is_archived = True
        self.vehicle.archived_at = timezone.now()
        self.vehicle.save(update_fields=['is_archived', 'archived_at', 'updated_at'])

        with self.assertRaises(ValidationError):
            device_operations.execute_device_operation(
                device=incoming_device,
                operation_type='transfer_vehicle',
                performed_by=self.admin,
                target_vehicle=self.vehicle,
                vehicle_assignment=True,
                reason='other',
            )

        incoming_device.refresh_from_db()
        self.assertIsNone(incoming_device.vehicle_id)
        self.assertFalse(DeviceOperation.objects.filter(device=incoming_device).exists())

    def test_vehicle_device_replacement_preserves_old_device_state_and_customer_access(self):
        incoming_device, old_device = self.devices
        incoming_device.branch = self.branch
        incoming_device.save(update_fields=['branch', 'updated_at'])
        old_device.vehicle = self.vehicle
        old_device.branch = self.branch
        old_device.management_status = 'active'
        old_device.save(update_fields=['vehicle', 'branch', 'management_status', 'updated_at'])

        old_access = DeviceCustomerAccessPeriod.objects.create(
            device=old_device,
            organization=self.organization,
            branch=self.branch,
            subscription=self.subscription,
            started_at=timezone.now() - timedelta(minutes=10),
        )
        old_holder_id = old_device.current_holder_organization_id
        old_status = old_device.management_status
        old_branch_id = old_device.branch_id
        old_link_id = old_device.subscription_links.get(
            unassigned_at__isnull=True
        ).pk

        device_operations.execute_device_operation(
            device=incoming_device,
            operation_type='transfer_vehicle',
            performed_by=self.admin,
            target_vehicle=self.vehicle,
            replaced_vehicle_device=old_device,
            vehicle_assignment=True,
            reason='replacement',
        )

        incoming_device.refresh_from_db()
        old_device.refresh_from_db()
        old_access.refresh_from_db()

        self.assertEqual(incoming_device.vehicle_id, self.vehicle.pk)
        self.assertEqual(incoming_device.branch_id, self.branch.pk)
        self.assertIsNone(old_device.vehicle_id)
        self.assertEqual(old_device.branch_id, old_branch_id)
        self.assertEqual(old_device.management_status, old_status)
        self.assertEqual(old_device.current_holder_organization_id, old_holder_id)
        self.assertEqual(old_device.organization_id, self.organization.pk)
        self.assertIsNone(old_access.ended_at)
        self.assertTrue(DeviceCustomerAccessPeriod.objects.filter(
            device=incoming_device,
            organization=self.organization,
            branch=self.branch,
            subscription=self.subscription,
            ended_at__isnull=True,
        ).exists())
        self.assertTrue(SubscriptionDevice.objects.filter(
            pk=old_link_id, unassigned_at__isnull=True
        ).exists())
        self.assertEqual(
            Device.objects.filter(vehicle_id=self.vehicle.pk).count(),
            1,
        )
        self.assertEqual(
            DeviceOperation.objects.filter(
                operation_type='transfer_vehicle',
                device__in=[incoming_device, old_device],
            ).count(),
            2,
        )
        self.assertTrue(DeviceLifecycleEvent.objects.filter(
            device=old_device,
            event_type='transferred',
            vehicle=self.vehicle,
            branch=self.branch,
        ).exists())

    def test_only_one_concurrent_transfer_can_claim_the_same_vehicle(self):
        if not connection.features.has_select_for_update:
            self.skipTest('The database backend does not support SELECT FOR UPDATE.')

        first_checked_vehicle = threading.Event()
        release_first_operation = threading.Event()
        second_reached_availability_check = threading.Event()
        original_check = device_operations._ensure_vehicle_available

        def controlled_check(vehicle, **kwargs):
            original_check(vehicle, **kwargs)
            thread_name = threading.current_thread().name
            if thread_name.endswith('_0'):
                first_checked_vehicle.set()
                if not release_first_operation.wait(timeout=10):
                    raise AssertionError('Timed out waiting to release the first vehicle claim.')
            elif thread_name.endswith('_1'):
                second_reached_availability_check.set()

        def claim_device(device_id):
            close_old_connections()
            try:
                device = Device.objects.get(pk=device_id)
                vehicle = Vehicle.objects.get(pk=self.vehicle.pk)
                return device_operations.execute_device_operation(
                    device=device,
                    operation_type='transfer_vehicle',
                    performed_by=self.admin,
                    subscription=self.subscription,
                    target_vehicle=vehicle,
                    reason='other',
                )
            finally:
                close_old_connections()

        with patch.object(device_operations, '_ensure_vehicle_available', side_effect=controlled_check):
            with ThreadPoolExecutor(max_workers=2, thread_name_prefix='vehicle-claim') as pool:
                first = pool.submit(claim_device, self.devices[0].pk)
                self.assertTrue(first_checked_vehicle.wait(timeout=5))

                second = pool.submit(claim_device, self.devices[1].pk)
                # The second operation must be blocked on the Vehicle row lock,
                # so it cannot reach the occupancy query while the first holds it.
                self.assertFalse(second_reached_availability_check.wait(timeout=0.5))

                release_first_operation.set()
                first_result = first.result(timeout=10)
                with self.assertRaises(ValidationError):
                    second.result(timeout=10)

        assigned_devices = Device.objects.filter(vehicle=self.vehicle)
        self.assertEqual(assigned_devices.count(), 1)
        self.assertEqual(assigned_devices.get().pk, self.devices[0].pk)
