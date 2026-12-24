from django.test import TestCase
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models.deletion import PROTECT
from rest_framework.test import APIClient
from unittest.mock import patch

from accounts.models import User, UserSession
from fleet.models import Device, Vehicle, Driver, VehicleType, DeviceCustomerAccessPeriod, DeviceOperation, DeviceLifecycleEvent
from organizations.models import (
    ArchiveOnlyModel, Branch, Organization, OrganizationAuditEvent, Subscription, SubscriptionDevice, SubscriptionPayment, SubscriptionOperation,
    SubscriptionOperationChange, SubscriptionInstallmentPlan, SubscriptionInstallment,
    SubscriptionPaymentAllocation,
)
from organizations.financial import create_installment_plan, allocate_payment, revise_installment_plan
from rest_framework.exceptions import ValidationError
from django.utils import timezone
from datetime import timedelta
from django.db import transaction
from django.db.models import Sum
from .serializers import SubscriptionWizardSerializer, SubscriptionPaymentSerializer, SubscriptionDeviceSerializer


class SubscriptionDeviceBranchAssignmentTests(TestCase):
    def setUp(self):
        today = timezone.localdate()
        self.organization = Organization.objects.create(
            name='Branch Assignment Contract Customer',
            code='BRANCH-ASSIGNMENT-CUSTOMER',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Branch Assignment Target',
            code='BRANCH-ASSIGNMENT-TARGET',
            status='active',
        )
        self.subscription = Subscription.objects.create(
            contract_number='BRANCH-ASSIGNMENT-CONTRACT',
            customer_type='organization',
            organization=self.organization,
            start_date=today,
            end_date=today + timedelta(days=30),
            status='active',
        )
        self.device = Device.objects.create(
            imei='860000000009991',
            management_status='warehouse',
        )

    def test_contract_device_creation_can_assign_an_organization_branch_atomically(self):
        serializer = SubscriptionDeviceSerializer(data={
            'subscription': self.subscription.pk,
            'device': self.device.pk,
            'start_date': self.subscription.start_date.isoformat(),
            'end_date': self.subscription.end_date.isoformat(),
            'branch_id': self.branch.pk,
        })
        self.assertTrue(serializer.is_valid(), serializer.errors)

        link = serializer.save()

        self.device.refresh_from_db()
        self.assertEqual(link.subscription_id, self.subscription.pk)
        self.assertEqual(self.device.branch_id, self.branch.pk)
        self.assertEqual(self.device.current_holder_organization_id, self.organization.pk)
        access_period = DeviceCustomerAccessPeriod.objects.filter(
            device=self.device,
            subscription=self.subscription,
            ended_at__isnull=True,
        ).latest('pk')
        self.assertEqual(access_period.branch_id, self.branch.pk)
        self.assertTrue(DeviceOperation.objects.filter(
            device=self.device,
            subscription=self.subscription,
            operation_type='assign_branch',
            target_branch=self.branch,
        ).exists())

    def test_personal_contract_cannot_receive_an_organization_branch(self):
        personal_user = User.objects.create_user(
            username='branch-assignment-personal',
            password='test-password',
            account_type='personal',
            role='personal_user',
        )
        personal_contract = Subscription.objects.create(
            contract_number='BRANCH-ASSIGNMENT-PERSONAL',
            customer_type='personal',
            user=personal_user,
            start_date=self.subscription.start_date,
            end_date=self.subscription.end_date,
            status='active',
        )
        device = Device.objects.create(
            imei='860000000009992',
            management_status='warehouse',
        )
        serializer = SubscriptionDeviceSerializer(data={
            'subscription': personal_contract.pk,
            'device': device.pk,
            'start_date': personal_contract.start_date.isoformat(),
            'end_date': personal_contract.end_date.isoformat(),
            'branch_id': self.branch.pk,
        })

        self.assertFalse(serializer.is_valid())
        self.assertIn('branch_id', serializer.errors)


