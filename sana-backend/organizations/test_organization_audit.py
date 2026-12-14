from datetime import timedelta

from django.contrib import admin as django_admin
from django.core.exceptions import ValidationError as DjangoValidationError
from django.test import RequestFactory
from django.utils import timezone
from django.db.models import Sum
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.admin import UserAdmin
from accounts.models import User
from fleet.models import Device
from organizations.models import (
    Branch, Organization, OrganizationAuditEvent, Subscription,
    SubscriptionOperation, SubscriptionPayment, SubscriptionPaymentAllocation,
    SubscriptionPaymentReversal, SubscriptionPaymentReversalAllocation,
)
from organizations.financial import create_installment_plan, installment_remaining_amount, payment_unallocated_amount


class OrganizationAuditHistoryAPITests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username='audit-site-admin',
            password='test-password-123',
            role='site_admin',
            account_type='admin',
            is_staff=True,
            is_superuser=True,
        )
        self.client.force_authenticate(self.admin)

    def _history_items(self, response):
        if isinstance(response.data, dict) and 'results' in response.data:
            return response.data['results']
        return response.data


    def test_legacy_inactive_company_is_exposed_and_restored_as_suspended(self):
        visible_legacy = Organization.objects.create(
            name='شرکت قدیمی غیرفعال',
            code='AUDIT-LEGACY-INACTIVE-VISIBLE',
        )
        # Simulate a row written by an older application version; normal model
        # saves in the current version already normalize this legacy value.
        Organization.objects.filter(pk=visible_legacy.pk).update(status='inactive')
        detail = self.client.get(f'/api/organizations/{visible_legacy.pk}/')
        self.assertEqual(detail.status_code, status.HTTP_200_OK, detail.data)
        self.assertEqual(detail.data['status'], 'suspended')
        normalized = self.client.patch(
            f'/api/organizations/{visible_legacy.pk}/',
            {'phone': '02100000000'},
            format='json',
        )
        self.assertEqual(normalized.status_code, status.HTTP_200_OK, normalized.data)
        visible_legacy.refresh_from_db()
        self.assertEqual(visible_legacy.status, 'suspended')

        archived_legacy = Organization.objects.create(
            name='شرکت قدیمی بایگانی‌شده',
            code='AUDIT-LEGACY-INACTIVE-ARCHIVED',
            status='archived',
            archived_from_status='inactive',
            archived_at=timezone.now(),
        )
        restored = self.client.post(
            f'/api/organizations/{archived_legacy.pk}/restore/',
            {'reason': 'بازیابی سابقه قدیمی'},
            format='json',
        )
        self.assertEqual(restored.status_code, status.HTTP_200_OK, restored.data)
        self.assertEqual(restored.data['status'], 'suspended')

    def test_company_create_suspend_archive_restore_are_recorded_in_order(self):
        created = self.client.post('/api/organizations/', {
            'name': 'شرکت تاریخچه',
            'code': 'AUDIT-ORG-001',
            'status': 'active',
        }, format='json')
        self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.data)
        organization_id = created.data['id']

        suspended = self.client.patch(
            f'/api/organizations/{organization_id}/',
            {'status': 'suspended', 'reason': 'توقف موقت فعالیت'},
            format='json',
        )
        self.assertEqual(suspended.status_code, status.HTTP_200_OK, suspended.data)

        archived = self.client.post(
            f'/api/organizations/{organization_id}/archive/',
            {'reason': 'پایان همکاری'},
            format='json',
        )
        self.assertEqual(archived.status_code, status.HTTP_200_OK, archived.data)

        restored = self.client.post(
            f'/api/organizations/{organization_id}/restore/',
            {'reason': 'رفع مانع همکاری'},
            format='json',
        )
        self.assertEqual(restored.status_code, status.HTTP_200_OK, restored.data)
        self.assertEqual(restored.data['status'], 'suspended')

        history = self.client.get(f'/api/organizations/{organization_id}/history/')
        self.assertEqual(history.status_code, status.HTTP_200_OK, history.data)
        self.assertEqual(
            [item['event_type'] for item in self._history_items(history)],
            ['restored', 'archived', 'suspended', 'created'],
        )
        self.assertTrue(all(item['actor'] == self.admin.pk for item in self._history_items(history)))
        self.assertEqual(self._history_items(history)[0]['reason'], 'رفع مانع همکاری')
        self.assertEqual(
            self._history_items(history)[2]['changes']['status'],
            {'old': 'active', 'new': 'suspended'},
        )

    def test_branch_create_update_archive_restore_are_in_company_history(self):
        organization = Organization.objects.create(
            name='شرکت دارای شعبه',
            code='AUDIT-BRANCH-ORG',
        )
        created = self.client.post('/api/branches/', {
            'organization': organization.pk,
            'name': 'شعبه تاریخچه',
            'code': 'AUDIT-BRANCH-001',
            'status': 'active',
        }, format='json')
        self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.data)
        branch_id = created.data['id']

        updated = self.client.patch(
            f'/api/branches/{branch_id}/',
            {'name': 'شعبه ویرایش‌شده'},
            format='json',
        )
        self.assertEqual(updated.status_code, status.HTTP_200_OK, updated.data)

        archived = self.client.post(
            f'/api/branches/{branch_id}/archive/',
            {'reason': 'تعطیلی شعبه'},
            format='json',
        )
        self.assertEqual(archived.status_code, status.HTTP_200_OK, archived.data)

        restored = self.client.post(
            f'/api/branches/{branch_id}/restore/',
            {'reason': 'بازگشایی شعبه'},
            format='json',
        )
        self.assertEqual(restored.status_code, status.HTTP_200_OK, restored.data)

        history = self.client.get(f'/api/organizations/{organization.pk}/history/')
        self.assertEqual(history.status_code, status.HTTP_200_OK, history.data)
        branch_events = [item for item in self._history_items(history) if item['entity_type'] == 'branch']
        self.assertEqual(
            [item['event_type'] for item in branch_events],
            ['restored', 'archived', 'updated', 'created'],
        )
        self.assertEqual(branch_events[2]['changes']['name'], {
            'old': 'شعبه تاریخچه',
            'new': 'شعبه ویرایش‌شده',
        })

        branch_history = self.client.get(f'/api/branches/{branch_id}/history/')
        self.assertEqual(branch_history.status_code, status.HTTP_200_OK, branch_history.data)
        self.assertEqual(len(self._history_items(branch_history)), 4)


    def test_user_branch_assignment_is_recorded_for_old_and_new_branch(self):
        from accounts.models import User

        organization = Organization.objects.create(
            name='شرکت انتساب کاربران',
            code='AUDIT-USER-ORG',
        )
        old_branch = Branch.objects.create(
            organization=organization,
            name='شعبه قدیمی',
            code='AUDIT-USER-BRANCH-OLD',
        )
        new_branch = Branch.objects.create(
            organization=organization,
            name='شعبه جدید',
            code='AUDIT-USER-BRANCH-NEW',
        )
        manager = User.objects.create_user(
            username='audit-branch-manager',
            password='test-password-123',
            role='branch_manager',
            account_type='organization',
            organization=organization,
            branch=old_branch,
        )

        response = self.client.patch(
            f'/api/users/{manager.pk}/',
            {'branch': new_branch.pk},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

        old_history = self.client.get(f'/api/branches/{old_branch.pk}/history/')
        new_history = self.client.get(f'/api/branches/{new_branch.pk}/history/')
        self.assertEqual(old_history.status_code, status.HTTP_200_OK)
        self.assertEqual(new_history.status_code, status.HTTP_200_OK)
        self.assertEqual(self._history_items(old_history)[-1]['event_type'], 'assignment_changed')
        self.assertEqual(self._history_items(new_history)[-1]['event_type'], 'assignment_changed')
        self.assertEqual(
            self._history_items(new_history)[-1]['changes']['user']['new']['branch_id'],
            new_branch.pk,
        )


    def test_archived_company_contract_is_read_only_for_renewal_device_and_payment_mutations(self):
        organization = Organization.objects.create(
            name='شرکت بایگانی قرارداد',
            code='AUDIT-ARCHIVED-CONTRACT-ORG',
        )
        today = timezone.localdate()
        subscription = Subscription.objects.create(
            contract_number='AUDIT-ARCHIVED-CONTRACT-001',
            customer_type='organization',
            organization=organization,
            start_date=today,
            end_date=today + timedelta(days=30),
            price=1000000,
            status='active',
        )

        archived = self.client.post(
            f'/api/organizations/{organization.pk}/archive/',
            {'reason': 'آزمون محدودیت شرکت بایگانی‌شده'},
            format='json',
        )
        self.assertEqual(archived.status_code, status.HTTP_200_OK, archived.data)

        renewal = self.client.post(
            f'/api/subscriptions/{subscription.pk}/renew/',
            {'new_end_date': (today + timedelta(days=60)).isoformat()},
            format='json',
        )
        self.assertEqual(renewal.status_code, status.HTTP_409_CONFLICT, renewal.data)

        modification = self.client.post(
            f'/api/subscriptions/{subscription.pk}/modify/',
            {},
            format='json',
        )
        self.assertEqual(modification.status_code, status.HTTP_409_CONFLICT, modification.data)

        payment = self.client.post('/api/subscription-payments/', {
            'subscription': subscription.pk,
            'amount': 100000,
            'payment_date': today.isoformat(),
            'description': 'نباید ثبت شود',
        }, format='json')
        self.assertEqual(payment.status_code, status.HTTP_409_CONFLICT, payment.data)

        device = Device.objects.create(imei='998877665544332')
        device_link = self.client.post('/api/subscription-devices/', {
            'subscription': subscription.pk,
            'device': device.pk,
            'start_date': today.isoformat(),
            'end_date': (today + timedelta(days=30)).isoformat(),
        }, format='json')
        self.assertEqual(device_link.status_code, status.HTTP_409_CONFLICT, device_link.data)

        self.assertFalse(subscription.payments.exists())
        self.assertFalse(subscription.subscription_devices.exists())


    def test_partial_reversal_reopens_only_the_reversed_installment_balance(self):
        organization = Organization.objects.create(
            name='شرکت برگشت پرداخت',
            code='AUDIT-PAYMENT-REVERSAL-ORG',
        )
        today = timezone.localdate()
        subscription = Subscription.objects.create(
            contract_number='AUDIT-PAYMENT-REVERSAL-001',
            customer_type='organization',
            organization=organization,
            start_date=today,
            end_date=today + timedelta(days=30),
            price=1000,
            status='active',
        )
        plan = create_installment_plan(subscription, {
            'scheduled_amount': 1000,
            'installment_count': 1,
            'interval_months': 1,
            'calculation_mode': 'equal',
            'first_due_date': today,
        }, created_by=self.admin)
        installment = plan.installments.get(number=1)

        receipt = self.client.post('/api/subscription-payments/', {
            'subscription': subscription.pk,
            'amount': 1000,
            'payment_date': today.isoformat(),
            'description': 'دریافت اصلی',
        }, format='json')
        self.assertEqual(receipt.status_code, status.HTTP_201_CREATED, receipt.data)
        payment_id = receipt.data['id']
        payment = subscription.payments.get(pk=payment_id)
        self.assertEqual(installment_remaining_amount(installment), 0)

        reversed_response = self.client.post(
            f'/api/subscription-payments/{payment_id}/reverse/',
            {'amount': 300, 'reason': 'اصلاح دریافت اشتباه'},
            format='json',
        )
        self.assertEqual(
            reversed_response.status_code,
            status.HTTP_200_OK,
            reversed_response.data,
        )

        payment.refresh_from_db()
        installment.refresh_from_db()
        self.assertEqual(payment.amount, 1000)
        self.assertEqual(payment.reversals.aggregate(total=Sum('amount'))['total'], 300)
        self.assertEqual(installment_remaining_amount(installment), 300)
        self.assertEqual(payment_unallocated_amount(payment), 0)
        self.assertEqual(reversed_response.data['reversals'][0]['reason'], 'اصلاح دریافت اشتباه')
        self.assertEqual(
            reversed_response.data['reversals'][0]['allocation_reversals'][0]['amount'],
            '300',
        )
        self.assertTrue(
            SubscriptionOperation.objects.filter(
                subscription=subscription,
                operation_type='payment_reversal',
            ).exists()
        )
        company_history = self.client.get(f'/api/organizations/{organization.pk}/history/')
        self.assertEqual(company_history.status_code, status.HTTP_200_OK)
        self.assertTrue(any(
            item['event_type'] == 'payment_reversal'
            and item['entity_type'] == 'payment'
            for item in self._history_items(company_history)
        ))

        reversal = payment.reversals.get()
        with self.assertRaises(DjangoValidationError):
            reversal.reason = 'تغییر غیرمجاز'
            reversal.save()
        with self.assertRaises(DjangoValidationError):
            SubscriptionPaymentReversal.objects.filter(pk=reversal.pk).update(
                reason='تغییر غیرمجاز'
            )

    def test_reversal_reduces_unallocated_customer_credit_without_rewriting_receipt(self):
        organization = Organization.objects.create(
            name='شرکت اعتبار برگشتی',
            code='AUDIT-CREDIT-REVERSAL-ORG',
        )
        today = timezone.localdate()
        subscription = Subscription.objects.create(
            contract_number='AUDIT-CREDIT-REVERSAL-001',
            customer_type='organization',
            organization=organization,
            start_date=today,
            end_date=today + timedelta(days=30),
            price=1000,
            status='active',
        )
        receipt = self.client.post('/api/subscription-payments/', {
            'subscription': subscription.pk,
            'amount': 500,
            'payment_date': today.isoformat(),
            'allocation_mode': 'credit',
            'description': 'اعتبار مشتری',
        }, format='json')
        self.assertEqual(receipt.status_code, status.HTTP_201_CREATED, receipt.data)
        payment_id = receipt.data['id']

        reversed_response = self.client.post(
            f'/api/subscription-payments/{payment_id}/reverse/',
            {'amount': 200, 'reason': 'برگشت بخشی از اعتبار'},
            format='json',
        )
        self.assertEqual(
            reversed_response.status_code,
            status.HTTP_200_OK,
            reversed_response.data,
        )
        payment = subscription.payments.get(pk=payment_id)
        self.assertEqual(payment.amount, 500)
        self.assertEqual(payment_unallocated_amount(payment), 300)
        self.assertEqual(reversed_response.data['unallocated_amount'], '300')
        self.assertEqual(reversed_response.data['reversals'][0]['allocation_reversals'], [])


    def test_company_manager_can_view_finance_but_cannot_mutate_contract_or_payments(self):
        organization = Organization.objects.create(
            name='شرکت دسترسی مالی',
            code='AUDIT-FINANCE-READONLY-ORG',
        )
        today = timezone.localdate()
        subscription = Subscription.objects.create(
            contract_number='AUDIT-FINANCE-READONLY-001',
            customer_type='organization',
            organization=organization,
            start_date=today,
            end_date=today + timedelta(days=30),
            price=1000,
            status='active',
        )
        manager = User.objects.create_user(
            username='audit-finance-readonly-manager',
            password='test-password-123',
            role='main_user',
            account_type='organization',
            organization=organization,
        )
        self.client.force_authenticate(manager)

        visible_payments = self.client.get(
            '/api/subscription-payments/',
            {'subscription': subscription.pk},
        )
        self.assertEqual(visible_payments.status_code, status.HTTP_200_OK)

        renewal = self.client.post(
            f'/api/subscriptions/{subscription.pk}/renew/',
            {'new_end_date': (today + timedelta(days=60)).isoformat()},
            format='json',
        )
        self.assertEqual(renewal.status_code, status.HTTP_403_FORBIDDEN)

        modification = self.client.post(
            f'/api/subscriptions/{subscription.pk}/modify/',
            {},
            format='json',
        )
        self.assertEqual(modification.status_code, status.HTTP_403_FORBIDDEN)

        payment = self.client.post('/api/subscription-payments/', {
            'subscription': subscription.pk,
            'amount': 100,
            'payment_date': today.isoformat(),
        }, format='json')
        self.assertEqual(payment.status_code, status.HTTP_403_FORBIDDEN)


    def test_django_user_admin_records_user_creation_and_profile_changes(self):
        organization = Organization.objects.create(
            name='شرکت تاریخچه مدیریت کاربران',
            code='AUDIT-ADMIN-USER-ORG',
        )
        request = RequestFactory().post('/admin/accounts/user/add/')
        request.user = self.admin
        model_admin = UserAdmin(User, django_admin.site)
        manager = User(
            username='audit-admin-created-manager',
            role='main_user',
            account_type='organization',
            organization=organization,
            first_name='مدیر',
            last_name='اولیه',
        )
        manager.set_password('test-password-123')
        model_admin.save_model(request, manager, None, False)

        created_event = OrganizationAuditEvent.objects.get(
            organization=organization,
            entity_type='organization',
            entity_id=organization.pk,
            event_type='assignment_changed',
            actor=self.admin,
        )
        self.assertEqual(
            created_event.changes['user']['new']['username'],
            manager.username,
        )

        manager.first_name = 'نام اصلاح‌شده'
        model_admin.save_model(request, manager, None, True)
        updated_event = OrganizationAuditEvent.objects.filter(
            organization=organization,
            entity_type='organization',
            entity_id=organization.pk,
            event_type='updated',
            actor=self.admin,
        ).latest('created_at')
        self.assertEqual(updated_event.changes['user']['old']['first_name'], 'مدیر')
        self.assertEqual(updated_event.changes['user']['new']['first_name'], 'نام اصلاح‌شده')


    def test_users_of_archived_companies_are_read_only_and_cannot_be_restored(self):
        organization = Organization.objects.create(
            name='شرکت کاربران بایگانی',
            code='AUDIT-ARCHIVED-USERS-ORG',
        )
        manager = User.objects.create_user(
            username='audit-archived-company-manager',
            password='test-password-123',
            role='main_user',
            account_type='organization',
            organization=organization,
        )
        archived_user = self.client.post(
            f'/api/users/{manager.pk}/archive/',
            {'reason': 'آماده‌سازی آزمون'},
            format='json',
        )
        self.assertEqual(archived_user.status_code, status.HTTP_200_OK, archived_user.data)
        active_user = User.objects.create_user(
            username='audit-active-company-manager',
            password='test-password-123',
            role='main_user',
            account_type='organization',
            organization=organization,
        )

        archived_company = self.client.post(
            f'/api/organizations/{organization.pk}/archive/',
            {'reason': 'آزمون فقط مشاهده'},
            format='json',
        )
        self.assertEqual(archived_company.status_code, status.HTTP_200_OK, archived_company.data)

        update = self.client.patch(
            f'/api/users/{active_user.pk}/',
            {'first_name': 'تغییر غیرمجاز'},
            format='json',
        )
        self.assertEqual(update.status_code, status.HTTP_400_BAD_REQUEST)

        restore = self.client.post(
            f'/api/users/{manager.pk}/restore/',
            {},
            format='json',
        )
        self.assertEqual(restore.status_code, status.HTTP_400_BAD_REQUEST)

        manager.refresh_from_db()
        active_user.refresh_from_db()
        self.assertIsNotNone(manager.archived_at)
        self.assertFalse(manager.is_active)
        self.assertEqual(active_user.first_name, '')

    def test_audit_events_cannot_be_updated_or_deleted(self):
        organization = Organization.objects.create(
            name='شرکت سوابق ثابت',
            code='AUDIT-IMMUTABLE-ORG',
        )
        event = OrganizationAuditEvent.objects.create(
            organization=organization,
            entity_type='organization',
            entity_id=organization.pk,
            entity_label=organization.name,
            event_type='created',
            actor=self.admin,
            changes={'name': {'old': None, 'new': organization.name}},
        )

        with self.assertRaises(DjangoValidationError):
            event.reason = 'تغییر غیرمجاز'
            event.save()

        with self.assertRaises(DjangoValidationError):
            OrganizationAuditEvent.objects.filter(pk=event.pk).update(reason='تغییر غیرمجاز')

        event.reason = 'تغییر گروهی غیرمجاز'
        with self.assertRaises(DjangoValidationError):
            OrganizationAuditEvent.objects.bulk_update([event], ['reason'])

        with self.assertRaises(DjangoValidationError):
            OrganizationAuditEvent.objects.bulk_create([OrganizationAuditEvent(
                organization=organization,
                entity_type='organization',
                entity_id=organization.pk,
                entity_label=organization.name,
                event_type='updated',
                actor=self.admin,
            )])

        with self.assertRaises(DjangoValidationError):
            event.delete()

        event.refresh_from_db()
        self.assertEqual(event.reason, '')

    def test_receipts_and_allocations_cannot_be_rewritten_through_models_or_querysets(self):
        organization = Organization.objects.create(
            name='شرکت حفاظت پرداخت',
            code='AUDIT-IMMUTABLE-RECEIPT-ORG',
        )
        today = timezone.localdate()
        subscription = Subscription.objects.create(
            contract_number='AUDIT-IMMUTABLE-RECEIPT-001',
            customer_type='organization',
            organization=organization,
            start_date=today,
            end_date=today + timedelta(days=30),
            price=1000,
            status='active',
        )
        payment = SubscriptionPayment.objects.create(
            subscription=subscription,
            amount=500,
            received_at=today,
            description='دریافت اولیه',
        )

        with self.assertRaises(DjangoValidationError):
            payment.amount = 400
            payment.save()
        with self.assertRaises(DjangoValidationError):
            SubscriptionPayment.objects.filter(pk=payment.pk).update(amount=400)

        allocation = SubscriptionPaymentAllocation.objects.create(
            payment=payment,
            allocation_type='contract_advance',
            amount=200,
        )
        with self.assertRaises(DjangoValidationError):
            allocation.amount = 100
            allocation.save()
        with self.assertRaises(DjangoValidationError):
            SubscriptionPaymentAllocation.objects.filter(pk=allocation.pk).update(amount=100)

        payment.refresh_from_db()
        allocation.refresh_from_db()
        self.assertEqual(payment.amount, 500)
        self.assertEqual(allocation.amount, 200)

    def test_all_financial_ledger_rows_reject_delete_bulk_update_and_bulk_create(self):
        organization = Organization.objects.create(
            name='شرکت حفاظت دفتر مالی',
            code='AUDIT-LEDGER-GUARD-ORG',
        )
        today = timezone.localdate()
        subscription = Subscription.objects.create(
            contract_number='AUDIT-LEDGER-GUARD-001',
            customer_type='organization',
            organization=organization,
            start_date=today,
            end_date=today + timedelta(days=30),
            price=1000,
            status='active',
        )
        payment = SubscriptionPayment.objects.create(
            subscription=subscription,
            amount=500,
            received_at=today,
            description='دریافت اولیه',
        )
        allocation = SubscriptionPaymentAllocation.objects.create(
            payment=payment,
            allocation_type='contract_advance',
            amount=200,
        )
        operation = SubscriptionOperation.objects.create(
            subscription=subscription,
            operation_type='payment_reversal',
            performed_by=self.admin,
            notes='آزمون برگشت',
        )
        reversal = SubscriptionPaymentReversal.objects.create(
            payment=payment,
            operation=operation,
            amount=100,
            reason='برگشت آزمایشی',
            performed_by=self.admin,
        )
        reversal_allocation = SubscriptionPaymentReversalAllocation.objects.create(
            reversal=reversal,
            allocation=allocation,
            amount=50,
        )

        ledger_rows = (
            (SubscriptionPayment, payment, 'amount', 450),
            (SubscriptionPaymentAllocation, allocation, 'amount', 150),
            (SubscriptionPaymentReversal, reversal, 'amount', 80),
            (SubscriptionPaymentReversalAllocation, reversal_allocation, 'amount', 30),
        )
        for model, instance, field_name, changed_value in ledger_rows:
            original_value = getattr(instance, field_name)

            with self.subTest(model=model.__name__, operation='instance delete'):
                with self.assertRaises(DjangoValidationError):
                    instance.delete()

            with self.subTest(model=model.__name__, operation='queryset delete'):
                with self.assertRaises(DjangoValidationError):
                    model.objects.filter(pk=instance.pk).delete()

            with self.subTest(model=model.__name__, operation='bulk update'):
                setattr(instance, field_name, changed_value)
                with self.assertRaises(DjangoValidationError):
                    model.objects.bulk_update([instance], [field_name])
                instance.refresh_from_db()
                self.assertEqual(getattr(instance, field_name), original_value)

            with self.subTest(model=model.__name__, operation='bulk create'):
                with self.assertRaises(DjangoValidationError):
                    model.objects.bulk_create([instance])

        self.assertEqual(SubscriptionPayment.objects.filter(pk=payment.pk).count(), 1)
        self.assertEqual(SubscriptionPaymentAllocation.objects.filter(pk=allocation.pk).count(), 1)
        self.assertEqual(SubscriptionPaymentReversal.objects.filter(pk=reversal.pk).count(), 1)
        self.assertEqual(
            SubscriptionPaymentReversalAllocation.objects.filter(pk=reversal_allocation.pk).count(),
            1,
        )

