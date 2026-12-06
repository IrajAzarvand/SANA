from datetime import timedelta

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from accounts.models import User
from fleet.models import Device, DeviceCustomerAccessPeriod, DeviceOwnershipHistory, Vehicle
from fleet.device_operations import _add_to_subscription
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIRequestFactory, force_authenticate
from fleet.views import DeviceViewSet
from organizations.models import Organization, Subscription, SubscriptionDevice


class ContractIntegrityDatabaseConstraintTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name='Integrity Constraint Org',
            code='INTEGRITY-CONSTRAINT-ORG',
        )
        self.other_organization = Organization.objects.create(
            name='Integrity Other Org',
            code='INTEGRITY-CONSTRAINT-OTHER',
        )
        today = timezone.localdate()
        self.subscription = Subscription.objects.create(
            contract_number='INTEGRITY-CONTRACT-ONE',
            customer_type='organization',
            organization=self.organization,
            start_date=today,
            end_date=today + timedelta(days=30),
            status='active',
        )
        self.other_subscription = Subscription.objects.create(
            contract_number='INTEGRITY-CONTRACT-TWO',
            customer_type='organization',
            organization=self.organization,
            start_date=today,
            end_date=today + timedelta(days=30),
            status='active',
        )
        self.device = Device.objects.create(imei='860000000000955')
        self.personal_user = User.objects.create_user(
            username='integrity-personal-user',
            password='test-password',
            account_type='personal',
            role='personal_user',
        )

    def assert_database_rejects(self, operation):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                operation()

    def test_subscription_requires_exact_customer_type_shape(self):
        today = timezone.localdate()
        self.assert_database_rejects(lambda: Subscription.objects.create(
            contract_number='INTEGRITY-BAD-CUSTOMER',
            customer_type='personal',
            organization=self.organization,
            user=None,
            start_date=today,
            end_date=today + timedelta(days=1),
        ))

    def test_subscription_and_device_link_dates_cannot_be_reversed(self):
        today = timezone.localdate()
        self.assert_database_rejects(lambda: Subscription.objects.create(
            contract_number='INTEGRITY-REVERSED-CONTRACT',
            customer_type='organization',
            organization=self.organization,
            start_date=today + timedelta(days=1),
            end_date=today,
        ))
        self.assert_database_rejects(lambda: SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=Device.objects.create(imei='860000000000956'),
            start_date=today + timedelta(days=1),
            end_date=today,
        ))

    def test_device_owner_and_holder_fields_must_each_have_one_identity(self):
        self.assert_database_rejects(lambda: Device.objects.create(
            imei='860000000000957',
            organization=self.organization,
            owner_user=self.personal_user,
        ))
        self.assert_database_rejects(lambda: Device.objects.create(
            imei='860000000000958',
            current_holder_organization=self.organization,
            current_holder_user=self.personal_user,
        ))

    def test_device_cannot_have_two_open_ownership_periods(self):
        DeviceOwnershipHistory.objects.create(
            device=self.device,
            organization=self.organization,
        )
        self.assert_database_rejects(lambda: DeviceOwnershipHistory.objects.bulk_create([
            DeviceOwnershipHistory(
                device=self.device,
                organization=self.other_organization,
            ),
        ]))

    def test_access_and_ownership_period_dates_cannot_be_reversed(self):
        now = timezone.now()
        self.assert_database_rejects(lambda: DeviceCustomerAccessPeriod.objects.create(
            device=Device.objects.create(imei='860000000000959'),
            organization=self.organization,
            started_at=now,
            ended_at=now - timedelta(seconds=1),
        ))
        self.assert_database_rejects(lambda: DeviceOwnershipHistory.objects.create(
            device=Device.objects.create(imei='860000000000960'),
            organization=self.organization,
            started_at=now,
            ended_at=now - timedelta(seconds=1),
        ))

    def test_device_api_cannot_change_legal_owner_without_lifecycle_transfer(self):
        from fleet.serializers import DeviceSerializer

        device = Device.objects.create(
            imei='860000000000970',
            organization=self.organization,
        )
        serializer = DeviceSerializer(
            instance=device,
            data={'organization': self.other_organization.id},
            partial=True,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn('organization', serializer.errors)

    def test_device_admin_keeps_imei_read_only(self):
        from django.contrib import admin

        registered_admin = admin.site._registry[Device]
        self.assertIn('imei', registered_admin.get_readonly_fields(None))

    def test_device_api_rejects_imei_change_after_registration(self):
        from fleet.serializers import DeviceSerializer

        device = Device.objects.create(imei='860000000000986')
        serializer = DeviceSerializer(
            instance=device,
            data={'imei': '860000000000987'},
            partial=True,
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn('imei', serializer.errors)
        device.refresh_from_db()
        self.assertEqual(device.imei, '860000000000986')

    def test_device_api_allows_other_edits_without_changing_imei(self):
        from fleet.models import DeviceModel
        from fleet.serializers import DeviceSerializer

        device = Device.objects.create(
            imei='860000000000988',
            sim_number='09120000000',
        )
        model = DeviceModel.objects.create(
            manufacturer='SANA Test',
            name='IMEI Edit Test Model',
            code='IMEI-EDIT-TEST',
            protocol='teltonika',
            is_verified=True,
        )
        serializer = DeviceSerializer(
            instance=device,
            data={
                'imei': device.imei,
                'sim_number': '09121111111',
                'device_model': model.pk,
            },
            partial=True,
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        updated = serializer.save()
        self.assertEqual(updated.imei, '860000000000988')
        self.assertEqual(updated.sim_number, '09121111111')
        self.assertEqual(updated.device_model_id, model.pk)

    def test_device_creation_cannot_preassign_holder_branch_or_vehicle(self):
        from fleet.models import Vehicle
        from fleet.serializers import DeviceSerializer
        from organizations.models import Branch

        branch = Branch.objects.create(
            organization=self.organization,
            name='Protected Assignment Branch',
            code='PROTECTED-ASSIGNMENT-BRANCH',
        )
        vehicle = Vehicle.objects.create(
            plate='88ب888',
            organization=self.organization,
            branch=branch,
        )
        invalid_assignments = (
            ('current_holder_organization', self.organization.id, '860000000000971'),
            ('branch', branch.id, '860000000000976'),
            ('vehicle', vehicle.id, '860000000000977'),
        )
        for field_name, value, imei in invalid_assignments:
            serializer = DeviceSerializer(data={
                'imei': imei,
                'organization': self.organization.id,
                field_name: value,
            })
            self.assertFalse(serializer.is_valid())
            self.assertIn(field_name, serializer.errors)

    def test_device_creation_records_initial_legal_ownership_history(self):
        from fleet.serializers import DeviceSerializer

        serializer = DeviceSerializer(data={
            'imei': '860000000000972',
            'organization': self.organization.id,
        })
        self.assertTrue(serializer.is_valid(), serializer.errors)
        device = serializer.save()

        ownership = DeviceOwnershipHistory.objects.get(
            device=device,
            ended_at__isnull=True,
        )
        self.assertEqual(ownership.organization_id, self.organization.id)
        self.assertIsNone(ownership.owner_user_id)


    def test_contract_assignment_preserves_legal_owner_and_sets_current_holder(self):
        from organizations.serializers import SubscriptionDeviceSerializer

        device = Device.objects.create(
            imei='860000000000973',
            owner_user=self.personal_user,
        )
        serializer = SubscriptionDeviceSerializer(data={
            'subscription': self.subscription.id,
            'device': device.id,
            'start_date': self.subscription.start_date,
            'end_date': self.subscription.end_date,
        })
        self.assertTrue(serializer.is_valid(), serializer.errors)
        serializer.save()

        device.refresh_from_db()
        self.assertEqual(device.owner_user_id, self.personal_user.id)
        self.assertIsNone(device.organization_id)
        self.assertEqual(device.current_holder_organization_id, self.organization.id)
        self.assertIsNone(device.current_holder_user_id)
        access = DeviceCustomerAccessPeriod.objects.get(
            device=device,
            ended_at__isnull=True,
        )
        self.assertEqual(access.organization_id, self.organization.id)
        self.assertIsNone(access.user_id)

    def test_returned_lifecycle_event_does_not_erase_legal_owner(self):
        from fleet.lifecycle import record_device_lifecycle_event

        device = Device.objects.create(
            imei='860000000000974',
            organization=self.organization,
            current_holder_organization=self.other_organization,
            management_status='installed',
        )
        record_device_lifecycle_event(
            device=device,
            event_type='returned',
            organization=self.other_organization,
            user=None,
        )

        device.refresh_from_db()
        self.assertEqual(device.organization_id, self.organization.id)
        self.assertIsNone(device.current_holder_organization_id)
        self.assertIsNone(device.current_holder_user_id)
        self.assertIsNone(device.branch_id)
        self.assertIsNone(device.vehicle_id)

    def test_repaired_lifecycle_event_marks_device_ready_for_disposition(self):
        from fleet.lifecycle import record_device_lifecycle_event

        device = Device.objects.create(
            imei='860000000000975',
            management_status='in_repair',
        )
        record_device_lifecycle_event(device=device, event_type='repaired')

        device.refresh_from_db()
        self.assertEqual(device.management_status, 'ready')


    def test_new_contract_link_cannot_implicitly_close_another_contract(self):
        from django.core.exceptions import ValidationError

        first_link = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=self.device,
            start_date=self.subscription.start_date,
            end_date=self.subscription.end_date,
        )
        with self.assertRaises(ValidationError):
            SubscriptionDevice.objects.create(
                subscription=self.other_subscription,
                device=self.device,
                start_date=self.other_subscription.start_date,
                end_date=self.other_subscription.end_date,
            )

        first_link.refresh_from_db()
        self.assertIsNone(first_link.unassigned_at)


    def test_device_assignment_dates_do_not_recalculate_legal_contract_dates(self):
        original_contract_end = self.subscription.end_date
        link_end = self.subscription.start_date + timedelta(days=5)
        SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=self.device,
            start_date=self.subscription.start_date,
            end_date=link_end,
        )

        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.end_date, original_contract_end)


    def test_permanent_replacement_uses_personal_primary_device_window(self):
        from fleet.device_operations import execute_device_operation
        from fleet.models import DeviceReplacementRelation

        today = timezone.localdate()
        subscription_end = today + timedelta(days=45)
        subscription = Subscription.objects.create(
            contract_number='INTEGRITY-PERSONAL-REPLACEMENT',
            customer_type='personal',
            user=self.personal_user,
            start_date=today,
            end_date=subscription_end,
            status='active',
        )
        source_end_date = today + timedelta(days=18)
        source = Device.objects.create(
            imei='860000000000981',
            owner_user=self.personal_user,
            current_holder_user=self.personal_user,
            management_status='installed',
        )
        source_link = SubscriptionDevice.objects.create(
            subscription=subscription,
            device=source,
            start_date=today,
            end_date=source_end_date,
        )
        replacement = Device.objects.create(
            imei='860000000000982',
            management_status='warehouse',
        )

        execute_device_operation(
            device=source,
            operation_type='return_for_repair',
            performed_by=None,
            replacement_device=replacement,
            subscription=subscription,
            replacement_type='permanent_replacement',
        )

        source.refresh_from_db()
        replacement.refresh_from_db()
        source_link.refresh_from_db()
        replacement_link = SubscriptionDevice.objects.get(
            subscription=subscription,
            device=replacement,
        )
        relation = DeviceReplacementRelation.objects.get(
            source_device=source,
            replacement_device=replacement,
        )
        source_ownership = DeviceOwnershipHistory.objects.get(device=source)
        replacement_ownership = DeviceOwnershipHistory.objects.get(
            device=replacement,
            ended_at__isnull=True,
        )
        self.assertIsNotNone(source_link.unassigned_at)
        self.assertIsNone(source.organization_id)
        self.assertIsNone(source.owner_user_id)
        self.assertIsNone(source.current_holder_user_id)
        self.assertIsNone(source.vehicle_id)
        self.assertIsNone(source.branch_id)
        self.assertIsNotNone(source_ownership.ended_at)
        self.assertEqual(replacement.owner_user_id, self.personal_user.pk)
        self.assertEqual(replacement_ownership.owner_user_id, self.personal_user.pk)
        self.assertEqual(replacement_link.start_date, today)
        self.assertEqual(replacement_link.end_date, source_end_date)
        self.assertEqual(timezone.localdate(relation.replacement_date), today)
        self.assertEqual(replacement_link.subscription.customer_type, 'personal')

    def test_followup_temporary_replacement_uses_original_device_window(self):
        from fleet.device_operations import execute_device_operation
        from fleet.models import DeviceReplacementRelation

        today = timezone.localdate()
        source_end_date = today + timedelta(days=11)
        source = Device.objects.create(
            imei='860000000000983',
            organization=self.other_organization,
            current_holder_organization=self.organization,
            management_status='in_repair',
        )
        SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=source,
            start_date=self.subscription.start_date,
            end_date=source_end_date,
        )
        replacement = Device.objects.create(
            imei='860000000000984',
            management_status='warehouse',
        )

        execute_device_operation(
            device=source,
            operation_type='temporary_replacement',
            performed_by=None,
            replacement_device=replacement,
            subscription=self.subscription,
            replacement_type='temporary_repair',
        )

        replacement_link = SubscriptionDevice.objects.get(
            subscription=self.subscription,
            device=replacement,
        )
        relation = DeviceReplacementRelation.objects.get(
            source_device=source,
            replacement_device=replacement,
        )
        self.assertEqual(replacement_link.start_date, today)
        self.assertEqual(replacement_link.end_date, source_end_date)
        self.assertEqual(timezone.localdate(relation.replacement_date), today)

    def test_followup_permanent_replacement_closes_original_contract_link(self):
        from fleet.device_operations import execute_device_operation
        from fleet.models import DeviceReplacementRelation

        today = timezone.localdate()
        source_end_date = today + timedelta(days=16)
        source = Device.objects.create(
            imei='860000000000985',
            organization=self.other_organization,
            current_holder_organization=self.organization,
            management_status='in_repair',
        )
        source_link = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=source,
            start_date=self.subscription.start_date,
            end_date=source_end_date,
        )
        replacement = Device.objects.create(
            imei='860000000000986',
            management_status='warehouse',
        )

        execute_device_operation(
            device=source,
            operation_type='permanent_replacement',
            performed_by=None,
            replacement_device=replacement,
            subscription=self.subscription,
            replacement_type='permanent_replacement',
        )

        source_link.refresh_from_db()
        replacement_link = SubscriptionDevice.objects.get(
            subscription=self.subscription,
            device=replacement,
        )
        relation = DeviceReplacementRelation.objects.get(
            source_device=source,
            replacement_device=replacement,
        )
        self.assertIsNotNone(source_link.unassigned_at)
        self.assertEqual(replacement_link.start_date, today)
        self.assertEqual(replacement_link.end_date, source_end_date)
        self.assertEqual(timezone.localdate(relation.replacement_date), today)
        self.assertFalse(SubscriptionDevice.objects.filter(
            subscription=self.subscription,
            device=source,
            unassigned_at__isnull=True,
        ).exists())

    def test_followup_replacement_moves_vehicle_from_faulty_source_without_prior_event(self):
        from fleet.device_operations import execute_device_operation
        from fleet.models import DeviceLifecycleEvent, DeviceReplacementRelation
        from organizations.models import Branch

        today = timezone.localdate()
        branch = Branch.objects.create(
            organization=self.organization,
            name='Faulty Replacement Branch',
            code='FAULTY-REPLACEMENT-BR',
            status='active',
        )
        vehicle = Vehicle.objects.create(
            organization=self.organization,
            branch=branch,
            plate='44الف444',
        )
        source_end_date = today + timedelta(days=20)
        source = Device.objects.create(
            imei='860000000000987',
            organization=self.organization,
            current_holder_organization=self.organization,
            branch=branch,
            vehicle=vehicle,
            management_status='faulty',
        )
        source_link = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=source,
            start_date=self.subscription.start_date,
            end_date=source_end_date,
        )
        source_ownership = DeviceOwnershipHistory.objects.create(
            device=source,
            organization=self.organization,
            started_at=timezone.now() - timedelta(days=30),
            reason='customer_assignment',
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=source,
            organization=self.organization,
            subscription=self.subscription,
            branch=branch,
            started_at=timezone.now() - timedelta(minutes=5),
        )
        replacement = Device.objects.create(
            imei='860000000000988',
            management_status='warehouse',
        )

        execute_device_operation(
            device=source,
            operation_type='temporary_replacement',
            performed_by=None,
            replacement_device=replacement,
            subscription=self.subscription,
            replacement_type='temporary_repair',
        )

        source.refresh_from_db()
        replacement.refresh_from_db()
        replacement_link = SubscriptionDevice.objects.get(
            subscription=self.subscription,
            device=replacement,
        )
        relation = DeviceReplacementRelation.objects.get(
            source_device=source,
            replacement_device=replacement,
        )
        source_ownership.refresh_from_db()
        self.assertIsNone(source.vehicle_id)
        self.assertIsNone(source.branch_id)
        self.assertIsNone(source.current_holder_organization_id)
        self.assertIsNone(source.current_holder_user_id)
        self.assertEqual(source.management_status, 'in_repair')
        self.assertEqual(source.organization_id, self.organization.pk)
        self.assertIsNone(source.owner_user_id)
        self.assertIsNone(source_ownership.ended_at)
        self.assertEqual(replacement.vehicle_id, vehicle.pk)
        self.assertEqual(replacement.branch_id, branch.pk)
        self.assertEqual(replacement.current_holder_organization_id, self.organization.pk)
        self.assertIsNone(replacement.organization_id)
        self.assertIsNone(source_link.unassigned_at)
        self.assertEqual(replacement_link.start_date, today)
        self.assertEqual(replacement_link.end_date, source_end_date)
        self.assertEqual(timezone.localdate(relation.replacement_date), today)
        source_event = DeviceLifecycleEvent.objects.get(
            device=source,
            device_operation__replacement_device=replacement,
            event_type='sent_to_repair',
        )
        self.assertEqual(source_event.vehicle_id, vehicle.pk)
        self.assertEqual(source_event.branch_id, branch.pk)

    def test_followup_permanent_replacement_moves_vehicle_from_faulty_source(self):
        from fleet.device_operations import execute_device_operation
        from fleet.models import DeviceLifecycleEvent, DeviceReplacementRelation
        from organizations.models import Branch

        today = timezone.localdate()
        branch = Branch.objects.create(
            organization=self.organization,
            name='Permanent Faulty Replacement Branch',
            code='PERM-FAULTY-REPLACEMENT-BR',
            status='active',
        )
        vehicle = Vehicle.objects.create(
            organization=self.organization,
            branch=branch,
            plate='55ب555',
        )
        source_end_date = today + timedelta(days=21)
        source = Device.objects.create(
            imei='860000000000989',
            organization=self.organization,
            current_holder_organization=self.organization,
            branch=branch,
            vehicle=vehicle,
            management_status='faulty',
        )
        source_link = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=source,
            start_date=self.subscription.start_date,
            end_date=source_end_date,
        )
        source_ownership = DeviceOwnershipHistory.objects.create(
            device=source,
            organization=self.organization,
            started_at=timezone.now() - timedelta(days=30),
            reason='customer_assignment',
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=source,
            organization=self.organization,
            subscription=self.subscription,
            branch=branch,
            started_at=timezone.now() - timedelta(minutes=5),
        )
        replacement = Device.objects.create(
            imei='860000000000990',
            management_status='warehouse',
        )

        execute_device_operation(
            device=source,
            operation_type='permanent_replacement',
            performed_by=None,
            replacement_device=replacement,
            subscription=self.subscription,
            replacement_type='permanent_replacement',
        )

        source.refresh_from_db()
        replacement.refresh_from_db()
        replacement_link = SubscriptionDevice.objects.get(
            subscription=self.subscription,
            device=replacement,
        )
        relation = DeviceReplacementRelation.objects.get(
            source_device=source,
            replacement_device=replacement,
        )
        source_link.refresh_from_db()
        source_ownership.refresh_from_db()
        replacement_ownership = DeviceOwnershipHistory.objects.get(
            device=replacement,
            ended_at__isnull=True,
        )
        self.assertIsNone(source.vehicle_id)
        self.assertIsNone(source.branch_id)
        self.assertIsNone(source.current_holder_organization_id)
        self.assertIsNone(source.current_holder_user_id)
        self.assertEqual(source.management_status, 'in_repair')
        self.assertIsNone(source.organization_id)
        self.assertIsNone(source.owner_user_id)
        self.assertIsNotNone(source_ownership.ended_at)
        self.assertEqual(replacement.vehicle_id, vehicle.pk)
        self.assertEqual(replacement.branch_id, branch.pk)
        self.assertEqual(replacement.current_holder_organization_id, self.organization.pk)
        self.assertEqual(replacement.organization_id, self.organization.pk)
        self.assertIsNone(replacement.owner_user_id)
        self.assertEqual(replacement_ownership.organization_id, self.organization.pk)
        self.assertEqual(replacement_ownership.started_at, relation.replacement_date)
        self.assertIsNotNone(source_link.unassigned_at)
        self.assertEqual(replacement_link.start_date, today)
        self.assertEqual(replacement_link.end_date, source_end_date)
        self.assertEqual(timezone.localdate(relation.replacement_date), today)
        source_event = DeviceLifecycleEvent.objects.get(
            device=source,
            device_operation__replacement_device=replacement,
            event_type='sent_to_repair',
        )
        self.assertEqual(source_event.vehicle_id, vehicle.pk)
        self.assertEqual(source_event.branch_id, branch.pk)

    def test_future_contract_assignment_is_recorded_but_access_starts_on_contract_date(self):
        from fleet.customer_access import active_customer_access_periods
        from organizations.serializers import SubscriptionDeviceSerializer

        today = timezone.localdate()
        future_start = today + timedelta(days=2)
        future_end = today + timedelta(days=30)
        subscription = Subscription.objects.create(
            contract_number='INTEGRITY-FUTURE-CONTRACT',
            customer_type='personal',
            user=self.personal_user,
            start_date=future_start,
            end_date=future_end,
            status='active',
        )
        device = Device.objects.create(
            imei='860000000000978',
            owner_user=self.personal_user,
        )
        serializer = SubscriptionDeviceSerializer(data={
            'subscription': subscription.id,
            'device': device.id,
            'start_date': future_start,
            'end_date': future_end,
        })
        self.assertTrue(serializer.is_valid(), serializer.errors)
        link = serializer.save()

        self.assertTrue(
            DeviceCustomerAccessPeriod.objects.filter(
                device=device,
                subscription=subscription,
                ended_at__isnull=True,
            ).exists()
        )
        self.assertFalse(
            active_customer_access_periods(user_id=self.personal_user.id)
            .filter(device=device)
            .exists()
        )

        subscription.start_date = today
        subscription.save(update_fields=['start_date'])
        link.start_date = today
        link.save(update_fields=['start_date'])

        self.assertTrue(
            active_customer_access_periods(user_id=self.personal_user.id)
            .filter(device=device)
            .exists()
        )


    def test_device_operation_choices_match_the_panel_actions(self):
        from fleet.models import DeviceOperation

        operation_types = [
            value for value, _label in DeviceOperation.OPERATION_TYPE_CHOICES
        ]
        internal_branch_operation_types = {'assign_branch', 'release_branch'}
        self.assertEqual(
            [value for value in operation_types if value not in internal_branch_operation_types],
            [
                'return_for_repair',
                'return_to_warehouse',
                'return_replacement',
                'temporary_replacement',
                'permanent_replacement',
                'lost',
                'transfer_customer',
                'transfer_branch',
                'transfer_vehicle',
                'dispose',
            ],
        )
        self.assertEqual(
            [value for value in operation_types if value in internal_branch_operation_types],
            ['assign_branch', 'release_branch'],
        )
        self.assertEqual(
            [value for value, _label in DeviceOperation._meta.get_field('replacement_type').choices],
            ['temporary_repair', 'permanent_replacement'],
        )
        self.assertEqual(
            [value for value, _label in DeviceOperation.REASON_CHOICES],
            ['repair', 'replacement', 'defective', 'other'],
        )
        self.assertNotIn('replacement_method', {
            field.name for field in DeviceOperation._meta.get_fields()
        })
        self.assertNotIn('outcome_action', {
            field.name for field in DeviceOperation._meta.get_fields()
        })
        from fleet.models import DeviceReplacementRelation
        replacement_relation_fields = {
            field.name for field in DeviceReplacementRelation._meta.get_fields()
        }
        self.assertIn('returned_at', replacement_relation_fields)
        self.assertIn('returned_by', replacement_relation_fields)
        self.assertIn('return_operation', replacement_relation_fields)