class SubscriptionWizardExistingUserTests(TestCase):
    def setUp(self):
        self.lifecycle_patcher = patch('organizations.serializers.record_device_lifecycle_event')
        self.lifecycle_patcher.start()
        self.addCleanup(self.lifecycle_patcher.stop)
        self.device = Device.objects.create(imei='111111111111111')
        self.user = User.objects.create_user(
            username='existing-person',
            password='Original-Password-123',
            first_name='نام قبلی',
            last_name='نام خانوادگی قبلی',
            mobile='09120000000',
            national_id='0098765432',
            account_type='personal',
            role='personal_user',
        )

    def _payload(self, **overrides):
        payload = {
            'customer_type': 'personal',
            'existing_user_id': self.user.id,
            'username': self.user.username,
            'first_name': 'نام جدید',
            'last_name': 'نام خانوادگی جدید',
            'mobile': '09121111111',
            'national_id': '0012345678',
            'address': 'نشانی جدید',
            'contract_number': 'PRS-TEST-0001',
            'start_date': '2026-11-07',
            'end_date': '2027-11-07',
            'price': '100000000',
            'devices': [{
                'device_id': self.device.id,
                'start_date': '2026-11-07',
                'end_date': '2027-11-07',
            }],
            'payments': [],
        }
        payload.update(overrides)
        return payload

    def test_wizard_rejects_non_finite_custom_installment_amount(self):
        payload = self._payload(
            installment_plan={
                'installment_count': 1,
                'interval_months': 1,
                'calculation_mode': 'custom',
                'custom_amounts': ['NaN'],
            }
        )
        serializer = SubscriptionWizardSerializer(data=payload)

        self.assertFalse(serializer.is_valid())
        self.assertIn('installment_plan', serializer.errors)

    @patch('organizations.serializers.record_device_lifecycle_event')
    def test_existing_user_profile_is_unchanged_when_creating_contract(self, _record_event):
        serializer = SubscriptionWizardSerializer(data=self._payload())
        self.assertTrue(serializer.is_valid(), serializer.errors)
        serializer.save()

        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, 'نام قبلی')
        self.assertEqual(self.user.last_name, 'نام خانوادگی قبلی')
        self.assertEqual(self.user.mobile, '09120000000')
        self.assertEqual(self.user.national_id, '0098765432')
        self.assertEqual(self.user.address, '')
        self.assertTrue(self.user.check_password('Original-Password-123'))

    def test_existing_user_username_must_match_selected_account(self):
        serializer = SubscriptionWizardSerializer(
            data=self._payload(username='another-username')
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn('username', serializer.errors)

    def test_new_user_requires_password(self):
        payload = self._payload()
        payload.pop('existing_user_id')
        payload['username'] = 'new-person'
        payload['contract_number'] = 'PRS-TEST-0002'
        serializer = SubscriptionWizardSerializer(data=payload)
        self.assertFalse(serializer.is_valid())
        self.assertIn('password', serializer.errors)

    def test_new_user_rejects_weak_passwords(self):
        for username, password in [
            ('wizard-numeric-password', '12345678'),
            ('wizard-common-password', 'password'),
            ('wizard-similar-password', 'wizard-similar-password'),
        ]:
            with self.subTest(username=username):
                payload = self._payload(
                    existing_user_id=None,
                    username=username,
                    password=password,
                    contract_number=f'PRS-{username.upper()}',
                )
                serializer = SubscriptionWizardSerializer(data=payload)
                self.assertFalse(serializer.is_valid())
                self.assertIn('password', serializer.errors)
                self.assertFalse(User.objects.filter(username=username).exists())

    def test_new_user_accepts_a_strong_password(self):
        payload = self._payload(
            existing_user_id=None,
            username='wizard-strong-password-user',
            password='N0t-Common-Password!739',
            contract_number='PRS-WIZARD-STRONG-PASSWORD',
        )
        serializer = SubscriptionWizardSerializer(data=payload)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        subscription = serializer.save()
        user = User.objects.get(username='wizard-strong-password-user')
        self.assertEqual(subscription.user_id, user.pk)
        self.assertTrue(user.check_password('N0t-Common-Password!739'))


    @patch('organizations.serializers.record_device_lifecycle_event')
    def test_wizard_records_upfront_receipt_and_creates_schedule_for_remaining_amount(self, _record_event):
        payload = self._payload(
            payments=[{
                'amount': '20000000',
                'payment_date': '2026-11-07',
                'description': 'پیش‌پرداخت',
            }],
            installment_plan={
                'installment_count': 4,
                'interval_months': 3,
                'calculation_mode': 'equal',
                'surplus_policy': 'credit',
            },
        )
        serializer = SubscriptionWizardSerializer(data=payload)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        subscription = serializer.save()

        plan = subscription.installment_plans.get(status='active')
        self.assertEqual(subscription.price, 100000000)
        self.assertEqual(plan.scheduled_amount, 80000000)
        self.assertEqual(
            list(plan.installments.order_by('number').values_list('amount', flat=True)),
            [20000000, 20000000, 20000000, 20000000],
        )
        receipt = subscription.payments.get()
        allocation = receipt.allocations.get()
        self.assertEqual(allocation.allocation_type, 'contract_advance')
        self.assertEqual(allocation.amount, 20000000)
        self.assertIsNone(allocation.installment_id)
        operation = subscription.operations.get(operation_type='create')
        change = operation.changes.get(
            entity_type='SubscriptionPaymentAllocation',
            field_name=f'allocation:{allocation.pk}',
        )
        import json
        details = json.loads(change.new_value)
        self.assertEqual(details['allocation_type'], 'contract_advance')
        self.assertEqual(details['amount'], '20000000')
        self.assertEqual(details['unallocated_after'], '0')

    @patch('organizations.serializers.record_device_lifecycle_event')
    def test_wizard_audits_receipt_left_entirely_as_customer_credit(self, _record_event):
        payload = self._payload(
            payments=[
                {'amount': '100000000', 'payment_date': '2026-11-07', 'description': 'تسویه قرارداد'},
                {'amount': '15000000', 'payment_date': '2026-11-08', 'description': 'مازاد دریافتی'},
            ],
        )
        serializer = SubscriptionWizardSerializer(data=payload)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        subscription = serializer.save()
        operation = subscription.operations.get(operation_type='create')
        import json
        changes = operation.changes.filter(
            entity_type='SubscriptionPaymentAllocation',
        ).order_by('id')
        self.assertEqual(changes.count(), 2)
        details = [json.loads(item.new_value) for item in changes]
        self.assertEqual(details[0]['allocation_type'], 'contract_advance')
        self.assertEqual(details[0]['unallocated_after'], '0')
        self.assertEqual(details[1]['allocation_type'], 'credit')
        self.assertEqual(details[1]['amount'], '0')
        self.assertEqual(details[1]['unallocated_after'], '15000000')

    def test_personal_contract_rejects_personal_account_linked_to_organization(self):
        self.user.organization = Organization.objects.create(
            name='Unexpected Personal Organization',
            code='PRS-LINKED-ORG',
        )
        self.user.save(update_fields=['organization'])
        serializer = SubscriptionWizardSerializer(data=self._payload())
        self.assertFalse(serializer.is_valid())
        self.assertIn('existing_user_id', serializer.errors)

    def test_personal_contract_rejects_account_with_non_personal_role(self):
        mismatched = User(
            username='legacy-personal-role-mismatch',
            account_type='personal',
            role='main_user',
        )
        mismatched.set_password('Original-Password-123')
        mismatched.save()
        serializer = SubscriptionWizardSerializer(data=self._payload(
            existing_user_id=mismatched.id,
            username=mismatched.username,
            contract_number='PRS-ROLE-MISMATCH',
        ))
        self.assertFalse(serializer.is_valid())
        self.assertIn('existing_user_id', serializer.errors)


class SubscriptionWizardOrganizationSelectionTests(TestCase):
    def setUp(self):
        self.lifecycle_patcher = patch('organizations.serializers.record_device_lifecycle_event')
        self.lifecycle_patcher.start()
        self.addCleanup(self.lifecycle_patcher.stop)
        self.device = Device.objects.create(imei='222222222222222')

        self.organization = Organization.objects.create(
            name='سازمان اولیه',
            code='ORG-EXISTING-01',
            phone='02111111111',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='شعبه اولیه',
            code='ORG-EXISTING-BRANCH-01',
        )
        self.manager = User.objects.create_user(
            username='existing-manager',
            password='Original-Password-123',
            first_name='مدیر',
            last_name='شرکت',
            mobile='09120000001',
            account_type='organization',
            role='main_user',
            organization=self.organization,
        )

    def _payload(self, **overrides):
        payload = {
            'customer_type': 'organization',
            'organization_id': self.organization.id,
            'organization_name': 'نام ویرایش‌شده سازمان',
            'organization_code': self.organization.code,
            'registration_number': '12345',
            'economy_code': '98765',
            'organization_phone': '02122222222',
            'organization_email': 'office@example.com',
            'organization_address': 'نشانی جدید سازمان',
            'existing_user_id': self.manager.id,
            'username': self.manager.username,
            'first_name': 'مدیر',
            'last_name': 'جدید',
            'mobile': '09121111111',
            'national_id': '',
            'address': '',
            'contract_number': 'ORG-TEST-0001',
            'start_date': '2026-11-07',
            'end_date': '2027-11-07',
            'price': '100000000',
            'devices': [{
                'device_id': self.device.id,
                'start_date': '2026-11-07',
                'end_date': '2027-11-07',
            }],
            'payments': [],
        }
        payload.update(overrides)
        return payload

    def test_wizard_records_contract_creation_in_organization_audit_history(self):
        serializer = SubscriptionWizardSerializer(
            data=self._payload(payments=[]),
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        subscription = serializer.save()

        event = OrganizationAuditEvent.objects.get(
            organization=self.organization,
            entity_type='contract',
            entity_id=subscription.pk,
            event_type='contract_created',
        )
        self.assertEqual(event.entity_label, subscription.contract_number)
        self.assertEqual(event.changes['price'], str(subscription.price))
        self.assertEqual(event.changes['start_date'], subscription.start_date.isoformat())

    def test_new_organization_rejects_duplicate_code_before_database_write(self):
        payload = self._payload(
            organization_id=None,
            organization_name='سازمان جدید با کد تکراری',
            organization_code=self.organization.code,
            existing_user_id=None,
            username='duplicate-org-code-manager',
            password='Strong-Password-123',
            contract_number='ORG-TEST-DUPLICATE-CODE',
        )
        serializer = SubscriptionWizardSerializer(data=payload)

        self.assertFalse(serializer.is_valid())
        self.assertIn('organization_code', serializer.errors)
        self.assertEqual(Organization.objects.count(), 1)

    def test_new_organization_code_respects_database_length_limit(self):
        payload = self._payload(
            organization_id=None,
            organization_name='سازمان با کد طولانی',
            organization_code='X' * 51,
            existing_user_id=None,
            username='long-org-code-manager',
            password='Strong-Password-123',
            contract_number='ORG-TEST-LONG-CODE',
        )
        serializer = SubscriptionWizardSerializer(data=payload)

        self.assertFalse(serializer.is_valid())
        self.assertIn('organization_code', serializer.errors)
        self.assertEqual(Organization.objects.count(), 1)

    def test_generated_organization_code_is_bounded_for_long_username(self):
        username = 'long-user-' + ('x' * 140)
        payload = self._payload(
            organization_id=None,
            organization_name='سازمان با نام کاربری طولانی',
            organization_code='',
            existing_user_id=None,
            username=username,
            password='Strong-Password-123',
            contract_number='ORG-TEST-GENERATED-LONG-CODE',
        )
        serializer = SubscriptionWizardSerializer(data=payload)
        self.assertTrue(serializer.is_valid(), serializer.errors)

        subscription = serializer.save()

        self.assertEqual(subscription.organization.code[:4], 'ORG-')
        self.assertLessEqual(len(subscription.organization.code), 50)

    def test_contract_number_respects_database_length_limit(self):
        payload = self._payload(contract_number='C' * 51)
        serializer = SubscriptionWizardSerializer(data=payload)

        self.assertFalse(serializer.is_valid())
        self.assertIn('contract_number', serializer.errors)

    def test_zero_existing_user_id_is_rejected(self):
        payload = self._payload(existing_user_id=0)
        serializer = SubscriptionWizardSerializer(data=payload)

        self.assertFalse(serializer.is_valid())
        self.assertIn('existing_user_id', serializer.errors)

    def test_zero_organization_id_is_rejected(self):
        payload = self._payload(organization_id=0)
        serializer = SubscriptionWizardSerializer(data=payload)

        self.assertFalse(serializer.is_valid())
        self.assertIn('organization_id', serializer.errors)

    def test_zero_device_id_is_rejected(self):
        payload = self._payload(
            devices=[{
                'device_id': 0,
                'start_date': '2026-11-07',
                'end_date': '2027-11-07',
            }]
        )
        serializer = SubscriptionWizardSerializer(data=payload)

        self.assertFalse(serializer.is_valid())
        self.assertIn('devices', serializer.errors)

    def test_installment_plan_must_be_an_object(self):
        payload = self._payload(installment_plan=['not', 'an', 'object'])
        serializer = SubscriptionWizardSerializer(data=payload)

        self.assertFalse(serializer.is_valid())
        self.assertIn('installment_plan', serializer.errors)

    def test_existing_organization_profile_is_unchanged_when_creating_contract(self):
        serializer = SubscriptionWizardSerializer(data=self._payload())
        self.assertTrue(serializer.is_valid(), serializer.errors)
        subscription = serializer.save()

        self.organization.refresh_from_db()
        self.manager.refresh_from_db()
        self.assertEqual(subscription.organization_id, self.organization.id)
        self.assertEqual(self.organization.name, 'سازمان اولیه')
        self.assertEqual(self.organization.registration_number, '')
        self.assertEqual(self.organization.phone, '02111111111')
        self.assertEqual(self.manager.first_name, 'مدیر')
        self.assertEqual(self.manager.last_name, 'شرکت')
        self.assertEqual(self.manager.mobile, '09120000001')
        self.assertEqual(self.manager.organization_id, self.organization.id)
        self.assertTrue(self.manager.check_password('Original-Password-123'))

    def test_new_contract_starts_device_without_branch_even_if_warehouse_record_has_one(self):
        self.device.branch = self.branch
        self.device.save(update_fields=['branch', 'updated_at'])

        serializer = SubscriptionWizardSerializer(data=self._payload())
        self.assertTrue(serializer.is_valid(), serializer.errors)
        subscription = serializer.save()

        self.device.refresh_from_db()
        access = DeviceCustomerAccessPeriod.objects.get(
            device=self.device,
            ended_at__isnull=True,
        )
        self.assertEqual(subscription.organization_id, self.organization.pk)
        self.assertIsNone(self.device.branch_id)
        self.assertIsNone(access.branch_id)

    def test_existing_organization_requires_a_non_empty_name(self):
        serializer = SubscriptionWizardSerializer(
            data=self._payload(organization_name='   ')
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn('organization_name', serializer.errors)

    def test_new_manager_is_attached_to_selected_existing_organization(self):
        payload = self._payload(
            existing_user_id=None,
            username='new-manager',
            password='New-Password-123',
            contract_number='ORG-TEST-0002',
        )
        serializer = SubscriptionWizardSerializer(data=payload)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        subscription = serializer.save()

        self.assertEqual(subscription.organization_id, self.organization.id)
        manager = User.objects.get(username='new-manager')
        self.assertEqual(manager.organization_id, self.organization.id)
        self.assertEqual(manager.role, 'main_user')

    def test_manager_from_another_organization_is_rejected(self):
        from organizations.models import Organization

        other_organization = Organization.objects.create(
            name='سازمان دوم',
            code='ORG-EXISTING-02',
        )
        self.manager.organization = other_organization
        self.manager.save(update_fields=['organization'])

        serializer = SubscriptionWizardSerializer(data=self._payload())
        self.assertFalse(serializer.is_valid())
        self.assertIn('existing_user_id', serializer.errors)

    def test_existing_manager_cannot_be_silently_moved_to_new_organization(self):
        payload = self._payload(
            organization_id=None,
            organization_name='سازمان تازه',
            contract_number='ORG-TEST-0003',
        )
        serializer = SubscriptionWizardSerializer(data=payload)
        self.assertFalse(serializer.is_valid())
        self.assertIn('organization_id', serializer.errors)


    def test_archived_organization_cannot_be_selected_for_new_contract(self):
        self.organization.status = 'archived'
        self.organization.save(update_fields=['status'])
        serializer = SubscriptionWizardSerializer(data=self._payload())
        self.assertFalse(serializer.is_valid())
        self.assertIn('organization_id', serializer.errors)

    def test_existing_company_manager_with_branch_assignment_is_rejected(self):
        self.manager.branch = self.branch
        self.manager.save(update_fields=['branch'])
        serializer = SubscriptionWizardSerializer(data=self._payload())
        self.assertFalse(serializer.is_valid())
        self.assertIn('existing_user_id', serializer.errors)

    def test_existing_inactive_company_manager_cannot_be_reused_for_contract(self):
        self.manager.is_active = False
        self.manager.save(update_fields=['is_active'])
        serializer = SubscriptionWizardSerializer(data=self._payload())
        self.assertFalse(serializer.is_valid())
        self.assertIn('existing_user_id', serializer.errors)

    def test_new_company_manager_is_created_with_normalized_role_and_organization(self):
        payload = self._payload(
            existing_user_id=None,
            username='wizard-new-main-user',
            password='N0t-Common-Password!739',
            contract_number='ORG-WIZARD-NEW-MANAGER',
        )
        serializer = SubscriptionWizardSerializer(data=payload)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        subscription = serializer.save()
        created = User.objects.get(username='wizard-new-main-user')
        self.assertEqual(subscription.organization_id, self.organization.id)
        self.assertEqual(created.role, 'main_user')
        self.assertEqual(created.account_type, 'organization')
        self.assertEqual(created.organization_id, self.organization.id)
        self.assertIsNone(created.branch_id)

    def test_attaching_existing_unassigned_manager_revokes_all_active_sessions(self):
        manager = User.objects.create_user(
            username='unassigned-existing-manager',
            password='Original-Password-123',
            account_type='organization',
            role='main_user',
        )
        active_session = UserSession.objects.create(
            user=manager,
            expires_at=timezone.now() + timedelta(hours=12),
            current_refresh_jti='wizard-existing-manager-refresh-jti',
        )
        already_revoked_session = UserSession.objects.create(
            user=manager,
            expires_at=timezone.now() + timedelta(hours=12),
            current_refresh_jti='wizard-old-revoked-refresh-jti',
            revoked_at=timezone.now(),
        )

        payload = self._payload(
            existing_user_id=manager.id,
            username=manager.username,
            contract_number='ORG-WIZARD-ATTACH-REVOKE-SESSIONS',
        )
        serializer = SubscriptionWizardSerializer(data=payload)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        subscription = serializer.save()

        manager.refresh_from_db()
        active_session.refresh_from_db()
        already_revoked_session.refresh_from_db()
        self.assertEqual(subscription.organization_id, self.organization.id)
        self.assertEqual(manager.organization_id, self.organization.id)
        self.assertIsNotNone(active_session.revoked_at)
        self.assertIsNotNone(already_revoked_session.revoked_at)


class SubscriptionWizardDeviceValidationTests(TestCase):
    def setUp(self):
        self.lifecycle_patcher = patch('organizations.serializers.record_device_lifecycle_event')
        self.lifecycle_patcher.start()
        self.addCleanup(self.lifecycle_patcher.stop)
        self.user = User.objects.create_user(
            username='device-test-user',
            password='Password-123456',
            account_type='personal',
            role='personal_user',
        )
        self.device = Device.objects.create(imei='333333333333333')

    def _payload(self, **overrides):
        payload = {
            'customer_type': 'personal',
            'username': self.user.username,
            'existing_user_id': self.user.id,
            'first_name': 'Test',
            'last_name': 'User',
            'mobile': '09120000000',
            'contract_number': 'DEVICE-TEST-0001',
            'start_date': '2026-11-07',
            'end_date': '2027-11-07',
            'price': '100000000',
            'devices': [{
                'device_id': self.device.id,
                'start_date': '2026-11-07',
                'end_date': '2027-11-07',
            }],
            'payments': [],
        }
        payload.update(overrides)
        return payload

    def test_empty_device_list_is_rejected(self):
        serializer = SubscriptionWizardSerializer(data=self._payload(devices=[]))
        self.assertFalse(serializer.is_valid())
        self.assertIn('devices', serializer.errors)

    def test_device_not_in_warehouse_is_rejected(self):
        self.device.management_status = 'installed'
        self.device.save(update_fields=['management_status'])
        serializer = SubscriptionWizardSerializer(data=self._payload())
        self.assertFalse(serializer.is_valid())
        self.assertIn('devices', serializer.errors)

    def test_device_with_active_subscription_is_rejected(self):
        existing_subscription = Subscription.objects.create(
            contract_number='DEVICE-TEST-EXISTING',
            customer_type='personal',
            user=self.user,
            start_date='2026-11-07',
            end_date='2027-11-07',
        )
        SubscriptionDevice.objects.create(
            subscription=existing_subscription,
            device=self.device,
            start_date='2026-11-07',
            end_date='2027-11-07',
        )
        serializer = SubscriptionWizardSerializer(data=self._payload())
        self.assertFalse(serializer.is_valid())
        self.assertIn('devices', serializer.errors)

    def test_device_date_range_must_be_inside_contract(self):
        serializer = SubscriptionWizardSerializer(data=self._payload(devices=[{
            'device_id': self.device.id,
            'start_date': '2026-11-06',
            'end_date': '2027-11-07',
        }]))
        self.assertFalse(serializer.is_valid())
        self.assertIn('devices', serializer.errors)

    def test_valid_warehouse_device_is_assigned_to_new_contract(self):
        serializer = SubscriptionWizardSerializer(data=self._payload())
        self.assertTrue(serializer.is_valid(), serializer.errors)
        subscription = serializer.save()
        link = SubscriptionDevice.objects.get(subscription=subscription, device=self.device)
        self.assertIsNone(link.unassigned_at)
        self.device.refresh_from_db()
        self.assertEqual(self.device.management_status, 'installed')
        access = DeviceCustomerAccessPeriod.objects.get(device=self.device, ended_at__isnull=True)
        self.assertEqual(access.user_id, self.user.id)
        self.assertEqual(access.organization_id, None)
        self.assertEqual(access.subscription_id, subscription.id)

class SubscriptionContractNumberUniquenessTests(TestCase):
    def test_contract_number_cannot_duplicate_any_existing_contract(self):
        existing_number = 'PRS-TEST-DUPLICATE'
        organization = Organization.objects.create(
            name='Contract Number Test Org',
            code='CONTRACT-NUMBER-TEST-ORG',
        )
        Subscription.objects.create(
            contract_number=existing_number,
            customer_type='organization',
            organization=organization,
            start_date='2026-11-07',
            end_date='2027-11-07',
        )
        device = Device.objects.create(imei='444444444444444')

        payload = {
            'customer_type': 'personal',
            'username': 'unique-number-test-user',
            'password': 'Password-123456',
            'first_name': 'Test',
            'last_name': 'User',
            'mobile': '09120000000',
            'contract_number': existing_number,
            'start_date': '2026-11-07',
            'end_date': '2027-11-07',
            'price': '100000000',
            'devices': [{
                'device_id': device.id,
                'start_date': '2026-11-07',
                'end_date': '2027-11-07',
            }],
            'payments': [],
        }

        serializer = SubscriptionWizardSerializer(data=payload)

        self.assertFalse(serializer.is_valid())
        self.assertIn('contract_number', serializer.errors)
        self.assertIn('قبلاً استفاده شده', str(serializer.errors['contract_number']))




class SubscriptionContractPriceTests(TestCase):
    def test_receipt_does_not_change_contract_total(self):
        user = User.objects.create_user(
            username='fin-test-personal',
            password='test-password',
            account_type='personal',
            role='personal_user',
        )
        subscription = Subscription.objects.create(
            contract_number='FIN-TEST-0001',
            customer_type='personal',
            user=user,
            start_date='2026-11-07',
            end_date='2027-11-07',
            price=100000000,
        )

        SubscriptionPayment.objects.create(
            subscription=subscription,
            amount=20000000,
            received_at='2026-11-07',
        )
        SubscriptionPayment.objects.create(
            subscription=subscription,
            amount=30000000,
            received_at='2026-12-07',
        )

        subscription.refresh_from_db()
        self.assertEqual(subscription.price, 100000000)
        self.assertEqual(
            sum(payment.amount for payment in subscription.payments.all()),
            50000000,
        )



class SubscriptionInstallmentLedgerTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(
            username='inst-test-personal',
            password='test-password',
            account_type='personal',
            role='personal_user',
        )
        self.subscription = Subscription.objects.create(
            contract_number='INST-TEST-0001',
            customer_type='personal',
            user=user,
            start_date='2026-01-31',
            end_date='2027-01-31',
            price=100,
        )

    def _plan(self, **overrides):
        data = {
            'scheduled_amount': 100,
            'installment_count': 3,
            'interval_months': 1,
            'calculation_mode': 'equal',
            'surplus_policy': 'credit',
        }
        data.update(overrides)
        return create_installment_plan(self.subscription, data)

    def test_equal_installments_put_rounding_remainder_on_last(self):
        plan = self._plan()
        installments = list(plan.installments.order_by('number'))
        self.assertEqual([item.amount for item in installments], [33, 33, 34])
        self.assertEqual(sum(item.amount for item in installments), 100)

    def test_due_dates_are_based_on_this_contract_start_date_and_clamp_month_end(self):
        plan = self._plan()
        dates = list(plan.installments.order_by('number').values_list('due_date', flat=True))
        self.assertEqual(
            [item.isoformat() for item in dates],
            ['2026-02-28', '2026-03-31', '2026-04-30'],
        )

    def test_custom_installments_must_sum_to_scheduled_amount(self):
        plan = self._plan(
            calculation_mode='custom',
            custom_amounts=[20, 30, 50],
        )
        self.assertEqual(
            list(plan.installments.order_by('number').values_list('amount', flat=True)),
            [20, 30, 50],
        )
        with self.assertRaises(ValidationError):
            self._plan(
                calculation_mode='custom',
                custom_amounts=[20, 30, 49],
            )

    def test_installment_plan_rejects_non_finite_scheduled_amount(self):
        with self.assertRaises(ValidationError):
            self._plan(scheduled_amount='NaN')

    def test_custom_installments_reject_non_finite_amounts(self):
        with self.assertRaises(ValidationError):
            self._plan(
                calculation_mode='custom',
                custom_amounts=['NaN', 30, 70],
            )

    def test_plan_revision_rejects_non_finite_contract_price(self):
        self._plan()
        with self.assertRaises(ValidationError):
            revise_installment_plan(
                self.subscription,
                {
                    'contract_price': 'NaN',
                    'installment_count': 3,
                    'interval_months': 1,
                    'calculation_mode': 'equal',
                },
            )

    def test_automatic_allocation_pays_oldest_due_installments_first(self):
        plan = self._plan(installment_count=2)
        payment = SubscriptionPayment.objects.create(
            subscription=self.subscription,
            amount=60,
            received_at='2026-04-01',
        )
        allocate_payment(payment)
        allocations = list(
            payment.allocations.order_by('installment__number').values_list(
                'installment__number', 'amount'
            )
        )
        self.assertEqual(allocations, [(1, 50), (2, 10)])

    def test_future_installments_remain_credit_by_default(self):
        self.subscription.start_date = '2026-01-01'
        self.subscription.save(update_fields=['start_date'])
        plan = self._plan(installment_count=2)
        payment = SubscriptionPayment.objects.create(
            subscription=self.subscription,
            amount=70,
            received_at='2026-01-15',
        )
        allocate_payment(payment)
        self.assertEqual(
            payment.allocations.aggregate(total=Sum('amount'))['total'],
            None,
        )

    def test_future_installments_can_be_allocated_when_plan_allows_it(self):
        self.subscription.start_date = '2026-01-01'
        self.subscription.save(update_fields=['start_date'])
        plan = self._plan(installment_count=2, surplus_policy='future')
        payment = SubscriptionPayment.objects.create(
            subscription=self.subscription,
            amount=70,
            received_at='2026-01-15',
        )
        allocate_payment(payment)
        self.assertEqual(
            list(payment.allocations.order_by('installment__number').values_list('amount', flat=True)),
            [50, 20],
        )

    def test_manual_allocation_can_target_a_selected_installment(self):
        plan = self._plan(installment_count=2)
        second = plan.installments.get(number=2)
        payment = SubscriptionPayment.objects.create(
            subscription=self.subscription,
            amount=25,
            received_at='2026-01-10',
        )
        allocate_payment(
            payment,
            mode='manual',
            allocations=[{'installment_id': second.id, 'amount': 25}],
        )
        allocation = payment.allocations.get()
        self.assertEqual(allocation.installment_id, second.id)
        self.assertEqual(allocation.amount, 25)

    def test_same_receipt_can_be_allocated_in_multiple_events_to_same_installment(self):
        plan = self._plan(installment_count=2)
        first = plan.installments.get(number=1)
        payment = SubscriptionPayment.objects.create(
            subscription=self.subscription,
            amount=30,
            received_at='2026-01-10',
        )
        allocate_payment(
            payment,
            mode='manual',
            allocations=[{'installment_id': first.id, 'amount': 10}],
        )
        allocate_payment(
            payment,
            mode='manual',
            allocations=[{'installment_id': first.id, 'amount': 10}],
        )
        self.assertEqual(payment.allocations.count(), 2)
        self.assertEqual(first.allocations.aggregate(total=Sum('amount'))['total'], 20)
        self.assertEqual(payment.amount - payment.allocations.aggregate(total=Sum('amount'))['total'], 10)

    def test_pre_plan_credit_cannot_be_allocated_again_to_active_installment(self):
        payment = SubscriptionPayment.objects.create(
            subscription=self.subscription,
            amount=20,
            received_at='2026-01-10',
        )
        plan = create_installment_plan(
            self.subscription,
            {
                'scheduled_amount': 80,
                'installment_count': 2,
                'interval_months': 1,
                'calculation_mode': 'equal',
            },
        )
        first = plan.installments.get(number=1)
        with self.assertRaises(ValidationError):
            allocate_payment(
                payment,
                mode='manual',
                allocations=[{'installment_id': first.id, 'amount': 20}],
            )
        self.assertEqual(payment.allocations.count(), 0)

    def test_manual_allocation_cannot_exceed_receipt_or_installment_balance(self):
        plan = self._plan(installment_count=2)
        first = plan.installments.get(number=1)
        payment = SubscriptionPayment.objects.create(
            subscription=self.subscription,
            amount=20,
            received_at='2026-01-10',
        )
        with self.assertRaises(ValidationError):
            allocate_payment(
                payment,
                mode='manual',
                allocations=[{'installment_id': first.id, 'amount': 21}],
            )

    def test_unallocated_overpayment_remains_customer_credit(self):
        plan = self._plan(installment_count=2)
        payment = SubscriptionPayment.objects.create(
            subscription=self.subscription,
            amount=130,
            received_at='2026-04-01',
        )
        allocate_payment(payment)
        allocated = payment.allocations.aggregate(
            total=Sum('amount')
        )['total']
        self.assertEqual(allocated, 100)
        self.assertEqual(payment.amount - allocated, 30)

    def test_payment_api_payment_date_alias_maps_to_received_at(self):
        today = timezone.localdate()
        serializer = SubscriptionPaymentSerializer(data={
            'subscription': self.subscription.id,
            'amount': 10,
            'payment_date': today.isoformat(),
            'description': 'تست تاریخ دریافت',
        })
        self.assertTrue(serializer.is_valid(), serializer.errors)
        payment = serializer.save()
        self.assertEqual(payment.received_at, today)

    def test_payment_api_rejects_future_receipt_date(self):
        future_date = timezone.localdate() + timedelta(days=1)
        serializer = SubscriptionPaymentSerializer(data={
            'subscription': self.subscription.id,
            'amount': 10,
            'payment_date': future_date.isoformat(),
        })
        self.assertFalse(serializer.is_valid())
        self.assertIn('payment_date', serializer.errors)

    def test_contract_advance_is_not_mistaken_for_installment_or_credit(self):
        payment = SubscriptionPayment.objects.create(
            subscription=self.subscription,
            amount=20,
            received_at='2026-01-31',
        )
        allocate_payment(payment, allocation_type='contract_advance')
        allocation = payment.allocations.get()
        self.assertEqual(allocation.allocation_type, 'contract_advance')
        self.assertIsNone(allocation.installment_id)
        self.assertEqual(allocation.amount, 20)

    def test_new_schedule_keeps_previous_plan_as_history(self):
        old_plan = self._plan(installment_count=2)
        new_plan = self._plan(installment_count=4, scheduled_amount=80)
        old_plan.refresh_from_db()
        self.assertEqual(old_plan.status, 'superseded')
        self.assertEqual(old_plan.installments.filter(status='superseded').count(), 2)
        self.assertEqual(new_plan.version, 2)
        self.assertEqual(old_plan.installments.count(), 2)
        self.assertEqual(new_plan.installments.count(), 4)


    def test_contract_price_change_rebalances_only_the_unpaid_schedule(self):
        old_plan = self._plan(installment_count=2)
        first, _ = list(old_plan.installments.order_by('number'))
        receipt = SubscriptionPayment.objects.create(
            subscription=self.subscription,
            amount=50,
            received_at=first.due_date,
        )
        allocate_payment(
            receipt,
            mode='manual',
            allocations=[{'installment_id': first.id, 'amount': 50}],
        )

        new_plan = revise_installment_plan(
            self.subscription,
            {
                'contract_price': 120,
                'installment_count': 2,
                'interval_months': 2,
                'calculation_mode': 'equal',
                'surplus_policy': 'credit',
            },
        )
        self.subscription.refresh_from_db()
        old_plan.refresh_from_db()
        first.refresh_from_db()
        self.assertEqual(self.subscription.price, 120)
        self.assertEqual(old_plan.status, 'superseded')
        self.assertEqual(first.amount, 50)
        self.assertEqual(first.allocations.get().amount, 50)
        self.assertEqual(new_plan.scheduled_amount, 70)
        self.assertEqual(
            list(new_plan.installments.order_by('number').values_list('amount', flat=True)),
            [35, 35],
        )

    def test_contract_price_cannot_be_reduced_below_already_allocated_amount(self):
        plan = self._plan(installment_count=2)
        first = plan.installments.get(number=1)
        receipt = SubscriptionPayment.objects.create(
            subscription=self.subscription,
            amount=50,
            received_at=first.due_date,
        )
        allocate_payment(
            receipt,
            mode='manual',
            allocations=[{'installment_id': first.id, 'amount': 50}],
        )
        with self.assertRaises(ValidationError):
            revise_installment_plan(
                self.subscription,
                {
                    'contract_price': 40,
                    'installment_count': 2,
                    'interval_months': 2,
                    'calculation_mode': 'equal',
                    'surplus_policy': 'credit',
                },
            )
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.price, 100)

    def test_schedule_revision_preserves_paid_and_partially_paid_installments(self):
        old_plan = self._plan(installment_count=2)
        first, second = list(old_plan.installments.order_by('number'))

        full_receipt = SubscriptionPayment.objects.create(
            subscription=self.subscription,
            amount=50,
            received_at=first.due_date,
        )
        allocate_payment(
            full_receipt,
            mode='manual',
            allocations=[{'installment_id': first.id, 'amount': 50}],
        )
        partial_receipt = SubscriptionPayment.objects.create(
            subscription=self.subscription,
            amount=20,
            received_at=second.due_date,
        )
        allocate_payment(
            partial_receipt,
            mode='manual',
            allocations=[{'installment_id': second.id, 'amount': 20}],
        )

        revised = revise_installment_plan(
            self.subscription,
            {
                'installment_count': 1,
                'interval_months': 2,
                'calculation_mode': 'equal',
                'surplus_policy': 'credit',
            },
        )

        old_plan.refresh_from_db()
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(old_plan.status, 'superseded')
        self.assertEqual(first.amount, 50)
        self.assertEqual(first.allocations.get().amount, 50)
        self.assertEqual(second.amount, 50)
        self.assertEqual(second.allocations.get().amount, 20)
        self.assertEqual(revised.scheduled_amount, 30)
        revised_installment = revised.installments.get()
        self.assertEqual(revised_installment.amount, 30)
        self.assertEqual(revised_installment.due_date, second.due_date)


    def test_revision_deducts_unallocated_credit_received_before_first_plan(self):
        SubscriptionPayment.objects.create(
            subscription=self.subscription, amount=20, received_at='2026-01-31',
        )
        revised = revise_installment_plan(
            self.subscription,
            {'installment_count': 2, 'interval_months': 1, 'calculation_mode': 'equal'},
        )
        self.assertEqual(revised.scheduled_amount, 80)

    def test_revision_deducts_unallocated_credit_received_after_plan_creation(self):
        self._plan(installment_count=2)
        SubscriptionPayment.objects.create(
            subscription=self.subscription, amount=20, received_at='2026-01-31',
        )
        revised = revise_installment_plan(
            self.subscription,
            {'installment_count': 2, 'interval_months': 1, 'calculation_mode': 'equal'},
        )
        self.assertEqual(revised.scheduled_amount, 80)

    def test_revision_deducts_contract_advance_recorded_after_plan_creation(self):
        self._plan(installment_count=2)
        payment = SubscriptionPayment.objects.create(
            subscription=self.subscription, amount=30, received_at='2026-01-31',
        )
        allocate_payment(payment, allocation_type='contract_advance')
        revised = revise_installment_plan(
            self.subscription,
            {'installment_count': 2, 'interval_months': 1, 'calculation_mode': 'equal'},
        )
        self.assertEqual(revised.scheduled_amount, 70)

    def test_repeated_revisions_do_not_deduct_the_same_receipt_twice(self):
        self._plan(installment_count=2)
        SubscriptionPayment.objects.create(
            subscription=self.subscription, amount=20, received_at='2026-01-31',
        )
        first_revision = revise_installment_plan(
            self.subscription,
            {'installment_count': 2, 'interval_months': 1, 'calculation_mode': 'equal'},
        )
        second_revision = revise_installment_plan(
            self.subscription,
            {'installment_count': 4, 'interval_months': 1, 'calculation_mode': 'equal'},
        )
        self.assertEqual(first_revision.scheduled_amount, 80)
        self.assertEqual(second_revision.scheduled_amount, 80)

    def test_overpayment_leaves_credit_and_does_not_create_negative_schedule(self):
        self._plan(installment_count=2)
        payment = SubscriptionPayment.objects.create(
            subscription=self.subscription, amount=130, received_at='2026-04-01',
        )
        allocate_payment(payment)
        revised = revise_installment_plan(
            self.subscription,
            {'installment_count': 2, 'interval_months': 1, 'calculation_mode': 'equal'},
        )
        self.assertIsNone(revised)
        self.assertEqual(payment.amount - payment.allocations.aggregate(total=Sum('amount'))['total'], 30)
        self.assertFalse(SubscriptionInstallmentPlan.objects.filter(
            subscription=self.subscription, status='active',
        ).exists())


    def test_pre_plan_receipt_is_not_deducted_twice_from_existing_schedule_balance(self):
        SubscriptionPayment.objects.create(
            subscription=self.subscription, amount=20, received_at='2026-01-31',
        )
        plan = create_installment_plan(
            self.subscription,
            {
                'scheduled_amount': 80,
                'installment_count': 2,
                'interval_months': 1,
                'calculation_mode': 'equal',
            },
        )
        from organizations.serializers import _subscription_due_balances
        overdue, future = _subscription_due_balances(self.subscription)
        self.assertEqual(overdue + future, 80)

    def test_post_plan_contract_advance_reduces_active_schedule_balance(self):
        plan = self._plan(installment_count=2)
        payment = SubscriptionPayment.objects.create(
            subscription=self.subscription, amount=20, received_at='2026-04-01',
        )
        allocate_payment(payment, allocation_type='contract_advance')
        from organizations.serializers import _subscription_due_balances
        overdue, future = _subscription_due_balances(self.subscription)
        self.assertEqual(overdue + future, 80)




class PersonalSubscriptionReadOnlyAccessTests(TestCase):
    def test_contract_number_lookup_is_limited_to_site_and_company_managers(self):
        self.client.force_authenticate(user=self.personal_user)
        personal_response = self.client.get(
            '/api/subscriptions/next_number/?type=organization'
        )
        self.assertEqual(personal_response.status_code, 403)

        organization = Organization.objects.create(
            name='Contract Number Scope Org',
            code='CONTRACT-NUMBER-SCOPE',
        )
        branch = Branch.objects.create(
            organization=organization,
            name='Contract Number Scope Branch',
            code='CONTRACT-NUMBER-BRANCH',
        )
        branch_manager = User.objects.create_user(
            username='contract-number-branch-manager',
            password='test-password',
            role='branch_manager',
            account_type='organization',
            organization=organization,
            branch=branch,
        )
        self.client.force_authenticate(user=branch_manager)
        branch_response = self.client.get(
            '/api/subscriptions/next_number/?type=organization'
        )
        self.assertEqual(branch_response.status_code, 403)

        company_manager = User.objects.create_user(
            username='contract-number-company-manager',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=organization,
        )
        self.client.force_authenticate(user=company_manager)
        company_response = self.client.get(
            '/api/subscriptions/next_number/?type=organization'
        )
        self.assertEqual(company_response.status_code, 200)
        self.assertIn('contract_number', company_response.data)

    def setUp(self):
        from datetime import timedelta

        self.client = APIClient()
        self.personal_user = User.objects.create_user(
            username='contract-view-owner',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        self.other_user = User.objects.create_user(
            username='contract-view-other',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        today = timezone.localdate()
        self.own_subscription = Subscription.objects.create(
            contract_number='PERSONAL-VIEW-001',
            customer_type='personal',
            user=self.personal_user,
            start_date=today - timedelta(days=10),
            end_date=today + timedelta(days=100),
            price=1000000,
        )
        self.other_subscription = Subscription.objects.create(
            contract_number='PERSONAL-VIEW-002',
            customer_type='personal',
            user=self.other_user,
            start_date=today - timedelta(days=10),
            end_date=today + timedelta(days=100),
            price=1000000,
        )

    def test_site_admin_cannot_bypass_contract_operation_log_with_direct_patch(self):
        admin = User.objects.create_user(
            username='contract-update-admin',
            password='test-password',
            role='site_admin',
            account_type='admin',
            is_staff=True,
            is_superuser=True,
        )
        self.client.force_authenticate(user=admin)

        response = self.client.patch(
            f'/api/subscriptions/{self.own_subscription.id}/',
            {'notes': 'ویرایش بدون سابقه'},
            format='json',
        )

        self.assertEqual(response.status_code, 405)
        self.own_subscription.refresh_from_db()
        self.assertEqual(self.own_subscription.notes, '')
        self.assertFalse(self.own_subscription.operations.exists())

    def test_site_admin_cannot_delete_contract_and_must_use_cancel_operation(self):
        admin = User.objects.create_user(
            username='contract-delete-admin',
            password='test-password',
            role='site_admin',
            account_type='admin',
            is_staff=True,
            is_superuser=True,
        )
        self.client.force_authenticate(user=admin)

        response = self.client.delete(f'/api/subscriptions/{self.own_subscription.id}/')

        self.assertEqual(response.status_code, 405)
        self.assertTrue(Subscription.objects.filter(pk=self.own_subscription.pk).exists())
        self.assertFalse(self.own_subscription.operations.exists())

    def test_site_admin_cannot_update_device_directly_and_delete_is_audited(self):
        admin = User.objects.create_user(
            username='subscription-device-admin',
            password='test-password',
            role='site_admin',
            account_type='admin',
            is_staff=True,
            is_superuser=True,
        )
        device = Device.objects.create(imei='555555555555555')
        link = SubscriptionDevice.objects.create(
            subscription=self.own_subscription,
            device=device,
            start_date=self.own_subscription.start_date,
            end_date=self.own_subscription.end_date,
        )
        self.client.force_authenticate(user=admin)
        before_operations = SubscriptionOperation.objects.count()

        patch_response = self.client.patch(
            f'/api/subscription-devices/{link.id}/',
            {'end_date': '2028-01-01'},
            format='json',
        )
        put_response = self.client.put(
            f'/api/subscription-devices/{link.id}/',
            {
                'subscription': self.own_subscription.id,
                'device': device.id,
                'start_date': '2026-11-07',
                'end_date': '2028-01-01',
            },
            format='json',
        )

        self.assertEqual(patch_response.status_code, 405)
        self.assertEqual(put_response.status_code, 405)
        link.refresh_from_db()
        self.assertEqual(link.end_date, self.own_subscription.end_date)
        self.assertEqual(SubscriptionOperation.objects.count(), before_operations)

        delete_response = self.client.delete(f'/api/subscription-devices/{link.id}/')
        self.assertEqual(delete_response.status_code, 405)
        link.refresh_from_db()
        self.assertIsNone(link.unassigned_at)
        self.assertEqual(SubscriptionOperation.objects.count(), before_operations)

        with patch('organizations.views.record_device_lifecycle_event'):
            release_response = self.client.post(f'/api/subscription-devices/{link.id}/release/')

        self.assertEqual(release_response.status_code, 204)
        link.refresh_from_db()
        self.assertIsNotNone(link.unassigned_at)
        self.assertIsNotNone(link.removed_by_operation_id)
        self.assertEqual(link.removed_by_operation.operation_type, 'remove_device')
        self.assertEqual(SubscriptionOperation.objects.count(), before_operations + 1)

    def test_site_admin_cannot_update_or_delete_payment_directly(self):
        admin = User.objects.create_user(
            username='subscription-payment-admin',
            password='test-password',
            role='site_admin',
            account_type='admin',
            is_staff=True,
            is_superuser=True,
        )
        payment = SubscriptionPayment.objects.create(
            subscription=self.own_subscription,
            amount=250000,
            received_at=timezone.localdate(),
            description='رسید اولیه',
        )
        self.client.force_authenticate(user=admin)
        before_operations = SubscriptionOperation.objects.count()

        patch_response = self.client.patch(
            f'/api/subscription-payments/{payment.id}/',
            {'amount': 500000, 'description': 'تغییر بدون سابقه'},
            format='json',
        )
        delete_response = self.client.delete(f'/api/subscription-payments/{payment.id}/')

        self.assertEqual(patch_response.status_code, 405)
        self.assertEqual(delete_response.status_code, 405)
        payment.refresh_from_db()
        self.assertEqual(payment.amount, 250000)
        self.assertEqual(payment.description, 'رسید اولیه')
        self.assertTrue(SubscriptionPayment.objects.filter(pk=payment.pk).exists())
        self.assertEqual(SubscriptionOperation.objects.count(), before_operations)

    def test_personal_customer_can_view_own_contract_details(self):
        self.client.force_authenticate(user=self.personal_user)

        response = self.client.get(f'/api/subscriptions/{self.own_subscription.id}/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['id'], self.own_subscription.id)
        self.assertEqual(response.data['contract_number'], self.own_subscription.contract_number)

    def test_personal_customer_cannot_view_another_customers_contract(self):
        self.client.force_authenticate(user=self.personal_user)

        response = self.client.get(f'/api/subscriptions/{self.other_subscription.id}/')

        self.assertEqual(response.status_code, 404)

    def test_company_manager_cannot_read_foreign_contract_device_link_or_payment_by_id(self):
        today = timezone.localdate()
        own_organization = Organization.objects.create(
            name='Contract Read Scope Own Org',
            code='CONTRACT-READ-OWN',
        )
        foreign_organization = Organization.objects.create(
            name='Contract Read Scope Foreign Org',
            code='CONTRACT-READ-FOREIGN',
        )
        manager = User.objects.create_user(
            username='contract-read-scope-manager',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=own_organization,
        )
        own_contract = Subscription.objects.create(
            contract_number='CONTRACT-READ-OWN-001',
            customer_type='organization',
            organization=own_organization,
            start_date=today - timedelta(days=5),
            end_date=today + timedelta(days=30),
            price=100000,
            status='active',
        )
        foreign_contract = Subscription.objects.create(
            contract_number='CONTRACT-READ-FOREIGN-001',
            customer_type='organization',
            organization=foreign_organization,
            start_date=today - timedelta(days=5),
            end_date=today + timedelta(days=30),
            price=100000,
            status='active',
        )
        own_device = Device.objects.create(imei='700000000000001')
        foreign_device = Device.objects.create(imei='700000000000002')
        own_link = SubscriptionDevice.objects.create(
            subscription=own_contract,
            device=own_device,
            start_date=own_contract.start_date,
            end_date=own_contract.end_date,
        )
        foreign_link = SubscriptionDevice.objects.create(
            subscription=foreign_contract,
            device=foreign_device,
            start_date=foreign_contract.start_date,
            end_date=foreign_contract.end_date,
        )
        own_payment = SubscriptionPayment.objects.create(
            subscription=own_contract,
            amount=25000,
            received_at=today,
            description='Own contract receipt',
        )
        foreign_payment = SubscriptionPayment.objects.create(
            subscription=foreign_contract,
            amount=25000,
            received_at=today,
            description='Foreign contract receipt',
        )

        self.client.force_authenticate(user=manager)

        self.assertEqual(
            self.client.get(f'/api/subscriptions/{own_contract.pk}/').status_code,
            200,
        )
        self.assertEqual(
            self.client.get(f'/api/subscription-devices/{own_link.pk}/').status_code,
            200,
        )
        self.assertEqual(
            self.client.get(f'/api/subscription-payments/{own_payment.pk}/').status_code,
            200,
        )

        self.assertEqual(
            self.client.get(f'/api/subscriptions/{foreign_contract.pk}/').status_code,
            404,
        )
        self.assertEqual(
            self.client.get(f'/api/subscription-devices/{foreign_link.pk}/').status_code,
            404,
        )
        self.assertEqual(
            self.client.get(f'/api/subscription-payments/{foreign_payment.pk}/').status_code,
            404,
        )

        filtered_contracts = self.client.get(
            '/api/subscriptions/',
            {'organization': foreign_organization.pk},
        )
        self.assertEqual(filtered_contracts.status_code, 200)
        returned_contracts = (
            filtered_contracts.data['results']
            if isinstance(filtered_contracts.data, dict)
            else filtered_contracts.data
        )
        self.assertEqual(returned_contracts, [])

    def test_branch_manager_cannot_read_contracts_or_financial_links_by_direct_id(self):
        today = timezone.localdate()
        organization = Organization.objects.create(
            name='Branch Contract Read Scope Org',
            code='BRANCH-CONTRACT-READ',
        )
        branch = Branch.objects.create(
            organization=organization,
            name='Branch Contract Read Scope',
            code='BRANCH-CONTRACT-READ-01',
        )
        manager = User.objects.create_user(
            username='branch-contract-read-scope-manager',
            password='test-password',
            role='branch_manager',
            account_type='organization',
            organization=organization,
            branch=branch,
        )
        contract = Subscription.objects.create(
            contract_number='BRANCH-CONTRACT-READ-001',
            customer_type='organization',
            organization=organization,
            start_date=today - timedelta(days=5),
            end_date=today + timedelta(days=30),
            price=100000,
            status='active',
        )
        device = Device.objects.create(imei='700000000000003')
        link = SubscriptionDevice.objects.create(
            subscription=contract,
            device=device,
            start_date=contract.start_date,
            end_date=contract.end_date,
        )
        payment = SubscriptionPayment.objects.create(
            subscription=contract,
            amount=25000,
            received_at=today,
            description='Branch manager must not see contract finance',
        )

        self.client.force_authenticate(user=manager)

        self.assertEqual(
            self.client.get(f'/api/subscriptions/{contract.pk}/').status_code,
            404,
        )
        self.assertEqual(
            self.client.get(f'/api/subscription-devices/{link.pk}/').status_code,
            404,
        )
        self.assertEqual(
            self.client.get(f'/api/subscription-payments/{payment.pk}/').status_code,
            404,
        )

    def test_personal_customer_cannot_modify_or_change_contract_status(self):
        self.client.force_authenticate(user=self.personal_user)

        update_response = self.client.patch(
            f'/api/subscriptions/{self.own_subscription.id}/',
            {'notes': 'تغییر غیرمجاز'},
            format='json',
        )
        suspend_response = self.client.post(
            f'/api/subscriptions/{self.own_subscription.id}/suspend/',
            {},
            format='json',
        )
        cancel_response = self.client.post(
            f'/api/subscriptions/{self.own_subscription.id}/cancel/',
            {},
            format='json',
        )

        self.assertEqual(update_response.status_code, 403)
        self.assertEqual(suspend_response.status_code, 403)
        self.assertEqual(cancel_response.status_code, 403)

        self.own_subscription.refresh_from_db()
        self.assertEqual(self.own_subscription.status, 'active')
        self.assertEqual(self.own_subscription.notes, '')


class OrganizationAndBranchDeletionPermissionTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.organization = Organization.objects.create(
            name='Deletion Test Organization',
            code='DELETE-ORG-TEST',
        )
        from organizations.models import Branch
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Deletion Test Branch',
            code='DELETE-BR-TEST',
        )
        self.company_manager = User.objects.create_user(
            username='delete-test-company-manager',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=self.organization,
        )
        self.site_admin = User.objects.create_user(
            username='delete-test-site-admin',
            password='test-password',
            role='site_admin',
            account_type='admin',
            is_staff=True,
            is_superuser=True,
        )

    def test_organization_and_branch_list_include_relationship_counts(self):
        self.client.force_authenticate(user=self.site_admin)
        organization_response = self.client.get(f'/api/organizations/{self.organization.id}/')
        organization_list_response = self.client.get('/api/organizations/')
        branch_response = self.client.get('/api/branches/')

        self.assertEqual(organization_response.status_code, 200)
        self.assertIn('subscriptions_count', organization_response.data)
        self.assertIn('users_count', organization_response.data)
        self.assertEqual(organization_list_response.status_code, 200)
        list_data = organization_list_response.data['results'] if isinstance(organization_list_response.data, dict) else organization_list_response.data
        self.assertTrue(any(
            item['id'] == self.organization.id
            and 'drivers_count' in item
            and 'vehicle_types_count' in item
            for item in list_data
        ))
        self.assertEqual(branch_response.status_code, 200)
        branch_data = branch_response.data['results'] if isinstance(branch_response.data, dict) else branch_response.data
        self.assertTrue(any(
            item['id'] == self.branch.id and 'users_count' in item
            for item in branch_data
        ))

    def test_organization_detail_reports_driver_and_vehicle_type_counts(self):
        Driver.objects.create(
            organization=self.organization,
            branch=self.branch,
            first_name='Test',
            last_name='Driver',
            mobile='09120000001',
        )
        VehicleType.objects.create(
            organization=self.organization,
            name='Test Vehicle Type',
        )
        Vehicle.objects.create(
            organization=self.organization,
            branch=self.branch,
            plate='BRCOUNTTEST01',
        )
        Device.objects.create(
            imei='987654321098761',
            organization=self.organization,
            branch=self.branch,
        )
        self.client.force_authenticate(user=self.site_admin)
        response = self.client.get(f'/api/organizations/{self.organization.id}/')
        branch_response = self.client.get(f'/api/branches/{self.branch.id}/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['drivers_count'], 1)
        self.assertEqual(response.data['vehicle_types_count'], 1)
        self.assertEqual(branch_response.status_code, 200)
        self.assertEqual(branch_response.data['drivers_count'], 1)
        self.assertEqual(branch_response.data['vehicles_count'], 1)
        self.assertEqual(branch_response.data['devices_count'], 1)

    def test_subscription_list_can_be_scoped_to_organization(self):
        today = timezone.localdate()
        other_organization = Organization.objects.create(
            name='Other Test Organization',
            code='DELETE-ORG-OTHER',
        )
        own_contract = Subscription.objects.create(
            contract_number='DELETE-ORG-CONTRACT-001',
            customer_type='organization',
            organization=self.organization,
            start_date=today,
            end_date=today + timedelta(days=30),
            price=1000,
        )
        other_contract = Subscription.objects.create(
            contract_number='DELETE-ORG-CONTRACT-002',
            customer_type='organization',
            organization=other_organization,
            start_date=today,
            end_date=today + timedelta(days=30),
            price=1000,
        )
        self.client.force_authenticate(user=self.site_admin)
        response = self.client.get(f'/api/subscriptions/?organization={self.organization.id}')

        self.assertEqual(response.status_code, 200)
        contract_data = response.data['results'] if isinstance(response.data, dict) else response.data
        contract_ids = {item['id'] for item in contract_data}
        self.assertIn(own_contract.id, contract_ids)
        self.assertNotIn(other_contract.id, contract_ids)

    def test_company_manager_cannot_physically_delete_organization(self):
        self.client.force_authenticate(user=self.company_manager)
        response = self.client.delete(f'/api/organizations/{self.organization.id}/')
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Organization.objects.filter(pk=self.organization.pk).exists())

    def test_site_admin_company_delete_archives_and_preserves_all_related_records(self):
        today = timezone.localdate()
        vehicle = Vehicle.objects.create(
            organization=self.organization,
            branch=self.branch,
            plate='ORGARCHIVE01',
        )
        driver = Driver.objects.create(
            organization=self.organization,
            branch=self.branch,
            first_name='Archive',
            last_name='Driver',
            mobile='09120000002',
        )
        device = Device.objects.create(
            imei='987654321098765',
            organization=self.organization,
            branch=self.branch,
        )
        subscription = Subscription.objects.create(
            contract_number='DELETE-ORG-ARCHIVE-001',
            customer_type='organization',
            organization=self.organization,
            start_date=today,
            end_date=today + timedelta(days=30),
            price=1000,
        )
        payment = SubscriptionPayment.objects.create(
            subscription=subscription,
            amount=1000,
            received_at=today,
            description='Archived company payment history',
        )
        plan = create_installment_plan(
            subscription,
            {
                'scheduled_amount': 1000,
                'installment_count': 1,
                'interval_months': 1,
                'calculation_mode': 'equal',
                'first_due_date': today + timedelta(days=30),
            },
            created_by=self.site_admin,
        )
        allocate_payment(
            payment,
            allocation_type='contract_advance',
            allocation_amount=1000,
        )
        manager = self.company_manager

        self.client.force_authenticate(user=self.site_admin)
        response = self.client.post(f'/api/organizations/{self.organization.id}/archive/')

        self.assertEqual(response.status_code, 200)
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.status, 'archived')
        self.assertIsNotNone(self.organization.archived_at)
        self.assertEqual(self.organization.archived_by, self.site_admin)
        self.assertEqual(self.organization.archived_from_status, 'active')
        self.assertTrue(self.branch.__class__.objects.filter(pk=self.branch.pk).exists())
        self.assertTrue(Vehicle.objects.filter(pk=vehicle.pk).exists())
        self.assertTrue(Device.objects.filter(pk=device.pk).exists())
        self.assertTrue(Driver.objects.filter(pk=driver.pk).exists())
        self.assertTrue(Subscription.objects.filter(pk=subscription.pk).exists())
        self.assertTrue(SubscriptionPayment.objects.filter(pk=payment.pk).exists())
        self.assertTrue(SubscriptionInstallmentPlan.objects.filter(pk=plan.pk).exists())
        self.assertTrue(SubscriptionPaymentAllocation.objects.filter(payment=payment).exists())
        manager.refresh_from_db()
        self.assertEqual(manager.organization_id, self.organization.pk)

        self.client.force_authenticate(user=self.company_manager)
        hidden_response = self.client.get(f'/api/organizations/{self.organization.id}/')
        self.assertEqual(hidden_response.status_code, 404)
        self.assertEqual(self.client.get('/api/branches/').data['count'], 0)
        self.assertEqual(self.client.get('/api/vehicles/').data['count'], 0)
        self.assertEqual(self.client.get('/api/drivers/').data['count'], 0)
        self.assertEqual(self.client.get('/api/subscriptions/').data['count'], 0)
        self.assertEqual(self.client.get('/api/users/').data['count'], 0)

    def test_site_admin_can_restore_archived_company_without_losing_history(self):
        self.organization.status = 'archived'
        self.organization.archived_from_status = 'suspended'
        self.organization.archived_at = timezone.now()
        self.organization.archived_by = self.site_admin
        self.organization.save(update_fields=['status', 'archived_from_status', 'archived_at', 'archived_by'])

        self.client.force_authenticate(user=self.site_admin)
        response = self.client.post(f'/api/organizations/{self.organization.id}/restore/')

        self.assertEqual(response.status_code, 200)
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.status, 'suspended')
        self.assertIsNone(self.organization.archived_at)
        self.assertIsNone(self.organization.archived_by)






class SubscriptionFinancialDatabaseConstraintTests(TestCase):
    def setUp(self):
        user = User.objects.create_user(
            username='financial-db-constraint-customer',
            password='test-password-123',
            account_type='personal',
            role='personal_user',
        )
        today = timezone.localdate()
        self.subscription = Subscription.objects.create(
            contract_number='FINANCIAL-DB-CONSTRAINT-001',
            customer_type='personal',
            user=user,
            start_date=today,
            end_date=today + timedelta(days=30),
            status='active',
            price=1000,
        )

    def _assert_constraint_rejects(self, callback):
        from django.db import IntegrityError
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                callback()

    def test_payment_amount_must_be_positive_at_database_level(self):
        self._assert_constraint_rejects(lambda: SubscriptionPayment.objects.create(
            subscription=self.subscription,
            amount=0,
            received_at=timezone.localdate(),
        ))
        self._assert_constraint_rejects(lambda: SubscriptionPayment.objects.create(
            subscription=self.subscription,
            amount=-1,
            received_at=timezone.localdate(),
        ))

    def test_installment_plan_amount_and_version_must_be_positive(self):
        common = {
            'subscription': self.subscription,
            'version': 1,
            'scheduled_amount': 1000,
            'installment_count': 2,
            'interval_months': 1,
            'calculation_mode': 'equal',
            'surplus_policy': 'credit',
            'status': 'superseded',
        }
        for invalid_amount in (0, -1):
            with self.subTest(scheduled_amount=invalid_amount):
                self._assert_constraint_rejects(lambda: SubscriptionInstallmentPlan.objects.create(
                    **{**common, 'scheduled_amount': invalid_amount},
                ))
        self._assert_constraint_rejects(lambda: SubscriptionInstallmentPlan.objects.create(
            **{**common, 'version': 0},
        ))

    def test_installment_count_and_interval_are_limited_to_one_through_120(self):
        common = {
            'subscription': self.subscription,
            'version': 1,
            'scheduled_amount': 1000,
            'installment_count': 2,
            'interval_months': 1,
            'calculation_mode': 'equal',
            'surplus_policy': 'credit',
            'status': 'superseded',
        }
        for field, invalid_value in (
            ('installment_count', 0),
            ('installment_count', 121),
            ('interval_months', 0),
            ('interval_months', 121),
        ):
            with self.subTest(field=field, invalid_value=invalid_value):
                self._assert_constraint_rejects(lambda: SubscriptionInstallmentPlan.objects.create(
                    **{**common, field: invalid_value},
                ))

    def test_valid_boundary_values_are_accepted(self):
        for version, count, interval in ((1, 1, 1), (2, 120, 120)):
            plan = SubscriptionInstallmentPlan.objects.create(
                subscription=self.subscription,
                version=version,
                scheduled_amount=1,
                installment_count=count,
                interval_months=interval,
                calculation_mode='equal',
                surplus_policy='credit',
                status='superseded',
            )
            self.assertEqual(plan.installment_count, count)
            self.assertEqual(plan.interval_months, interval)


class SubscriptionPaymentMutationValidationTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='payment-mutation-admin',
            password='test-password-123',
            account_type='admin',
            role='site_admin',
            is_staff=True,
            is_superuser=True,
        )
        self.client.force_authenticate(user=self.admin)
        user = User.objects.create_user(
            username='payment-mutation-customer',
            password='test-password-123',
            account_type='personal',
            role='personal_user',
        )
        today = timezone.localdate()
        self.subscription = Subscription.objects.create(
            contract_number='PAYMENT-MUTATION-CONTRACT',
            customer_type='personal',
            user=user,
            start_date=today - timedelta(days=10),
            end_date=today + timedelta(days=30),
            status='active',
            price=1000,
        )
        self.payment = SubscriptionPayment.objects.create(
            subscription=self.subscription,
            amount=500,
            received_at=today,
            description='Original receipt',
        )

    def test_recorded_payment_cannot_be_rewritten_even_when_unallocated(self):
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/modify/',
            {
                'contract_changes': {},
                'payment_changes': [
                    {
                        'id': self.payment.pk,
                        'amount': 600,
                        'description': 'Updated receipt',
                    }
                ],
            },
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.amount, 500)
        self.assertEqual(self.payment.description, 'Original receipt')
        self.assertEqual(self.subscription.operations.count(), 0)

    def test_payment_edit_rejects_non_positive_amount_without_partial_write(self):
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/modify/',
            {
                'contract_changes': {},
                'payment_changes': [{'id': self.payment.pk, 'amount': 0}],
            },
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.amount, 500)
        self.assertEqual(self.payment.description, 'Original receipt')
        self.assertEqual(self.subscription.operations.count(), 0)

    def test_payment_edit_rejects_future_receipt_date_without_partial_write(self):
        future_date = (timezone.localdate() + timedelta(days=1)).isoformat()
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/modify/',
            {
                'contract_changes': {},
                'payment_changes': [{'id': self.payment.pk, 'payment_date': future_date}],
            },
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.received_at, timezone.localdate())
        self.assertEqual(self.subscription.operations.count(), 0)

    def test_payment_edit_rejects_duplicate_receipt_ids(self):
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/modify/',
            {
                'contract_changes': {},
                'payment_changes': [
                    {'id': self.payment.pk, 'description': 'First'},
                    {'id': self.payment.pk, 'description': 'Second'},
                ],
            },
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.description, 'Original receipt')
        self.assertEqual(self.subscription.operations.count(), 0)


    def test_payment_creation_records_initial_allocation_history(self):
        plan = create_installment_plan(
            self.subscription,
            {
                'scheduled_amount': 1000,
                'installment_count': 2,
                'interval_months': 1,
                'calculation_mode': 'equal',
                'surplus_policy': 'credit',
            },
        )
        installment = plan.installments.get(number=1)
        response = self.client.post(
            '/api/subscription-payments/',
            {
                'subscription': self.subscription.pk,
                'amount': 200,
                'payment_date': timezone.localdate().isoformat(),
                'allocation_mode': 'manual',
                'allocations': [{'installment_id': installment.pk, 'amount': 100}],
            },
            format='json',
        )
        self.assertEqual(response.status_code, 201, response.data)
        operation = self.subscription.operations.get(operation_type='payment')
        change = operation.changes.get(
            entity_type='SubscriptionPaymentAllocation',
            field_name__startswith='allocation:',
        )
        import json
        details = json.loads(change.new_value)
        self.assertEqual(details['payment_id'], response.data['id'])
        self.assertEqual(details['installment_id'], installment.pk)
        self.assertEqual(details['amount'], '100')
        self.assertEqual(details['unallocated_after'], '100')

    def test_multi_installment_allocation_history_records_running_credit_balance(self):
        plan = create_installment_plan(
            self.subscription,
            {
                'scheduled_amount': 1000,
                'installment_count': 2,
                'interval_months': 1,
                'calculation_mode': 'equal',
                'surplus_policy': 'credit',
            },
        )
        first, second = list(plan.installments.order_by('number'))
        response = self.client.post(
            '/api/subscription-payments/',
            {
                'subscription': self.subscription.pk,
                'amount': 300,
                'payment_date': timezone.localdate().isoformat(),
                'allocation_mode': 'manual',
                'allocations': [
                    {'installment_id': first.pk, 'amount': 100},
                    {'installment_id': second.pk, 'amount': 150},
                ],
            },
            format='json',
        )
        self.assertEqual(response.status_code, 201, response.data)
        operation = self.subscription.operations.get(operation_type='payment')
        import json
        changes = operation.changes.filter(
            entity_type='SubscriptionPaymentAllocation',
        ).order_by('id')
        balances = [json.loads(item.new_value)['unallocated_after'] for item in changes]
        self.assertEqual(balances, ['200', '50'])

    def test_payment_allocation_api_records_receipt_and_installment_details(self):
        plan = create_installment_plan(
            self.subscription,
            {
                'scheduled_amount': 1000,
                'installment_count': 2,
                'interval_months': 1,
                'calculation_mode': 'equal',
                'surplus_policy': 'credit',
            },
        )
        installment = plan.installments.get(number=1)
        payment = SubscriptionPayment.objects.create(
            subscription=self.subscription,
            amount=500,
            received_at=timezone.localdate(),
            description='Receipt after installment plan creation',
        )
        response = self.client.post(
            f'/api/subscription-payments/{payment.pk}/allocate/',
            {
                'allocation_mode': 'manual',
                'allocations': [{'installment_id': installment.pk, 'amount': 100}],
            },
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        operation = self.subscription.operations.get(operation_type='payment')
        change = operation.changes.get(
            entity_type='SubscriptionPaymentAllocation',
            field_name__startswith='allocation:',
        )
        import json
        details = json.loads(change.new_value)
        self.assertEqual(details['payment_id'], payment.pk)
        self.assertEqual(details['installment_id'], installment.pk)
        self.assertEqual(details['installment_number'], 1)
        self.assertEqual(details['amount'], '100')
        self.assertEqual(details['unallocated_after'], '400')

    def test_renewal_payment_records_installment_allocation_details(self):
        plan = create_installment_plan(
            self.subscription,
            {
                'scheduled_amount': 1000,
                'installment_count': 2,
                'interval_months': 1,
                'calculation_mode': 'equal',
                'surplus_policy': 'credit',
                'first_due_date': timezone.localdate().isoformat(),
            },
        )
        installment = plan.installments.get(number=1)
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/renew/',
            {
                'new_end_date': (self.subscription.end_date + timedelta(days=30)).isoformat(),
                'payments': [{
                    'amount': 300,
                    'payment_date': timezone.localdate().isoformat(),
                    'description': 'دریافتی تمدید',
                }],
            },
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        operation = self.subscription.operations.get(operation_type='renew')
        allocation = operation.changes.get(
            entity_type='SubscriptionPaymentAllocation',
        )
        import json
        details = json.loads(allocation.new_value)
        self.assertEqual(details['installment_id'], installment.pk)
        self.assertEqual(details['installment_number'], installment.number)
        self.assertEqual(details['amount'], '300')
        self.assertEqual(details['unallocated_after'], '0')

    def test_renewal_payment_without_active_plan_is_audited_as_credit(self):
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/renew/',
            {
                'new_end_date': (self.subscription.end_date + timedelta(days=30)).isoformat(),
                'payments': [{
                    'amount': 300,
                    'payment_date': timezone.localdate().isoformat(),
                    'description': 'اعتبار تمدید',
                }],
            },
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        operation = self.subscription.operations.get(operation_type='renew')
        change = operation.changes.get(entity_type='SubscriptionPaymentAllocation')
        import json
        details = json.loads(change.new_value)
        self.assertEqual(details['allocation_type'], 'credit')
        self.assertEqual(details['unallocated_after'], '300')

    def test_cancelled_contract_rejects_new_payment_without_writes(self):
        self.subscription.status = 'cancelled'
        self.subscription.save(update_fields=['status'])
        response = self.client.post(
            '/api/subscription-payments/',
            {
                'subscription': self.subscription.pk,
                'amount': 100,
                'payment_date': timezone.localdate().isoformat(),
                'description': 'must be rejected',
            },
            format='json',
        )
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual(self.subscription.payments.count(), 1)
        self.assertEqual(self.subscription.operations.count(), 0)

    def test_cancelled_contract_rejects_payment_allocation_without_writes(self):
        self.subscription.status = 'cancelled'
        self.subscription.save(update_fields=['status'])
        response = self.client.post(
            f'/api/subscription-payments/{self.payment.pk}/allocate/',
            {'allocation_mode': 'automatic'},
            format='json',
        )
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual(self.payment.allocations.count(), 0)
        self.assertEqual(self.subscription.operations.count(), 0)

    def test_cancelled_contract_rejects_installment_plan_revision_without_writes(self):
        self.subscription.status = 'cancelled'
        self.subscription.save(update_fields=['status'])
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/revise_installment_plan/',
            {
                'installment_count': 2,
                'interval_months': 1,
                'calculation_mode': 'equal',
            },
            format='json',
        )
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual(self.subscription.installment_plans.count(), 0)
        self.assertEqual(self.subscription.operations.count(), 0)


    def _create_allocation_plan(self):
        plan = create_installment_plan(
            self.subscription,
            {
                'scheduled_amount': 1000,
                'installment_count': 2,
                'interval_months': 1,
                'calculation_mode': 'equal',
                'surplus_policy': 'credit',
            },
        )
        return plan

    def test_payment_creation_rejects_malformed_manual_allocations_without_writes(self):
        plan = self._create_allocation_plan()
        installment = plan.installments.get(number=1)
        invalid_allocations = [
            {'installment_id': installment.pk, 'amount': 100},
            'not-a-list',
            [None],
            [{'installment_id': [installment.pk], 'amount': 100}],
            [{'installment_id': 0, 'amount': 100}],
            [{'installment_id': installment.pk, 'amount': 'not-a-number'}],
            [{'installment_id': installment.pk, 'amount': 'NaN'}],
            [{'installment_id': installment.pk, 'amount': 'Infinity'}],
            [{'installment_id': installment.pk, 'amount': '10.5'}],
            [
                {'installment_id': installment.pk, 'amount': 10},
                {'installment_id': installment.pk, 'amount': 20},
            ],
        ]
        for index, allocations in enumerate(invalid_allocations):
            with self.subTest(allocations=allocations):
                response = self.client.post(
                    '/api/subscription-payments/',
                    {
                        'subscription': self.subscription.pk,
                        'amount': 200,
                        'payment_date': timezone.localdate().isoformat(),
                        'allocation_mode': 'manual',
                        'allocations': allocations,
                    },
                    format='json',
                )
                self.assertEqual(response.status_code, 400, response.data)
                self.assertEqual(self.subscription.payments.count(), 1)
                self.assertEqual(self.subscription.operations.count(), 0)
                self.assertEqual(
                    plan.installments.aggregate(total=Sum('allocations__amount'))['total'] or 0,
                    0,
                )

    def test_existing_payment_allocation_rejects_non_object_items_without_writes(self):
        plan = self._create_allocation_plan()
        payment = SubscriptionPayment.objects.create(
            subscription=self.subscription,
            amount=200,
            received_at=timezone.localdate(),
            description='Receipt for malformed allocation test',
        )
        response = self.client.post(
            f'/api/subscription-payments/{payment.pk}/allocate/',
            {
                'allocation_mode': 'manual',
                'allocations': [None],
            },
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(payment.allocations.count(), 0)
        self.assertEqual(self.subscription.operations.count(), 0)
        self.assertEqual(
            plan.installments.aggregate(total=Sum('allocations__amount'))['total'] or 0,
            0,
        )

    def test_contract_advance_rejects_non_finite_fractional_and_negative_amounts(self):
        from rest_framework.exceptions import ValidationError

        for amount in ('not-a-number', 'NaN', 'Infinity', '10.5', '-1'):
            with self.subTest(amount=amount):
                with self.assertRaises(ValidationError):
                    allocate_payment(
                        self.payment,
                        allocation_type='contract_advance',
                        allocation_amount=amount,
                    )
                self.assertEqual(self.payment.allocations.count(), 0)

class SubscriptionDeviceCustomerAccessClosureTests(TestCase):
    """Removing a device from a contract must close access without rewriting history or ownership."""

    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='access-close-admin',
            password='test-password',
            role='site_admin',
            account_type='admin',
            is_staff=True,
            is_superuser=True,
        )
        self.customer = User.objects.create_user(
            username='access-close-customer',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        today = timezone.localdate()
        self.subscription = Subscription.objects.create(
            contract_number='ACCESS-CLOSE-001',
            customer_type='personal',
            user=self.customer,
            start_date=today - timedelta(days=5),
            end_date=today + timedelta(days=90),
            price=1000,
        )
        self.device = Device.objects.create(
            imei='888888888888881',
            owner_user=self.customer,
            management_status='installed',
        )
        self.link = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=self.device,
            start_date=self.subscription.start_date,
            end_date=self.subscription.end_date,
        )
        self.original_link_end_date = self.link.end_date
        self.access_started_at = timezone.now() - timedelta(days=2)
        self.access = DeviceCustomerAccessPeriod.objects.create(
            device=self.device,
            user=self.customer,
            subscription=self.subscription,
            started_at=self.access_started_at,
            reason='contract_assignment',
        )
        self.client.force_authenticate(user=self.admin)

    def _assert_access_closed_and_history_preserved(self):
        self.link.refresh_from_db()
        self.access.refresh_from_db()
        self.device.refresh_from_db()

        self.assertIsNotNone(self.link.unassigned_at)
        self.assertIsNotNone(self.link.removed_by_operation_id)
        self.assertEqual(self.link.end_date, self.original_link_end_date)
        self.assertTrue(SubscriptionDevice.objects.filter(pk=self.link.pk).exists())

        self.assertIsNotNone(self.access.ended_at)
        self.assertTrue(DeviceCustomerAccessPeriod.objects.filter(pk=self.access.pk).exists())
        self.assertEqual(self.access.device_id, self.device.pk)
        self.assertEqual(self.access.user_id, self.customer.pk)
        self.assertIsNone(self.access.organization_id)
        self.assertEqual(self.access.subscription_id, self.subscription.pk)
        self.assertEqual(self.access.started_at, self.access_started_at)

        # Ending access is not an ownership transfer or a device lifecycle/status change.
        self.assertEqual(self.device.owner_user_id, self.customer.pk)
        self.assertIsNone(self.device.organization_id)
        self.assertEqual(self.device.management_status, 'installed')

    def test_renew_rejects_non_string_date_without_server_error(self):
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/renew/',
            {'new_end_date': 12345},
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.end_date, timezone.localdate() + timedelta(days=90))

    def test_modify_rejects_non_text_contract_notes(self):
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/modify/',
            {'contract_changes': {'notes': 123}},
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.notes, '')

    def test_modify_rejects_empty_contract_date_without_server_error(self):
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/modify/',
            {'contract_changes': {'end_date': ''}},
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.end_date, timezone.localdate() + timedelta(days=90))

    def test_modify_rejects_malformed_device_removal_ids(self):
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/modify/',
            {'contract_changes': {}, 'remove_device_ids': 'not-a-list'},
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIsNone(self.link.unassigned_at)

    def test_modify_rejects_malformed_add_device_payload(self):
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/modify/',
            {'contract_changes': {}, 'add_devices': ['not-an-object']},
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.assertEqual(
            self.subscription.subscription_devices.filter(unassigned_at__isnull=True).count(),
            1,
        )

    def test_modify_adds_multiple_devices_in_one_atomic_operation(self):
        devices = [
            Device.objects.create(
                imei='888888888888882',
                management_status='warehouse',
            ),
            Device.objects.create(
                imei='888888888888883',
                management_status='warehouse',
            ),
        ]
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/modify/',
            {
                'contract_changes': {},
                'customer_changes': {},
                'add_devices': [
                    {
                        'device_id': device.pk,
                        'start_date': self.subscription.start_date.isoformat(),
                        'end_date': self.subscription.end_date.isoformat(),
                    }
                    for device in devices
                ],
            },
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        links = self.subscription.subscription_devices.filter(
            device__in=devices,
            unassigned_at__isnull=True,
        )
        self.assertEqual(links.count(), 2)
        operation = self.subscription.operations.get(operation_type='modify')
        self.assertEqual(operation.added_devices.count(), 2)
        self.assertEqual(
            set(links.values_list('device_id', flat=True)),
            {device.pk for device in devices},
        )

    def test_renew_rejects_device_removal_without_changing_expiry_associations(self):
        new_end_date = timezone.localdate() + timedelta(days=180)
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/renew/',
            {'new_end_date': new_end_date.isoformat(), 'remove_device_ids': [self.link.pk]},
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.subscription.refresh_from_db()
        self.link.refresh_from_db()
        self.access.refresh_from_db()
        self.assertEqual(self.subscription.end_date, timezone.localdate() + timedelta(days=90))
        self.assertIsNone(self.link.unassigned_at)
        self.assertIsNone(self.access.ended_at)
        self.assertFalse(self.subscription.operations.filter(operation_type='renew').exists())

    def test_renew_rejects_device_addition(self):
        new_end_date = timezone.localdate() + timedelta(days=180)
        new_device = Device.objects.create(imei='888888888888882')
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/renew/',
            {
                'new_end_date': new_end_date.isoformat(),
                'add_devices': [{
                    'device_id': new_device.pk,
                    'start_date': self.subscription.start_date.isoformat(),
                    'end_date': new_end_date.isoformat(),
                }],
            },
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(SubscriptionDevice.objects.filter(device=new_device).exists())
        self.assertFalse(self.subscription.operations.filter(operation_type='renew').exists())

    def test_modify_rejects_cancelled_contract_without_mutating_it(self):
        with patch('organizations.views.record_device_lifecycle_event'):
            cancel_response = self.client.post(
                f'/api/subscriptions/{self.subscription.pk}/cancel/',
                {},
                format='json',
            )
        self.assertEqual(cancel_response.status_code, 200, cancel_response.data)
        self.subscription.refresh_from_db()
        original_end_date = self.subscription.end_date
        original_notes = self.subscription.notes
        original_operation_count = self.subscription.operations.count()

        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/modify/',
            {
                'contract_changes': {
                    'end_date': (original_end_date - timedelta(days=1)).isoformat(),
                    'notes': 'تلاش برای ویرایش قرارداد لغوشده',
                },
            },
            format='json',
        )

        self.assertEqual(response.status_code, 409, response.data)
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.status, 'cancelled')
        self.assertEqual(self.subscription.end_date, original_end_date)
        self.assertEqual(self.subscription.notes, original_notes)
        self.assertEqual(self.subscription.operations.count(), original_operation_count)

    def test_modify_rejects_end_date_extension_and_requires_renewal(self):
        original_end_date = self.subscription.end_date
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/modify/',
            {
                'contract_changes': {
                    'end_date': (original_end_date + timedelta(days=30)).isoformat(),
                },
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.end_date, original_end_date)
        self.assertFalse(self.subscription.operations.filter(operation_type='modify').exists())
        self.assertFalse(self.subscription.operations.filter(operation_type='renew').exists())

    def test_modify_can_shorten_contract_when_outgoing_device_is_removed(self):
        new_end_date = timezone.localdate() + timedelta(days=10)
        with patch('organizations.views.record_device_lifecycle_event'):
            response = self.client.post(
                f'/api/subscriptions/{self.subscription.pk}/modify/',
                {
                    'contract_changes': {'end_date': new_end_date.isoformat()},
                    'remove_device_ids': [self.link.pk],
                },
                format='json',
            )

        self.assertEqual(response.status_code, 200, response.data)
        self.subscription.refresh_from_db()
        self.link.refresh_from_db()
        self.assertEqual(self.subscription.end_date, new_end_date)
        self.assertEqual(self.link.end_date, self.original_link_end_date)
        self.assertIsNotNone(self.link.unassigned_at)

    def test_modify_closes_access_when_device_is_removed(self):
        with patch('organizations.views.record_device_lifecycle_event'):
            response = self.client.post(
                f'/api/subscriptions/{self.subscription.pk}/modify/',
                {'contract_changes': {}, 'remove_device_ids': [self.link.pk]},
                format='json',
            )

        self.assertEqual(response.status_code, 200, response.data)
        self._assert_access_closed_and_history_preserved()
        self.assertEqual(self.link.removed_by_operation.operation_type, 'modify')

    def test_cancelled_subscription_cannot_be_renewed_through_api(self):
        with patch('organizations.views.record_device_lifecycle_event'):
            cancel_response = self.client.post(
                f'/api/subscriptions/{self.subscription.pk}/cancel/',
                {},
                format='json',
            )

        self.assertEqual(cancel_response.status_code, 200, cancel_response.data)
        self.subscription.refresh_from_db()
        self.link.refresh_from_db()
        self.access.refresh_from_db()
        original_end_date = self.subscription.end_date
        original_operation_count = self.subscription.operations.count()

        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/renew/',
            {'new_end_date': (timezone.localdate() + timedelta(days=180)).isoformat()},
            format='json',
        )

        self.assertEqual(response.status_code, 409, response.data)
        self.subscription.refresh_from_db()
        self.link.refresh_from_db()
        self.access.refresh_from_db()
        self.assertEqual(self.subscription.status, 'cancelled')
        self.assertEqual(self.subscription.end_date, original_end_date)
        self.assertEqual(self.subscription.operations.count(), original_operation_count)
        self.assertFalse(self.subscription.operations.filter(operation_type='renew').exists())
        self.assertIsNotNone(self.link.unassigned_at)
        self.assertIsNotNone(self.access.ended_at)

    def test_cancel_closes_access_for_each_active_device(self):
        with patch('organizations.views.record_device_lifecycle_event'):
            response = self.client.post(
                f'/api/subscriptions/{self.subscription.pk}/cancel/',
                {},
                format='json',
            )

        self.assertEqual(response.status_code, 200, response.data)
        self._assert_access_closed_and_history_preserved()
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.status, 'cancelled')
        self.assertEqual(self.link.removed_by_operation.operation_type, 'cancel')

    def test_cancel_closes_all_active_device_access_and_preserves_prior_history(self):
        second_device = Device.objects.create(
            imei='888888888888882',
            owner_user=self.customer,
            management_status='installed',
        )
        historical_end = timezone.now() - timedelta(days=1)
        historical_link = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=second_device,
            start_date=self.subscription.start_date,
            end_date=self.subscription.end_date,
        )
        SubscriptionDevice.objects.filter(pk=historical_link.pk).update(
            assigned_at=historical_end - timedelta(days=4),
            unassigned_at=historical_end,
        )
        historical_access = DeviceCustomerAccessPeriod.objects.create(
            device=second_device,
            user=self.customer,
            subscription=self.subscription,
            started_at=historical_end - timedelta(days=3),
            ended_at=historical_end,
            reason='contract_assignment',
        )
        second_link = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=second_device,
            start_date=self.subscription.start_date,
            end_date=self.subscription.end_date,
        )
        second_access = DeviceCustomerAccessPeriod.objects.create(
            device=second_device,
            user=self.customer,
            subscription=self.subscription,
            started_at=timezone.now() - timedelta(hours=1),
            reason='contract_assignment',
        )
        historical_link.refresh_from_db()
        historical_access.refresh_from_db()
        historical_unassigned_at = historical_link.unassigned_at
        historical_access_ended_at = historical_access.ended_at

        with patch('organizations.views.record_device_lifecycle_event'):
            response = self.client.post(
                f'/api/subscriptions/{self.subscription.pk}/cancel/',
                {},
                format='json',
            )

        self.assertEqual(response.status_code, 200, response.data)
        self.subscription.refresh_from_db()
        self.assertEqual(self.subscription.status, 'cancelled')

        self.link.refresh_from_db()
        self.access.refresh_from_db()
        second_link.refresh_from_db()
        second_access.refresh_from_db()
        historical_link.refresh_from_db()
        historical_access.refresh_from_db()

        for active_link in (self.link, second_link):
            self.assertIsNotNone(active_link.unassigned_at)
            self.assertIsNotNone(active_link.removed_by_operation_id)
            self.assertEqual(active_link.removed_by_operation.operation_type, 'cancel')
            self.assertTrue(SubscriptionDevice.objects.filter(pk=active_link.pk).exists())

        for active_access in (self.access, second_access):
            self.assertIsNotNone(active_access.ended_at)
            self.assertTrue(DeviceCustomerAccessPeriod.objects.filter(pk=active_access.pk).exists())

        self.assertEqual(historical_link.unassigned_at, historical_unassigned_at)
        self.assertEqual(historical_access.ended_at, historical_access_ended_at)
        self.assertTrue(SubscriptionDevice.objects.filter(pk=historical_link.pk).exists())
        self.assertTrue(DeviceCustomerAccessPeriod.objects.filter(pk=historical_access.pk).exists())

    def test_direct_device_link_release_closes_access_and_preserves_records(self):
        with patch('organizations.views.record_device_lifecycle_event'):
            response = self.client.post(
                f'/api/subscription-devices/{self.link.pk}/release/',
            )

        self.assertEqual(response.status_code, 204)
        self._assert_access_closed_and_history_preserved()
        self.assertEqual(self.link.removed_by_operation.operation_type, 'remove_device')

class BranchDeletionDataIntegrityTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.organization = Organization.objects.create(name='Branch Integrity Organization', code='BRANCH-INTEGRITY-ORG-001')
        self.branch = Branch.objects.create(organization=self.organization, name='Branch With History', code='BRANCH-INTEGRITY-001')
        self.site_admin = User.objects.create_user(username='branch-integrity-admin', password='test-password-123', role='site_admin', account_type='admin', is_staff=True, is_superuser=True)
        self.client.force_authenticate(user=self.site_admin)

    def test_branch_with_history_can_be_archived_without_deleting_related_records(self):
        manager = User.objects.create_user(username='branch-integrity-user', password='test-password-123', role='branch_manager', account_type='organization', branch=self.branch)
        vehicle = Vehicle.objects.create(organization=self.organization, branch=self.branch, plate='BRINTEGRITY01')
        driver = Driver.objects.create(
            organization=self.organization,
            branch=self.branch,
            first_name='Branch',
            last_name='Integrity',
            mobile='09120000000',
        )
        device = Device.objects.create(imei='987654321098799', organization=self.organization, branch=self.branch)
        access_period = DeviceCustomerAccessPeriod.objects.create(device=device, organization=self.organization, branch=self.branch, started_at=timezone.now())
        operation = DeviceOperation.objects.create(
            operation_type='lost',
            device=device,
            target_branch=self.branch,
        )
        lifecycle_event = DeviceLifecycleEvent.objects.create(
            device=device,
            event_type='received',
            branch=self.branch,
        )

        response = self.client.post(f'/api/branches/{self.branch.pk}/archive/')

        self.assertEqual(response.status_code, 200, response.data)
        self.branch.refresh_from_db()
        self.assertEqual(self.branch.status, 'archived')
        self.assertIsNotNone(self.branch.archived_at)
        self.assertEqual(self.branch.archived_by_id, self.site_admin.pk)
        self.assertTrue(Branch.objects.filter(pk=self.branch.pk).exists())
        self.assertTrue(User.objects.filter(pk=manager.pk).exists())
        self.assertTrue(Vehicle.objects.filter(pk=vehicle.pk).exists())
        self.assertTrue(Device.objects.filter(pk=device.pk).exists())
        access_period.refresh_from_db()
        self.assertEqual(access_period.branch_id, self.branch.pk)
        driver.refresh_from_db()
        self.assertEqual(driver.branch_id, self.branch.pk)
        operation.refresh_from_db()
        lifecycle_event.refresh_from_db()
        self.assertEqual(operation.target_branch_id, self.branch.pk)
        self.assertEqual(lifecycle_event.branch_id, self.branch.pk)

        from fleet.customer_access import branch_manager_organization_id
        manager.refresh_from_db()
        self.assertIsNone(branch_manager_organization_id(manager))

    def test_empty_branch_is_archived_instead_of_deleted(self):
        response = self.client.post(f'/api/branches/{self.branch.pk}/archive/')
        self.assertEqual(response.status_code, 200, response.data)
        self.branch.refresh_from_db()
        self.assertEqual(self.branch.status, 'archived')
        self.assertTrue(Branch.objects.filter(pk=self.branch.pk).exists())

    def test_branch_delete_endpoint_is_disabled_even_when_empty(self):
        response = self.client.delete(f'/api/branches/{self.branch.pk}/')
        self.assertEqual(response.status_code, 405)
        self.assertTrue(Branch.objects.filter(pk=self.branch.pk).exists())

    def test_company_manager_cannot_archive_branch(self):
        manager = User.objects.create_user(username='branch-integrity-manager', password='test-password-123', role='main_user', account_type='organization', organization=self.organization)
        self.client.force_authenticate(user=manager)
        response = self.client.post(f'/api/branches/{self.branch.pk}/archive/')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.branch.__class__.objects.get(pk=self.branch.pk).status, 'active')

    def test_archived_branch_is_filtered_and_can_be_restored(self):
        archive_response = self.client.post(f'/api/branches/{self.branch.pk}/archive/')
        self.assertEqual(archive_response.status_code, 200, archive_response.data)

        default_list = self.client.get('/api/branches/')
        archived_list = self.client.get('/api/branches/?archived=true')
        default_items = default_list.data['results'] if isinstance(default_list.data, dict) else default_list.data
        archived_items = archived_list.data['results'] if isinstance(archived_list.data, dict) else archived_list.data
        self.assertFalse(any(item['id'] == self.branch.pk for item in default_items))
        self.assertTrue(any(item['id'] == self.branch.pk for item in archived_items))

        restore_response = self.client.post(f'/api/branches/{self.branch.pk}/restore/')
        self.assertEqual(restore_response.status_code, 200, restore_response.data)
        self.branch.refresh_from_db()
        self.assertEqual(self.branch.status, 'active')
        self.assertIsNone(self.branch.archived_at)
        self.assertIsNone(self.branch.archived_by_id)


class BranchDetailAccessTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name='Branch Detail Organization',
            code='BRANCH-DETAIL-ORG',
        )
        self.other_organization = Organization.objects.create(
            name='Foreign Branch Detail Organization',
            code='BRANCH-DETAIL-FOREIGN',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Branch Detail Office',
            code='BRANCH-DETAIL-001',
            phone='02112345678',
            address='نشانی کامل شعبه',
        )
        self.foreign_branch = Branch.objects.create(
            organization=self.other_organization,
            name='Foreign Detail Office',
            code='BRANCH-DETAIL-002',
            phone='02187654321',
            address='نشانی شرکت دیگر',
        )
        self.site_admin = User.objects.create_user(
            username='branch_detail_site_admin',
            password='test-password',
            role='site_admin',
            account_type='admin',
            is_staff=True,
            is_superuser=True,
        )
        self.company_manager = User.objects.create_user(
            username='branch_detail_company_manager',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=self.organization,
        )
        self.branch_manager = User.objects.create_user(
            username='branch_detail_branch_manager',
            password='test-password',
            role='branch_manager',
            account_type='organization',
            branch=self.branch,
        )
        self.foreign_manager = User.objects.create_user(
            username='branch_detail_foreign_manager',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=self.other_organization,
        )
        self.personal_user = User.objects.create_user(
            username='branch_detail_personal_user',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        self.client = APIClient()

    def test_site_admin_can_read_complete_branch_details(self):
        self.client.force_authenticate(user=self.site_admin)
        response = self.client.get(f'/api/branches/{self.branch.pk}/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['name'], self.branch.name)
        self.assertEqual(response.data['code'], self.branch.code)
        self.assertEqual(response.data['phone'], self.branch.phone)
        self.assertEqual(response.data['address'], self.branch.address)
        self.assertEqual(response.data['organization_name'], self.organization.name)

    def test_company_manager_can_read_complete_details_of_own_branch(self):
        self.client.force_authenticate(user=self.company_manager)
        response = self.client.get(f'/api/branches/{self.branch.pk}/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['phone'], self.branch.phone)
        self.assertEqual(response.data['address'], self.branch.address)
        self.assertEqual(response.data['organization_name'], self.organization.name)

    def test_branch_manager_can_read_complete_details_of_assigned_branch(self):
        self.client.force_authenticate(user=self.branch_manager)
        response = self.client.get(f'/api/branches/{self.branch.pk}/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['phone'], self.branch.phone)
        self.assertEqual(response.data['address'], self.branch.address)
        self.assertIsNone(response.data['organization'])
        self.assertIsNone(response.data['organization_name'])

    def test_company_manager_cannot_read_foreign_branch_details_by_id(self):
        self.client.force_authenticate(user=self.company_manager)
        response = self.client.get(f'/api/branches/{self.foreign_branch.pk}/')

        self.assertEqual(response.status_code, 404)
        self.foreign_branch.refresh_from_db()
        self.assertEqual(self.foreign_branch.address, 'نشانی شرکت دیگر')

    def test_branch_manager_cannot_read_another_branch_details_by_id(self):
        self.client.force_authenticate(user=self.branch_manager)
        response = self.client.get(f'/api/branches/{self.foreign_branch.pk}/')

        self.assertEqual(response.status_code, 404)

    def test_personal_user_cannot_read_branch_details(self):
        self.client.force_authenticate(user=self.personal_user)
        response = self.client.get(f'/api/branches/{self.branch.pk}/')

        self.assertEqual(response.status_code, 404)


class SubscriptionCustomerProfileChangeTests(TestCase):
    def setUp(self):
        from organizations.views import _apply_customer_profile_changes

        def apply_changes(*args, **kwargs):
            with transaction.atomic():
                return _apply_customer_profile_changes(*args, **kwargs)

        self.apply_changes = apply_changes
        today = timezone.localdate()
        self.organization = Organization.objects.create(
            name='Shared Customer Profile Org',
            code='SHARED-CUSTOMER-PROFILE',
            email='old@example.com',
        )
        self.user = User.objects.create_user(
            username='shared-customer-profile-user',
            password='test-password-123',
            account_type='personal',
            role='personal_user',
            first_name='Old',
            last_name='Customer',
            mobile='09120000000',
            address='Old address',
        )
        self.org_subscription = Subscription.objects.create(
            contract_number='SHARED-CUSTOMER-ORG-CONTRACT',
            customer_type='organization',
            organization=self.organization,
            start_date=today,
            end_date=today + timedelta(days=30),
            status='active',
        )
        self.second_org_subscription = Subscription.objects.create(
            contract_number='SHARED-CUSTOMER-ORG-CONTRACT-2',
            customer_type='organization',
            organization=self.organization,
            start_date=today,
            end_date=today + timedelta(days=30),
            status='active',
        )
        self.personal_subscription = Subscription.objects.create(
            contract_number='SHARED-CUSTOMER-PERSONAL-CONTRACT',
            customer_type='personal',
            user=self.user,
            start_date=today,
            end_date=today + timedelta(days=30),
            status='active',
        )
        self.operation = SubscriptionOperation.objects.create(
            subscription=self.org_subscription,
            operation_type='modify',
        )

    def test_organization_profile_changes_are_validated_and_shared(self):
        self.apply_changes(
            self.org_subscription,
            {'name': 'Updated Shared Org', 'email': 'new@example.com'},
            self.operation,
        )
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.name, 'Updated Shared Org')
        self.assertEqual(self.organization.email, 'new@example.com')
        self.assertEqual(
            set(self.operation.changes.values_list('field_name', flat=True)),
            {'name', 'email'},
        )
        # A second contract references the same shared Organization row.
        self.assertEqual(self.second_org_subscription.organization.name, 'Updated Shared Org')

    def test_invalid_organization_email_does_not_partially_update_profile(self):
        with self.assertRaises(ValidationError):
            self.apply_changes(
                self.org_subscription,
                {'name': 'Must Roll Back', 'email': 'not-an-email'},
                self.operation,
            )
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.name, 'Shared Customer Profile Org')
        self.assertEqual(self.organization.email, 'old@example.com')
        self.assertFalse(self.operation.changes.exists())

    def test_duplicate_organization_code_is_rejected(self):
        duplicate = Organization.objects.create(
            name='Duplicate Code Org',
            code='DUPLICATE-SHARED-CODE',
        )
        with self.assertRaises(ValidationError):
            self.apply_changes(
                self.org_subscription,
                {'code': duplicate.code},
                self.operation,
            )
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.code, 'SHARED-CUSTOMER-PROFILE')

    def test_organization_max_length_is_enforced(self):
        with self.assertRaises(ValidationError):
            self.apply_changes(
                self.org_subscription,
                {'name': 'x' * 201},
                self.operation,
            )
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.name, 'Shared Customer Profile Org')

    def test_personal_customer_fields_are_validated(self):
        personal_operation = SubscriptionOperation.objects.create(
            subscription=self.personal_subscription,
            operation_type='modify',
        )
        with self.assertRaises(ValidationError):
            self.apply_changes(
                self.personal_subscription,
                {'mobile': '1' * 21},
                personal_operation,
            )
        self.user.refresh_from_db()
        self.assertEqual(self.user.mobile, '09120000000')

        self.apply_changes(
            self.personal_subscription,
            {'first_name': 'Updated', 'address': 'New address'},
            personal_operation,
        )
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, 'Updated')
        self.assertEqual(self.user.address, 'New address')
        self.assertEqual(
            set(personal_operation.changes.values_list('field_name', flat=True)),
            {'first_name', 'address'},
        )

    def test_non_object_customer_changes_are_rejected_even_when_empty(self):
        with self.assertRaises(ValidationError):
            self.apply_changes(self.org_subscription, [], self.operation)
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.name, 'Shared Customer Profile Org')
        self.assertFalse(self.operation.changes.exists())

    def test_unknown_customer_fields_are_rejected(self):
        with self.assertRaises(ValidationError):
            self.apply_changes(
                self.org_subscription,
                {'is_superuser': True},
                self.operation,
            )
        self.organization.refresh_from_db()
        self.assertFalse(self.user.is_superuser)
        self.assertFalse(self.operation.changes.exists())


