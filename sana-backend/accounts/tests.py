from datetime import timedelta
import uuid
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from rest_framework.test import APIClient, APIRequestFactory
from rest_framework.request import Request
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.models import User, UserSession
from accounts.views import paginate_notification_results
from organizations.models import (
    Branch, Organization, Subscription, SubscriptionPayment,
    SubscriptionInstallmentPlan, SubscriptionInstallment,
    SubscriptionPaymentAllocation,
)
from fleet.models import Driver, DriverVehicleAssignment, Vehicle


class ContractExpirationAccessTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.organization = Organization.objects.create(
            name='Test Organization',
            code='TEST-ORG-001',
        )
        self.organization_user = User.objects.create_user(
            username='org-manager',
            password='test-password-123',
            account_type='organization',
            role='main_user',
            organization=self.organization,
        )
        self.subscription = Subscription.objects.create(
            contract_number='TEST-CONTRACT-001',
            customer_type='organization',
            organization=self.organization,
            start_date=self.today - timedelta(days=30),
            end_date=self.today - timedelta(days=1),
            status='active',
        )
        self.client = APIClient()

    def authenticate_as(self, user):
        refresh = RefreshToken.for_user(user)
        session = UserSession.objects.create(
            user=user,
            expires_at=timezone.now() + timedelta(hours=12),
            current_refresh_jti=refresh['jti'],
        )
        refresh['sid'] = str(session.pk)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {refresh.access_token}')
        return str(refresh)

    def test_expired_organization_contract_blocks_existing_access_token(self):
        self.authenticate_as(self.organization_user)
        response = self.client.get('/api/users/me/')
        self.assertEqual(response.status_code, 401)

    def test_expired_organization_contract_blocks_refresh_token(self):
        refresh = self.authenticate_as(self.organization_user)
        response = self.client.post('/api/auth/refresh/', {'refresh': refresh}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('detail', response.data)

    def test_contract_is_valid_through_its_end_date(self):
        self.subscription.end_date = self.today
        self.subscription.save(update_fields=['end_date'])
        self.authenticate_as(self.organization_user)
        response = self.client.get('/api/users/me/')
        self.assertEqual(response.status_code, 200)

    def test_expired_personal_contract_blocks_existing_access_token(self):
        personal_user = User.objects.create_user(
            username='personal-customer',
            password='test-password-123',
            account_type='personal',
            role='personal_user',
        )
        Subscription.objects.create(
            contract_number='TEST-CONTRACT-PERSONAL',
            customer_type='personal',
            user=personal_user,
            start_date=self.today - timedelta(days=30),
            end_date=self.today - timedelta(days=1),
            status='active',
        )
        self.authenticate_as(personal_user)
        response = self.client.get('/api/users/me/')
        self.assertEqual(response.status_code, 401)

    def test_branch_user_uses_parent_organization_contract(self):
        branch = Branch.objects.create(
            organization=self.organization,
            name='Test Branch',
            code='TEST-BRANCH-001',
        )
        branch_user = User.objects.create_user(
            username='branch-manager',
            password='test-password-123',
            account_type='organization',
            role='branch_manager',
            branch=branch,
            # Intentionally omit organization to verify fallback through branch.
        )
        self.subscription.end_date = self.today
        self.subscription.save(update_fields=['end_date'])
        self.authenticate_as(branch_user)
        allowed_response = self.client.get('/api/users/me/')
        self.assertEqual(allowed_response.status_code, 200)

        self.subscription.end_date = self.today - timedelta(days=1)
        self.subscription.save(update_fields=['end_date'])
        denied_response = self.client.get('/api/users/me/')
        self.assertEqual(denied_response.status_code, 401)

    def test_branch_manager_login_does_not_return_parent_subscription_metadata(self):
        branch = Branch.objects.create(
            organization=self.organization,
            name='Contract Private Branch',
            code='CONTRACT-PRIVATE-BRANCH',
        )
        branch_user = User.objects.create_user(
            username='contract_private_branch_user',
            password='test-password-123',
            account_type='organization',
            role='branch_manager',
            branch=branch,
        )
        self.subscription.end_date = self.today + timedelta(days=10)
        self.subscription.save(update_fields=['end_date'])

        response = self.client.post(
            '/api/auth/login/',
            {'username': branch_user.username, 'password': 'test-password-123'},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertNotIn('subscription', response.data)
        self.assertNotIn('organization_id', response.data['user'])
        self.assertIsNone(response.data['user']['organization'])

    def test_legacy_branch_user_cannot_login_when_parent_organization_is_inactive(self):
        branch = Branch.objects.create(
            organization=self.organization,
            name='Inactive Parent Branch',
            code='INACTIVE-PARENT-BRANCH',
        )
        branch_user = User.objects.create_user(
            username='inactive_parent_branch_user',
            password='test-password-123',
            account_type='organization',
            role='branch_manager',
            branch=branch,
        )
        self.subscription.end_date = self.today + timedelta(days=10)
        self.subscription.save(update_fields=['end_date'])
        self.organization.status = 'suspended'
        self.organization.save(update_fields=['status'])

        response = self.client.post(
            '/api/auth/login/',
            {'username': branch_user.username, 'password': 'test-password-123'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('غیرفعال شده است', str(response.data['detail']))

    def test_site_admin_is_not_blocked_by_customer_contracts(self):
        admin = User.objects.create_user(
            username='site-admin',
            password='test-password-123',
            account_type='admin',
            role='site_admin',
            is_staff=True,
            is_superuser=True,
        )
        self.authenticate_as(admin)
        response = self.client.get('/api/users/me/')
        self.assertEqual(response.status_code, 200)


    def test_suspended_organization_blocks_existing_manager_access_and_refresh_until_reactivated(self):
        self.subscription.end_date = self.today + timedelta(days=10)
        self.subscription.save(update_fields=['end_date'])
        refresh = self.authenticate_as(self.organization_user)

        self.organization.status = 'suspended'
        self.organization.save(update_fields=['status'])

        denied_api = self.client.get('/api/users/me/')
        self.assertEqual(denied_api.status_code, 401)

        denied_refresh = self.client.post(
            '/api/auth/refresh/', {'refresh': refresh}, format='json'
        )
        self.assertEqual(denied_refresh.status_code, 400)
        self.assertIn('detail', denied_refresh.data)

        # The account and session are preserved; reactivation restores access.
        self.organization.status = 'active'
        self.organization.save(update_fields=['status'])
        restored_api = self.client.get('/api/users/me/')
        self.assertEqual(restored_api.status_code, 200, restored_api.data)

    def test_suspended_parent_organization_blocks_branch_manager_access_and_refresh_until_reactivated(self):
        branch = Branch.objects.create(
            organization=self.organization,
            name='Inactive Tenant Access Branch',
            code='INACTIVE-TENANT-ACCESS-BRANCH',
        )
        branch_manager = User.objects.create_user(
            username='inactive_tenant_branch_manager',
            password='test-password-123',
            account_type='organization',
            role='branch_manager',
            organization=self.organization,
            branch=branch,
        )
        self.subscription.end_date = self.today + timedelta(days=10)
        self.subscription.save(update_fields=['end_date'])
        refresh = self.authenticate_as(branch_manager)

        self.organization.status = 'suspended'
        self.organization.save(update_fields=['status'])

        denied_api = self.client.get('/api/users/me/')
        self.assertEqual(denied_api.status_code, 401)

        denied_refresh = self.client.post(
            '/api/auth/refresh/', {'refresh': refresh}, format='json'
        )
        self.assertEqual(denied_refresh.status_code, 400)
        self.assertIn('detail', denied_refresh.data)

        # Branch membership cannot bypass the parent organization's status.
        self.organization.status = 'active'
        self.organization.save(update_fields=['status'])
        restored_api = self.client.get('/api/users/me/')
        self.assertEqual(restored_api.status_code, 200, restored_api.data)


    def test_suspended_organization_api_blocks_existing_manager_access_and_refresh_until_reactivated(self):
        self.subscription.end_date = self.today + timedelta(days=10)
        self.subscription.save(update_fields=['end_date'])
        refresh = self.authenticate_as(self.organization_user)
        access = str(RefreshToken(refresh).access_token)

        admin = User.objects.create_user(
            username='organization-lifecycle-api-admin',
            password='test-password-123',
            account_type='admin',
            role='site_admin',
        )
        self.client.force_authenticate(user=admin)
        deactivated = self.client.patch(
            f'/api/organizations/{self.organization.pk}/',
            {'status': 'suspended'},
            format='json',
        )
        self.assertEqual(deactivated.status_code, 200, deactivated.data)
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.status, 'suspended')

        self.client.force_authenticate(user=None)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {access}')
        denied_api = self.client.get('/api/users/me/')
        self.assertEqual(denied_api.status_code, 401)
        denied_refresh = self.client.post(
            '/api/auth/refresh/', {'refresh': refresh}, format='json'
        )
        self.assertEqual(denied_refresh.status_code, 400)
        self.assertIn('detail', denied_refresh.data)

        self.client.force_authenticate(user=admin)
        reactivated = self.client.patch(
            f'/api/organizations/{self.organization.pk}/',
            {'status': 'active'},
            format='json',
        )
        self.assertEqual(reactivated.status_code, 200, reactivated.data)
        self.client.force_authenticate(user=None)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {access}')
        restored_api = self.client.get('/api/users/me/')
        self.assertEqual(restored_api.status_code, 200, restored_api.data)

    def test_inactive_branch_api_blocks_manager_access_and_refresh_until_reactivated(self):
        branch = Branch.objects.create(
            organization=self.organization,
            name='Branch Lifecycle API',
            code='BRANCH-LIFECYCLE-API',
        )
        branch_manager = User.objects.create_user(
            username='branch-lifecycle-api-manager',
            password='test-password-123',
            account_type='organization',
            role='branch_manager',
            organization=self.organization,
            branch=branch,
        )
        self.subscription.end_date = self.today + timedelta(days=10)
        self.subscription.save(update_fields=['end_date'])
        refresh = self.authenticate_as(branch_manager)
        access = str(RefreshToken(refresh).access_token)

        admin = User.objects.create_user(
            username='branch-lifecycle-api-admin',
            password='test-password-123',
            account_type='admin',
            role='site_admin',
        )
        self.client.force_authenticate(user=admin)
        deactivated = self.client.patch(
            f'/api/branches/{branch.pk}/',
            {'status': 'inactive'},
            format='json',
        )
        self.assertEqual(deactivated.status_code, 200, deactivated.data)
        branch.refresh_from_db()
        self.assertEqual(branch.status, 'inactive')

        self.client.force_authenticate(user=None)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {access}')
        denied_api = self.client.get('/api/users/me/')
        self.assertEqual(denied_api.status_code, 401)
        denied_branch = self.client.get(f'/api/branches/{branch.pk}/')
        self.assertEqual(denied_branch.status_code, 401)
        denied_refresh = self.client.post(
            '/api/auth/refresh/', {'refresh': refresh}, format='json'
        )
        self.assertEqual(denied_refresh.status_code, 400)
        self.assertIn('detail', denied_refresh.data)

        self.client.force_authenticate(user=admin)
        reactivated = self.client.patch(
            f'/api/branches/{branch.pk}/',
            {'status': 'active'},
            format='json',
        )
        self.assertEqual(reactivated.status_code, 200, reactivated.data)
        self.client.force_authenticate(user=None)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {access}')
        restored_api = self.client.get('/api/users/me/')
        self.assertEqual(restored_api.status_code, 200, restored_api.data)


class UsernameAvailabilityTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='availability-admin',
            password='test-password-123',
            account_type='admin',
            role='site_admin',
            is_staff=True,
            is_superuser=True,
        )
        self.organization_user = User.objects.create_user(
            username='existing-org-user',
            password='test-password-123',
            account_type='organization',
            role='main_user',
        )

    def authenticate_as(self, user):
        refresh = RefreshToken.for_user(user)
        session = UserSession.objects.create(
            user=user,
            expires_at=timezone.now() + timedelta(hours=12),
            current_refresh_jti=refresh['jti'],
        )
        refresh['sid'] = str(session.pk)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {refresh.access_token}')

    def test_site_admin_sees_username_used_by_another_account_type_as_taken(self):
        self.authenticate_as(self.admin)

        response = self.client.get(
            '/api/users/username-availability/',
            {'username': self.organization_user.username},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {'available': False, 'exists': True})

    def test_site_admin_sees_unused_username_as_available(self):
        self.authenticate_as(self.admin)

        response = self.client.get(
            '/api/users/username-availability/',
            {'username': 'new-personal-user'},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {'available': True, 'exists': False})

    def test_username_availability_requires_site_admin(self):
        regular_user = User.objects.create_user(
            username='availability-regular-user',
            password='test-password-123',
            account_type='personal',
            role='personal_user',
        )
        # Bypass subscription-aware JWT authentication so this test isolates
        # the endpoint's site-admin permission check.
        self.client.force_authenticate(user=regular_user)

        response = self.client.get(
            '/api/users/username-availability/',
            {'username': 'existing-org-user'},
        )

        self.assertEqual(response.status_code, 403)

    def test_username_availability_rejects_blank_username(self):
        self.authenticate_as(self.admin)

        response = self.client.get('/api/users/username-availability/')

        self.assertEqual(response.status_code, 400)



class ProfileSelfServiceTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def make_user(self, role, username):
        account_type = 'admin' if role == 'site_admin' else (
            'personal' if role == 'personal_user' else 'organization'
        )
        return User.objects.create_user(
            username=username,
            password='test-password-123',
            account_type=account_type,
            role=role,
            first_name='نام',
            last_name='خانوادگی',
            email=f'{username}@example.com',
            mobile='09120000000',
        )

    def test_every_role_can_read_and_update_own_profile(self):
        roles = [
            ('site_admin', 'profile-admin'),
            ('main_user', 'profile-main'),
            ('branch_manager', 'profile-branch'),
            ('personal_user', 'profile-personal'),
        ]

        for role, username in roles:
            with self.subTest(role=role):
                user = self.make_user(role, username)
                self.client.force_authenticate(user=user)

                get_response = self.client.get('/api/users/me/')
                self.assertEqual(get_response.status_code, 200)
                self.assertEqual(get_response.data['first_name'], 'نام')
                self.assertEqual(get_response.data['role'], role)

                patch_response = self.client.patch(
                    '/api/users/me/',
                    {
                        'first_name': 'نام جدید',
                        'last_name': 'نام خانوادگی جدید',
                        'email': f'new-{username}@example.com',
                        'mobile': '09129999999',
                    },
                    format='json',
                )
                self.assertEqual(patch_response.status_code, 200)
                user.refresh_from_db()
                self.assertEqual(user.first_name, 'نام جدید')
                self.assertEqual(user.last_name, 'نام خانوادگی جدید')
                self.assertEqual(user.email, f'new-{username}@example.com')
                self.assertEqual(user.mobile, '09129999999')

    def test_profile_update_ignores_fields_outside_profile_scope(self):
        user = self.make_user('personal_user', 'profile-protected')
        self.client.force_authenticate(user=user)

        response = self.client.patch(
            '/api/users/me/',
            {
                'first_name': 'نام ویرایش‌شده',
                'username': 'changed-username',
                'role': 'site_admin',
                'account_type': 'admin',
                'is_active': False,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        user.refresh_from_db()
        self.assertEqual(user.first_name, 'نام ویرایش‌شده')
        self.assertEqual(user.username, 'profile-protected')
        self.assertEqual(user.role, 'personal_user')
        self.assertEqual(user.account_type, 'personal')
        self.assertTrue(user.is_active)

    def test_user_cannot_update_another_users_profile_through_me_endpoint(self):
        user = self.make_user('personal_user', 'profile-owner')
        other_user = self.make_user('personal_user', 'profile-other')
        self.client.force_authenticate(user=user)

        response = self.client.patch(
            '/api/users/me/',
            {'first_name': 'تغییر فقط برای خودم'},
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        other_user.refresh_from_db()
        self.assertEqual(other_user.first_name, 'نام')



class ChangePasswordTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_user(
            username='account-owner-001',
            password='Current-Password-123!',
            account_type='personal',
            role='personal_user',
        )
        self.other_user = User.objects.create_user(
            username='password-change-other',
            password='Other-Password-123!',
            account_type='personal',
            role='personal_user',
        )
        self.client.force_authenticate(user=self.user)

    def test_authenticated_user_can_change_own_password(self):
        response = self.client.post(
            '/api/users/change_password/',
            {
                'old_password': 'Current-Password-123!',
                'new_password': 'New-Strong-Password-456!',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['detail'], 'رمز عبور با موفقیت تغییر کرد')
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('New-Strong-Password-456!'))
        self.assertFalse(self.user.check_password('Current-Password-123!'))

    def test_all_authenticated_roles_can_change_their_own_password(self):
        roles = [
            ('site_admin', 'admin'),
            ('main_user', 'organization'),
            ('branch_manager', 'organization'),
            ('personal_user', 'personal'),
        ]

        for index, (role, account_type) in enumerate(roles):
            with self.subTest(role=role):
                user = User.objects.create_user(
                    username=f'role-password-user-{index}',
                    password='Current-Password-123!',
                    account_type=account_type,
                    role=role,
                )
                self.client.force_authenticate(user=user)
                response = self.client.post(
                    '/api/users/change_password/',
                    {
                        'old_password': 'Current-Password-123!',
                        'new_password': 'Fresh-Strong-Password-789!',
                    },
                    format='json',
                )

                self.assertEqual(response.status_code, 200)
                user.refresh_from_db()
                self.assertTrue(user.check_password('Fresh-Strong-Password-789!'))

    def test_new_password_must_differ_from_current_password(self):
        response = self.client.post(
            '/api/users/change_password/',
            {
                'old_password': 'Current-Password-123!',
                'new_password': 'Current-Password-123!',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('new_password', response.data)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('Current-Password-123!'))

    def test_password_change_revokes_all_active_sessions(self):
        sessions = [
            UserSession.objects.create(
                user=self.user,
                expires_at=timezone.now() + timedelta(hours=12),
                current_refresh_jti=f'active-session-{index}',
            )
            for index in range(2)
        ]

        response = self.client.post(
            '/api/users/change_password/',
            {
                'old_password': 'Current-Password-123!',
                'new_password': 'New-Strong-Password-456!',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        for session in sessions:
            session.refresh_from_db()
            self.assertIsNotNone(session.revoked_at)

    def test_incorrect_current_password_is_rejected(self):
        response = self.client.post(
            '/api/users/change_password/',
            {
                'old_password': 'incorrect-current-password',
                'new_password': 'New-Strong-Password-456!',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('old_password', response.data)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('Current-Password-123!'))

    def test_weak_new_password_is_rejected_by_django_validators(self):
        response = self.client.post(
            '/api/users/change_password/',
            {
                'old_password': 'Current-Password-123!',
                'new_password': '12345678',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('new_password', response.data)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('Current-Password-123!'))

    def test_missing_password_fields_are_rejected(self):
        response = self.client.post(
            '/api/users/change_password/',
            {'old_password': 'Current-Password-123!'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('new_password', response.data)

    def test_unauthenticated_user_cannot_change_password(self):
        self.client.force_authenticate(user=None)

        response = self.client.post(
            '/api/users/change_password/',
            {
                'old_password': 'Current-Password-123!',
                'new_password': 'New-Strong-Password-456!',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 401)

    def test_password_change_does_not_modify_another_user(self):
        response = self.client.post(
            '/api/users/change_password/',
            {
                'old_password': 'Current-Password-123!',
                'new_password': 'New-Strong-Password-456!',
            },
            format='json',
        )

        self.assertEqual(response.status_code, 200)
        self.other_user.refresh_from_db()
        self.assertTrue(self.other_user.check_password('Other-Password-123!'))


class PanelNotificationTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.organization = Organization.objects.create(
            name='Notification Organization',
            code='NOTIF-ORG-001',
        )
        self.other_organization = Organization.objects.create(
            name='Other Notification Organization',
            code='NOTIF-ORG-002',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Main Branch',
            code='NOTIF-BR-001',
        )
        self.other_branch = Branch.objects.create(
            organization=self.other_organization,
            name='Other Branch',
            code='NOTIF-BR-002',
        )
        self.admin = User.objects.create_user(
            username='notifications-admin',
            password='test-password-123',
            account_type='admin',
            role='site_admin',
            is_staff=True,
            is_superuser=True,
        )
        self.main_user = User.objects.create_user(
            username='notifications-main',
            password='test-password-123',
            account_type='organization',
            role='main_user',
            organization=self.organization,
        )
        self.branch_user = User.objects.create_user(
            username='notifications-branch',
            password='test-password-123',
            account_type='organization',
            role='branch_manager',
            organization=self.organization,
            branch=self.branch,
        )

    def test_organization_user_only_receives_its_own_branch_events(self):
        self.client.force_authenticate(user=self.main_user)
        response = self.client.get('/api/users/notifications/')

        self.assertEqual(response.status_code, 200)
        branch_events = [
            item for item in response.data['results']
            if item['id'].startswith('branch-created:')
        ]
        self.assertEqual(len(branch_events), 1)
        self.assertIn('Main Branch', branch_events[0]['message'])
        self.assertEqual(response.data['counts']['unread'], 2)

    def test_slow_password_hash_does_not_create_a_false_user_updated_notification(self):
        original_set_password = User.set_password

        def slow_set_password(user, raw_password):
            original_set_password(user, raw_password)
            user.date_joined -= timedelta(seconds=2)

        slow_hash_branch = Branch.objects.create(
            organization=self.organization,
            name='Slow Hash Notification Branch',
            code='NOTIF-SLOW-HASH',
        )
        with patch.object(User, 'set_password', slow_set_password):
            created_user = User.objects.create_user(
                username='notifications-slow-hash-created',
                password='Strong-Test-Password-456!',
                account_type='organization',
                role='branch_manager',
                organization=self.organization,
                branch=slow_hash_branch,
            )

        self.client.force_authenticate(user=self.main_user)
        response = self.client.get('/api/users/notifications/')

        self.assertEqual(response.status_code, 200)
        notification_ids = [item['id'] for item in response.data['results']]
        self.assertIn(f'user-created:{created_user.pk}', notification_ids)
        self.assertFalse(any(
            item_id.startswith(f'user-updated:{created_user.pk}:')
            for item_id in notification_ids
        ))

    def test_slow_password_hash_does_not_create_a_false_user_updated_notification_via_api(self):
        original_set_password = User.set_password

        def slow_set_password(user, raw_password):
            original_set_password(user, raw_password)
            user.date_joined -= timedelta(seconds=2)

        self.client.force_authenticate(user=self.admin)
        with patch.object(User, 'set_password', slow_set_password):
            response = self.client.post(
                '/api/users/',
                {
                    'username': 'notifications-api-slow-hash-created',
                    'password': 'Strong-Test-Password-456!',
                    'account_type': 'personal',
                    'role': 'personal_user',
                },
                format='json',
            )

        self.assertEqual(response.status_code, 201, response.data)
        created_user_id = User.objects.get(
            username='notifications-api-slow-hash-created'
        ).pk

        notification_response = self.client.get('/api/users/notifications/')

        self.assertEqual(notification_response.status_code, 200)
        notification_ids = [
            item['id'] for item in notification_response.data['results']
        ]
        self.assertIn(f'user-created:{created_user_id}', notification_ids)
        self.assertFalse(any(
            item_id.startswith(f'user-updated:{created_user_id}:')
            for item_id in notification_ids
        ))

    def test_branch_manager_does_not_receive_device_events_without_active_access(self):
        from fleet.models import Device, DeviceLifecycleEvent, DeviceOperation

        device = Device.objects.create(
            imei='860000000000771',
            organization=self.organization,
            branch=self.branch,
        )
        operation = DeviceOperation.objects.create(
            operation_type='transfer_branch',
            device=device,
            target_branch=self.branch,
            description='private device transfer',
        )
        lifecycle = DeviceLifecycleEvent.objects.create(
            device=device,
            event_type='transferred',
            branch=self.branch,
            description='private lifecycle event',
        )

        self.client.force_authenticate(user=self.branch_user)
        response = self.client.get('/api/users/notifications/')

        self.assertEqual(response.status_code, 200)
        notification_ids = [item['id'] for item in response.data['results']]
        self.assertNotIn(f'device-operation:{operation.pk}', notification_ids)
        self.assertNotIn(f'device-lifecycle:{lifecycle.pk}', notification_ids)
        self.assertFalse(any('860000000000771' in item['message'] for item in response.data['results']))

    def test_branch_manager_only_receives_its_branch_events(self):
        self.client.force_authenticate(user=self.branch_user)
        response = self.client.get('/api/users/notifications/')

        self.assertEqual(response.status_code, 200)
        branch_events = [
            item for item in response.data['results']
            if item['id'].startswith('branch-created:')
        ]
        self.assertEqual(len(branch_events), 1)
        self.assertIn('Main Branch', branch_events[0]['message'])

    def test_conflicting_branch_manager_binding_receives_no_branch_notifications(self):
        conflicting_branch = Branch.objects.create(
            organization=self.organization,
            name='Conflicting Assignment Branch',
            code='NOTIF-BR-CONFLICT-1',
        )
        conflicting_manager = User.objects.create_user(
            username='notifications-conflicting-branch',
            password='test-password-123',
            account_type='organization',
            role='branch_manager',
            organization=self.other_organization,
            branch=conflicting_branch,
        )

        self.client.force_authenticate(user=conflicting_manager)
        response = self.client.get('/api/users/notifications/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['results'], [])

    def test_main_user_notifications_exclude_conflicting_branch_manager(self):
        conflicting_branch = Branch.objects.create(
            organization=self.organization,
            name='Conflicting Direct Assignment Branch',
            code='NOTIF-BR-CONFLICT-2',
        )
        conflicting_manager = User.objects.create_user(
            username='notifications-conflicting-direct-tenant',
            password='test-password-123',
            account_type='organization',
            role='branch_manager',
            organization=self.other_organization,
            branch=conflicting_branch,
        )

        self.client.force_authenticate(user=self.main_user)
        response = self.client.get('/api/users/notifications/')

        self.assertEqual(response.status_code, 200)
        notification_ids = [item['id'] for item in response.data['results']]
        self.assertNotIn(f'user-created:{conflicting_manager.pk}', notification_ids)

    def test_site_admin_receives_events_across_organizations(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.get('/api/users/notifications/')

        self.assertEqual(response.status_code, 200)
        branch_events = [
            item for item in response.data['results']
            if item['id'].startswith('branch-created:')
        ]
        self.assertEqual(len(branch_events), 2)

    def test_notification_read_state_is_persisted_per_user(self):
        self.client.force_authenticate(user=self.main_user)
        listing = self.client.get('/api/users/notifications/')
        event = next(
            item for item in listing.data['results']
            if item['id'].startswith('branch-created:')
        )

        marked = self.client.post(
            '/api/users/notifications/',
            {'event_key': event['id']},
            format='json',
        )
        self.assertEqual(marked.status_code, 200)
        self.assertTrue(marked.data['is_read'])

        refreshed = self.client.get('/api/users/notifications/')
        matching = next(item for item in refreshed.data['results'] if item['id'] == event['id'])
        self.assertTrue(matching['is_read'])
        self.assertEqual(refreshed.data['counts']['unread'], 1)

    def test_user_cannot_mark_an_event_outside_their_scope_as_read(self):
        self.client.force_authenticate(user=self.main_user)
        response = self.client.post(
            '/api/users/notifications/',
            {'event_key': f'branch-created:{self.other_branch.pk}'},
            format='json',
        )
        self.assertEqual(response.status_code, 404)

    def test_personal_customer_does_not_receive_panel_activity_feed(self):
        personal = User.objects.create_user(
            username='notifications-personal',
            password='test-password-123',
            account_type='personal',
            role='personal_user',
        )
        self.client.force_authenticate(user=personal)
        response = self.client.get('/api/users/notifications/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['results'], [])
        self.assertEqual(response.data['counts']['all'], 0)
        self.assertEqual(response.data['counts']['unread'], 0)

    def test_mark_all_notifications_read_persists_for_the_current_user(self):
        self.client.force_authenticate(user=self.main_user)
        response = self.client.post(
            '/api/users/notifications/',
            {'mark_all': True},
            format='json',
        )
        self.assertEqual(response.status_code, 200)

        refreshed = self.client.get('/api/users/notifications/')
        self.assertEqual(refreshed.data['counts']['unread'], 0)
        self.assertTrue(all(item['is_read'] for item in refreshed.data['results']))

    def test_unread_count_and_mark_all_cover_business_notifications_beyond_display_limit(self):
        from fleet.models import DeviceAlertState

        for index in range(205):
            Branch.objects.create(
                organization=self.organization,
                name=f'Additional Branch {index}',
                code=f'NOTIF-BR-EXTRA-{index:03d}',
            )

        self.client.force_authenticate(user=self.main_user)
        listing = self.client.get('/api/users/notifications/')

        self.assertEqual(listing.status_code, 200)
        self.assertEqual(len(listing.data['results']), 200)
        self.assertGreater(listing.data['counts']['all_total'], 200)
        self.assertEqual(
            listing.data['counts']['unread_total'],
            listing.data['counts']['all_total'],
        )

        marked = self.client.post(
            '/api/users/notifications/',
            {'mark_all': True},
            format='json',
        )

        self.assertEqual(marked.status_code, 200)
        self.assertEqual(marked.data['total'], listing.data['counts']['all_total'])
        self.assertEqual(
            DeviceAlertState.objects.filter(user=self.main_user, status='unread').count(),
            0,
        )
        refreshed = self.client.get('/api/users/notifications/')
        self.assertEqual(refreshed.data['counts']['unread_total'], 0)

    def test_organization_user_receives_notifications_when_another_user_is_updated(self):
        colleague_branch = Branch.objects.create(
            organization=self.organization,
            name='Colleague Branch',
            code='NOTIF-BR-COLLEAGUE',
        )
        colleague = User.objects.create_user(
            username='notifications-colleague',
            password='test-password-123',
            account_type='organization',
            role='branch_manager',
            organization=self.organization,
            branch=colleague_branch,
        )
        User.objects.filter(pk=colleague.pk).update(
            updated_at=timezone.now() + timedelta(seconds=2)
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.client.get('/api/users/notifications/')

        self.assertEqual(response.status_code, 200)
        updated_events = [
            item for item in response.data['results']
            if item['id'].startswith(f'user-updated:{colleague.pk}:')
        ]
        self.assertEqual(len(updated_events), 1)
        self.assertEqual(updated_events[0]['title'], 'اطلاعات کاربر به‌روزرسانی شد')



    def make_driver_assignment(
        self, *, branch=None, organization=None, plate='11الف111'
    ):
        organization = organization or self.organization
        branch = branch or self.branch
        driver = Driver.objects.create(
            organization=organization,
            branch=branch,
            first_name='علی',
            last_name='رضایی',
            mobile='09120000001',
        )
        vehicle = Vehicle.objects.create(
            organization=organization,
            branch=branch,
            plate=plate,
        )
        assignment = DriverVehicleAssignment.objects.create(
            driver=driver,
            vehicle=vehicle,
            started_at=timezone.now() - timedelta(minutes=5),
        )
        return assignment

    def test_main_user_receives_internal_driver_assignment_notifications(self):
        assignment = self.make_driver_assignment()
        self.client.force_authenticate(user=self.main_user)

        response = self.client.get('/api/users/notifications/')

        self.assertEqual(response.status_code, 200)
        event = next(
            item for item in response.data['results']
            if item['id'] == f'driver-assignment-started:{assignment.pk}'
        )
        self.assertIn('علی رضایی', event['message'])
        self.assertIn('11الف111', event['message'])
        self.assertEqual(event['path'], '/panel/drivers')

    def test_branch_manager_receives_only_assignments_for_own_branch(self):
        own_assignment = self.make_driver_assignment()
        same_org_other_branch = Branch.objects.create(
            organization=self.organization,
            name='Secondary Notification Branch',
            code='NOTIF-BR-SECONDARY',
        )
        other_branch_assignment = self.make_driver_assignment(
            branch=same_org_other_branch,
            organization=self.organization,
            plate='22ب222',
        )
        foreign_assignment = self.make_driver_assignment(
            branch=self.other_branch,
            organization=self.other_organization,
            plate='23پ333',
        )
        self.client.force_authenticate(user=self.branch_user)

        response = self.client.get('/api/users/notifications/')

        self.assertEqual(response.status_code, 200)
        event_ids = {item['id'] for item in response.data['results']}
        self.assertIn(f'driver-assignment-started:{own_assignment.pk}', event_ids)
        self.assertNotIn(f'driver-assignment-started:{other_branch_assignment.pk}', event_ids)
        self.assertNotIn(f'driver-assignment-started:{foreign_assignment.pk}', event_ids)

    def test_main_user_does_not_receive_foreign_organization_driver_assignments(self):
        assignment = self.make_driver_assignment(
            branch=self.other_branch,
            organization=self.other_organization,
            plate='32ج232',
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.client.get('/api/users/notifications/')

        self.assertEqual(response.status_code, 200)
        self.assertFalse(any(
            item['id'] == f'driver-assignment-started:{assignment.pk}'
            for item in response.data['results']
        ))

    def test_main_user_does_not_receive_driver_alerts_when_organization_is_inactive(self):
        assignment = self.make_driver_assignment()
        self.organization.status = 'suspended'
        self.organization.save(update_fields=['status'])
        self.client.force_authenticate(user=self.main_user)

        response = self.client.get('/api/users/notifications/')

        self.assertEqual(response.status_code, 200)
        self.assertFalse(any(
            item['id'] == f'driver-assignment-started:{assignment.pk}'
            for item in response.data['results']
        ))

    def test_branch_manager_does_not_receive_driver_alerts_when_organization_is_suspended(self):
        assignment = self.make_driver_assignment()
        self.organization.status = 'suspended'
        self.organization.save(update_fields=['status'])
        self.client.force_authenticate(user=self.branch_user)

        response = self.client.get('/api/users/notifications/')

        self.assertEqual(response.status_code, 200)
        self.assertFalse(any(
            item['id'] == f'driver-assignment-started:{assignment.pk}'
            for item in response.data['results']
        ))

    def test_site_admin_receives_driver_assignments_across_organizations(self):
        assignment = self.make_driver_assignment(
            branch=self.other_branch,
            organization=self.other_organization,
            plate='33ج333',
        )
        self.client.force_authenticate(user=self.admin)

        response = self.client.get('/api/users/notifications/')

        self.assertEqual(response.status_code, 200)
        self.assertTrue(any(
            item['id'] == f'driver-assignment-started:{assignment.pk}'
            for item in response.data['results']
        ))
        event = next(
            item for item in response.data['results']
            if item['id'] == f'driver-assignment-started:{assignment.pk}'
        )
        self.assertEqual(event['path'], '/panel/alerts')

    def test_ending_driver_assignment_creates_a_separate_notification(self):
        assignment = self.make_driver_assignment()
        assignment.ended_at = timezone.now()
        assignment.save(update_fields=['ended_at'])
        self.client.force_authenticate(user=self.main_user)

        response = self.client.get('/api/users/notifications/')

        self.assertEqual(response.status_code, 200)
        ended_event = next(
            item for item in response.data['results']
            if item['id'] == f'driver-assignment-ended:{assignment.pk}'
        )
        self.assertIn('تخصیص راننده به پایان رسید', ended_event['title'])
        self.assertIn('11الف111', ended_event['message'])

    def test_future_assignment_end_is_not_reported_as_already_ended(self):
        assignment = self.make_driver_assignment()
        assignment.ended_at = timezone.now() + timedelta(hours=2)
        assignment.save(update_fields=['ended_at'])
        self.client.force_authenticate(user=self.main_user)

        response = self.client.get('/api/users/notifications/')

        self.assertEqual(response.status_code, 200)
        event_ids = {item['id'] for item in response.data['results']}
        self.assertIn(f'driver-assignment-started:{assignment.pk}', event_ids)
        self.assertNotIn(f'driver-assignment-ended:{assignment.pk}', event_ids)

    def test_personal_customer_does_not_receive_internal_driver_assignment_alerts(self):
        assignment = self.make_driver_assignment()
        personal = User.objects.create_user(
            username='driver-alert-personal',
            password='test-password-123',
            account_type='personal',
            role='personal_user',
        )
        self.client.force_authenticate(user=personal)

        response = self.client.get('/api/users/notifications/')

        self.assertEqual(response.status_code, 200)
        self.assertFalse(any(
            item['id'] in {
                f'driver-assignment-started:{assignment.pk}',
                f'driver-assignment-ended:{assignment.pk}',
            }
            for item in response.data['results']
        ))

    def test_driver_assignment_notification_read_state_is_persisted(self):
        assignment = self.make_driver_assignment()
        event_key = f'driver-assignment-started:{assignment.pk}'
        self.client.force_authenticate(user=self.main_user)

        marked = self.client.post(
            '/api/users/notifications/',
            {'event_key': event_key},
            format='json',
        )
        self.assertEqual(marked.status_code, 200)
        self.assertTrue(marked.data['is_read'])

        refreshed = self.client.get('/api/users/notifications/')
        event = next(
            item for item in refreshed.data['results'] if item['id'] == event_key
        )
        self.assertTrue(event['is_read'])


    def test_notifications_reject_non_object_json_payloads(self):
        self.client.force_authenticate(user=self.main_user)

        response = self.client.post(
            '/api/users/notifications/',
            [1, 2, 3],
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('detail', response.data)


    def test_announcement_is_published_to_recipient_rows_and_read_state_is_independent(self):
        from fleet.models import DeviceAlertState

        personal_user = User.objects.create_user(
            username='notifications-announcement-personal',
            password='test-password-123',
            account_type='personal',
            role='personal_user',
        )
        self.client.force_authenticate(user=self.admin)
        published = self.client.post(
            '/api/users/announcements/',
            {
                'title': 'اطلاعیه آزمایشی',
                'body': 'متن اطلاعیه برای همه کاربران',
                'audience': 'all',
            },
            format='json',
        )

        self.assertEqual(published.status_code, 201, published.data)
        announcement_id = published.data['announcement_id']
        self.assertEqual(published.data['recipient_count'], 4)
        states = DeviceAlertState.objects.filter(announcement_id=announcement_id)
        self.assertEqual(states.count(), 4)
        self.assertEqual(
            states.values('user_id').distinct().count(),
            4,
        )
        self.assertTrue(all(state.status == 'unread' for state in states))

        self.client.force_authenticate(user=self.main_user)
        inbox = self.client.get('/api/users/announcements/')
        self.assertEqual(inbox.status_code, 200, inbox.data)
        self.assertEqual(len(inbox.data['results']), 1)
        self.assertEqual(inbox.data['results'][0]['title'], 'اطلاعیه آزمایشی')
        self.assertFalse(inbox.data['results'][0]['is_read'])

        marked = self.client.post(
            '/api/users/announcements/',
            {'announcement_id': announcement_id, 'status': 'read'},
            format='json',
        )
        self.assertEqual(marked.status_code, 200, marked.data)
        self.assertTrue(marked.data['is_read'])

        self.client.force_authenticate(user=self.branch_user)
        other_inbox = self.client.get('/api/users/announcements/')
        self.assertEqual(other_inbox.status_code, 200, other_inbox.data)
        self.assertFalse(other_inbox.data['results'][0]['is_read'])

        self.client.force_authenticate(user=personal_user)
        personal_inbox = self.client.get('/api/users/announcements/')
        self.assertEqual(personal_inbox.status_code, 200, personal_inbox.data)
        self.assertFalse(personal_inbox.data['results'][0]['is_read'])

    def test_organization_and_branch_audiences_are_snapshotted_at_publish_time(self):
        from fleet.models import DeviceAlertState

        other_main = User.objects.create_user(
            username='notifications-announcement-other-main',
            password='test-password-123',
            account_type='organization',
            role='main_user',
            organization=self.other_organization,
        )
        conflicting_branch = Branch.objects.create(
            organization=self.other_organization,
            name='Conflicting Announcement Branch',
            code='NOTIF-ANN-CONFLICT',
        )
        conflicting_manager = User.objects.create_user(
            username='notifications-announcement-conflicting-manager',
            password='test-password-123',
            account_type='organization',
            role='branch_manager',
            organization=self.organization,
            branch=conflicting_branch,
        )
        self.client.force_authenticate(user=self.admin)
        organization_result = self.client.post(
            '/api/users/announcements/',
            {
                'title': 'اطلاعیه سازمان',
                'body': 'ویژه سازمان اول',
                'audience': 'organization',
                'organization_id': self.organization.pk,
            },
            format='json',
        )
        self.assertEqual(organization_result.status_code, 201, organization_result.data)
        organization_states = DeviceAlertState.objects.filter(
            announcement_id=organization_result.data['announcement_id']
        )
        self.assertEqual(
            set(organization_states.values_list('user_id', flat=True)),
            {self.main_user.pk, self.branch_user.pk},
        )
        self.assertNotIn(
            conflicting_manager.pk,
            set(organization_states.values_list('user_id', flat=True)),
        )

        branch_result = self.client.post(
            '/api/users/announcements/',
            {
                'title': 'اطلاعیه شعبه',
                'body': 'ویژه شعبه اصلی',
                'audience': 'branch',
                'branch_id': self.branch.pk,
            },
            format='json',
        )
        self.assertEqual(branch_result.status_code, 201, branch_result.data)
        branch_states = DeviceAlertState.objects.filter(
            announcement_id=branch_result.data['announcement_id']
        )
        self.assertEqual(
            set(branch_states.values_list('user_id', flat=True)),
            {self.branch_user.pk},
        )
        self.assertNotIn(
            other_main.pk,
            set(organization_states.values_list('user_id', flat=True)),
        )

    def test_only_site_admin_can_publish_and_non_recipients_cannot_read(self):
        self.client.force_authenticate(user=self.main_user)
        forbidden = self.client.post(
            '/api/users/announcements/',
            {
                'title': 'غیرمجاز',
                'body': 'این انتشار نباید انجام شود',
                'audience': 'all',
            },
            format='json',
        )
        self.assertEqual(forbidden.status_code, 403)

        self.client.force_authenticate(user=self.admin)
        published = self.client.post(
            '/api/users/announcements/',
            {
                'title': 'فقط مدیران',
                'body': 'متن محرمانه برای مدیران سایت',
                'audience': 'site_admin',
            },
            format='json',
        )
        self.assertEqual(published.status_code, 201, published.data)

        self.client.force_authenticate(user=self.main_user)
        hidden = self.client.get('/api/users/announcements/')
        self.assertEqual(hidden.status_code, 200, hidden.data)
        self.assertEqual(hidden.data['results'], [])

    def test_announcement_revision_creates_a_new_immutable_announcement(self):
        from fleet.models import DeviceAlertState

        self.client.force_authenticate(user=self.admin)
        original = self.client.post(
            '/api/users/announcements/',
            {
                'title': 'نسخه اولیه',
                'body': 'متن اولیه',
                'audience': 'all',
            },
            format='json',
        )
        self.assertEqual(original.status_code, 201, original.data)

        revised = self.client.post(
            '/api/users/announcements/',
            {
                'title': 'نسخه اصلاح‌شده',
                'body': 'متن جدید',
                'audience': 'all',
                'revision_of': original.data['announcement_id'],
                'revision_note': 'اصلاح تاریخ اعلام‌شده',
            },
            format='json',
        )
        self.assertEqual(revised.status_code, 201, revised.data)
        original_rows = DeviceAlertState.objects.filter(
            announcement_id=original.data['announcement_id']
        )
        revised_rows = DeviceAlertState.objects.filter(
            announcement_id=revised.data['announcement_id']
        )
        self.assertEqual(original_rows.count(), 3)
        self.assertEqual(revised_rows.count(), 3)
        self.assertTrue(all(row.announcement_title == 'نسخه اولیه' for row in original_rows))
        self.assertTrue(all(row.announcement_revision_of == uuid.UUID(original.data['announcement_id']) for row in revised_rows))


    def test_personal_and_selected_user_audiences_target_only_eligible_accounts(self):
        from fleet.models import DeviceAlertState

        personal_user = User.objects.create_user(
            username='notifications-announcement-personal-only',
            password='test-password-123',
            account_type='personal',
            role='personal_user',
        )
        self.client.force_authenticate(user=self.admin)
        personal_result = self.client.post(
            '/api/users/announcements/',
            {
                'title': 'اطلاعیه مشتریان شخصی',
                'body': 'ویژه کاربران شخصی',
                'audience': 'personal',
            },
            format='json',
        )
        self.assertEqual(personal_result.status_code, 201, personal_result.data)
        personal_recipients = set(DeviceAlertState.objects.filter(
            announcement_id=personal_result.data['announcement_id']
        ).values_list('user_id', flat=True))
        self.assertEqual(personal_recipients, {personal_user.pk})

        selected_result = self.client.post(
            '/api/users/announcements/',
            {
                'title': 'اطلاعیه انتخابی',
                'body': 'فقط برای دو کاربر مشخص',
                'audience': 'users',
                'user_ids': [self.branch_user.pk, personal_user.pk],
            },
            format='json',
        )
        self.assertEqual(selected_result.status_code, 201, selected_result.data)
        selected_recipients = set(DeviceAlertState.objects.filter(
            announcement_id=selected_result.data['announcement_id']
        ).values_list('user_id', flat=True))
        self.assertEqual(selected_recipients, {self.branch_user.pk, personal_user.pk})

        invalid_selection = self.client.post(
            '/api/users/announcements/',
            {
                'title': 'انتخاب نامعتبر',
                'body': 'نباید منتشر شود',
                'audience': 'users',
                'user_ids': [self.branch_user.pk, 999999999],
            },
            format='json',
        )
        self.assertEqual(invalid_selection.status_code, 400, invalid_selection.data)


    def test_marking_announcements_read_does_not_change_gps_notification_state(self):
        from fleet.models import DeviceAlertState

        gps_state = DeviceAlertState.objects.create(
            user=self.main_user,
            device=None,
            event_key='gps:device-77:event-900',
            notification_type='gps',
            traccar_event_id='event-900',
            event_type='deviceOffline',
            event_time=timezone.now(),
            status='unread',
        )
        self.client.force_authenticate(user=self.admin)
        published = self.client.post(
            '/api/users/announcements/',
            {
                'title': 'اطلاعیه مستقل',
                'body': 'وضعیت هشدار GPS نباید تغییر کند',
                'audience': 'all',
            },
            format='json',
        )
        self.assertEqual(published.status_code, 201, published.data)

        self.client.force_authenticate(user=self.main_user)
        marked = self.client.post(
            '/api/users/announcements/',
            {'mark_all': True},
            format='json',
        )
        self.assertEqual(marked.status_code, 200, marked.data)

        gps_state.refresh_from_db()
        self.assertEqual(gps_state.status, 'unread')
        announcement_state = DeviceAlertState.objects.get(
            user=self.main_user,
            announcement_id=published.data['announcement_id'],
        )
        self.assertEqual(announcement_state.status, 'read')


class PersonalAndTenantFinancialNotificationTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.today = timezone.localdate()
        self.personal = User.objects.create_user(
            username='financial-personal-owner',
            password='test-password-123',
            account_type='personal',
            role='personal_user',
        )
        self.other_personal = User.objects.create_user(
            username='financial-personal-other',
            password='test-password-123',
            account_type='personal',
            role='personal_user',
        )
        self.organization = Organization.objects.create(
            name='Financial Notification Org',
            code='FIN-NOTIF-ORG-001',
        )
        self.org_user = User.objects.create_user(
            username='financial-org-manager',
            password='test-password-123',
            account_type='organization',
            role='main_user',
            organization=self.organization,
        )
        self.admin = User.objects.create_user(
            username='financial-notification-admin',
            password='test-password-123',
            account_type='admin',
            role='site_admin',
            is_staff=True,
            is_superuser=True,
        )

    def make_contract(self, *, owner=None, organization=None, number='FIN-CONTRACT-001'):
        return Subscription.objects.create(
            contract_number=number,
            customer_type='personal' if owner else 'organization',
            user=owner,
            organization=organization,
            start_date=self.today - timedelta(days=10),
            end_date=self.today + timedelta(days=90),
            status='active',
            price=300000,
        )

    def make_plan(self, subscription, *, version=1):
        return SubscriptionInstallmentPlan.objects.create(
            subscription=subscription,
            version=version,
            scheduled_amount=300000,
            installment_count=3,
            interval_months=1,
            calculation_mode='equal',
            status='active',
        )

    def make_installment(self, plan, *, number, due_date, amount=100000):
        return SubscriptionInstallment.objects.create(
            plan=plan,
            number=number,
            amount=amount,
            due_date=due_date,
            status='active',
        )

    def test_personal_customer_receives_only_own_contract_and_financial_events(self):
        own_contract = self.make_contract(owner=self.personal, number='PRS-OWN-001')
        other_contract = self.make_contract(owner=self.other_personal, number='PRS-OTHER-001')
        own_plan = self.make_plan(own_contract)
        other_plan = self.make_plan(other_contract)
        due = self.make_installment(
            own_plan, number=1, due_date=self.today + timedelta(days=3)
        )
        self.make_installment(
            other_plan, number=1, due_date=self.today + timedelta(days=2)
        )
        payment = SubscriptionPayment.objects.create(
            subscription=own_contract,
            amount=50000,
            received_at=self.today,
            description='پرداخت آزمایشی',
        )

        self.client.force_authenticate(user=self.personal)
        response = self.client.get('/api/users/notifications/')

        self.assertEqual(response.status_code, 200)
        ids = [item['id'] for item in response.data['results']]
        self.assertIn(f'installment:{due.pk}:plan-{own_plan.pk}:{due.due_date}:due-soon', ids)
        self.assertIn(f'payment-received:{payment.pk}', ids)
        self.assertFalse(any('PRS-OTHER-001' in item['message'] for item in response.data['results']))

    def test_fully_paid_installment_does_not_generate_due_or_overdue_notification(self):
        contract = self.make_contract(owner=self.personal, number='PRS-PAID-001')
        plan = self.make_plan(contract)
        installment = self.make_installment(
            plan, number=1, due_date=self.today - timedelta(days=2)
        )
        payment = SubscriptionPayment.objects.create(
            subscription=contract,
            amount=100000,
            received_at=self.today,
        )
        SubscriptionPaymentAllocation.objects.create(
            payment=payment,
            installment=installment,
            allocation_type='installment',
            amount=100000,
        )

        self.client.force_authenticate(user=self.personal)
        response = self.client.get('/api/users/notifications/')

        self.assertEqual(response.status_code, 200)
        self.assertFalse(any(
            item['id'].startswith(f'installment:{installment.pk}:')
            for item in response.data['results']
        ))

    def test_cancelled_contract_does_not_generate_installment_reminders(self):
        contract = self.make_contract(owner=self.personal, number='PRS-CANCELLED-001')
        contract.status = 'cancelled'
        contract.save(update_fields=['status'])
        plan = self.make_plan(contract)
        installment = self.make_installment(
            plan, number=1, due_date=self.today - timedelta(days=1)
        )

        self.client.force_authenticate(user=self.personal)
        response = self.client.get('/api/users/notifications/')

        self.assertEqual(response.status_code, 200)
        self.assertFalse(any(
            item['id'].startswith(f'installment:{installment.pk}:')
            for item in response.data['results']
        ))

    def test_overdue_notification_uses_remaining_balance_not_original_amount(self):
        contract = self.make_contract(owner=self.personal, number='PRS-PARTIAL-001')
        plan = self.make_plan(contract)
        installment = self.make_installment(
            plan, number=1, due_date=self.today - timedelta(days=5)
        )
        payment = SubscriptionPayment.objects.create(
            subscription=contract,
            amount=40000,
            received_at=self.today,
        )
        SubscriptionPaymentAllocation.objects.create(
            payment=payment,
            installment=installment,
            allocation_type='installment',
            amount=40000,
        )

        self.client.force_authenticate(user=self.personal)
        response = self.client.get('/api/users/notifications/')

        overdue = next(
            item for item in response.data['results']
            if item['id'].startswith(f'installment:{installment.pk}:')
        )
        self.assertIn('مانده 60,000 ریال', overdue['message'])
        self.assertIn(':overdue', overdue['id'])

    def test_organization_customer_receives_its_own_financial_reminders(self):
        contract = self.make_contract(
            organization=self.organization, number='ORG-FIN-001'
        )
        plan = self.make_plan(contract)
        installment = self.make_installment(
            plan, number=1, due_date=self.today
        )

        self.client.force_authenticate(user=self.org_user)
        response = self.client.get('/api/users/notifications/')

        self.assertEqual(response.status_code, 200)
        self.assertTrue(any(
            item['id'].startswith(f'installment:{installment.pk}:')
            and item['title'] == 'سررسید قسط امروز است'
            for item in response.data['results']
        ))

    def test_site_admin_receives_financial_events_across_tenants(self):
        personal_contract = self.make_contract(
            owner=self.personal, number='PRS-ADMIN-VIEW-001'
        )
        org_contract = self.make_contract(
            organization=self.organization, number='ORG-ADMIN-VIEW-001'
        )
        personal_plan = self.make_plan(personal_contract)
        org_plan = self.make_plan(org_contract)
        personal_installment = self.make_installment(
            personal_plan, number=1, due_date=self.today - timedelta(days=1)
        )
        org_installment = self.make_installment(
            org_plan, number=1, due_date=self.today - timedelta(days=1)
        )

        self.client.force_authenticate(user=self.admin)
        response = self.client.get('/api/users/notifications/')

        ids = [item['id'] for item in response.data['results']]
        self.assertTrue(any(item.startswith(f'installment:{personal_installment.pk}:') for item in ids))
        self.assertTrue(any(item.startswith(f'installment:{org_installment.pk}:') for item in ids))

    def test_new_active_plan_version_replaces_old_plan_reminder_key(self):
        contract = self.make_contract(owner=self.personal, number='PRS-PLAN-VERSION-001')
        old_plan = self.make_plan(contract, version=1)
        old_installment = self.make_installment(
            old_plan, number=1, due_date=self.today + timedelta(days=2)
        )
        old_plan.status = 'superseded'
        old_plan.save(update_fields=['status'])
        new_plan = self.make_plan(contract, version=2)
        new_installment = self.make_installment(
            new_plan, number=1, due_date=self.today + timedelta(days=5)
        )

        self.client.force_authenticate(user=self.personal)
        response = self.client.get('/api/users/notifications/')
        ids = [item['id'] for item in response.data['results']]

        self.assertFalse(any(item.startswith(f'installment:{old_installment.pk}:') for item in ids))
        self.assertTrue(any(item.startswith(f'installment:{new_installment.pk}:') for item in ids))


    def test_personal_customer_can_mark_own_financial_notification_read(self):
        contract = self.make_contract(owner=self.personal, number='PRS-READ-STATE-001')
        plan = self.make_plan(contract)
        installment = self.make_installment(
            plan, number=1, due_date=self.today + timedelta(days=1)
        )
        self.client.force_authenticate(user=self.personal)
        listing = self.client.get('/api/users/notifications/')
        event = next(
            item for item in listing.data['results']
            if item['id'].startswith(f'installment:{installment.pk}:')
        )

        marked = self.client.post(
            '/api/users/notifications/',
            {'event_key': event['id']},
            format='json',
        )
        self.assertEqual(marked.status_code, 200)
        refreshed = self.client.get('/api/users/notifications/')
        matching = next(item for item in refreshed.data['results'] if item['id'] == event['id'])
        self.assertTrue(matching['is_read'])

    def test_contract_expiry_notifications_cover_upcoming_and_recently_expired_contracts(self):
        upcoming = self.make_contract(owner=self.personal, number='PRS-EXPIRING-001')
        upcoming.end_date = self.today + timedelta(days=10)
        upcoming.save(update_fields=['end_date'])
        expired = self.make_contract(owner=self.personal, number='PRS-EXPIRED-001')
        expired.end_date = self.today - timedelta(days=2)
        expired.save(update_fields=['end_date'])

        self.client.force_authenticate(user=self.personal)
        response = self.client.get('/api/users/notifications/')
        titles = [item['title'] for item in response.data['results']]
        messages = [item['message'] for item in response.data['results']]

        self.assertIn('موعد پایان قرارداد نزدیک است', titles)
        self.assertIn('قرارداد منقضی شده است', titles)
        self.assertTrue(any('PRS-EXPIRING-001' in message for message in messages))
        self.assertTrue(any('PRS-EXPIRED-001' in message for message in messages))


    def test_branch_manager_without_organization_fk_cannot_access_org_contract_or_finance(self):
        branch = Branch.objects.create(
            organization=self.organization,
            name='Financial Branch',
            code='FIN-BR-001',
        )
        branch_manager = User.objects.create_user(
            username='financial-branch-only',
            password='test-password-123',
            account_type='organization',
            role='branch_manager',
            branch=branch,
        )
        contract = self.make_contract(
            organization=self.organization, number='ORG-BRANCH-DETAIL-001'
        )
        plan = self.make_plan(contract)
        installment = self.make_installment(plan, number=1, due_date=self.today)

        self.client.force_authenticate(user=branch_manager)
        detail = self.client.get(f'/api/subscriptions/{contract.pk}/')
        notifications = self.client.get('/api/users/notifications/')

        self.assertEqual(detail.status_code, 404)
        self.assertFalse(any(
            item['id'].startswith(f'installment:{installment.pk}:')
            for item in notifications.data['results']
        ))

    def test_cancel_endpoint_records_contract_cancellation_notification(self):
        contract = self.make_contract(
            owner=self.personal, number='PRS-DESTROY-CANCEL-001'
        )
        self.client.force_authenticate(user=self.admin)

        cancelled = self.client.post(f'/api/subscriptions/{contract.pk}/cancel/', {}, format='json')
        self.assertEqual(cancelled.status_code, 200)

        notifications = self.client.get('/api/users/notifications/')
        self.assertEqual(notifications.status_code, 200)
        matches = [
            item for item in notifications.data['results']
            if item['id'].startswith('subscription-operation:')
            and 'لغو' in item['title']
            and contract.contract_number in item['message']
        ]
        self.assertEqual(len(matches), 1)

    def test_revise_installment_plan_endpoint_notifies_using_new_schedule(self):
        contract = self.make_contract(
            owner=self.personal, number='PRS-PLAN-ENDPOINT-001'
        )
        old_plan = self.make_plan(contract)
        old_installment = self.make_installment(
            old_plan, number=1, due_date=self.today + timedelta(days=20)
        )
        self.make_installment(
            old_plan, number=2, due_date=self.today + timedelta(days=50)
        )
        self.make_installment(
            old_plan, number=3, due_date=self.today + timedelta(days=80)
        )
        self.client.force_authenticate(user=self.admin)

        response = self.client.post(
            f'/api/subscriptions/{contract.pk}/revise_installment_plan/',
            {
                'installment_count': 2,
                'interval_months': 2,
                'calculation_mode': 'equal',
                'surplus_policy': 'credit',
                'first_due_date': (self.today + timedelta(days=3)).isoformat(),
            },
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)

        old_plan.refresh_from_db()
        self.assertEqual(old_plan.status, 'superseded')
        new_plan = contract.installment_plans.get(status='active')
        self.assertEqual(new_plan.installments.count(), 2)

        notifications = self.client.get('/api/users/notifications/')
        ids = [item['id'] for item in notifications.data['results']]
        self.assertIn(f'installment-plan:{new_plan.pk}', ids)
        self.assertTrue(any(
            item.startswith(f'installment:{installment.pk}:plan-{new_plan.pk}:')
            for installment in new_plan.installments.all()
            for item in ids
        ))
        self.assertFalse(any(
            item.startswith(f'installment:{old_installment.pk}:')
            for item in ids
        ))

    def test_organization_and_branch_manager_notifications_are_tenant_scoped(self):
        own_contract = self.make_contract(
            organization=self.organization, number='ORG-SCOPE-OWN-001'
        )
        from organizations.models import SubscriptionOperation
        own_operation = SubscriptionOperation.objects.create(
            subscription=own_contract,
            operation_type='modify',
        )
        other_org = Organization.objects.create(
            name='Other Notification Tenant', code='FIN-NOTIF-ORG-099'
        )
        other_contract = self.make_contract(
            organization=other_org, number='ORG-SCOPE-OTHER-001'
        )
        own_plan = self.make_plan(own_contract)
        other_plan = self.make_plan(other_contract)
        own_installment = self.make_installment(
            own_plan, number=1, due_date=self.today
        )
        other_installment = self.make_installment(
            other_plan, number=1, due_date=self.today
        )
        branch = Branch.objects.create(
            organization=self.organization,
            name='Scoped Branch',
            code='FIN-SCOPE-BR-001',
        )
        branch_manager = User.objects.create_user(
            username='financial-scope-branch',
            password='test-password-123',
            account_type='organization',
            role='branch_manager',
            branch=branch,
        )

        self.client.force_authenticate(user=self.org_user)
        organization_notifications = self.client.get('/api/users/notifications/')
        self.assertEqual(organization_notifications.status_code, 200)
        organization_ids = [item['id'] for item in organization_notifications.data['results']]
        self.assertTrue(any(
            item.startswith(f'installment:{own_installment.pk}:')
            for item in organization_ids
        ))
        self.assertIn(f'subscription-operation:{own_operation.pk}', organization_ids)
        self.assertFalse(any(
            item.startswith(f'installment:{other_installment.pk}:')
            for item in organization_ids
        ))
        self.assertFalse(any(
            'ORG-SCOPE-OTHER-001' in item['message']
            for item in organization_notifications.data['results']
        ))

        self.client.force_authenticate(user=branch_manager)
        branch_notifications = self.client.get('/api/users/notifications/')
        self.assertEqual(branch_notifications.status_code, 200)
        branch_ids = [item['id'] for item in branch_notifications.data['results']]
        self.assertFalse(any(item.startswith('installment:') for item in branch_ids))
        self.assertFalse(any(item.startswith('payment-received:') for item in branch_ids))
        self.assertFalse(any(item.startswith('subscription-operation:') for item in branch_ids))

    def test_contract_suspend_activate_and_cancel_operations_generate_notifications(self):
        contract = self.make_contract(
            owner=self.personal, number='PRS-LIFECYCLE-NOTIF-001'
        )
        self.client.force_authenticate(user=self.admin)

        suspended = self.client.post(
            f'/api/subscriptions/{contract.pk}/suspend/',
            {'notes': 'تعلیق برای آزمون اعلان‌ها'}, format='json'
        )
        self.assertEqual(suspended.status_code, 200, suspended.data)
        self.assertEqual(suspended.data['status'], 'suspended')

        activated = self.client.post(
            f'/api/subscriptions/{contract.pk}/activate/', {}, format='json'
        )
        self.assertEqual(activated.status_code, 200, activated.data)
        self.assertEqual(activated.data['status'], 'active')

        cancelled = self.client.post(
            f'/api/subscriptions/{contract.pk}/cancel/', {}, format='json'
        )
        self.assertEqual(cancelled.status_code, 200, cancelled.data)
        self.assertEqual(cancelled.data['status'], 'cancelled')

        self.client.force_authenticate(user=self.personal)
        response = self.client.get('/api/users/notifications/')
        self.assertEqual(response.status_code, 200)
        events = [
            item for item in response.data['results']
            if item['id'].startswith('subscription-operation:')
            and contract.contract_number in item['message']
        ]
        titles = [item['title'] for item in events]
        self.assertEqual(len(events), 3)
        self.assertTrue(any('تعلیق' in title for title in titles))
        self.assertTrue(any('فعال‌سازی' in title or 'فعال سازی' in title for title in titles))
        self.assertTrue(any('لغو' in title for title in titles))

    def test_contract_renewal_operation_generates_notification(self):
        contract = self.make_contract(
            owner=self.personal, number='PRS-RENEW-NOTIF-001'
        )
        new_end_date = (contract.end_date + timedelta(days=90)).isoformat()
        self.client.force_authenticate(user=self.admin)

        response = self.client.post(
            f'/api/subscriptions/{contract.pk}/renew/',
            {'new_end_date': new_end_date, 'notes': 'تمدید آزمایشی'},
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['end_date'], new_end_date)

        self.client.force_authenticate(user=self.personal)
        notifications = self.client.get('/api/users/notifications/')
        self.assertEqual(notifications.status_code, 200)
        matches = [
            item for item in notifications.data['results']
            if item['id'].startswith('subscription-operation:')
            and 'تمدید' in item['title']
            and contract.contract_number in item['message']
        ]
        self.assertEqual(len(matches), 1)

class OrganizationRelatedUsersQueryTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(name='Related Users Organization', code='RELATED-USERS-ORG-001')
        self.other_organization = Organization.objects.create(name='Other Related Users Organization', code='RELATED-USERS-ORG-002')
        self.branch = Branch.objects.create(organization=self.organization, name='Related Users Branch', code='RELATED-USERS-BR-001')
        self.other_branch = Branch.objects.create(organization=self.other_organization, name='Other Related Users Branch', code='RELATED-USERS-BR-002')
        self.manager = User.objects.create_user(username='related-users-main', password='test-password-123', account_type='organization', role='main_user', organization=self.organization)
        self.legacy_branch_manager = User.objects.create_user(username='related-users-legacy', password='test-password-123', account_type='organization', role='branch_manager', branch=self.branch)
        self.direct_branch_manager = User.objects.create_user(username='related-users-direct', password='test-password-123', account_type='organization', role='branch_manager', organization=self.organization)
        self.other_branch_manager = User.objects.create_user(username='related-users-other', password='test-password-123', account_type='organization', role='branch_manager', branch=self.other_branch)
        self.client = APIClient()
        self.client.force_authenticate(user=self.manager)

    def test_company_filter_includes_direct_and_legacy_branch_users(self):
        response = self.client.get('/api/users/', {'organization': self.organization.pk})
        self.assertEqual(response.status_code, 200, response.data)
        results = response.data['results'] if isinstance(response.data, dict) else response.data
        returned_ids = {item['id'] for item in results}
        self.assertIn(self.legacy_branch_manager.pk, returned_ids)
        self.assertIn(self.direct_branch_manager.pk, returned_ids)
        self.assertNotIn(self.other_branch_manager.pk, returned_ids)

    def test_company_manager_cannot_expand_user_list_to_another_tenant(self):
        response = self.client.get('/api/users/', {'organization': self.other_organization.pk})
        self.assertEqual(response.status_code, 200, response.data)
        results = response.data['results'] if isinstance(response.data, dict) else response.data
        self.assertEqual(results, [])

    def test_conflicting_organization_and_branch_relations_do_not_leak_users(self):
        mismatch_branch = Branch.objects.create(
            organization=self.organization,
            name='Mismatch Branch',
            code='RELATED-USERS-MISMATCH-BR',
        )
        reverse_mismatch_branch = Branch.objects.create(
            organization=self.other_organization,
            name='Reverse Mismatch Branch',
            code='RELATED-USERS-REVERSE-MISMATCH-BR',
        )
        mismatched_user = User.objects.create_user(username='related-users-mismatch', password='test-password-123', account_type='organization', role='branch_manager', organization=self.other_organization, branch=mismatch_branch)
        reverse_mismatch_user = User.objects.create_user(username='related-users-reverse-mismatch', password='test-password-123', account_type='organization', role='branch_manager', organization=self.organization, branch=reverse_mismatch_branch)
        response = self.client.get('/api/users/', {'organization': self.organization.pk})
        self.assertEqual(response.status_code, 200, response.data)
        results = response.data['results'] if isinstance(response.data, dict) else response.data
        returned_ids = {item['id'] for item in results}
        self.assertNotIn(mismatched_user.pk, returned_ids)
        self.assertNotIn(reverse_mismatch_user.pk, returned_ids)



class BusinessNotificationPaginationTests(SimpleTestCase):
    def test_requested_page_returns_only_its_bounded_slice_and_metadata(self):
        request = Request(APIRequestFactory().get(
            '/api/users/notifications/?page=2&page_size=2'
        ))
        items = [{'id': value} for value in range(5)]

        response = paginate_notification_results(
            request, items, {'all_total': 5}, default_limit=200
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual([item['id'] for item in response.data['results']], [2, 3])
        self.assertEqual(response.data['pagination'], {
            'count': 5,
            'page': 2,
            'page_size': 2,
            'total_pages': 3,
            'next': 3,
            'previous': 1,
        })

    def test_legacy_request_keeps_existing_two_hundred_item_limit(self):
        request = Request(APIRequestFactory().get('/api/users/notifications/'))
        items = [{'id': value} for value in range(205)]

        response = paginate_notification_results(
            request, items, {'all_total': 205}, default_limit=200
        )

        self.assertEqual(len(response.data['results']), 200)
        self.assertEqual(response.data['counts']['all_total'], 205)

    def test_invalid_page_parameters_return_bad_request(self):
        request = Request(APIRequestFactory().get(
            '/api/users/notifications/?page=zero&page_size=10'
        ))
        response = paginate_notification_results(request, [], {})

        self.assertEqual(response.status_code, 400)



class UserDefaultLandingPageTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='landing-page-admin',
            password='test-password-123',
            role='site_admin',
            account_type='admin',
        )
        self.target = User.objects.create_user(
            username='landing-page-target',
            password='test-password-123',
            role='personal_user',
            account_type='personal',
        )
        today = timezone.localdate()
        Subscription.objects.create(
            contract_number='LANDING-PAGE-PERSONAL-001',
            customer_type='personal',
            user=self.target,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=30),
            status='active',
        )

    def test_login_returns_the_users_default_landing_page(self):
        self.target.default_landing_page = 'vehicles'
        self.target.save(update_fields=['default_landing_page'])

        response = self.client.post(
            '/api/auth/login/',
            {'username': self.target.username, 'password': 'test-password-123'},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['user']['default_landing_page'], 'vehicles')

    def test_existing_users_default_to_dashboard(self):
        self.assertEqual(self.target.default_landing_page, 'dashboard')

    def test_site_admin_can_update_a_users_default_landing_page(self):
        self.client.force_authenticate(user=self.admin)

        response = self.client.patch(
            f'/api/users/{self.target.pk}/',
            {'default_landing_page': 'map'},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.target.refresh_from_db()
        self.assertEqual(self.target.default_landing_page, 'map')
        self.assertEqual(response.data['default_landing_page'], 'map')

    def test_user_cannot_be_assigned_a_page_forbidden_to_their_role(self):
        self.client.force_authenticate(user=self.admin)

        response = self.client.patch(
            f'/api/users/{self.target.pk}/',
            {'default_landing_page': 'liveLogs'},
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.target.refresh_from_db()
        self.assertEqual(self.target.default_landing_page, 'dashboard')

    def test_role_change_resets_an_incompatible_landing_page_to_dashboard(self):
        another_admin = User.objects.create_user(
            username='landing-page-admin-2',
            password='test-password-123',
            role='site_admin',
            account_type='admin',
        )
        self.target.role = 'site_admin'
        self.target.account_type = 'admin'
        self.target.default_landing_page = 'liveLogs'
        self.target.save(update_fields=['role', 'account_type', 'default_landing_page'])

        self.client.force_authenticate(user=self.admin)
        response = self.client.patch(
            f'/api/users/{self.target.pk}/',
            {'role': 'personal_user', 'account_type': 'personal'},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.target.refresh_from_db()
        self.assertEqual(self.target.role, 'personal_user')
        self.assertEqual(self.target.default_landing_page, 'dashboard')
        self.assertTrue(another_admin.is_active)
