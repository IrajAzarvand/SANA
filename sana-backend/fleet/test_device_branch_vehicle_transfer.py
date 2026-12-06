from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from fleet.models import Device, DeviceCustomerAccessPeriod, DeviceLifecycleEvent, DeviceOperation, Vehicle
from organizations.models import Branch, Organization, Subscription, SubscriptionDevice


class DeviceBranchAndVehicleTransferTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name='Device Move Organization',
            code='DEVICE-MOVE-ORG',
        )
        self.source_branch = Branch.objects.create(
            organization=self.organization,
            name='Source Branch',
            code='DEVICE-MOVE-SOURCE',
            status='active',
        )
        self.target_branch = Branch.objects.create(
            organization=self.organization,
            name='Target Branch',
            code='DEVICE-MOVE-TARGET',
            status='active',
        )
        self.source_vehicle = Vehicle.objects.create(
            organization=self.organization,
            branch=self.source_branch,
            plate='31الف311',
        )
        self.target_vehicle = Vehicle.objects.create(
            organization=self.organization,
            branch=self.target_branch,
            plate='32ب322',
        )
        today = timezone.localdate()
        self.subscription = Subscription.objects.create(
            contract_number='DEVICE-MOVE-CONTRACT',
            customer_type='organization',
            organization=self.organization,
            start_date=today - timedelta(days=5),
            end_date=today + timedelta(days=30),
            status='active',
        )
        self.device = Device.objects.create(
            imei='860000000009931',
            organization=self.organization,
            current_holder_organization=self.organization,
            branch=self.source_branch,
            vehicle=self.source_vehicle,
            management_status='installed',
        )
        self.link = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=self.device,
            start_date=self.subscription.start_date,
            end_date=self.subscription.end_date,
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=self.device,
            organization=self.organization,
            subscription=self.subscription,
            branch=self.source_branch,
            started_at=timezone.now() - timedelta(minutes=5),
        )
        self.admin = User.objects.create_user(
            username='device-move-site-admin',
            password='test-password',
            role='site_admin',
            account_type='admin',
            is_staff=True,
            is_superuser=True,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def _post_operation(self, operation_type, **extra):
        return self.client.post(
            '/api/device-operations/',
            {
                'device': self.device.pk,
                'operation_type': operation_type,
                'reason': 'other',
                **extra,
            },
            format='json',
        )

    def test_vehicle_transfer_updates_device_branch_from_target_vehicle(self):
        response = self._post_operation(
            'transfer_vehicle',
            target_vehicle=self.target_vehicle.pk,
        )

        self.assertEqual(response.status_code, 201, response.data)
        self.device.refresh_from_db()
        self.assertEqual(self.device.vehicle_id, self.target_vehicle.pk)
        self.assertEqual(self.device.branch_id, self.target_branch.pk)
        self.assertTrue(
            DeviceCustomerAccessPeriod.objects.filter(
                device=self.device,
                subscription=self.subscription,
                branch=self.target_branch,
                ended_at__isnull=True,
            ).exists()
        )
        self.assertEqual(
            DeviceOperation.objects.filter(
                device=self.device,
                operation_type='transfer_vehicle',
            ).count(),
            1,
        )

    def test_branch_transfer_updates_branch_when_device_has_no_vehicle(self):
        self.device.vehicle = None
        self.device.save(update_fields=['vehicle'])

        response = self._post_operation(
            'transfer_branch',
            target_branch=self.target_branch.pk,
        )

        self.assertEqual(response.status_code, 201, response.data)
        self.device.refresh_from_db()
        self.assertEqual(self.device.branch_id, self.target_branch.pk)
        self.assertIsNone(self.device.vehicle_id)
        self.assertTrue(
            DeviceCustomerAccessPeriod.objects.filter(
                device=self.device,
                subscription=self.subscription,
                branch=self.target_branch,
                ended_at__isnull=True,
            ).exists()
        )

    def test_branch_transfer_moves_attached_vehicle_and_device_together(self):
        response = self._post_operation(
            'transfer_branch',
            target_branch=self.target_branch.pk,
        )

        self.assertEqual(response.status_code, 201, response.data)
        self.device.refresh_from_db()
        self.source_vehicle.refresh_from_db()
        self.assertEqual(self.device.branch_id, self.target_branch.pk)
        self.assertEqual(self.device.vehicle_id, self.source_vehicle.pk)
        self.assertEqual(self.source_vehicle.branch_id, self.target_branch.pk)
        operation = DeviceOperation.objects.get(
            device=self.device,
            operation_type='transfer_branch',
        )
        self.assertEqual(operation.target_branch_id, self.target_branch.pk)
        event = DeviceLifecycleEvent.objects.get(device_operation=operation)
        self.assertEqual(event.event_type, 'transferred')
        self.assertEqual(event.branch_id, self.target_branch.pk)
        self.assertEqual(event.vehicle_id, self.source_vehicle.pk)

    def test_branch_transfer_rejects_unassigned_device(self):
        self.device.branch = None
        self.device.save(update_fields=['branch'])

        response = self._post_operation(
            'transfer_branch',
            target_branch=self.target_branch.pk,
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(DeviceOperation.objects.filter(device=self.device).exists())
        self.assertFalse(DeviceLifecycleEvent.objects.filter(device=self.device).exists())
        self.device.refresh_from_db()
        self.assertIsNone(self.device.branch_id)

    def test_branch_transfer_rejects_inactive_customer_organization(self):
        self.organization.status = 'inactive'
        self.organization.save(update_fields=['status'])

        response = self._post_operation(
            'transfer_branch',
            target_branch=self.target_branch.pk,
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(DeviceOperation.objects.filter(device=self.device).exists())
        self.assertFalse(DeviceLifecycleEvent.objects.filter(device=self.device).exists())
        self.device.refresh_from_db()
        self.source_vehicle.refresh_from_db()
        self.assertEqual(self.device.branch_id, self.source_branch.pk)
        self.assertEqual(self.source_vehicle.branch_id, self.source_branch.pk)

    def test_branch_transfer_rejects_same_branch_without_creating_history(self):
        response = self._post_operation(
            'transfer_branch',
            target_branch=self.source_branch.pk,
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(DeviceOperation.objects.filter(device=self.device).exists())
        self.assertFalse(DeviceLifecycleEvent.objects.filter(device=self.device).exists())
        self.device.refresh_from_db()
        self.assertEqual(self.device.branch_id, self.source_branch.pk)

    def test_branch_transfer_rejects_inactive_branch_without_creating_history(self):
        inactive_branch = Branch.objects.create(
            organization=self.organization,
            name='Inactive Transfer Branch',
            code='DEVICE-MOVE-INACTIVE-TRANSFER',
            status='inactive',
        )

        response = self._post_operation(
            'transfer_branch',
            target_branch=inactive_branch.pk,
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(DeviceOperation.objects.filter(device=self.device).exists())
        self.assertFalse(DeviceLifecycleEvent.objects.filter(device=self.device).exists())
        self.device.refresh_from_db()
        self.source_vehicle.refresh_from_db()
        self.assertEqual(self.device.branch_id, self.source_branch.pk)
        self.assertEqual(self.source_vehicle.branch_id, self.source_branch.pk)

    def test_formal_branch_transfer_rolls_back_operation_vehicle_and_access_if_event_fails(self):
        original_period_count = DeviceCustomerAccessPeriod.objects.filter(
            device=self.device
        ).count()

        with patch(
            'fleet.device_operations.record_device_lifecycle_event',
            side_effect=RuntimeError('simulated lifecycle event failure'),
        ):
            with self.assertRaises(RuntimeError):
                self._post_operation(
                    'transfer_branch',
                    target_branch=self.target_branch.pk,
                )

        self.device.refresh_from_db()
        self.source_vehicle.refresh_from_db()
        self.assertEqual(self.device.branch_id, self.source_branch.pk)
        self.assertEqual(self.source_vehicle.branch_id, self.source_branch.pk)
        self.assertEqual(
            DeviceCustomerAccessPeriod.objects.filter(device=self.device).count(),
            original_period_count,
        )
        self.assertFalse(DeviceOperation.objects.filter(device=self.device).exists())
        self.assertFalse(DeviceLifecycleEvent.objects.filter(device=self.device).exists())

    def test_branch_transfer_requires_a_current_active_contract(self):
        today = timezone.localdate()
        self.subscription.end_date = today - timedelta(days=1)
        self.subscription.save(update_fields=['end_date'])
        self.link.end_date = today - timedelta(days=1)
        self.link.save(update_fields=['end_date'])

        self.device.vehicle = None
        self.device.save(update_fields=['vehicle'])

        response = self._post_operation(
            'transfer_branch',
            target_branch=self.target_branch.pk,
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.device.refresh_from_db()
        self.assertEqual(self.device.branch_id, self.source_branch.pk)

    def test_vehicle_transfer_rejects_the_same_vehicle_without_creating_history(self):
        response = self._post_operation(
            'transfer_vehicle',
            target_vehicle=self.source_vehicle.pk,
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.device.refresh_from_db()
        self.assertEqual(self.device.vehicle_id, self.source_vehicle.pk)
        self.assertEqual(
            DeviceOperation.objects.filter(device=self.device, operation_type='transfer_vehicle').count(),
            0,
        )
        self.assertEqual(
            DeviceLifecycleEvent.objects.filter(device=self.device, event_type='transferred').count(),
            0,
        )

    def test_vehicle_transfer_rejects_inactive_customer_organization(self):
        self.organization.status = 'inactive'
        self.organization.save(update_fields=['status'])

        response = self._post_operation(
            'transfer_vehicle',
            target_vehicle=self.target_vehicle.pk,
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.device.refresh_from_db()
        self.assertEqual(self.device.vehicle_id, self.source_vehicle.pk)
        self.assertFalse(DeviceOperation.objects.filter(device=self.device, operation_type='transfer_vehicle').exists())

    def test_vehicle_list_marks_device_reservation_for_connection_picker(self):
        response = self.client.get('/api/vehicles/')

        self.assertEqual(response.status_code, 200, response.data)
        rows = response.data.get('results', response.data)
        by_id = {row['id']: row for row in rows}
        self.assertTrue(by_id[self.source_vehicle.pk]['has_device_reserving_vehicle'])
        self.assertFalse(by_id[self.target_vehicle.pk]['has_device_reserving_vehicle'])

    def test_vehicle_picker_occupancy_matches_server_exemption_statuses(self):
        occupying_device = Device.objects.create(
            imei='860000000009933',
            organization=self.organization,
            current_holder_organization=self.organization,
            vehicle=self.target_vehicle,
            management_status='disconnected',
        )

        response = self.client.get('/api/vehicles/')
        self.assertEqual(response.status_code, 200, response.data)
        rows = response.data.get('results', response.data)
        by_id = {row['id']: row for row in rows}
        self.assertTrue(by_id[self.target_vehicle.pk]['has_device_reserving_vehicle'])

        # The API picker must match the server's availability check even for
        # legacy archived links that still reference a vehicle.
        occupying_device.is_archived = True
        occupying_device.save(update_fields=['is_archived'])
        response = self.client.get('/api/vehicles/')
        rows = response.data.get('results', response.data)
        by_id = {row['id']: row for row in rows}
        self.assertTrue(by_id[self.target_vehicle.pk]['has_device_reserving_vehicle'])

        occupying_device.management_status = 'in_repair'
        occupying_device.save(update_fields=['management_status'])
        response = self.client.get('/api/vehicles/')
        rows = response.data.get('results', response.data)
        by_id = {row['id']: row for row in rows}
        self.assertFalse(by_id[self.target_vehicle.pk]['has_device_reserving_vehicle'])

    def test_vehicle_transfer_rejects_vehicle_in_inactive_branch(self):
        inactive_branch = Branch.objects.create(
            organization=self.organization,
            name='Inactive Branch',
            code='DEVICE-MOVE-INACTIVE',
            status='inactive',
        )
        inactive_vehicle = Vehicle.objects.create(
            organization=self.organization,
            branch=inactive_branch,
            plate='33ج333',
        )

        response = self._post_operation(
            'transfer_vehicle',
            target_vehicle=inactive_vehicle.pk,
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.device.refresh_from_db()
        self.assertEqual(self.device.vehicle_id, self.source_vehicle.pk)
        self.assertEqual(self.device.branch_id, self.source_branch.pk)

    def test_change_branch_moves_attached_vehicle_and_device_in_one_operation(self):
        original_period = DeviceCustomerAccessPeriod.objects.get(
            device=self.device,
            ended_at__isnull=True,
        )

        response = self.client.post(
            f'/api/devices/{self.device.pk}/change-branch/',
            {'branch_id': self.target_branch.pk},
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        self.device.refresh_from_db()
        self.source_vehicle.refresh_from_db()
        original_period.refresh_from_db()
        self.assertEqual(self.device.branch_id, self.target_branch.pk)
        self.assertEqual(self.source_vehicle.branch_id, self.target_branch.pk)
        self.assertIsNotNone(original_period.ended_at)
        self.assertTrue(
            DeviceCustomerAccessPeriod.objects.filter(
                device=self.device,
                subscription=self.subscription,
                branch=self.target_branch,
                ended_at__isnull=True,
            ).exists()
        )
        self.assertEqual(
            DeviceCustomerAccessPeriod.objects.filter(device=self.device).count(),
            2,
        )
        operation = DeviceOperation.objects.get(
            device=self.device,
            operation_type='transfer_branch',
        )
        self.assertEqual(operation.subscription_id, self.subscription.pk)
        self.assertEqual(operation.target_branch_id, self.target_branch.pk)
        self.assertEqual(operation.performed_by_id, self.admin.pk)
        self.assertEqual(operation.old_status, 'installed')
        self.assertEqual(operation.new_status, 'installed')
        event = DeviceLifecycleEvent.objects.get(device_operation=operation)
        self.assertEqual(event.event_type, 'transferred')
        self.assertEqual(event.branch_id, self.target_branch.pk)
        self.assertEqual(event.vehicle_id, self.source_vehicle.pk)
        self.assertEqual(event.performed_by_id, self.admin.pk)
        self.assertIn(self.source_branch.name, event.description)
        self.assertIn(self.target_branch.name, event.description)

    def test_change_branch_rejects_foreign_branch_without_partial_vehicle_move(self):
        foreign_organization = Organization.objects.create(
            name='Foreign Device Move Organization',
            code='DEVICE-MOVE-FOREIGN',
        )
        foreign_branch = Branch.objects.create(
            organization=foreign_organization,
            name='Foreign Branch',
            code='DEVICE-MOVE-FOREIGN-BRANCH',
            status='active',
        )

        response = self.client.post(
            f'/api/devices/{self.device.pk}/change-branch/',
            {'branch_id': foreign_branch.pk},
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.device.refresh_from_db()
        self.source_vehicle.refresh_from_db()
        self.assertEqual(self.device.branch_id, self.source_branch.pk)
        self.assertEqual(self.source_vehicle.branch_id, self.source_branch.pk)
        self.assertEqual(
            DeviceCustomerAccessPeriod.objects.filter(device=self.device).count(),
            1,
        )
        self.assertTrue(
            DeviceCustomerAccessPeriod.objects.filter(
                device=self.device,
                branch=self.source_branch,
                ended_at__isnull=True,
            ).exists()
        )

    def test_clearing_branch_clears_attached_vehicle_branch_and_keeps_history(self):
        original_period = DeviceCustomerAccessPeriod.objects.get(
            device=self.device,
            ended_at__isnull=True,
        )

        response = self.client.post(
            f'/api/devices/{self.device.pk}/change-branch/',
            {'branch_id': None},
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        self.device.refresh_from_db()
        self.source_vehicle.refresh_from_db()
        original_period.refresh_from_db()
        self.assertIsNone(self.device.branch_id)
        self.assertIsNone(self.source_vehicle.branch_id)
        self.assertIsNotNone(original_period.ended_at)
        self.assertTrue(
            DeviceCustomerAccessPeriod.objects.filter(
                device=self.device,
                subscription=self.subscription,
                branch__isnull=True,
                ended_at__isnull=True,
            ).exists()
        )
        self.assertEqual(
            DeviceCustomerAccessPeriod.objects.filter(device=self.device).count(),
            2,
        )
        operation = DeviceOperation.objects.get(pk=response.data['operation_id'])
        self.assertEqual(operation.operation_type, 'release_branch')
        self.assertIsNone(operation.target_branch_id)
        event = DeviceLifecycleEvent.objects.get(device_operation=operation)
        self.assertEqual(event.event_type, 'released_from_branch')
        self.assertIsNone(event.branch_id)

    def test_assign_branch_also_assigns_an_attached_unbranched_vehicle(self):
        self.device.branch = None
        self.device.save(update_fields=['branch'])
        self.source_vehicle.branch = None
        self.source_vehicle.save(update_fields=['branch'])
        DeviceCustomerAccessPeriod.objects.filter(
            device=self.device,
            ended_at__isnull=True,
        ).update(branch=None)

        response = self.client.post(
            f'/api/devices/{self.device.pk}/assign-branch/',
            {'branch_id': self.target_branch.pk},
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        self.device.refresh_from_db()
        self.source_vehicle.refresh_from_db()
        self.assertEqual(self.device.branch_id, self.target_branch.pk)
        self.assertEqual(self.source_vehicle.branch_id, self.target_branch.pk)
        self.assertTrue(
            DeviceCustomerAccessPeriod.objects.filter(
                device=self.device,
                branch=self.target_branch,
                ended_at__isnull=True,
            ).exists()
        )

    def test_change_branch_rolls_back_vehicle_and_access_history_if_device_save_fails(self):
        original_period_count = DeviceCustomerAccessPeriod.objects.filter(
            device=self.device
        ).count()

        with patch.object(Device, 'save', side_effect=RuntimeError('simulated device write failure')):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    f'/api/devices/{self.device.pk}/change-branch/',
                    {'branch_id': self.target_branch.pk},
                    format='json',
                )

        self.device.refresh_from_db()
        self.source_vehicle.refresh_from_db()
        self.assertEqual(self.device.branch_id, self.source_branch.pk)
        self.assertEqual(self.source_vehicle.branch_id, self.source_branch.pk)
        self.assertEqual(
            DeviceCustomerAccessPeriod.objects.filter(device=self.device).count(),
            original_period_count,
        )
        self.assertTrue(
            DeviceCustomerAccessPeriod.objects.filter(
                device=self.device,
                branch=self.source_branch,
                ended_at__isnull=True,
            ).exists()
        )
        self.assertFalse(DeviceOperation.objects.filter(device=self.device).exists())
        self.assertFalse(DeviceLifecycleEvent.objects.filter(device=self.device).exists())

    def test_change_branch_rolls_back_operation_and_access_history_if_lifecycle_event_fails(self):
        original_period_count = DeviceCustomerAccessPeriod.objects.filter(
            device=self.device
        ).count()

        with patch(
            'fleet.lifecycle.record_device_lifecycle_event',
            side_effect=RuntimeError('simulated lifecycle event failure'),
        ):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    f'/api/devices/{self.device.pk}/change-branch/',
                    {'branch_id': self.target_branch.pk},
                    format='json',
                )

        self.device.refresh_from_db()
        self.source_vehicle.refresh_from_db()
        self.assertEqual(self.device.branch_id, self.source_branch.pk)
        self.assertEqual(self.source_vehicle.branch_id, self.source_branch.pk)
        self.assertEqual(
            DeviceCustomerAccessPeriod.objects.filter(device=self.device).count(),
            original_period_count,
        )
        self.assertFalse(DeviceOperation.objects.filter(device=self.device).exists())
        self.assertFalse(DeviceLifecycleEvent.objects.filter(device=self.device).exists())

    def test_company_manager_can_move_attached_vehicle_and_device_within_own_company(self):
        manager = User.objects.create_user(
            username='device-move-company-manager',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=self.organization,
        )
        self.client.force_authenticate(user=manager)

        response = self.client.post(
            f'/api/devices/{self.device.pk}/change-branch/',
            {'branch_id': self.target_branch.pk},
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        self.device.refresh_from_db()
        self.source_vehicle.refresh_from_db()
        self.assertEqual(self.device.branch_id, self.target_branch.pk)
        self.assertEqual(self.source_vehicle.branch_id, self.target_branch.pk)
        operation = DeviceOperation.objects.get(
            device=self.device,
            operation_type='transfer_branch',
        )
        self.assertEqual(operation.performed_by_id, manager.pk)
        self.assertEqual(
            DeviceLifecycleEvent.objects.get(device_operation=operation).branch_id,
            self.target_branch.pk,
        )

    def test_personal_customer_device_can_be_connected_to_their_own_vehicle(self):
        personal_user = User.objects.create_user(
            username='device-move-personal-connection',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        personal_vehicle = Vehicle.objects.create(
            owner_user=personal_user,
            plate='46و666',
        )
        today = timezone.localdate()
        personal_subscription = Subscription.objects.create(
            contract_number='DEVICE-MOVE-PERSONAL-CONTRACT',
            customer_type='personal',
            user=personal_user,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=20),
            status='active',
        )
        personal_device = Device.objects.create(
            imei='860000000009932',
            owner_user=personal_user,
            current_holder_user=personal_user,
            management_status='installed',
        )
        SubscriptionDevice.objects.create(
            subscription=personal_subscription,
            device=personal_device,
            start_date=personal_subscription.start_date,
            end_date=personal_subscription.end_date,
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=personal_device,
            user=personal_user,
            subscription=personal_subscription,
            started_at=timezone.now() - timedelta(minutes=5),
        )

        response = self.client.post(
            '/api/device-operations/',
            {
                'device': personal_device.pk,
                'operation_type': 'transfer_vehicle',
                'target_vehicle': personal_vehicle.pk,
                'reason': 'other',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        personal_device.refresh_from_db()
        self.assertEqual(personal_device.vehicle_id, personal_vehicle.pk)
        self.assertIsNone(personal_device.branch_id)
        event = DeviceLifecycleEvent.objects.get(
            device=personal_device,
            event_type='transferred',
        )
        self.assertEqual(event.vehicle_id, personal_vehicle.pk)
        self.assertEqual(event.user_id, personal_user.pk)

    def test_personal_vehicle_filter_is_available_to_site_admin(self):
        personal_user = User.objects.create_user(
            username='device-move-personal-customer',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        personal_vehicle = Vehicle.objects.create(
            owner_user=personal_user,
            plate='44د444',
        )
        other_user = User.objects.create_user(
            username='device-move-other-personal',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        other_vehicle = Vehicle.objects.create(
            owner_user=other_user,
            plate='45ه555',
        )

        response = self.client.get(f'/api/vehicles/?owner_user={personal_user.pk}')

        self.assertEqual(response.status_code, 200, response.data)
        rows = response.data.get('results', response.data) if isinstance(response.data, dict) else response.data
        ids = [row['id'] for row in rows]
        self.assertIn(personal_vehicle.pk, ids)
        self.assertNotIn(other_vehicle.pk, ids)