class SubscriptionRenewalCustomerProfilePreservationTests(TestCase):
    """Renewal without customer edits must leave shared customer profiles untouched."""

    def setUp(self):
        today = timezone.localdate()
        self.client = APIClient()
        admin = User.objects.create_user(
            username='renew-profile-admin',
            password='test-password-123',
            account_type='admin',
            role='site_admin',
            is_staff=True,
            is_superuser=True,
        )
        self.client.force_authenticate(user=admin)
        self.organization = Organization.objects.create(
            name='Renewal Profile Organization',
            code='RENEW-PROFILE-ORG',
            phone='02112345678',
            email='renewal-org@example.com',
            address='نشانی سازمان',
            website='https://renewal-org.example.com',
        )
        self.personal_customer = User.objects.create_user(
            username='renew-profile-personal',
            password='test-password-123',
            account_type='personal',
            role='personal_user',
            first_name='مشتری',
            last_name='شخصی',
            mobile='09121112233',
            national_id='0012345678',
            address='نشانی شخصی',
        )
        self.organization_contract = Subscription.objects.create(
            contract_number='RENEW-PROFILE-ORG-001',
            customer_type='organization',
            organization=self.organization,
            start_date=today - timedelta(days=30),
            end_date=today + timedelta(days=30),
            price=1000,
        )
        self.personal_contract = Subscription.objects.create(
            contract_number='RENEW-PROFILE-PER-001',
            customer_type='personal',
            user=self.personal_customer,
            start_date=today - timedelta(days=30),
            end_date=today + timedelta(days=30),
            price=1000,
        )
        self.new_end_date = today + timedelta(days=90)

    def _renew_without_customer_changes(self, subscription):
        return self.client.post(
            f'/api/subscriptions/{subscription.pk}/renew/',
            {'new_end_date': self.new_end_date.isoformat()},
            format='json',
        )

    def test_renewal_without_customer_changes_preserves_organization_profile(self):
        response = self._renew_without_customer_changes(self.organization_contract)

        self.assertEqual(response.status_code, 200, response.data)
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.name, 'Renewal Profile Organization')
        self.assertEqual(self.organization.code, 'RENEW-PROFILE-ORG')
        self.assertEqual(self.organization.phone, '02112345678')
        self.assertEqual(self.organization.email, 'renewal-org@example.com')
        self.assertEqual(self.organization.address, 'نشانی سازمان')
        self.assertEqual(self.organization.website, 'https://renewal-org.example.com')

    def test_renewal_without_customer_changes_preserves_personal_profile(self):
        response = self._renew_without_customer_changes(self.personal_contract)

        self.assertEqual(response.status_code, 200, response.data)
        self.personal_customer.refresh_from_db()
        self.assertEqual(self.personal_customer.first_name, 'مشتری')
        self.assertEqual(self.personal_customer.last_name, 'شخصی')
        self.assertEqual(self.personal_customer.mobile, '09121112233')
        self.assertEqual(self.personal_customer.national_id, '0012345678')
        self.assertEqual(self.personal_customer.address, 'نشانی شخصی')


class SubscriptionRenewalAssociationSnapshotTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='renew-snapshot-admin',
            password='test-password-123',
            account_type='admin',
            role='site_admin',
            is_staff=True,
            is_superuser=True,
        )
        self.client.force_authenticate(user=self.admin)
        today = timezone.localdate()
        self.organization = Organization.objects.create(
            name='Renewal Snapshot Org',
            code='RENEW-SNAPSHOT-ORG',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Snapshot Branch',
            code='SNAPSHOT-BR',
        )
        self.subscription = Subscription.objects.create(
            contract_number='RENEW-SNAPSHOT-001',
            customer_type='organization',
            organization=self.organization,
            start_date=today - timedelta(days=30),
            end_date=today + timedelta(days=30),
            price=1000,
        )
        self.original_end_date = self.subscription.end_date
        self.vehicle = Vehicle.objects.create(
            plate='88ب888',
            organization=self.organization,
        )
        self.current_vehicle = Vehicle.objects.create(
            plate='99ت999',
            organization=self.organization,
        )
        self.device = Device.objects.create(
            imei='999999999999991',
            organization=self.organization,
            vehicle=self.current_vehicle,
            management_status='installed',
        )
        DeviceLifecycleEvent.objects.create(
            device=self.device,
            event_type='transferred',
            event_date=timezone.now() - timedelta(days=5),
            subscription=self.subscription,
            vehicle=self.vehicle,
        )
        DeviceLifecycleEvent.objects.create(
            device=self.device,
            event_type='transferred',
            event_date=timezone.now() + timedelta(days=31),
            subscription=self.subscription,
            vehicle=self.current_vehicle,
        )
        self.link = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=self.device,
            start_date=self.subscription.start_date,
            end_date=self.subscription.end_date,
        )
        self.access = DeviceCustomerAccessPeriod.objects.create(
            device=self.device,
            organization=self.organization,
            subscription=self.subscription,
            branch=self.branch,
            started_at=timezone.now() - timedelta(days=20),
            reason='contract_assignment',
        )

    def test_renewal_keeps_device_set_and_records_expiry_branch_snapshot(self):
        new_end_date = timezone.localdate() + timedelta(days=90)
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/renew/',
            {'new_end_date': new_end_date.isoformat()},
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.subscription.refresh_from_db()
        self.link.refresh_from_db()
        self.assertEqual(self.subscription.end_date, new_end_date)
        self.assertIsNone(self.link.unassigned_at)
        self.assertEqual(self.link.end_date, new_end_date)
        snapshot = response.data['operations'][0]['association_snapshot']
        self.assertEqual(len(snapshot), 1)
        self.assertEqual(snapshot[0]['device_id'], self.device.pk)
        self.assertEqual(snapshot[0]['branch_id'], self.branch.pk)
        self.assertEqual(snapshot[0]['branch_name'], self.branch.name)
        self.assertEqual(snapshot[0]['vehicle_id'], self.vehicle.pk)
        self.assertEqual(snapshot[0]['vehicle_plate'], self.vehicle.plate)
        self.assertEqual(snapshot[0]['as_of'], self.original_end_date.isoformat())


    def test_explicitly_expired_contract_stays_expired_after_renewal(self):
        self.subscription.status = 'expired'
        self.subscription.save(update_fields=['status'])

        new_end_date = timezone.localdate() + timedelta(days=90)
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/renew/',
            {'new_end_date': new_end_date.isoformat()},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.subscription.refresh_from_db()
        operation = self.subscription.operations.get(operation_type='renew')
        self.assertEqual(self.subscription.status, 'expired')
        self.assertEqual(self.subscription.computed_status, 'expired')
        self.assertEqual(operation.old_status, 'expired')
        self.assertEqual(operation.new_status, 'expired')

    def test_effectively_expired_contract_stays_expired_after_renewal(self):
        self.subscription.status = 'active'
        self.subscription.end_date = timezone.localdate() - timedelta(days=1)
        self.subscription.save(update_fields=['status', 'end_date'])

        new_end_date = timezone.localdate() + timedelta(days=90)
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/renew/',
            {'new_end_date': new_end_date.isoformat()},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.subscription.refresh_from_db()
        operation = self.subscription.operations.get(operation_type='renew')
        self.assertEqual(self.subscription.status, 'expired')
        self.assertEqual(self.subscription.computed_status, 'expired')
        self.assertEqual(operation.old_status, 'expired')
        self.assertEqual(operation.new_status, 'expired')

    def test_suspended_contract_stays_suspended_after_renewal(self):
        self.subscription.status = 'suspended'
        self.subscription.save(update_fields=['status'])

        new_end_date = timezone.localdate() + timedelta(days=90)
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/renew/',
            {'new_end_date': new_end_date.isoformat()},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.subscription.refresh_from_db()
        operation = self.subscription.operations.get(operation_type='renew')
        self.assertEqual(self.subscription.status, 'suspended')
        self.assertEqual(self.subscription.computed_status, 'suspended')
        self.assertEqual(operation.old_status, 'suspended')
        self.assertEqual(operation.new_status, 'suspended')

    def test_company_manager_can_view_expiry_snapshot_after_device_access_ends(self):
        from types import SimpleNamespace
        from organizations.serializers import SubscriptionOperationSerializer

        new_end_date = timezone.localdate() + timedelta(days=90)
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/renew/',
            {'new_end_date': new_end_date.isoformat()},
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)

        # Simulate the device being removed after renewal. Current operational
        # access is gone, but the historical contract snapshot remains visible
        # to the manager of the organization that owned this contract.
        self.link.unassigned_at = timezone.now()
        self.link.save(update_fields=['unassigned_at'])
        self.access.ended_at = timezone.now()
        self.access.save(update_fields=['ended_at'])

        manager = User.objects.create_user(
            username='renew-snapshot-company-manager',
            password='test-password-123',
            role='main_user',
            account_type='organization',
            organization=self.organization,
        )
        operation = self.subscription.operations.get(operation_type='renew')
        serialized = SubscriptionOperationSerializer(
            operation,
            context={'request': SimpleNamespace(user=manager)},
        ).data

        self.assertEqual(len(serialized['association_snapshot']), 1)
        snapshot = serialized['association_snapshot'][0]
        self.assertEqual(snapshot['device_imei'], self.device.imei)
        self.assertEqual(snapshot['branch_name'], self.branch.name)
        self.assertEqual(snapshot['vehicle_plate'], self.vehicle.plate)

class SubscriptionActivationLifecycleTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='subscription-lifecycle-admin',
            password='test-password-123',
            account_type='admin',
            role='site_admin',
            is_staff=True,
            is_superuser=True,
        )
        self.client.force_authenticate(user=self.admin)
        today = timezone.localdate()
        self.today = today

    def make_contract(self, number, status, end_offset=30):
        return Subscription.objects.create(
            contract_number=number,
            customer_type='personal',
            user=User.objects.create_user(
                username=f'{number.lower()}-user',
                password='test-password-123',
                account_type='personal',
                role='personal_user',
            ),
            start_date=self.today - timedelta(days=2),
            end_date=self.today + timedelta(days=end_offset),
            status=status,
        )

    def test_suspended_contract_cannot_receive_new_devices_through_modify(self):
        contract = self.make_contract('SUSPENDED-DEVICE-BLOCKED', 'suspended')
        device = Device.objects.create(imei='888888888888883')

        response = self.client.post(
            f'/api/subscriptions/{contract.pk}/modify/',
            {
                'add_devices': [{
                    'device_id': device.pk,
                    'start_date': contract.start_date.isoformat(),
                    'end_date': contract.end_date.isoformat(),
                }],
            },
            format='json',
        )

        self.assertEqual(response.status_code, 409, response.data)
        self.assertFalse(contract.subscription_devices.exists())
        self.assertFalse(contract.operations.exists())

    def test_expired_contract_cannot_be_modified_outside_renewal(self):
        contract = self.make_contract('EXPIRED-MODIFY-BLOCKED', 'expired', end_offset=-1)
        original_notes = contract.notes

        response = self.client.post(
            f'/api/subscriptions/{contract.pk}/modify/',
            {'contract_changes': {'notes': 'تغییر غیرمجاز پس از انقضا'}},
            format='json',
        )

        self.assertEqual(response.status_code, 409, response.data)
        contract.refresh_from_db()
        self.assertEqual(contract.notes, original_notes)
        self.assertFalse(contract.operations.exists())

    def test_expired_contract_device_assignment_cannot_be_added_or_released(self):
        contract = self.make_contract('EXPIRED-DEVICE-BLOCKED', 'expired', end_offset=-1)
        device = Device.objects.create(imei='888888888888881')
        link = SubscriptionDevice.objects.create(
            subscription=contract,
            device=device,
            start_date=contract.start_date,
            end_date=contract.end_date,
        )

        add_response = self.client.post(
            '/api/subscription-devices/',
            {
                'subscription': contract.pk,
                'device': Device.objects.create(imei='888888888888882').pk,
                'start_date': contract.start_date.isoformat(),
                'end_date': contract.end_date.isoformat(),
            },
            format='json',
        )
        release_response = self.client.post(
            f'/api/subscription-devices/{link.pk}/release/',
            {},
            format='json',
        )

        self.assertEqual(add_response.status_code, 409, add_response.data)
        self.assertEqual(release_response.status_code, 409, release_response.data)
        link.refresh_from_db()
        self.assertIsNone(link.unassigned_at)
        self.assertFalse(contract.operations.exists())

    def test_cancelled_contract_cannot_be_reactivated(self):
        contract = self.make_contract('ACTIVATE-CANCELLED', 'cancelled')
        response = self.client.post(
            f'/api/subscriptions/{contract.pk}/activate/', {}, format='json'
        )
        self.assertEqual(response.status_code, 409)
        contract.refresh_from_db()
        self.assertEqual(contract.status, 'cancelled')

    def test_expired_contract_cannot_be_reactivated(self):
        contract = self.make_contract('ACTIVATE-EXPIRED', 'expired', end_offset=-1)
        response = self.client.post(
            f'/api/subscriptions/{contract.pk}/activate/', {}, format='json'
        )
        self.assertEqual(response.status_code, 409)
        contract.refresh_from_db()
        self.assertEqual(contract.status, 'expired')

    def test_effectively_expired_active_contract_cannot_be_suspended(self):
        contract = self.make_contract('SUSPEND-COMPUTED-EXPIRED', 'active', end_offset=-1)
        response = self.client.post(
            f'/api/subscriptions/{contract.pk}/suspend/', {}, format='json'
        )
        self.assertEqual(response.status_code, 409)
        contract.refresh_from_db()
        self.assertEqual(contract.status, 'active')
        self.assertEqual(contract.computed_status, 'expired')

    def test_already_suspended_contract_cannot_create_duplicate_suspend_operation(self):
        contract = self.make_contract('SUSPEND-ALREADY-SUSPENDED', 'suspended')
        response = self.client.post(
            f'/api/subscriptions/{contract.pk}/suspend/', {}, format='json'
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(contract.operations.count(), 0)

    def test_suspended_unexpired_contract_can_be_reactivated(self):
        contract = self.make_contract('ACTIVATE-SUSPENDED', 'suspended')
        contract.start_date = self.today + timedelta(days=3)
        contract.save(update_fields=['start_date'])
        response = self.client.post(
            f'/api/subscriptions/{contract.pk}/activate/', {}, format='json'
        )
        self.assertEqual(response.status_code, 200)
        contract.refresh_from_db()
        operation = contract.operations.get(operation_type='activate')
        self.assertEqual(contract.status, 'active')
        self.assertEqual(contract.computed_status, 'pending')
        self.assertEqual(operation.old_status, 'suspended')
        self.assertEqual(operation.new_status, 'pending')

    def test_pending_contract_can_be_suspended_with_required_reason_and_stays_suspended(self):
        contract = self.make_contract('SUSPEND-PENDING-START', 'active')
        contract.start_date = self.today + timedelta(days=2)
        contract.save(update_fields=['start_date'])
        missing_reason = self.client.post(
            f'/api/subscriptions/{contract.pk}/suspend/', {}, format='json'
        )
        self.assertEqual(missing_reason.status_code, 400)
        self.assertEqual(contract.operations.count(), 0)

        response = self.client.post(
            f'/api/subscriptions/{contract.pk}/suspend/',
            {'notes': 'در انتظار تکمیل مدارک'},
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        contract.refresh_from_db()
        operation = contract.operations.get(operation_type='suspend')
        self.assertEqual(contract.status, 'suspended')
        self.assertEqual(operation.old_status, 'pending')
        self.assertEqual(operation.new_status, 'suspended')
        self.assertEqual(operation.notes, 'در انتظار تکمیل مدارک')
        self.assertEqual(operation.performed_by, self.admin)
        self.assertIsNotNone(operation.performed_at)

        contract.start_date = self.today
        contract.save(update_fields=['start_date'])
        self.assertEqual(contract.computed_status, 'suspended')

    def test_expired_contract_cannot_be_cancelled(self):
        contract = self.make_contract('CANCEL-COMPUTED-EXPIRED', 'active', end_offset=-1)
        response = self.client.post(
            f'/api/subscriptions/{contract.pk}/cancel/', {}, format='json'
        )
        self.assertEqual(response.status_code, 409)
        contract.refresh_from_db()
        self.assertEqual(contract.status, 'active')
        self.assertEqual(contract.computed_status, 'expired')
        self.assertFalse(contract.operations.filter(operation_type='cancel').exists())

    def test_pending_contract_can_be_cancelled(self):
        contract = self.make_contract('CANCEL-PENDING-START', 'active')
        contract.start_date = self.today + timedelta(days=2)
        contract.save(update_fields=['start_date'])
        response = self.client.post(
            f'/api/subscriptions/{contract.pk}/cancel/', {}, format='json'
        )
        self.assertEqual(response.status_code, 200, response.data)
        contract.refresh_from_db()
        operation = contract.operations.get(operation_type='cancel')
        self.assertEqual(contract.status, 'cancelled')
        self.assertEqual(operation.old_status, 'pending')
        self.assertEqual(operation.new_status, 'cancelled')

    def test_suspended_expired_contract_cannot_be_reactivated(self):
        contract = self.make_contract('ACTIVATE-SUSPENDED-EXPIRED', 'suspended', end_offset=-1)
        response = self.client.post(
            f'/api/subscriptions/{contract.pk}/activate/', {}, format='json'
        )
        self.assertEqual(response.status_code, 409)
        contract.refresh_from_db()
        self.assertEqual(contract.status, 'suspended')

    def test_pending_contract_can_be_suspended_with_required_reason_and_stays_suspended(self):
        contract = self.make_contract('SUSPEND-PENDING-START', 'active')
        contract.start_date = self.today + timedelta(days=2)
        contract.save(update_fields=['start_date'])
        missing_reason = self.client.post(
            f'/api/subscriptions/{contract.pk}/suspend/', {}, format='json'
        )
        self.assertEqual(missing_reason.status_code, 400)
        self.assertEqual(contract.operations.count(), 0)

        response = self.client.post(
            f'/api/subscriptions/{contract.pk}/suspend/',
            {'notes': 'در انتظار تکمیل مدارک'},
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        contract.refresh_from_db()
        operation = contract.operations.get(operation_type='suspend')
        self.assertEqual(contract.status, 'suspended')
        self.assertEqual(operation.notes, 'در انتظار تکمیل مدارک')
        self.assertEqual(operation.performed_by, self.admin)
        self.assertIsNotNone(operation.performed_at)

        contract.start_date = self.today
        contract.save(update_fields=['start_date'])
        self.assertEqual(contract.computed_status, 'suspended')

    def test_expired_contract_cannot_be_cancelled(self):
        contract = self.make_contract('CANCEL-COMPUTED-EXPIRED', 'active', end_offset=-1)
        response = self.client.post(
            f'/api/subscriptions/{contract.pk}/cancel/', {}, format='json'
        )
        self.assertEqual(response.status_code, 409)
        contract.refresh_from_db()
        self.assertEqual(contract.status, 'active')
        self.assertEqual(contract.computed_status, 'expired')
        self.assertFalse(contract.operations.filter(operation_type='cancel').exists())

    def test_pending_contract_can_be_cancelled(self):
        contract = self.make_contract('CANCEL-PENDING-START', 'active')
        contract.start_date = self.today + timedelta(days=2)
        contract.save(update_fields=['start_date'])
        response = self.client.post(
            f'/api/subscriptions/{contract.pk}/cancel/', {}, format='json'
        )
        self.assertEqual(response.status_code, 200, response.data)
        contract.refresh_from_db()
        self.assertEqual(contract.status, 'cancelled')

    def test_suspended_expired_contract_cannot_be_reactivated(self):
        contract = self.make_contract('ACTIVATE-SUSPENDED-EXPIRED', 'suspended', end_offset=-1)
        response = self.client.post(
            f'/api/subscriptions/{contract.pk}/activate/', {}, format='json'
        )
        self.assertEqual(response.status_code, 409)
        contract.refresh_from_db()
        self.assertEqual(contract.status, 'suspended')


class SubscriptionAdminEffectiveStatusTests(TestCase):
    def setUp(self):
        from django.test import RequestFactory
        from django.contrib import admin
        from organizations.admin import (
            EffectiveSubscriptionStatusFilter,
            SubscriptionAdmin,
        )
        self.RequestFactory = RequestFactory
        self.Filter = EffectiveSubscriptionStatusFilter
        self.admin_view = SubscriptionAdmin(Subscription, admin.site)

    def test_admin_displays_computed_status_instead_of_stored_status(self):
        today = timezone.localdate()
        user = User.objects.create_user(
            username='admin-pending-status-user',
            password='test-password-123',
            account_type='personal',
            role='personal_user',
        )
        contract = Subscription.objects.create(
            contract_number='ADMIN-EFFECTIVE-PENDING',
            customer_type='personal',
            user=user,
            start_date=today + timedelta(days=2),
            end_date=today + timedelta(days=30),
            status='active',
        )
        self.assertEqual(contract.status, 'active')
        self.assertEqual(
            self.admin_view.effective_status_display(contract), 'pending'
        )

    def test_admin_filter_uses_effective_date_based_status(self):
        today = timezone.localdate()
        user = User.objects.create_user(
            username='admin-filter-pending-user',
            password='test-password-123',
            account_type='personal',
            role='personal_user',
        )
        pending = Subscription.objects.create(
            contract_number='ADMIN-FILTER-PENDING',
            customer_type='personal',
            user=user,
            start_date=today + timedelta(days=2),
            end_date=today + timedelta(days=30),
            status='active',
        )
        request = self.RequestFactory().get(
            '/admin/organizations/subscription/', {'effective_status': 'pending'}
        )
        filtered = self.Filter(
            request, request.GET.copy(), Subscription, self.admin_view
        ).queryset(request, Subscription.objects.all())
        self.assertEqual(list(filtered.values_list('pk', flat=True)), [pending.pk])


class SubscriptionComputedStatusFilterTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='computed-status-filter-admin',
            password='test-password-123',
            account_type='admin',
            role='site_admin',
            is_staff=True,
            is_superuser=True,
        )
        self.client.force_authenticate(user=self.admin)
        today = timezone.localdate()
        self.expired = self.make_contract(
            'FILTER-COMPUTED-EXPIRED',
            today - timedelta(days=5),
            today - timedelta(days=1),
        )
        self.pending = self.make_contract(
            'FILTER-COMPUTED-PENDING',
            today + timedelta(days=1),
            today + timedelta(days=10),
        )
        self.active = self.make_contract(
            'FILTER-COMPUTED-ACTIVE',
            today,
            today + timedelta(days=10),
        )

    def make_contract(self, number, start_date, end_date):
        user = User.objects.create_user(
            username=f'{number.lower()}-user',
            password='test-password-123',
            account_type='personal',
            role='personal_user',
        )
        return Subscription.objects.create(
            contract_number=number,
            customer_type='personal',
            user=user,
            start_date=start_date,
            end_date=end_date,
            status='active',
        )

    def get_contract_ids(self, status_filter):
        response = self.client.get('/api/subscriptions/', {'status': status_filter})
        self.assertEqual(response.status_code, 200, response.data)
        results = response.data.get('results', response.data)
        return {item['id'] for item in results}

    def test_status_filters_use_effective_contract_dates(self):
        self.assertIn(self.expired.pk, self.get_contract_ids('expired'))
        self.assertIn(self.pending.pk, self.get_contract_ids('pending'))
        self.assertIn(self.active.pk, self.get_contract_ids('active'))
        self.assertNotIn(self.expired.pk, self.get_contract_ids('active'))
        self.assertNotIn(self.pending.pk, self.get_contract_ids('active'))


    def test_user_filter_returns_only_selected_personal_customer_contracts(self):
        response = self.client.get(
            '/api/subscriptions/',
            {'status': 'active', 'customer_type': 'personal', 'user': self.active.user_id},
        )
        self.assertEqual(response.status_code, 200, response.data)
        results = response.data.get('results', response.data)
        self.assertEqual({item['id'] for item in results}, {self.active.pk})


class SubscriptionListSearchTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='contract-search-admin',
            password='test-password-123',
            account_type='admin',
            role='site_admin',
            is_staff=True,
            is_superuser=True,
        )
        self.client.force_authenticate(user=self.admin)
        today = timezone.localdate()

        self.personal_user = User.objects.create_user(
            username='contract-search-personal',
            password='test-password-123',
            first_name='آرمان',
            last_name='رضایی',
            account_type='personal',
            role='personal_user',
        )
        self.personal_contract = Subscription.objects.create(
            contract_number='SEARCH-PERSONAL-001',
            customer_type='personal',
            user=self.personal_user,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=30),
            status='active',
        )

        self.organization = Organization.objects.create(
            name='شرکت جستجوی نمونه',
            code='CONTRACT-SEARCH-ORG',
        )
        self.organization_contract = Subscription.objects.create(
            contract_number='SEARCH-ORG-002',
            customer_type='organization',
            organization=self.organization,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=30),
            status='active',
        )

    def _search_ids(self, term, **filters):
        response = self.client.get('/api/subscriptions/', {'search': term, **filters})
        self.assertEqual(response.status_code, 200, response.data)
        results = response.data.get('results', response.data)
        return {item['id'] for item in results}

    def test_search_matches_contract_number(self):
        self.assertEqual(
            self._search_ids('SEARCH-PERSONAL-001'),
            {self.personal_contract.pk},
        )

    def test_search_matches_organization_name(self):
        self.assertEqual(
            self._search_ids('شرکت جستجوی نمونه'),
            {self.organization_contract.pk},
        )

    def test_search_matches_personal_customer_full_name_and_username(self):
        self.assertEqual(
            self._search_ids('آرمان رضایی'),
            {self.personal_contract.pk},
        )
        self.assertEqual(
            self._search_ids('contract-search-personal'),
            {self.personal_contract.pk},
        )

    def test_search_combines_with_status_and_customer_type_filters(self):
        self.assertEqual(
            self._search_ids(
                'SEARCH', status='active', customer_type='personal',
            ),
            {self.personal_contract.pk},
        )
        self.assertEqual(
            self._search_ids(
                'SEARCH', status='active', customer_type='organization',
            ),
            {self.organization_contract.pk},
        )

    def test_company_manager_search_remains_scoped_to_own_organization(self):
        foreign_org = Organization.objects.create(
            name='شرکت خارجی جستجو',
            code='CONTRACT-SEARCH-FOREIGN',
        )
        foreign_contract = Subscription.objects.create(
            contract_number='SEARCH-FOREIGN-003',
            customer_type='organization',
            organization=foreign_org,
            start_date=self.organization_contract.start_date,
            end_date=self.organization_contract.end_date,
            status='active',
        )
        manager = User.objects.create_user(
            username='contract-search-manager',
            password='test-password-123',
            account_type='organization',
            role='main_user',
            organization=self.organization,
        )
        self.client.force_authenticate(user=manager)

        response = self.client.get('/api/subscriptions/', {'search': 'SEARCH'})
        self.assertEqual(response.status_code, 200, response.data)
        results = response.data.get('results', response.data)
        result_ids = {item['id'] for item in results}
        self.assertIn(self.organization_contract.pk, result_ids)
        self.assertNotIn(foreign_contract.pk, result_ids)
        self.assertNotIn(self.personal_contract.pk, result_ids)