class SingleOpenDeviceRelationshipTests(TestCase):
    def setUp(self):
        today = timezone.localdate()
        self.organization = Organization.objects.create(
            name='Single Open Relationship Org',
            code='SINGLE-OPEN-REL-ORG',
        )
        self.subscription = Subscription.objects.create(
            contract_number='SINGLE-OPEN-REL-CONTRACT-1',
            customer_type='organization',
            organization=self.organization,
            start_date=today,
            end_date=today + timedelta(days=30),
            status='active',
        )
        self.second_subscription = Subscription.objects.create(
            contract_number='SINGLE-OPEN-REL-CONTRACT-2',
            customer_type='organization',
            organization=self.organization,
            start_date=today,
            end_date=today + timedelta(days=30),
            status='active',
        )
        self.device = Device.objects.create(imei='860000000009951')

    def test_device_cannot_have_two_open_contract_links(self):
        SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=self.device,
            start_date=self.subscription.start_date,
            end_date=self.subscription.end_date,
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            SubscriptionDevice.objects.bulk_create([SubscriptionDevice(
                subscription=self.second_subscription,
                device=self.device,
                start_date=self.second_subscription.start_date,
                end_date=self.second_subscription.end_date,
            )])

    def test_device_cannot_have_two_open_customer_access_periods(self):
        DeviceCustomerAccessPeriod.objects.create(
            device=self.device,
            organization=self.organization,
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            DeviceCustomerAccessPeriod.objects.bulk_create([
                DeviceCustomerAccessPeriod(
                    device=self.device,
                    organization=self.organization,
                ),
            ])


class DeviceAssignmentValidationTests(TestCase):
    def setUp(self):
        today = timezone.localdate()
        self.organization = Organization.objects.create(
            name='Assignment Validation Org',
            code='ASSIGNMENT-VALIDATION-ORG',
        )
        self.subscription = Subscription.objects.create(
            contract_number='ASSIGNMENT-VALIDATION-CONTRACT',
            customer_type='organization',
            organization=self.organization,
            start_date=today,
            end_date=today + timedelta(days=30),
            status='active',
        )
        self.personal_user = User.objects.create_user(
            username='assignment-validation-personal',
            password='test-password',
            account_type='personal',
            role='personal_user',
        )

    def test_device_held_by_another_customer_cannot_be_added_to_contract(self):
        device = Device.objects.create(
            imei='860000000009955',
            management_status='installed',
        )
        Device.objects.filter(pk=device.pk).update(
            current_holder_user=self.personal_user
        )
        device.refresh_from_db()
        with transaction.atomic():
            with self.assertRaises(ValidationError):
                _add_to_subscription(device, self.subscription, operation=None)

    def test_device_assignment_window_must_fit_inside_contract(self):
        device = Device.objects.create(imei='860000000009956')
        with transaction.atomic():
            with self.assertRaises(ValidationError):
                _add_to_subscription(
                    device,
                    self.subscription,
                    operation=None,
                    start_date=self.subscription.start_date - timedelta(days=1),
                    end_date=self.subscription.end_date,
                )


class DeviceArchivePolicyTests(TestCase):
    def test_archived_device_cannot_be_used_for_data_or_contract_assignment(self):
        from fleet.models import Device
        from fleet.device_operations import _validate_device_customer_assignment

        device = Device.objects.create(
            imei='860000000001101',
            is_archived=True,
            archived_at=timezone.now(),
        )
        self.assertFalse(device.is_data_active)
        with self.assertRaises(ValidationError):
            _validate_device_customer_assignment(device, object())

    def test_archived_device_cannot_be_edited_through_device_serializer(self):
        from fleet.serializers import DeviceSerializer

        device = Device.objects.create(
            imei='860000000001102',
            is_archived=True,
            archived_at=timezone.now(),
        )
        serializer = DeviceSerializer(
            instance=device,
            data={'sim_number': '09120000000'},
            partial=True,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn('دستگاه بایگانی‌شده', str(serializer.errors['non_field_errors'][0]))

    def test_device_archive_metadata_is_retained_when_restored(self):
        device = Device.objects.create(imei='860000000001103')
        archived_at = timezone.now()
        device.is_archived = True
        device.archived_at = archived_at
        device.save(update_fields=['is_archived', 'archived_at', 'updated_at'])
        device.is_archived = False
        device.restored_at = timezone.now()
        device.save(update_fields=['is_archived', 'restored_at', 'updated_at'])
        device.refresh_from_db()
        self.assertFalse(device.is_archived)
        self.assertEqual(device.archived_at, archived_at)
        self.assertIsNotNone(device.restored_at)


class DeviceArchiveApiTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username='device-archive-admin',
            password='test-password',
            account_type='admin',
            role='site_admin',
            is_staff=True,
        )
        self.device = Device.objects.create(imei='860000000001201')
        self.factory = APIRequestFactory()

    def call_action(self, action, data=None, user=None):
        request = self.factory.post(
            f'/devices/{self.device.pk}/{action}/',
            data or {},
            format='json',
        )
        force_authenticate(request, user=user or self.admin)
        view = DeviceViewSet.as_view({'post': action})
        return view(request, pk=self.device.pk)

    def test_archive_requires_exact_imei_confirmation(self):
        response = self.call_action('archive', {'confirm_imei': 'wrong-imei'})
        self.assertEqual(response.status_code, 400)
        self.device.refresh_from_db()
        self.assertFalse(self.device.is_archived)

    def test_archive_preserves_device_and_records_actor_and_time(self):
        response = self.call_action('archive', {'confirm_imei': self.device.imei})
        self.assertEqual(response.status_code, 200)
        self.device.refresh_from_db()
        self.assertTrue(self.device.is_archived)
        self.assertIsNotNone(self.device.archived_at)
        self.assertEqual(self.device.archived_by_id, self.admin.pk)
        self.assertFalse(self.device.is_data_active)

    def test_archive_is_blocked_while_contract_link_is_open(self):
        organization = Organization.objects.create(
            name='Device Archive Org',
            code='DEVICE-ARCHIVE-ORG',
        )
        today = timezone.localdate()
        subscription = Subscription.objects.create(
            contract_number='DEVICE-ARCHIVE-CONTRACT',
            customer_type='organization',
            organization=organization,
            start_date=today,
            end_date=today + timedelta(days=30),
            status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=subscription,
            device=self.device,
            start_date=today,
            end_date=today + timedelta(days=30),
        )
        response = self.call_action('archive', {'confirm_imei': self.device.imei})
        self.assertEqual(response.status_code, 409)
        self.device.refresh_from_db()
        self.assertFalse(self.device.is_archived)

    def test_only_site_admin_can_archive_device(self):
        user = User.objects.create_user(
            username='device-archive-personal',
            password='test-password',
            account_type='personal',
            role='personal_user',
        )
        response = self.call_action(
            'archive',
            {'confirm_imei': self.device.imei},
            user=user,
        )
        self.assertEqual(response.status_code, 403)

    def test_restore_keeps_archive_audit_metadata(self):
        archived_at = timezone.now()
        self.device.is_archived = True
        self.device.archived_at = archived_at
        self.device.archived_by = self.admin
        self.device.save(update_fields=['is_archived', 'archived_at', 'archived_by', 'updated_at'])
        response = self.call_action('restore')
        self.assertEqual(response.status_code, 200)
        self.device.refresh_from_db()
        self.assertFalse(self.device.is_archived)
        self.assertEqual(self.device.archived_at, archived_at)
        self.assertEqual(self.device.archived_by_id, self.admin.pk)
        self.assertIsNotNone(self.device.restored_at)
        self.assertEqual(self.device.restored_by_id, self.admin.pk)



class LostDevicePermanentReplacementOwnershipTests(TestCase):
    def setUp(self):
        self.customer = Organization.objects.create(
            name='Lost Replacement Customer',
            code='LOST-REPLACEMENT-CUSTOMER',
        )
        self.legal_owner = Organization.objects.create(
            name='Lost Replacement Legal Owner',
            code='LOST-REPLACEMENT-LEGAL-OWNER',
        )
        today = timezone.localdate()
        self.subscription = Subscription.objects.create(
            contract_number='LOST-REPLACEMENT-CONTRACT',
            customer_type='organization',
            organization=self.customer,
            start_date=today,
            end_date=today + timedelta(days=30),
            status='active',
        )

    def test_lost_operation_permanent_replacement_transfers_and_closes_legal_ownership(self):
        from fleet.device_operations import execute_device_operation
        from fleet.models import DeviceReplacementRelation

        today = timezone.localdate()
        source_end_date = today + timedelta(days=20)
        source = Device.objects.create(
            imei='860000000009981',
            organization=self.legal_owner,
            current_holder_organization=self.customer,
            management_status='installed',
        )
        source_link = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=source,
            start_date=today,
            end_date=source_end_date,
        )
        source_ownership = DeviceOwnershipHistory.objects.create(
            device=source,
            organization=self.legal_owner,
            started_at=timezone.now() - timedelta(days=3),
            reason='initial',
        )
        replacement = Device.objects.create(
            imei='860000000009982',
            management_status='warehouse',
        )

        execute_device_operation(
            device=source,
            operation_type='lost',
            performed_by=None,
            replacement_device=replacement,
            subscription=self.subscription,
            replacement_type='permanent_replacement',
            reason='replacement',
        )

        source.refresh_from_db()
        replacement.refresh_from_db()
        source_link.refresh_from_db()
        source_ownership.refresh_from_db()
        replacement_ownership = DeviceOwnershipHistory.objects.get(
            device=replacement,
            ended_at__isnull=True,
        )
        replacement_link = SubscriptionDevice.objects.get(
            subscription=self.subscription,
            device=replacement,
            unassigned_at__isnull=True,
        )
        relation = DeviceReplacementRelation.objects.get(
            source_device=source,
            replacement_device=replacement,
        )

        self.assertEqual(source.management_status, 'lost')
        self.assertIsNone(source.organization_id)
        self.assertIsNone(source.owner_user_id)
        self.assertIsNotNone(source_ownership.ended_at)
        self.assertEqual(replacement.organization_id, self.legal_owner.pk)
        self.assertIsNone(replacement.owner_user_id)
        self.assertEqual(replacement_ownership.organization_id, self.legal_owner.pk)
        self.assertIsNotNone(source_link.unassigned_at)
        self.assertEqual(replacement_link.start_date, today)
        self.assertEqual(replacement_link.end_date, source_end_date)
        self.assertEqual(relation.replacement_type, 'permanent_replacement')

    def test_stolen_device_followup_permanent_replacement_preserves_stolen_status(self):
        from fleet.device_operations import execute_device_operation
        from fleet.models import DeviceLifecycleEvent, DeviceReplacementRelation

        source = Device.objects.create(
            imei='860000000009983',
            organization=self.legal_owner,
            current_holder_organization=self.customer,
            management_status='stolen',
        )
        source_ownership = DeviceOwnershipHistory.objects.create(
            device=source,
            organization=self.legal_owner,
            started_at=timezone.now() - timedelta(days=3),
            reason='initial',
        )
        DeviceLifecycleEvent.objects.create(
            device=source,
            event_type='stolen',
            organization=self.customer,
        )
        replacement = Device.objects.create(
            imei='860000000009984',
            management_status='warehouse',
        )

        execute_device_operation(
            device=source,
            operation_type='permanent_replacement',
            performed_by=None,
            replacement_device=replacement,
            replacement_type='permanent_replacement',
            reason='replacement',
        )

        source.refresh_from_db()
        replacement.refresh_from_db()
        source_ownership.refresh_from_db()
        replacement_ownership = DeviceOwnershipHistory.objects.get(
            device=replacement,
            ended_at__isnull=True,
        )
        self.assertEqual(source.management_status, 'stolen')
        self.assertIsNone(source.organization_id)
        self.assertIsNone(source.owner_user_id)
        self.assertIsNotNone(source_ownership.ended_at)
        self.assertEqual(replacement.organization_id, self.legal_owner.pk)
        self.assertEqual(replacement_ownership.organization_id, self.legal_owner.pk)
        self.assertTrue(DeviceReplacementRelation.objects.filter(
            source_device=source,
            replacement_device=replacement,
            replacement_type='permanent_replacement',
        ).exists())



