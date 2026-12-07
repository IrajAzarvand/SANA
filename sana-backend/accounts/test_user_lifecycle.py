from django.core.exceptions import ValidationError as DjangoValidationError
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User, UserSession
from fleet.models import Vehicle
from organizations.models import Branch, Organization, Subscription


class UserLifecycleHardeningTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='lifecycle-site-admin',
            password='test-password-123',
            role='site_admin',
            account_type='admin',
        )
        self.client.force_authenticate(self.admin)
        self.today = timezone.localdate()

    def create_organization_contract(self, organization, number):
        return Subscription.objects.create(
            contract_number=number,
            customer_type='organization',
            organization=organization,
            start_date=self.today - timedelta(days=5),
            end_date=self.today + timedelta(days=30),
            status='active',
        )

    def archive(self, user):
        response = self.client.post(f'/api/users/{user.pk}/archive/', {}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        user.refresh_from_db()
        return response

    def test_restore_does_not_reactivate_user_when_branch_is_inactive(self):
        organization = Organization.objects.create(
            name='Lifecycle Branch Org',
            code='LIFECYCLE-BRANCH-ORG',
        )
        self.create_organization_contract(organization, 'LIFECYCLE-BRANCH-CONTRACT')
        branch = Branch.objects.create(
            organization=organization,
            name='Lifecycle Branch',
            code='LIFECYCLE-BRANCH',
        )
        target = User.objects.create_user(
            username='lifecycle-branch-user',
            password='test-password-123',
            role='branch_manager',
            account_type='organization',
            organization=organization,
            branch=branch,
        )
        self.archive(target)

        branch.status = 'inactive'
        branch.save(update_fields=['status'])
        restored = self.client.post(
            f'/api/users/{target.pk}/restore/', {}, format='json'
        )

        self.assertEqual(restored.status_code, 200, restored.data)
        target.refresh_from_db()
        self.assertIsNone(target.archived_at)
        self.assertFalse(target.is_active)
        self.assertFalse(target.is_organization_active)
        self.assertFalse(target.can_login)

        # Re-enabling the branch must not silently activate the user.
        branch.status = 'active'
        branch.save(update_fields=['status'])
        target.refresh_from_db()
        self.assertFalse(target.is_active)

    def test_restore_does_not_reactivate_user_when_organization_is_inactive(self):
        organization = Organization.objects.create(
            name='Lifecycle Inactive Org',
            code='LIFECYCLE-INACTIVE-ORG',
        )
        self.create_organization_contract(organization, 'LIFECYCLE-INACTIVE-CONTRACT')
        target = User.objects.create_user(
            username='lifecycle-org-user',
            password='test-password-123',
            role='main_user',
            account_type='organization',
            organization=organization,
        )
        self.archive(target)

        organization.status = 'inactive'
        organization.save(update_fields=['status'])
        restored = self.client.post(
            f'/api/users/{target.pk}/restore/', {}, format='json'
        )

        self.assertEqual(restored.status_code, 200, restored.data)
        target.refresh_from_db()
        self.assertIsNone(target.archived_at)
        self.assertFalse(target.is_active)
        self.assertFalse(target.can_login)

    def test_restore_preserves_previously_inactive_account(self):
        target = User.objects.create_user(
            username='lifecycle-already-inactive',
            password='test-password-123',
            role='personal_user',
            account_type='personal',
            is_active=False,
        )
        self.archive(target)

        restored = self.client.post(
            f'/api/users/{target.pk}/restore/', {}, format='json'
        )

        self.assertEqual(restored.status_code, 200, restored.data)
        target.refresh_from_db()
        self.assertIsNone(target.archived_at)
        self.assertFalse(target.is_active)

    def test_repeated_archive_revokes_any_remaining_session_and_restore_never_revives_sessions(self):
        target = User.objects.create_user(
            username='lifecycle-session-user',
            password='test-password-123',
            role='personal_user',
            account_type='personal',
        )
        first_session = UserSession.objects.create(
            user=target,
            expires_at=timezone.now() + timedelta(hours=4),
        )
        self.archive(target)
        first_session.refresh_from_db()
        self.assertIsNotNone(first_session.revoked_at)

        # Simulate an inconsistent late-created session and verify an
        # idempotent archive request still revokes it.
        late_session = UserSession.objects.create(
            user=target,
            expires_at=timezone.now() + timedelta(hours=4),
        )
        repeated = self.client.post(
            f'/api/users/{target.pk}/archive/?archived=true', {}, format='json'
        )
        self.assertEqual(repeated.status_code, 200, repeated.data)
        late_session.refresh_from_db()
        self.assertIsNotNone(late_session.revoked_at)

        restored = self.client.post(
            f'/api/users/{target.pk}/restore/', {}, format='json'
        )
        self.assertEqual(restored.status_code, 200, restored.data)
        first_session.refresh_from_db()
        late_session.refresh_from_db()
        self.assertIsNotNone(first_session.revoked_at)
        self.assertIsNotNone(late_session.revoked_at)

    def test_archive_preserves_personal_contract_and_vehicle(self):
        target = User.objects.create_user(
            username='lifecycle-personal-customer',
            password='test-password-123',
            role='personal_user',
            account_type='personal',
        )
        contract = Subscription.objects.create(
            contract_number='LIFECYCLE-PERSONAL-CONTRACT',
            customer_type='personal',
            user=target,
            start_date=self.today - timedelta(days=5),
            end_date=self.today + timedelta(days=30),
            status='active',
        )
        vehicle = Vehicle.objects.create(
            owner_user=target,
            plate='12الف345',
        )

        delete_response = self.client.delete(f'/api/users/{target.pk}/')
        self.assertEqual(delete_response.status_code, 405, delete_response.data)
        target.refresh_from_db()
        self.assertIsNone(target.archived_at)

        archive_response = self.client.post(f'/api/users/{target.pk}/archive/', {}, format='json')
        self.assertEqual(archive_response.status_code, 200, archive_response.data)
        target.refresh_from_db()

        self.assertIsNotNone(target.archived_at)
        self.assertTrue(Subscription.objects.filter(pk=contract.pk, user=target).exists())
        self.assertTrue(Vehicle.objects.filter(pk=vehicle.pk, owner_user=target).exists())

    def test_physical_user_deletion_is_blocked_for_instances_and_querysets(self):
        target = User.objects.create_user(
            username='lifecycle-no-hard-delete',
            password='test-password-123',
            role='personal_user',
            account_type='personal',
        )

        with self.assertRaisesMessage(DjangoValidationError, 'حذف فیزیکی حساب کاربری مجاز نیست'):
            target.delete()

        with self.assertRaisesMessage(DjangoValidationError, 'حذف فیزیکی حساب کاربری مجاز نیست'):
            User.objects.filter(pk=target.pk).delete()

        self.assertTrue(User.objects.filter(pk=target.pk).exists())

    def test_restore_rejects_inconsistent_organization_and_branch_assignment(self):
        organization = Organization.objects.create(
            name='Lifecycle Assignment Org',
            code='LIFECYCLE-ASSIGNMENT-ORG',
        )
        other_organization = Organization.objects.create(
            name='Lifecycle Other Assignment Org',
            code='LIFECYCLE-OTHER-ASSIGNMENT-ORG',
        )
        branch = Branch.objects.create(
            organization=other_organization,
            name='Mismatched Lifecycle Branch',
            code='LIFECYCLE-MISMATCHED-BRANCH',
        )
        target = User.objects.create_user(
            username='lifecycle-mismatched-assignment',
            password='test-password-123',
            role='branch_manager',
            account_type='organization',
            organization=organization,
            branch=branch,
            is_active=False,
        )
        target.archived_at = timezone.now()
        target.save(update_fields=['archived_at'])

        response = self.client.post(
            f'/api/users/{target.pk}/restore/', {}, format='json'
        )

        self.assertEqual(response.status_code, 400, response.data)
        target.refresh_from_db()
        self.assertIsNotNone(target.archived_at)
        self.assertFalse(target.is_active)


class UserSessionHardDeleteProtectionTests(TestCase):
    def test_session_instance_and_queryset_delete_are_blocked(self):
        user = User.objects.create_user(
            username='session-history-protected-user',
            password='test-password-123',
            role='personal_user',
            account_type='personal',
        )
        session = UserSession.objects.create(
            user=user,
            expires_at=timezone.now() + timedelta(hours=2),
        )

        with self.assertRaises(DjangoValidationError):
            session.delete()
        with self.assertRaises(DjangoValidationError):
            UserSession.objects.filter(pk=session.pk).delete()

        self.assertTrue(UserSession.objects.filter(pk=session.pk, user=user).exists())
        self.assertTrue(User.objects.filter(pk=user.pk).exists())