class SubscriptionActiveDeviceCountTests(TestCase):
    def test_active_device_count_requires_active_contract_and_active_link_window(self):
        today = timezone.localdate()
        user = User.objects.create_user(
            username='active-device-count-user',
            password='test-password-123',
            account_type='personal',
            role='personal_user',
        )
        subscription = Subscription.objects.create(
            contract_number='ACTIVE-DEVICE-COUNT',
            customer_type='personal',
            user=user,
            start_date=today,
            end_date=today + timedelta(days=30),
            status='active',
        )
        active_device = Device.objects.create(imei='860000000009953')
        future_device = Device.objects.create(imei='860000000009954')
        SubscriptionDevice.objects.create(
            subscription=subscription,
            device=active_device,
            start_date=today,
            end_date=today + timedelta(days=30),
        )
        SubscriptionDevice.objects.create(
            subscription=subscription,
            device=future_device,
            start_date=today + timedelta(days=2),
            end_date=today + timedelta(days=30),
        )

        from organizations.serializers import SubscriptionListSerializer, SubscriptionSerializer
        self.assertEqual(subscription.active_device_count, 1)
        self.assertEqual(
            SubscriptionSerializer(subscription).data['active_device_count'],
            1,
        )
        self.assertEqual(
            SubscriptionListSerializer(subscription).data['active_device_count'],
            1,
        )

        subscription.status = 'suspended'
        subscription.save(update_fields=['status'])
        self.assertEqual(
            SubscriptionSerializer(subscription).data['active_device_count'],
            0,
        )
        self.assertEqual(
            SubscriptionListSerializer(subscription).data['active_device_count'],
            0,
        )
        self.assertEqual(subscription.active_device_count, 0)


class PersonalSubscriptionReplacementDisclosureTests(TestCase):
    def _create_customer_and_contract(self, username, contract_number):
        from datetime import timedelta
        from django.utils import timezone
        from accounts.models import User
        from organizations.models import Subscription

        user = User.objects.create_user(
            username=username, password='test-password',
            role='personal_user', account_type='personal',
        )
        today = timezone.localdate()
        contract = Subscription.objects.create(
            contract_number=contract_number, customer_type='personal', user=user,
            start_date=today-timedelta(days=2), end_date=today+timedelta(days=20),
            status='active',
        )
        return user, contract

    def test_personal_contract_hides_replacement_device_owned_by_another_customer(self):
        from rest_framework.test import APIClient
        from fleet.models import Device, DeviceReplacementRelation
        from organizations.models import SubscriptionDevice

        user, own_contract = self._create_customer_and_contract(
            'replacement_disclosure_owner', 'REPL-DISCLOSURE-OWN',
        )
        _other_user, other_contract = self._create_customer_and_contract(
            'replacement_disclosure_other', 'REPL-DISCLOSURE-OTHER',
        )
        own_device = Device.objects.create(imei='860000000009801', management_status='active')
        foreign_device = Device.objects.create(
            imei='860000000009802', sim_number='09129998877', management_status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=own_contract, device=own_device,
            start_date=own_contract.start_date, end_date=own_contract.end_date,
        )
        SubscriptionDevice.objects.create(
            subscription=other_contract, device=foreign_device,
            start_date=other_contract.start_date, end_date=other_contract.end_date,
        )
        DeviceReplacementRelation.objects.create(
            source_device=own_device, replacement_device=foreign_device,
            replacement_type='temporary_repair',
        )

        client = APIClient()
        client.force_authenticate(user=user)
        response = client.get(f'/api/subscriptions/{own_contract.pk}/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(len(response.data['devices']), 1)
        self.assertIsNone(response.data['devices'][0]['replacement_relation'])
        self.assertNotIn(foreign_device.imei, str(response.data))
        self.assertNotIn(foreign_device.sim_number, str(response.data))

    def test_personal_contract_shows_replacement_when_both_devices_are_authorized(self):
        from rest_framework.test import APIClient
        from fleet.models import Device, DeviceReplacementRelation
        from organizations.models import SubscriptionDevice

        user, contract = self._create_customer_and_contract(
            'replacement_disclosure_same', 'REPL-DISCLOSURE-SAME',
        )
        first = Device.objects.create(imei='860000000009803', management_status='active')
        second = Device.objects.create(imei='860000000009804', management_status='active')
        for device in (first, second):
            SubscriptionDevice.objects.create(
                subscription=contract, device=device,
                start_date=contract.start_date, end_date=contract.end_date,
            )
        DeviceReplacementRelation.objects.create(
            source_device=first, replacement_device=second,
            replacement_type='temporary_repair',
        )

        client = APIClient()
        client.force_authenticate(user=user)
        response = client.get(f'/api/subscriptions/{contract.pk}/')

        self.assertEqual(response.status_code, 200, response.data)
        relation = next(
            item['replacement_relation'] for item in response.data['devices']
            if item['device'] == first.pk
        )
        self.assertEqual(relation['related_device_imei'], second.imei)

 
class HistoricalSubscriptionDeviceRedactionTests(TestCase):
    def test_expired_contract_keeps_own_history_but_redacts_current_device_identifiers(self):
        from datetime import timedelta
        from django.utils import timezone
        from rest_framework.test import APIClient
        from accounts.models import User
        from fleet.models import Device, Vehicle
        from organizations.models import Subscription, SubscriptionDevice

        user = User.objects.create_user(
            username='historical_device_redaction', password='test-password',
            role='personal_user', account_type='personal',
        )
        today = timezone.localdate()
        contract = Subscription.objects.create(
            contract_number='HISTORICAL-DEVICE-REDACTION', customer_type='personal', user=user,
            start_date=today-timedelta(days=40), end_date=today-timedelta(days=10),
            status='active',
        )
        vehicle = Vehicle.objects.create(plate='99ج999', owner_user=user)
        device = Device.objects.create(
            imei='860000000009901', sim_number='09128887766',
            vehicle=vehicle, management_status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=contract, device=device,
            start_date=contract.start_date, end_date=contract.end_date,
        )

        client = APIClient()
        client.force_authenticate(user=user)
        response = client.get(f'/api/subscriptions/{contract.pk}/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(len(response.data['devices']), 1)
        historical_link = response.data['devices'][0]
        self.assertEqual(historical_link['device'], device.pk)
        self.assertIsNone(historical_link['device_imei'])
        self.assertIsNone(historical_link['device_sim'])
        self.assertIsNone(historical_link['vehicle_plate'])
        self.assertIsNone(historical_link['replacement_relation'])
        self.assertNotIn(device.imei, str(response.data))
        self.assertNotIn(device.sim_number, str(response.data))


class HistoricalSubscriptionOperationDeviceDisclosureTests(TestCase):
    def test_old_customer_cannot_see_device_identifiers_after_transfer(self):
        from fleet.models import DeviceCustomerAccessPeriod
        from organizations.serializers import SubscriptionOperationSerializer

        old_org = Organization.objects.create(
            name='Historical Operation Old Org',
            code='HIST-OP-OLD-ORG',
        )
        new_org = Organization.objects.create(
            name='Historical Operation New Org',
            code='HIST-OP-NEW-ORG',
        )
        old_manager = User.objects.create_user(
            username='historical_operation_old_manager',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=old_org,
        )
        device = Device.objects.create(
            imei='860000000009961',
            sim_number='09120009961',
            organization=old_org,
        )
        today = timezone.localdate()
        old_contract = Subscription.objects.create(
            contract_number='HIST-OP-OLD-CONTRACT',
            customer_type='organization',
            organization=old_org,
            start_date=today - timedelta(days=20),
            end_date=today - timedelta(days=2),
            status='active',
        )
        operation = SubscriptionOperation.objects.create(
            subscription=old_contract,
            operation_type='remove_device',
        )
        old_link = SubscriptionDevice.objects.create(
            subscription=old_contract,
            device=device,
            start_date=old_contract.start_date,
            end_date=old_contract.end_date,
            removed_by_operation=operation,
        )
        historical_end = timezone.now() - timedelta(days=2)
        SubscriptionDevice.objects.filter(pk=old_link.pk).update(
            assigned_at=historical_end - timedelta(days=4),
            unassigned_at=historical_end,
        )

        new_contract = Subscription.objects.create(
            contract_number='HIST-OP-NEW-CONTRACT',
            customer_type='organization',
            organization=new_org,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=20),
            status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=new_contract,
            device=device,
            start_date=new_contract.start_date,
            end_date=new_contract.end_date,
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=device,
            organization=new_org,
            subscription=new_contract,
            started_at=timezone.now() - timedelta(days=1),
        )

        serializer = SubscriptionOperationSerializer(
            operation,
            context={'request': type('Request', (), {'user': old_manager})()}
        )
        rows = serializer.get_removed_devices(operation)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['device_id'], device.pk)
        self.assertIsNone(rows[0]['device_imei'])
        self.assertIsNone(rows[0]['device_sim'])
        self.assertIsNone(rows[0]['vehicle_plate'])