class LostDeviceOwnershipBoundaryTests(TestCase):
    def setUp(self):
        self.customer = Organization.objects.create(
            name='Lost Ownership Boundary Customer',
            code='LOST-OWNERSHIP-BOUNDARY-CUSTOMER',
        )
        self.legal_owner = User.objects.create_user(
            username='lost-ownership-legal-owner',
            password='test-password',
            account_type='personal',
            role='personal_user',
        )
        today = timezone.localdate()
        self.subscription = Subscription.objects.create(
            contract_number='LOST-OWNERSHIP-BOUNDARY-CONTRACT',
            customer_type='organization',
            organization=self.customer,
            start_date=today,
            end_date=today + timedelta(days=30),
            status='active',
        )

    def test_lost_permanent_replacement_transfers_personal_legal_owner(self):
        from fleet.device_operations import execute_device_operation

        today = timezone.localdate()
        source = Device.objects.create(
            imei='860000000009985',
            owner_user=self.legal_owner,
            current_holder_organization=self.customer,
            management_status='installed',
        )
        source_link = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=source,
            start_date=today,
            end_date=today + timedelta(days=15),
        )
        source_ownership = DeviceOwnershipHistory.objects.create(
            device=source,
            owner_user=self.legal_owner,
            started_at=timezone.now() - timedelta(days=2),
            reason='initial',
        )
        replacement = Device.objects.create(
            imei='860000000009986',
            management_status='warehouse',
        )

        execute_device_operation(
            device=source,
            operation_type='lost',
            performed_by=None,
            replacement_device=replacement,
            subscription=self.subscription,
            replacement_type='permanent_replacement',
            reason='replacement',
        )

        source.refresh_from_db()
        replacement.refresh_from_db()
        source_link.refresh_from_db()
        source_ownership.refresh_from_db()
        replacement_ownership = DeviceOwnershipHistory.objects.get(
            device=replacement,
            ended_at__isnull=True,
        )

        self.assertEqual(source.management_status, 'lost')
        self.assertIsNone(source.organization_id)
        self.assertIsNone(source.owner_user_id)
        self.assertIsNotNone(source_ownership.ended_at)
        self.assertEqual(replacement.organization_id, None)
        self.assertEqual(replacement.owner_user_id, self.legal_owner.pk)
        self.assertEqual(replacement_ownership.organization_id, None)
        self.assertEqual(replacement_ownership.owner_user_id, self.legal_owner.pk)
        self.assertIsNotNone(source_link.unassigned_at)

    def test_lost_without_replacement_preserves_legal_ownership(self):
        from fleet.device_operations import execute_device_operation

        source = Device.objects.create(
            imei='860000000009987',
            owner_user=self.legal_owner,
            current_holder_organization=self.customer,
            management_status='installed',
        )
        source_ownership = DeviceOwnershipHistory.objects.create(
            device=source,
            owner_user=self.legal_owner,
            started_at=timezone.now() - timedelta(days=2),
            reason='initial',
        )

        execute_device_operation(
            device=source,
            operation_type='lost',
            performed_by=None,
            reason='lost_without_replacement',
        )

        source.refresh_from_db()
        source_ownership.refresh_from_db()
        self.assertEqual(source.management_status, 'lost')
        self.assertEqual(source.owner_user_id, self.legal_owner.pk)
        self.assertIsNone(source.organization_id)
        self.assertIsNone(source_ownership.ended_at)