class SubscriptionVehiclePlateTenantVisibilityTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name='Subscription Vehicle Visibility Customer',
            code='SUB-VEH-VIS-CUSTOMER',
        )
        self.foreign_organization = Organization.objects.create(
            name='Subscription Vehicle Visibility Foreign',
            code='SUB-VEH-VIS-FOREIGN',
        )
        self.manager = User.objects.create_user(
            username='subscription_vehicle_visibility_manager',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=self.organization,
        )
        self.vehicle = Vehicle.objects.create(
            plate='77الف777',
            organization=self.foreign_organization,
        )
        self.device = Device.objects.create(
            imei='860000000009977',
            sim_number='09120009977',
            organization=self.organization,
            vehicle=self.vehicle,
        )
        now = timezone.now()
        today = timezone.localdate(now)
        self.contract = Subscription.objects.create(
            contract_number='SUB-VEH-VIS-CONTRACT',
            customer_type='organization',
            organization=self.organization,
            start_date=today - timedelta(days=5),
            end_date=today + timedelta(days=30),
            status='active',
        )
        self.operation = SubscriptionOperation.objects.create(
            subscription=self.contract,
            operation_type='modify',
            performed_by=self.manager,
        )
        self.link = SubscriptionDevice.objects.create(
            subscription=self.contract,
            device=self.device,
            start_date=self.contract.start_date,
            end_date=self.contract.end_date,
            added_by_operation=self.operation,
        )
        SubscriptionDevice.objects.filter(pk=self.link.pk).update(
            assigned_at=now - timedelta(minutes=5),
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=self.device,
            organization=self.organization,
            subscription=self.contract,
            started_at=now - timedelta(minutes=5),
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.manager)

    def test_subscription_detail_hides_vehicle_plate_from_another_tenant(self):
        response = self.client.get(f'/api/subscriptions/{self.contract.pk}/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(len(response.data['devices']), 1)
        row = response.data['devices'][0]
        self.assertEqual(row['device_imei'], self.device.imei)
        self.assertIsNone(row['vehicle_plate'])
        self.assertNotIn(self.vehicle.plate, str(response.data))

    def test_subscription_operation_history_hides_foreign_vehicle_plate(self):
        response = self.client.get(
            f'/api/subscriptions/{self.contract.pk}/operations/'
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(len(response.data[0]['added_devices']), 1)
        row = response.data[0]['added_devices'][0]
        self.assertEqual(row['device_imei'], self.device.imei)
        self.assertIsNone(row['vehicle_plate'])
        self.assertNotIn(self.vehicle.plate, str(response.data))





class OrganizationManagerProfileUpdateTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name='Manager Profile Organization',
            code='MGR-PROFILE-ORG',
            registration_number='100',
            economy_code='200',
            phone='02111111111',
            email='old@example.com',
            address='نشانی قبلی',
            website='https://old.example.com',
        )
        self.other_organization = Organization.objects.create(
            name='Foreign Manager Profile Organization',
            code='MGR-PROFILE-FOREIGN',
        )
        self.manager = User.objects.create_user(
            username='manager_profile_owner',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=self.organization,
        )
        self.personal_user = User.objects.create_user(
            username='manager_profile_personal',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        self.client = APIClient()

    def test_company_manager_can_update_editable_fields_of_own_organization(self):
        self.client.force_authenticate(user=self.manager)

        response = self.client.patch(
            f'/api/organizations/{self.organization.pk}/',
            {
                'name': 'Updated Organization Name',
                'registration_number': '300',
                'economy_code': '400',
                'phone': '02122222222',
                'email': 'new@example.com',
                'address': 'نشانی جدید',
                'website': 'https://new.example.com',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.name, 'Updated Organization Name')
        self.assertEqual(self.organization.registration_number, '300')
        self.assertEqual(self.organization.economy_code, '400')
        self.assertEqual(self.organization.phone, '02122222222')
        self.assertEqual(self.organization.email, 'new@example.com')
        self.assertEqual(self.organization.address, 'نشانی جدید')
        self.assertEqual(self.organization.website, 'https://new.example.com')

    def test_company_manager_cannot_change_organization_code_or_status(self):
        self.client.force_authenticate(user=self.manager)

        response = self.client.patch(
            f'/api/organizations/{self.organization.pk}/',
            {
                'name': 'Safe Profile Update',
                'code': 'ATTEMPTED-FOREIGN-CODE',
                'status': 'archived',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.name, 'Safe Profile Update')
        self.assertEqual(self.organization.code, 'MGR-PROFILE-ORG')
        self.assertEqual(self.organization.status, 'active')

    def test_company_manager_cannot_update_another_organizations_profile(self):
        self.client.force_authenticate(user=self.manager)

        response = self.client.patch(
            f'/api/organizations/{self.other_organization.pk}/',
            {'name': 'Unauthorized Change'},
            format='json',
        )

        self.assertEqual(response.status_code, 404)
        self.other_organization.refresh_from_db()
        self.assertEqual(
            self.other_organization.name,
            'Foreign Manager Profile Organization',
        )

    def test_personal_user_cannot_update_organization_profile(self):
        self.client.force_authenticate(user=self.personal_user)

        response = self.client.patch(
            f'/api/organizations/{self.organization.pk}/',
            {'name': 'Unauthorized Personal Change'},
            format='json',
        )

        self.assertEqual(response.status_code, 403)
        self.organization.refresh_from_db()
        self.assertEqual(
            self.organization.name,
            'Manager Profile Organization',
        )

class OrganizationStatusManagementTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name='Status Management Organization',
            code='STATUS-MGMT-ORG',
        )
        self.site_admin = User.objects.create_user(
            username='organization-status-site-admin',
            password='test-password',
            role='site_admin',
            account_type='admin',
            is_staff=True,
            is_superuser=True,
        )
        self.manager = User.objects.create_user(
            username='organization-status-manager',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=self.organization,
        )
        self.client = APIClient()

    def test_site_admin_can_suspend_and_activate_organization(self):
        self.client.force_authenticate(user=self.site_admin)

        suspended_response = self.client.patch(
            f'/api/organizations/{self.organization.pk}/',
            {'status': 'suspended'},
            format='json',
        )
        self.assertEqual(suspended_response.status_code, 200, suspended_response.data)
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.status, 'suspended')

        active_response = self.client.patch(
            f'/api/organizations/{self.organization.pk}/',
            {'status': 'active'},
            format='json',
        )
        self.assertEqual(active_response.status_code, 200, active_response.data)
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.status, 'active')

    def test_company_manager_cannot_change_organization_status(self):
        self.client.force_authenticate(user=self.manager)

        response = self.client.patch(
            f'/api/organizations/{self.organization.pk}/',
            {'status': 'suspended'},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.status, 'active')



class ContractDeviceDateInheritanceTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='contract-date-owner',
            password='Original-Password-123',
            first_name='Contract',
            last_name='Date Owner',
            role='personal_user',
            account_type='personal',
        )
        self.admin = User.objects.create_user(
            username='contract-date-site-admin',
            password='test-password',
            role='site_admin',
            account_type='admin',
            is_staff=True,
            is_superuser=True,
        )
        self.device = Device.objects.create(
            imei='860000000009991',
            management_status='warehouse',
        )
        self.today = timezone.localdate()

    def _wizard_payload(self, **overrides):
        start = self.today + timedelta(days=30)
        end = self.today + timedelta(days=395)
        payload = {
            'customer_type': 'personal',
            'existing_user_id': self.user.pk,
            'username': self.user.username,
            'first_name': self.user.first_name,
            'last_name': self.user.last_name,
            'mobile': '09120000000',
            'contract_number': 'PRS-CONTRACT-DATE-INHERITANCE',
            'start_date': start.isoformat(),
            'end_date': end.isoformat(),
            'price': '1000000',
            'devices': [{
                'device_id': self.device.pk,
                'start_date': start.isoformat(),
                'end_date': end.isoformat(),
            }],
            'payments': [],
        }
        payload.update(overrides)
        return payload

    @patch('organizations.serializers.record_device_lifecycle_event')
    def test_wizard_accepts_future_contract_dates_and_device_defaults_to_full_window(self, _record_event):
        serializer = SubscriptionWizardSerializer(data=self._wizard_payload())
        self.assertTrue(serializer.is_valid(), serializer.errors)
        contract = serializer.save()
        link = contract.subscription_devices.get()

        self.assertEqual(contract.start_date, self.today + timedelta(days=30))
        self.assertEqual(contract.end_date, self.today + timedelta(days=395))
        self.assertEqual(link.start_date, contract.start_date)
        self.assertEqual(link.end_date, contract.end_date)
        self.assertEqual(contract.computed_status, 'pending')

    @patch('organizations.serializers.record_device_lifecycle_event')
    def test_wizard_accepts_past_contract_start_with_future_end(self, _record_event):
        start = self.today - timedelta(days=30)
        end = self.today + timedelta(days=180)
        payload = self._wizard_payload(
            contract_number='PRS-CONTRACT-DATE-STARTED',
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            devices=[{
                'device_id': self.device.pk,
                'start_date': start.isoformat(),
                'end_date': end.isoformat(),
            }],
        )
        serializer = SubscriptionWizardSerializer(data=payload)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        contract = serializer.save()
        link = contract.subscription_devices.get()

        self.assertEqual(contract.start_date, start)
        self.assertEqual(contract.end_date, end)
        self.assertEqual(contract.computed_status, 'active')
        self.assertEqual((link.start_date, link.end_date), (start, end))

    @patch('organizations.serializers.record_device_lifecycle_event')
    def test_wizard_preserves_explicit_custom_device_window(self, _record_event):
        payload = self._wizard_payload()
        payload['devices'][0].update({
            'start_date': (self.today + timedelta(days=60)).isoformat(),
            'end_date': (self.today + timedelta(days=120)).isoformat(),
        })
        serializer = SubscriptionWizardSerializer(data=payload)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        contract = serializer.save()
        link = contract.subscription_devices.get()

        self.assertEqual(link.start_date, self.today + timedelta(days=60))
        self.assertEqual(link.end_date, self.today + timedelta(days=120))

    def test_device_serializer_defaults_assignment_to_full_contract_window(self):
        contract = Subscription.objects.create(
            contract_number='PRS-CONTRACT-DEVICE-DEFAULT',
            customer_type='personal',
            user=self.user,
            start_date=self.today - timedelta(days=5),
            end_date=self.today + timedelta(days=60),
        )
        from organizations.serializers import SubscriptionDeviceSerializer
        serializer = SubscriptionDeviceSerializer(data={
            'subscription': contract.pk,
            'device': self.device.pk,
        })
        self.assertTrue(serializer.is_valid(), serializer.errors)
        link = serializer.save()

        self.assertEqual(link.start_date, contract.start_date)
        self.assertEqual(link.end_date, contract.end_date)

    def test_device_cannot_be_attached_to_an_expired_contract(self):
        contract = Subscription.objects.create(
            contract_number='PRS-CONTRACT-DEVICE-EXPIRED',
            customer_type='personal',
            user=self.user,
            start_date=self.today - timedelta(days=90),
            end_date=self.today - timedelta(days=1),
        )
        from organizations.serializers import SubscriptionDeviceSerializer
        serializer = SubscriptionDeviceSerializer(data={
            'subscription': contract.pk,
            'device': self.device.pk,
        })
        self.assertFalse(serializer.is_valid())
        self.assertIn('subscription', serializer.errors)

    def _create_contract_with_link(self, inherits_contract_dates, start_offset=-10, end_offset=40):
        contract = Subscription.objects.create(
            contract_number=f'PRS-DATE-MODIFY-{inherits_contract_dates}-{start_offset}-{end_offset}',
            customer_type='personal',
            user=self.user,
            start_date=self.today + timedelta(days=start_offset),
            end_date=self.today + timedelta(days=end_offset),
        )
        device = Device.objects.create(
            imei=f'86000000001{abs(start_offset):04d}',
            management_status='installed',
        )
        link = SubscriptionDevice.objects.create(
            subscription=contract,
            device=device,
            start_date=contract.start_date if inherits_contract_dates else self.today,
            end_date=contract.end_date if inherits_contract_dates else self.today + timedelta(days=10),
        )
        return contract, link

    def _modify(self, contract, new_start, new_end):
        client = APIClient()
        client.force_authenticate(user=self.admin)
        return client.post(
            f'/api/subscriptions/{contract.pk}/modify/',
            {
                'contract_changes': {
                    'start_date': new_start.isoformat(),
                    'end_date': new_end.isoformat(),
                },
                'payment_changes': [],
                'add_devices': [],
                'remove_device_ids': [],
            },
            format='json',
        )

    def test_renewal_extends_only_device_windows_matching_old_contract_window(self):
        contract, inherited_link = self._create_contract_with_link(True)
        custom_device = Device.objects.create(
            imei='860000000019993',
            management_status='installed',
        )
        custom_link = SubscriptionDevice.objects.create(
            subscription=contract,
            device=custom_device,
            start_date=self.today,
            end_date=self.today + timedelta(days=10),
        )
        new_end = self.today + timedelta(days=80)
        client = APIClient()
        client.force_authenticate(user=self.admin)

        response = client.post(
            f'/api/subscriptions/{contract.pk}/renew/',
            {'new_end_date': new_end.isoformat()},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        inherited_link.refresh_from_db()
        custom_link.refresh_from_db()
        self.assertEqual(inherited_link.end_date, new_end)
        self.assertEqual(custom_link.end_date, self.today + timedelta(days=10))

    def test_contract_edit_updates_inherited_device_dates_and_records_history(self):
        contract, link = self._create_contract_with_link(True)
        new_start = self.today - timedelta(days=20)
        # Editing may correct/shorten a period, but extensions belong to renewal.
        new_end = self.today + timedelta(days=30)

        response = self._modify(contract, new_start, new_end)

        self.assertEqual(response.status_code, 200, response.data)
        link.refresh_from_db()
        contract.refresh_from_db()
        self.assertEqual((link.start_date, link.end_date), (new_start, new_end))
        self.assertEqual((contract.start_date, contract.end_date), (new_start, new_end))
        from organizations.models import SubscriptionOperationChange
        self.assertEqual(
            SubscriptionOperationChange.objects.filter(
                operation__subscription=contract,
                entity_type='SubscriptionDevice',
            ).count(),
            2,
        )

    def test_contract_edit_records_effective_status_change_from_active_to_pending(self):
        contract, _link = self._create_contract_with_link(
            True, start_offset=-10, end_offset=40
        )
        self.assertEqual(contract.computed_status, 'active')
        new_start = self.today + timedelta(days=5)
        new_end = self.today + timedelta(days=30)

        response = self._modify(contract, new_start, new_end)

        self.assertEqual(response.status_code, 200, response.data)
        operation = contract.operations.get(operation_type='modify')
        self.assertEqual(operation.old_status, 'active')
        self.assertEqual(operation.new_status, 'pending')
        contract.refresh_from_db()
        self.assertEqual(contract.computed_status, 'pending')

    def test_contract_edit_records_effective_status_change_from_active_to_expired(self):
        contract, _link = self._create_contract_with_link(
            True, start_offset=-10, end_offset=40
        )
        self.assertEqual(contract.computed_status, 'active')
        new_start = self.today - timedelta(days=10)
        new_end = self.today - timedelta(days=1)

        response = self._modify(contract, new_start, new_end)

        self.assertEqual(response.status_code, 200, response.data)
        operation = contract.operations.get(operation_type='modify')
        self.assertEqual(operation.old_status, 'active')
        self.assertEqual(operation.new_status, 'expired')
        contract.refresh_from_db()
        self.assertEqual(contract.computed_status, 'expired')

    def test_contract_edit_preserves_custom_device_dates(self):
        contract, link = self._create_contract_with_link(False)
        custom_dates = (link.start_date, link.end_date)
        new_start = self.today - timedelta(days=20)
        # Keep this as a non-extension edit; extension is covered by renew tests.
        new_end = self.today + timedelta(days=30)

        response = self._modify(contract, new_start, new_end)

        self.assertEqual(response.status_code, 200, response.data)
        link.refresh_from_db()
        self.assertEqual((link.start_date, link.end_date), custom_dates)

    def test_contract_edit_rejects_new_window_excluding_custom_device_dates(self):
        contract, link = self._create_contract_with_link(False)
        original_dates = (contract.start_date, contract.end_date, link.start_date, link.end_date)
        new_start = self.today + timedelta(days=2)
        new_end = self.today + timedelta(days=5)

        response = self._modify(contract, new_start, new_end)

        self.assertEqual(response.status_code, 400, response.data)
        contract.refresh_from_db()
        link.refresh_from_db()
        self.assertEqual(
            (contract.start_date, contract.end_date, link.start_date, link.end_date),
            original_dates,
        )


class BranchSettingsApiTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name='Branch Settings Organization',
            code='BRANCH-SETTINGS-ORG',
        )
        self.other_organization = Organization.objects.create(
            name='Other Branch Settings Organization',
            code='BRANCH-SETTINGS-OTHER',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Settings Branch',
            code='SETTINGS-BR-01',
            phone='02111111111',
            address='نشانی شعبه',
        )
        self.site_admin = User.objects.create_user(
            username='branch_settings_admin',
            password='test-password',
            role='site_admin',
            account_type='admin',
            is_staff=True,
            is_superuser=True,
        )
        self.company_manager = User.objects.create_user(
            username='branch_settings_manager',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=self.organization,
        )
        self.other_manager = User.objects.create_user(
            username='branch_settings_other_manager',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=self.other_organization,
        )
        self.branch_manager = User.objects.create_user(
            username='branch_settings_branch_manager',
            password='test-password',
            role='branch_manager',
            account_type='organization',
            organization=self.organization,
            branch=self.branch,
            first_name='مدیر',
            last_name='شعبه',
        )
        self.client = APIClient()

    def test_company_manager_can_create_branch_without_submitting_organization(self):
        self.client.force_authenticate(user=self.company_manager)
        response = self.client.post(
            '/api/branches/',
            {
                'name': 'New Company Branch',
                'code': 'NEW-COMPANY-BR',
                'phone': '02122222222',
                'address': 'نشانی شعبه جدید',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        branch = Branch.objects.get(pk=response.data['id'])
        self.assertEqual(branch.organization_id, self.organization.pk)
        self.assertEqual(branch.name, 'New Company Branch')

    def test_site_admin_must_select_organization_when_creating_branch(self):
        self.client.force_authenticate(user=self.site_admin)
        response = self.client.post(
            '/api/branches/',
            {'name': 'Missing Organization', 'code': 'MISSING-ORG'},
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('organization', response.data)

    def test_site_admin_can_create_branch_for_selected_organization(self):
        self.client.force_authenticate(user=self.site_admin)
        response = self.client.post(
            '/api/branches/',
            {
                'organization': self.other_organization.pk,
                'name': 'Admin Created Branch',
                'code': 'ADMIN-CREATED-BR',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(
            Branch.objects.get(pk=response.data['id']).organization_id,
            self.other_organization.pk,
        )

    def test_site_admin_cannot_create_branch_under_archived_organization(self):
        self.other_organization.status = 'archived'
        self.other_organization.save(update_fields=['status'])
        self.client.force_authenticate(user=self.site_admin)

        response = self.client.post(
            '/api/branches/',
            {
                'organization': self.other_organization.pk,
                'name': 'Branch Under Archived Company',
                'code': 'ARCHIVED-PARENT-BRANCH',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(
            Branch.objects.filter(code='ARCHIVED-PARENT-BRANCH').exists()
        )

    def test_branch_list_and_detail_return_real_active_manager_name(self):
        expected_name = self.branch_manager.full_name
        self.client.force_authenticate(user=self.company_manager)

        list_response = self.client.get('/api/branches/')
        self.assertEqual(list_response.status_code, 200, list_response.data)
        list_items = (
            list_response.data.get('results', [])
            if isinstance(list_response.data, dict)
            else list_response.data
        )
        listed_branch = next(
            item for item in list_items
            if item['id'] == self.branch.pk
        )
        self.assertEqual(listed_branch['manager_name'], expected_name)

        detail_response = self.client.get(f'/api/branches/{self.branch.pk}/')
        self.assertEqual(detail_response.status_code, 200, detail_response.data)
        self.assertEqual(detail_response.data['manager_name'], expected_name)

    def test_company_manager_can_edit_own_branch_but_cannot_access_foreign_branch(self):
        self.client.force_authenticate(user=self.company_manager)
        response = self.client.patch(
            f'/api/branches/{self.branch.pk}/',
            {'phone': '02133333333', 'address': 'نشانی ویرایش‌شده'},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.branch.refresh_from_db()
        self.assertEqual(self.branch.phone, '02133333333')
        self.assertEqual(self.branch.address, 'نشانی ویرایش‌شده')

        foreign_branch = Branch.objects.create(
            organization=self.other_organization,
            name='Foreign Branch',
            code='FOREIGN-BR',
        )
        denied = self.client.patch(
            f'/api/branches/{foreign_branch.pk}/',
            {'name': 'Unauthorized Change'},
            format='json',
        )
        self.assertEqual(denied.status_code, 404)
        foreign_branch.refresh_from_db()
        self.assertEqual(foreign_branch.name, 'Foreign Branch')

    def test_branch_manager_cannot_edit_branch_settings(self):
        self.client.force_authenticate(user=self.branch_manager)
        response = self.client.patch(
            f'/api/branches/{self.branch.pk}/',
            {'phone': '02199999999'},
            format='json',
        )

        self.assertEqual(response.status_code, 403, response.data)
        self.branch.refresh_from_db()
        self.assertEqual(self.branch.phone, '02111111111')


class ArchiveOnlyCompanyAndBranchDeletionTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name='Archive Only Organization',
            code='ARCHIVE-ONLY-ORG',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Archive Only Branch',
            code='ARCHIVE-ONLY-BRANCH',
        )
        self.site_admin = User.objects.create_user(
            username='archive-only-site-admin',
            password='test-password-123',
            role='site_admin',
            account_type='admin',
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.site_admin)

    def test_company_delete_endpoint_is_disabled_and_explicit_archive_remains_available(self):
        response = self.client.delete(f'/api/organizations/{self.organization.pk}/')
        self.assertEqual(response.status_code, 405, response.data)
        self.assertTrue(Organization.objects.filter(pk=self.organization.pk).exists())

        archive_response = self.client.post(f'/api/organizations/{self.organization.pk}/archive/')
        self.assertEqual(archive_response.status_code, 200, archive_response.data)
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.status, 'archived')

    def test_archived_company_is_read_only_until_restored(self):
        archived = self.client.post(
            f'/api/organizations/{self.organization.pk}/archive/'
        )
        self.assertEqual(archived.status_code, 200, archived.data)

        response = self.client.patch(
            f'/api/organizations/{self.organization.pk}/',
            {'name': 'Should Not Change'},
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.name, 'Archive Only Organization')

    def test_company_and_branch_model_and_queryset_hard_delete_are_blocked(self):
        with self.assertRaises(DjangoValidationError):
            self.organization.delete()
        with self.assertRaises(DjangoValidationError):
            Organization.objects.filter(pk=self.organization.pk).delete()
        with self.assertRaises(DjangoValidationError):
            self.branch.delete()
        with self.assertRaises(DjangoValidationError):
            Branch.objects.filter(pk=self.branch.pk).delete()

        self.assertTrue(Organization.objects.filter(pk=self.organization.pk).exists())
        self.assertTrue(Branch.objects.filter(pk=self.branch.pk).exists())

    def test_branch_delete_endpoint_is_disabled_even_for_empty_branch(self):
        response = self.client.delete(f'/api/branches/{self.branch.pk}/')
        self.assertEqual(response.status_code, 405, response.data)
        self.assertTrue(Branch.objects.filter(pk=self.branch.pk).exists())


class ArchiveOnlyContractHistoryTests(TestCase):
    def setUp(self):
        today = timezone.localdate()
        self.organization = Organization.objects.create(
            name='Archive Only Contract Organization',
            code='ARCHIVE-CONTRACT-ORG',
        )
        self.subscription = Subscription.objects.create(
            contract_number='ARCHIVE-CONTRACT-001',
            customer_type='organization',
            organization=self.organization,
            start_date=today,
            end_date=today + timedelta(days=30),
            price=1000,
        )
        self.operation = SubscriptionOperation.objects.create(
            subscription=self.subscription,
            operation_type='create',
        )
        self.change = SubscriptionOperationChange.objects.create(
            operation=self.operation,
            entity_type='Organization',
            field_name='name',
            old_value='Old name',
            new_value='New name',
        )
        self.device = Device.objects.create(imei='987654321099901')
        self.link = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=self.device,
            start_date=today,
            end_date=today + timedelta(days=30),
        )
        self.payment = SubscriptionPayment.objects.create(
            subscription=self.subscription,
            amount=1000,
            received_at=today,
        )
        self.plan = SubscriptionInstallmentPlan.objects.create(
            subscription=self.subscription,
            version=1,
            scheduled_amount=1000,
            installment_count=1,
            interval_months=1,
            calculation_mode='equal',
        )
        self.installment = SubscriptionInstallment.objects.create(
            plan=self.plan,
            number=1,
            amount=1000,
            due_date=today + timedelta(days=30),
        )
        self.allocation = SubscriptionPaymentAllocation.objects.create(
            payment=self.payment,
            installment=self.installment,
            allocation_type='installment',
            amount=1000,
        )

    def test_every_contract_and_organization_model_is_archive_only_and_protects_relations(self):
        models_to_check = (
            Organization,
            Branch,
            Subscription,
            SubscriptionOperation,
            SubscriptionOperationChange,
            SubscriptionDevice,
            SubscriptionPayment,
            SubscriptionInstallmentPlan,
            SubscriptionInstallment,
            SubscriptionPaymentAllocation,
        )
        for model in models_to_check:
            with self.subTest(model=model.__name__):
                self.assertTrue(issubclass(model, ArchiveOnlyModel))
                for field in model._meta.fields:
                    if field.is_relation and field.remote_field is not None:
                        with self.subTest(field=field.name):
                            self.assertIs(field.remote_field.on_delete, PROTECT)

    def test_contract_and_financial_history_models_reject_instance_and_queryset_delete(self):
        records = (
            self.subscription,
            self.operation,
            self.change,
            self.link,
            self.payment,
            self.plan,
            self.installment,
            self.allocation,
        )
        for record in records:
            with self.subTest(model=record.__class__.__name__, method='instance'):
                with self.assertRaises(DjangoValidationError):
                    record.delete()
            with self.subTest(model=record.__class__.__name__, method='queryset'):
                with self.assertRaises(DjangoValidationError):
                    record.__class__.objects.filter(pk=record.pk).delete()

        self.assertTrue(Subscription.objects.filter(pk=self.subscription.pk).exists())
        self.assertTrue(SubscriptionOperation.objects.filter(pk=self.operation.pk).exists())
        self.assertTrue(SubscriptionOperationChange.objects.filter(pk=self.change.pk).exists())
        self.assertTrue(SubscriptionDevice.objects.filter(pk=self.link.pk).exists())
        self.assertTrue(SubscriptionPayment.objects.filter(pk=self.payment.pk).exists())
        self.assertTrue(SubscriptionInstallmentPlan.objects.filter(pk=self.plan.pk).exists())
        self.assertTrue(SubscriptionInstallment.objects.filter(pk=self.installment.pk).exists())
        self.assertTrue(SubscriptionPaymentAllocation.objects.filter(pk=self.allocation.pk).exists())
