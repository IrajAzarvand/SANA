from datetime import timedelta

from django.test import TestCase, RequestFactory
from django.contrib import admin as django_admin
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User, UserSession
from accounts.admin import UserAdmin
from organizations.models import Organization, Branch


class UserManagementRoleBoundaryTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.organization = Organization.objects.create(name='Role Test Org', code='ROLE-ORG')
        self.other_organization = Organization.objects.create(name='Other Role Org', code='ROLE-ORG-2')
        self.branch = Branch.objects.create(
            organization=self.organization, name='Role Test Branch', code='ROLE-BRANCH'
        )
        self.other_branch = Branch.objects.create(
            organization=self.other_organization, name='Other Branch', code='ROLE-BRANCH-2'
        )
        self.second_branch = Branch.objects.create(
            organization=self.organization, name='Second Role Test Branch', code='ROLE-BRANCH-SECOND'
        )
        self.admin = User.objects.create_user(
            username='role-admin', password='test-password-123',
            role='site_admin', account_type='admin', is_staff=True, is_superuser=True,
        )
        self.company_manager = User.objects.create_user(
            username='role-company-manager', password='test-password-123',
            role='main_user', account_type='organization', organization=self.organization,
        )
        self.branch_manager = User.objects.create_user(
            username='role-branch-manager', password='test-password-123',
            role='branch_manager', account_type='organization',
            organization=self.organization, branch=self.branch,
        )

    def test_branch_manager_cannot_read_full_organization_details(self):
        self.client.force_authenticate(self.branch_manager)

        own_profile = self.client.get('/api/users/me/')
        self.assertEqual(own_profile.status_code, 200)
        self.assertIsNone(own_profile.data['organization_data'])

        own_user_list = self.client.get('/api/users/')
        self.assertEqual(own_user_list.status_code, 200)
        payload = own_user_list.data['results'] if isinstance(own_user_list.data, dict) else own_user_list.data
        self.assertEqual(len(payload), 1)
        self.assertIsNone(payload[0]['organization_data'])

        self.client.force_authenticate(self.admin)
        admin_list = self.client.get('/api/users/')
        self.assertEqual(admin_list.status_code, 200)
        admin_payload = admin_list.data['results'] if isinstance(admin_list.data, dict) else admin_list.data
        branch_user = next(item for item in admin_payload if item['id'] == self.branch_manager.id)
        self.assertEqual(branch_user['organization_data']['code'], self.organization.code)

    def test_branch_manager_responses_do_not_expose_parent_organization(self):
        from accounts.serializers import CustomTokenObtainPairSerializer
        from fleet.models import Driver

        self.client.force_authenticate(self.branch_manager)

        profile = self.client.get('/api/users/me/')
        self.assertEqual(profile.status_code, 200)
        self.assertIsNone(profile.data['organization'])
        self.assertIsNone(profile.data['organization_name'])
        self.assertIsNone(profile.data['organization_data'])

        branch_list = self.client.get('/api/branches/')
        self.assertEqual(branch_list.status_code, 200)
        branch_payload = branch_list.data['results'] if isinstance(branch_list.data, dict) else branch_list.data
        own_branch = next(item for item in branch_payload if item['id'] == self.branch.id)
        self.assertIsNone(own_branch['organization'])
        self.assertIsNone(own_branch['organization_name'])

        branch_detail = self.client.get(f'/api/branches/{self.branch.id}/')
        self.assertEqual(branch_detail.status_code, 200)
        self.assertIsNone(branch_detail.data['organization'])
        self.assertIsNone(branch_detail.data['organization_name'])

        Driver.objects.create(
            first_name='Branch',
            last_name='Driver',
            mobile='09120000000',
            organization=self.organization,
            branch=self.branch,
        )
        drivers = self.client.get('/api/drivers/')
        self.assertEqual(drivers.status_code, 200)
        driver_payload = drivers.data['results'] if isinstance(drivers.data, dict) else drivers.data
        self.assertEqual(len(driver_payload), 1)
        self.assertIsNone(driver_payload[0]['organization'])
        self.assertIsNone(driver_payload[0]['organization_name'])

        token = CustomTokenObtainPairSerializer.get_token(self.branch_manager)
        self.assertNotIn('organization_id', token.payload)
        self.assertNotIn('organization_name', token.payload)
        self.assertEqual(token.payload['branch_id'], self.branch.id)

    def test_branch_manager_user_list_contains_only_self(self):
        User.objects.create_user(
            username='another-branch-user', password='test-password-123',
            role='branch_manager', account_type='organization',
            organization=self.organization, branch=self.second_branch,
        )
        self.client.force_authenticate(self.branch_manager)
        response = self.client.get('/api/users/')
        self.assertEqual(response.status_code, 200)
        payload = response.data['results'] if isinstance(response.data, dict) else response.data
        self.assertEqual([item['id'] for item in payload], [self.branch_manager.id])

    def test_company_manager_can_manage_legacy_branch_user_without_organization_fk(self):
        legacy_user = User.objects.create_user(
            username='legacy-branch-user', password='test-password-123',
            role='branch_manager', account_type='organization', branch=self.second_branch,
        )
        self.client.force_authenticate(self.company_manager)
        listed = self.client.get('/api/users/')
        payload = listed.data['results'] if isinstance(listed.data, dict) else listed.data
        self.assertIn(legacy_user.id, [item['id'] for item in payload])
        legacy_payload = next(item for item in payload if item['id'] == legacy_user.id)
        self.assertEqual(legacy_payload['organization_name'], self.organization.name)
        archived = self.client.post(f'/api/users/{legacy_user.id}/archive/', {}, format='json')
        self.assertEqual(archived.status_code, 200)

    def test_company_manager_does_not_list_branch_manager_with_mismatched_tenant_links(self):
        inconsistent = User.objects.create_user(
            username='tenant-mismatch-branch-manager', password='test-password-123',
            role='branch_manager', account_type='organization',
            organization=self.organization, branch=self.other_branch,
        )
        self.client.force_authenticate(self.company_manager)
        response = self.client.get('/api/users/')
        self.assertEqual(response.status_code, 200)
        payload = response.data['results'] if isinstance(response.data, dict) else response.data
        self.assertNotIn(inconsistent.id, [item['id'] for item in payload])

    def test_branch_manager_cannot_create_or_archive_users(self):
        self.client.force_authenticate(self.branch_manager)
        create_response = self.client.post('/api/users/', {
            'username': 'forbidden-new-user',
            'password': 'test-password-123',
            'account_type': 'organization',
            'role': 'branch_manager',
            'organization': self.organization.id,
            'branch': self.branch.id,
        }, format='json')
        self.assertEqual(create_response.status_code, 403)

        target = User.objects.create_user(
            username='archive-target', password='test-password-123',
            role='branch_manager', account_type='organization',
            organization=self.organization, branch=self.second_branch,
        )
        archive_response = self.client.post(f'/api/users/{target.id}/archive/', {}, format='json')
        self.assertEqual(archive_response.status_code, 403)

    def test_branch_manager_cannot_create_vehicles_or_devices(self):
        self.client.force_authenticate(self.branch_manager)
        vehicle_response = self.client.post('/api/vehicles/', {
            'plate': '12الف345',
            'branch': self.branch.id,
        }, format='json')
        device_response = self.client.post('/api/devices/', {
            'imei': '123456789012345',
            'branch': self.branch.id,
        }, format='json')
        self.assertEqual(vehicle_response.status_code, 403)
        self.assertEqual(device_response.status_code, 403)

    def test_company_manager_can_deactivate_user_and_sessions_are_revoked(self):
        target = User.objects.create_user(
            username='deactivate-target', password='test-password-123',
            role='branch_manager', account_type='organization',
            organization=self.organization, branch=self.second_branch,
        )
        session = UserSession.objects.create(
            user=target, expires_at=timezone.now() + timedelta(hours=2),
        )
        self.client.force_authenticate(self.company_manager)
        response = self.client.patch(
            f'/api/users/{target.id}/',
            {'is_active': False},
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        target.refresh_from_db()
        session.refresh_from_db()
        self.assertFalse(target.is_active)
        self.assertIsNotNone(session.revoked_at)

    def test_branch_manager_cannot_manage_branches_or_drivers(self):
        self.client.force_authenticate(self.branch_manager)
        branch_response = self.client.post('/api/branches/', {
            'name': 'Forbidden Branch', 'code': 'FORBIDDEN', 'organization': self.organization.id,
        }, format='json')
        driver_response = self.client.post('/api/drivers/', {
            'first_name': 'Test', 'last_name': 'Driver', 'organization': self.organization.id,
            'branch': self.branch.id,
        }, format='json')
        self.assertEqual(branch_response.status_code, 403)
        self.assertEqual(driver_response.status_code, 403)

    def test_company_manager_can_create_branch_manager_only_in_own_organization(self):
        self.client.force_authenticate(self.company_manager)
        allowed = self.client.post('/api/users/', {
            'username': 'new-branch-manager',
            'password': 'test-password-123',
            'account_type': 'organization',
            'role': 'branch_manager',
            'branch': self.second_branch.id,
        }, format='json')
        self.assertEqual(allowed.status_code, 201)
        self.assertEqual(allowed.data['organization'], self.organization.id)

        denied = self.client.post('/api/users/', {
            'username': 'foreign-branch-manager',
            'password': 'test-password-123',
            'account_type': 'organization',
            'role': 'branch_manager',
            'branch': self.other_branch.id,
        }, format='json')
        self.assertEqual(denied.status_code, 400)

    def test_destroy_archives_user_and_revokes_sessions_instead_of_deleting(self):
        self.client.force_authenticate(self.company_manager)
        target = User.objects.create_user(
            username='archive-me', password='test-password-123',
            role='branch_manager', account_type='organization',
            organization=self.organization, branch=self.second_branch,
        )
        session = UserSession.objects.create(
            user=target, expires_at=timezone.now() + timedelta(hours=2),
        )
        delete_response = self.client.delete(f'/api/users/{target.id}/')
        self.assertEqual(delete_response.status_code, 405, delete_response.data)
        target.refresh_from_db()
        session.refresh_from_db()
        self.assertIsNone(target.archived_at)
        self.assertTrue(target.is_active)
        self.assertIsNone(session.revoked_at)

        archive_response = self.client.post(f'/api/users/{target.id}/archive/', {}, format='json')
        self.assertEqual(archive_response.status_code, 200, archive_response.data)
        target.refresh_from_db()
        session.refresh_from_db()
        self.assertIsNotNone(target.archived_at)
        self.assertFalse(target.is_active)
        self.assertIsNotNone(session.revoked_at)
        self.assertTrue(User.objects.filter(pk=target.pk).exists())

        restore_response = self.client.post(f'/api/users/{target.id}/restore/', {}, format='json')
        self.assertEqual(restore_response.status_code, 200)
        target.refresh_from_db()
        self.assertIsNone(target.archived_at)
        self.assertTrue(target.is_active)

    def test_company_manager_cannot_archive_users_outside_own_organization(self):
        foreign = User.objects.create_user(
            username='foreign-user', password='test-password-123',
            role='branch_manager', account_type='organization',
            organization=self.other_organization, branch=self.other_branch,
        )
        self.client.force_authenticate(self.company_manager)
        response = self.client.post(f'/api/users/{foreign.id}/archive/', {}, format='json')
        self.assertEqual(response.status_code, 404)


    def test_api_created_site_admin_gets_django_admin_permissions(self):
        self.client.force_authenticate(self.admin)
        response = self.client.post('/api/users/', {
            'username': 'new-site-admin',
            'password': 'test-password-123',
            'account_type': 'admin',
            'role': 'site_admin',
        }, format='json')
        self.assertEqual(response.status_code, 201)
        created = User.objects.get(username='new-site-admin')
        self.assertTrue(created.is_staff)
        self.assertTrue(created.is_superuser)

    def test_demoting_site_admin_revokes_django_admin_permissions(self):
        second_admin = User.objects.create_user(
            username='second-site-admin', password='test-password-123',
            role='site_admin', account_type='admin', is_staff=True, is_superuser=True,
        )
        self.client.force_authenticate(self.admin)
        response = self.client.patch(
            f'/api/users/{second_admin.id}/',
            {'role': 'personal_user', 'account_type': 'personal'},
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        second_admin.refresh_from_db()
        self.assertEqual(second_admin.role, 'personal_user')
        self.assertFalse(second_admin.is_staff)
        self.assertFalse(second_admin.is_superuser)

    def test_site_admin_cannot_demote_or_deactivate_own_account(self):
        self.client.force_authenticate(self.admin)
        demote = self.client.patch(
            f'/api/users/{self.admin.id}/',
            {'role': 'personal_user', 'account_type': 'personal'},
            format='json',
        )
        deactivate = self.client.patch(
            f'/api/users/{self.admin.id}/',
            {'is_active': False},
            format='json',
        )
        self.assertEqual(demote.status_code, 400)
        self.assertEqual(deactivate.status_code, 400)
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.role, 'site_admin')
        self.assertTrue(self.admin.is_active)
        self.assertTrue(self.admin.is_staff)
        self.assertTrue(self.admin.is_superuser)


    def test_archiving_site_admin_revokes_sessions_without_removing_last_admin(self):
        second_admin = User.objects.create_user(
            username='archived-site-admin', password='test-password-123',
            role='site_admin', account_type='admin', is_staff=True, is_superuser=True,
        )
        session = UserSession.objects.create(
            user=second_admin, expires_at=timezone.now() + timedelta(hours=2),
        )
        self.client.force_authenticate(self.admin)
        response = self.client.post(f'/api/users/{second_admin.id}/archive/', {}, format='json')
        self.assertEqual(response.status_code, 200)
        second_admin.refresh_from_db()
        session.refresh_from_db()
        self.assertIsNotNone(second_admin.archived_at)
        self.assertFalse(second_admin.is_active)
        self.assertIsNotNone(session.revoked_at)
        self.assertTrue(User.objects.filter(role='site_admin', is_active=True).exists())

    def test_restoring_site_admin_restores_django_admin_permissions(self):
        target = User.objects.create_user(
            username='restore-site-admin', password='test-password-123',
            role='site_admin', account_type='admin',
        )
        # Simulate a legacy row whose Django admin flags drifted from its role.
        target.is_staff = False
        target.is_superuser = False
        target.save(update_fields=['is_staff', 'is_superuser'])
        self.client.force_authenticate(self.admin)
        archived = self.client.post(f'/api/users/{target.id}/archive/', {}, format='json')
        self.assertEqual(archived.status_code, 200)
        restored = self.client.post(f'/api/users/{target.id}/restore/', {}, format='json')
        self.assertEqual(restored.status_code, 200)
        target.refresh_from_db()
        self.assertTrue(target.is_staff)
        self.assertTrue(target.is_superuser)


    def test_django_admin_save_model_synchronizes_role_permissions(self):
        request = RequestFactory().post('/admin/accounts/user/')
        request.user = self.admin
        model_admin = UserAdmin(User, django_admin.site)
        target = User.objects.create_user(
            username='admin-ui-target', password='test-password-123',
            role='site_admin', account_type='admin', is_staff=True, is_superuser=True,
        )
        target.role = 'personal_user'
        target.account_type = 'personal'
        model_admin.save_model(request, target, form=None, change=True)
        target.refresh_from_db()
        self.assertFalse(target.is_staff)
        self.assertFalse(target.is_superuser)

    def test_django_admin_cannot_demote_or_deactivate_own_account(self):
        request = RequestFactory().post('/admin/accounts/user/')
        request.user = self.admin
        model_admin = UserAdmin(User, django_admin.site)
        self.admin.role = 'personal_user'
        self.admin.account_type = 'personal'
        with self.assertRaises(DjangoValidationError):
            model_admin.save_model(request, self.admin, form=None, change=True)
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.role, 'site_admin')
        self.assertTrue(self.admin.is_active)


    def test_user_manager_keeps_site_admin_role_and_permissions_consistent(self):
        admin_user = User.objects.create_user(
            username='manager-created-admin', password='test-password-123',
            role='site_admin', account_type='admin',
        )
        ordinary_user = User.objects.create_user(
            username='manager-created-ordinary', password='test-password-123',
            role='personal_user', account_type='personal', is_staff=True, is_superuser=True,
        )
        self.assertTrue(admin_user.is_staff)
        self.assertTrue(admin_user.is_superuser)
        self.assertFalse(ordinary_user.is_staff)
        self.assertFalse(ordinary_user.is_superuser)

    def test_create_superuser_rejects_non_admin_application_role(self):
        with self.assertRaises(ValueError):
            User.objects.create_superuser(
                username='invalid-superuser-role', password='test-password-123',
                role='main_user', account_type='organization',
            )


    def test_site_admin_role_change_revokes_all_existing_sessions(self):
        target = User.objects.create_user(
            username='role-change-session-target', password='test-password-123',
            role='site_admin', account_type='admin',
        )
        session = UserSession.objects.create(
            user=target, expires_at=timezone.now() + timedelta(hours=2),
        )
        self.client.force_authenticate(self.admin)
        response = self.client.patch(
            f'/api/users/{target.id}/',
            {'role': 'personal_user', 'account_type': 'personal'},
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        session.refresh_from_db()
        self.assertIsNotNone(session.revoked_at)

    def test_company_manager_branch_transfer_revokes_user_sessions(self):
        other_branch = Branch.objects.create(
            organization=self.organization, name='Third Branch', code='ROLE-BRANCH-3'
        )
        target = User.objects.create_user(
            username='branch-transfer-session-target', password='test-password-123',
            role='branch_manager', account_type='organization',
            organization=self.organization, branch=self.second_branch,
        )
        session = UserSession.objects.create(
            user=target, expires_at=timezone.now() + timedelta(hours=2),
        )
        self.client.force_authenticate(self.company_manager)
        response = self.client.patch(
            f'/api/users/{target.id}/',
            {'branch': other_branch.id},
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        session.refresh_from_db()
        self.assertIsNotNone(session.revoked_at)


    def test_django_admin_access_scope_change_revokes_sessions(self):
        request = RequestFactory().post('/admin/accounts/user/')
        request.user = self.admin
        model_admin = UserAdmin(User, django_admin.site)
        target = User.objects.create_user(
            username='admin-ui-branch-transfer', password='test-password-123',
            role='branch_manager', account_type='organization',
            organization=self.organization, branch=self.second_branch,
        )
        other_branch = Branch.objects.create(
            organization=self.organization, name='Admin UI Second Branch', code='ROLE-BRANCH-4'
        )
        session = UserSession.objects.create(
            user=target, expires_at=timezone.now() + timedelta(hours=2),
        )
        target.branch = other_branch
        model_admin.save_model(request, target, form=None, change=True)
        session.refresh_from_db()
        self.assertIsNotNone(session.revoked_at)


    def test_django_admin_rejects_role_account_type_mismatch(self):
        request = RequestFactory().post('/admin/accounts/user/')
        request.user = self.admin
        model_admin = UserAdmin(User, django_admin.site)
        target = User(
            username='invalid-admin-account-type',
            role='site_admin',
            account_type='personal',
        )
        with self.assertRaises(DjangoValidationError):
            model_admin.save_model(request, target, form=None, change=False)

    def test_django_admin_rejects_branch_from_another_organization(self):
        request = RequestFactory().post('/admin/accounts/user/')
        request.user = self.admin
        model_admin = UserAdmin(User, django_admin.site)
        target = User(
            username='invalid-admin-branch-link',
            role='branch_manager',
            account_type='organization',
            organization=self.organization,
            branch=self.other_branch,
        )
        with self.assertRaises(DjangoValidationError):
            model_admin.save_model(request, target, form=None, change=False)


    def test_user_manager_defaults_account_type_from_role_and_rejects_mismatch(self):
        site_admin = User.objects.create_user(
            username='manager-admin-default-type', password='test-password-123',
            role='site_admin',
        )
        self.assertEqual(site_admin.account_type, 'admin')
        self.assertTrue(site_admin.is_staff)
        self.assertTrue(site_admin.is_superuser)
        with self.assertRaises(ValueError):
            User.objects.create_user(
                username='manager-role-type-mismatch', password='test-password-123',
                role='branch_manager', account_type='personal',
            )


    def test_user_manager_rejects_unknown_application_role(self):
        with self.assertRaises(ValueError):
            User.objects.create_user(
                username='manager-invalid-role', password='test-password-123',
                role='unknown_role',
            )


    def test_django_admin_cannot_reactivate_archived_user_without_restore(self):
        request = RequestFactory().post('/admin/accounts/user/')
        request.user = self.admin
        model_admin = UserAdmin(User, django_admin.site)
        target = User.objects.create_user(
            username='archived-admin-ui-target', password='test-password-123',
            role='branch_manager', account_type='organization',
            organization=self.organization, branch=self.second_branch,
        )
        target.is_active = False
        target.archived_at = timezone.now()
        target.archived_was_active = True
        target.save(update_fields=['is_active', 'archived_at', 'archived_was_active'])
        target.is_active = True
        with self.assertRaises(DjangoValidationError):
            model_admin.save_model(request, target, form=None, change=True)
        target.refresh_from_db()
        self.assertFalse(target.is_active)
        self.assertIsNotNone(target.archived_at)


    def test_archived_user_cannot_be_reactivated_through_update_api(self):
        target = User.objects.create_user(
            username='archived-api-reactivation-target', password='test-password-123',
            role='branch_manager', account_type='organization',
            organization=self.organization, branch=self.second_branch,
        )
        target.is_active = False
        target.archived_at = timezone.now()
        target.archived_was_active = True
        target.save(update_fields=['is_active', 'archived_at', 'archived_was_active'])
        self.client.force_authenticate(self.admin)
        response = self.client.patch(
            f'/api/users/{target.id}/?archived=true',
            {'is_active': True},
            format='json',
        )
        self.assertEqual(response.status_code, 400)
        target.refresh_from_db()
        self.assertFalse(target.is_active)
        self.assertIsNotNone(target.archived_at)


    def test_personal_user_can_only_read_own_user_record(self):
        personal = User.objects.create_user(
            username='role-personal-user', password='test-password-123',
            role='personal_user', account_type='personal',
        )
        another = User.objects.create_user(
            username='another-role-personal-user', password='test-password-123',
            role='personal_user', account_type='personal',
        )
        self.client.force_authenticate(personal)
        listing = self.client.get('/api/users/')
        self.assertEqual(listing.status_code, 200)
        payload = listing.data['results'] if isinstance(listing.data, dict) else listing.data
        self.assertEqual([item['id'] for item in payload], [personal.id])
        own_detail = self.client.get(f'/api/users/{personal.id}/')
        other_detail = self.client.get(f'/api/users/{another.id}/')
        self.assertEqual(own_detail.status_code, 200)
        self.assertEqual(other_detail.status_code, 404)

    def test_branch_manager_cannot_read_another_user_detail(self):
        another = User.objects.create_user(
            username='other-branch-user-detail', password='test-password-123',
            role='branch_manager', account_type='organization',
            organization=self.organization, branch=self.second_branch,
        )
        self.client.force_authenticate(self.branch_manager)
        response = self.client.get(f'/api/users/{another.id}/')
        self.assertEqual(response.status_code, 404)

    def test_company_manager_cannot_update_or_restore_foreign_user(self):
        foreign = User.objects.create_user(
            username='foreign-user-management-target', password='test-password-123',
            role='branch_manager', account_type='organization',
            organization=self.other_organization, branch=self.other_branch,
        )
        foreign.is_active = False
        foreign.archived_at = timezone.now()
        foreign.archived_was_active = True
        foreign.save(update_fields=['is_active', 'archived_at', 'archived_was_active'])

        self.client.force_authenticate(self.company_manager)
        update_response = self.client.patch(
            f'/api/users/{foreign.id}/?archived=true',
            {'mobile': '09129999999'},
            format='json',
        )
        restore_response = self.client.post(
            f'/api/users/{foreign.id}/restore/', {}, format='json',
        )
        self.assertEqual(update_response.status_code, 404)
        self.assertEqual(restore_response.status_code, 404)
        foreign.refresh_from_db()
        self.assertIsNotNone(foreign.archived_at)
        self.assertFalse(foreign.is_active)


    def test_archived_user_cannot_login_if_legacy_active_flag_is_inconsistent(self):
        archived_user = User.objects.create_user(
            username='archived-but-active-legacy-user', password='test-password-123',
            role='site_admin', account_type='admin',
        )
        archived_user.archived_at = timezone.now()
        archived_user.is_active = True
        archived_user.save(update_fields=['archived_at', 'is_active'])
        self.assertFalse(archived_user.can_login)

    def test_site_admin_cannot_promote_branch_manager_without_clearing_branch(self):
        self.client.force_authenticate(self.admin)
        response = self.client.patch(
            f'/api/users/{self.branch_manager.id}/',
            {'role': 'main_user', 'account_type': 'organization'},
            format='json',
        )
        self.assertEqual(response.status_code, 400)
        self.branch_manager.refresh_from_db()
        self.assertEqual(self.branch_manager.role, 'branch_manager')
        self.assertEqual(self.branch_manager.branch_id, self.branch.id)

    def test_site_admin_can_promote_branch_manager_after_clearing_branch(self):
        self.client.force_authenticate(self.admin)
        response = self.client.patch(
            f'/api/users/{self.branch_manager.id}/',
            {'role': 'main_user', 'account_type': 'organization', 'branch': None},
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.branch_manager.refresh_from_db()
        self.assertEqual(self.branch_manager.role, 'main_user')
        self.assertIsNone(self.branch_manager.branch_id)
        self.assertEqual(self.branch_manager.organization_id, self.organization.id)

    def test_company_manager_cannot_escalate_managed_user_role_through_api(self):
        self.client.force_authenticate(self.company_manager)
        response = self.client.patch(
            f'/api/users/{self.branch_manager.id}/',
            {
                'role': 'site_admin',
                'account_type': 'admin',
                'organization': self.other_organization.id,
                'is_superuser': True,
            },
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.branch_manager.refresh_from_db()
        self.assertEqual(self.branch_manager.role, 'branch_manager')
        self.assertEqual(self.branch_manager.account_type, 'organization')
        self.assertEqual(self.branch_manager.organization_id, self.organization.id)
        self.assertFalse(self.branch_manager.is_superuser)

    def test_user_cannot_escalate_own_role_through_profile_api(self):
        self.client.force_authenticate(self.branch_manager)
        response = self.client.patch(
            '/api/users/me/',
            {
                'first_name': 'Updated',
                'role': 'site_admin',
                'account_type': 'admin',
                'organization': self.other_organization.id,
                'branch': self.other_branch.id,
                'is_staff': True,
                'is_superuser': True,
            },
            format='json',
        )
        self.assertEqual(response.status_code, 200)
        self.branch_manager.refresh_from_db()
        self.assertEqual(self.branch_manager.first_name, 'Updated')
        self.assertEqual(self.branch_manager.role, 'branch_manager')
        self.assertEqual(self.branch_manager.account_type, 'organization')
        self.assertEqual(self.branch_manager.organization_id, self.organization.id)
        self.assertEqual(self.branch_manager.branch_id, self.branch.id)
        self.assertFalse(self.branch_manager.is_staff)
        self.assertFalse(self.branch_manager.is_superuser)

    def test_site_admin_can_create_company_manager_for_active_organization(self):
        self.client.force_authenticate(self.admin)
        response = self.client.post('/api/users/', {
            'username': 'new-company-manager',
            'password': 'test-password-123',
            'account_type': 'organization',
            'role': 'main_user',
            'organization': self.organization.id,
            'branch': None,
        }, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        created = User.objects.get(username='new-company-manager')
        self.assertEqual(created.organization_id, self.organization.id)
        self.assertIsNone(created.branch_id)

    def test_site_admin_can_create_personal_user_without_organization_links(self):
        self.client.force_authenticate(self.admin)
        response = self.client.post('/api/users/', {
            'username': 'new-personal-account',
            'password': 'test-password-123',
            'account_type': 'personal',
            'role': 'personal_user',
            'organization': None,
            'branch': None,
        }, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        created = User.objects.get(username='new-personal-account')
        self.assertEqual(created.role, 'personal_user')
        self.assertIsNone(created.organization_id)
        self.assertIsNone(created.branch_id)

    def test_api_rejects_new_user_for_archived_organization(self):
        self.organization.status = 'archived'
        self.organization.save(update_fields=['status'])
        self.client.force_authenticate(self.admin)
        response = self.client.post('/api/users/', {
            'username': 'archived-org-manager',
            'password': 'test-password-123',
            'account_type': 'organization',
            'role': 'main_user',
            'organization': self.organization.id,
        }, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(User.objects.filter(username='archived-org-manager').exists())

    def test_api_rejects_new_branch_manager_for_inactive_branch(self):
        self.branch.status = 'inactive'
        self.branch.save(update_fields=['status'])
        self.client.force_authenticate(self.admin)
        response = self.client.post('/api/users/', {
            'username': 'inactive-branch-manager',
            'password': 'test-password-123',
            'account_type': 'organization',
            'role': 'branch_manager',
            'organization': self.organization.id,
            'branch': self.branch.id,
        }, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(User.objects.filter(username='inactive-branch-manager').exists())

    def test_django_admin_rejects_new_user_for_archived_organization(self):
        self.organization.status = 'archived'
        self.organization.save(update_fields=['status'])
        request = RequestFactory().post('/admin/accounts/user/add/')
        request.user = self.admin
        model_admin = UserAdmin(User, django_admin.site)
        target = User(
            username='admin-archived-org-user',
            role='main_user',
            account_type='organization',
            organization=self.organization,
        )
        with self.assertRaises(DjangoValidationError):
            model_admin.save_model(request, target, form=None, change=False)
        self.assertFalse(User.objects.filter(username='admin-archived-org-user').exists())

    def test_api_rejects_reassigning_user_to_inactive_organization(self):
        inactive_organization = Organization.objects.create(
            name='Inactive Update Org',
            code='ROLE-INACTIVE-UPDATE-ORG',
            status='suspended',
        )
        target = User.objects.create_user(
            username='update-inactive-org-target',
            password='test-password-123',
            role='main_user',
            account_type='organization',
            organization=self.organization,
        )

        self.client.force_authenticate(self.admin)
        response = self.client.patch(
            f'/api/users/{target.pk}/',
            {'organization': inactive_organization.pk},
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        target.refresh_from_db()
        self.assertEqual(target.organization_id, self.organization.pk)
        self.assertEqual(target.role, 'main_user')

    def test_api_rejects_reassigning_branch_manager_to_inactive_branch(self):
        inactive_branch = Branch.objects.create(
            organization=self.organization,
            name='Inactive Update Branch',
            code='ROLE-INACTIVE-UPDATE-BRANCH',
            status='inactive',
        )
        target = User.objects.create_user(
            username='update-inactive-branch-target',
            password='test-password-123',
            role='branch_manager',
            account_type='organization',
            organization=self.organization,
            branch=self.second_branch,
        )

        self.client.force_authenticate(self.admin)
        response = self.client.patch(
            f'/api/users/{target.pk}/',
            {'branch': inactive_branch.pk},
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        target.refresh_from_db()
        self.assertEqual(target.branch_id, self.second_branch.pk)
        self.assertEqual(target.organization_id, self.organization.pk)

    def test_api_rejects_assignment_to_branch_with_inactive_parent_organization(self):
        inactive_organization = Organization.objects.create(
            name='Inactive Parent Update Org',
            code='ROLE-INACTIVE-PARENT-UPDATE-ORG',
            status='suspended',
        )
        active_branch = Branch.objects.create(
            organization=inactive_organization,
            name='Active Child Of Inactive Org',
            code='ROLE-ACTIVE-BRANCH-INACTIVE-PARENT',
            status='active',
        )
        target = User.objects.create_user(
            username='update-inactive-parent-target',
            password='test-password-123',
            role='branch_manager',
            account_type='organization',
            organization=self.organization,
            branch=self.second_branch,
        )

        self.client.force_authenticate(self.admin)
        response = self.client.patch(
            f'/api/users/{target.pk}/',
            {
                'organization': inactive_organization.pk,
                'branch': active_branch.pk,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        target.refresh_from_db()
        self.assertEqual(target.organization_id, self.organization.pk)
        self.assertEqual(target.branch_id, self.second_branch.pk)

    def test_profile_fields_remain_editable_for_legacy_inactive_assignment(self):
        inactive_organization = Organization.objects.create(
            name='Legacy Inactive Update Org',
            code='ROLE-LEGACY-INACTIVE-UPDATE-ORG',
            status='suspended',
        )
        target = User.objects.create_user(
            username='legacy-inactive-assignment-target',
            password='test-password-123',
            role='main_user',
            account_type='organization',
            organization=inactive_organization,
        )

        self.client.force_authenticate(self.admin)
        response = self.client.patch(
            f'/api/users/{target.pk}/',
            {'email': 'updated-legacy@example.com'},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        target.refresh_from_db()
        self.assertEqual(target.email, 'updated-legacy@example.com')
        self.assertEqual(target.organization_id, inactive_organization.pk)

    def test_api_rejects_second_branch_manager_for_same_branch(self):
        self.client.force_authenticate(self.admin)
        response = self.client.post('/api/users/', {
            'username': 'duplicate-branch-manager',
            'password': 'test-password-123',
            'account_type': 'organization',
            'role': 'branch_manager',
            'organization': self.organization.id,
            'branch': self.branch.id,
        }, format='json')
        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(User.objects.filter(username='duplicate-branch-manager').exists())

    def test_api_rejects_promoting_another_user_to_occupied_branch_manager(self):
        candidate = User.objects.create_user(
            username='candidate-branch-manager',
            password='test-password-123',
            role='main_user',
            account_type='organization',
            organization=self.organization,
        )
        self.client.force_authenticate(self.admin)
        response = self.client.patch(
            f'/api/users/{candidate.pk}/',
            {'role': 'branch_manager', 'account_type': 'organization', 'branch': self.branch.pk},
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        candidate.refresh_from_db()
        self.assertEqual(candidate.role, 'main_user')
        self.assertIsNone(candidate.branch_id)

    def test_replacing_branch_manager_requires_removing_previous_assignment_first(self):
        self.client.force_authenticate(self.admin)
        released = self.client.patch(
            f'/api/users/{self.branch_manager.pk}/',
            {'role': 'main_user', 'account_type': 'organization', 'branch': None},
            format='json',
        )
        self.assertEqual(released.status_code, 200, released.data)

        appointed = self.client.post('/api/users/', {
            'username': 'replacement-branch-manager',
            'password': 'test-password-123',
            'account_type': 'organization',
            'role': 'branch_manager',
            'organization': self.organization.id,
            'branch': self.branch.id,
        }, format='json')
        self.assertEqual(appointed.status_code, 201, appointed.data)

    def test_django_admin_rejects_second_branch_manager_for_same_branch(self):
        request = RequestFactory().post('/admin/accounts/user/add/')
        request.user = self.admin
        model_admin = UserAdmin(User, django_admin.site)
        target = User(
            username='duplicate-admin-branch-manager',
            role='branch_manager',
            account_type='organization',
            organization=self.organization,
            branch=self.branch,
        )
        with self.assertRaises(DjangoValidationError):
            model_admin.save_model(request, target, form=None, change=False)
        self.assertFalse(User.objects.filter(username=target.username).exists())

    def test_database_constraint_rejects_second_branch_manager(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                User.objects.create_user(
                    username='duplicate-db-branch-manager',
                    password='test-password-123',
                    role='branch_manager',
                    account_type='organization',
                    organization=self.organization,
                    branch=self.branch,
                )



    def test_company_manager_can_archive_own_branch_manager_and_appoint_replacement(self):
        session = UserSession.objects.create(
            user=self.branch_manager,
            expires_at=timezone.now() + timedelta(hours=2),
        )
        self.client.force_authenticate(self.company_manager)

        archived = self.client.post(
            f'/api/users/{self.branch_manager.pk}/archive/', {}, format='json'
        )
        self.assertEqual(archived.status_code, 200, archived.data)
        self.branch_manager.refresh_from_db()
        session.refresh_from_db()
        self.assertIsNotNone(self.branch_manager.archived_at)
        self.assertFalse(self.branch_manager.is_active)
        self.assertIsNotNone(session.revoked_at)

        replacement = self.client.post('/api/users/', {
            'username': 'company-appointed-replacement',
            'password': 'test-password-123',
            'account_type': 'organization',
            'role': 'branch_manager',
            'branch': self.branch.pk,
        }, format='json')
        self.assertEqual(replacement.status_code, 201, replacement.data)
        self.assertEqual(replacement.data['branch'], self.branch.pk)
        self.assertEqual(
            User.objects.filter(
                branch=self.branch, role='branch_manager', archived_at__isnull=True
            ).count(),
            1,
        )

    def test_company_manager_cannot_restore_archived_manager_after_replacement(self):
        self.client.force_authenticate(self.company_manager)
        archived = self.client.post(
            f'/api/users/{self.branch_manager.pk}/archive/', {}, format='json'
        )
        self.assertEqual(archived.status_code, 200, archived.data)

        replacement = self.client.post('/api/users/', {
            'username': 'restore-conflict-replacement',
            'password': 'test-password-123',
            'account_type': 'organization',
            'role': 'branch_manager',
            'branch': self.branch.pk,
        }, format='json')
        self.assertEqual(replacement.status_code, 201, replacement.data)

        restored = self.client.post(
            f'/api/users/{self.branch_manager.pk}/restore/?archived=true',
            {},
            format='json',
        )
        self.assertEqual(restored.status_code, 400, restored.data)
        self.branch_manager.refresh_from_db()
        self.assertIsNotNone(self.branch_manager.archived_at)
        self.assertFalse(self.branch_manager.is_active)
        self.assertFalse(
            User.objects.filter(
                pk=self.branch_manager.pk, archived_at__isnull=True
            ).exists()
        )

    def test_django_admin_password_reset_revokes_existing_sessions(self):
        target = User.objects.create_user(
            username='admin-password-reset-target',
            password='Original-Password-123!',
            role='personal_user',
            account_type='personal',
        )
        session = UserSession.objects.create(
            user=target,
            expires_at=timezone.now() + timedelta(hours=2),
        )
        request = RequestFactory().post('/admin/accounts/user/')
        request.user = self.admin
        model_admin = UserAdmin(User, django_admin.site)

        target.set_password('Changed-Password-456!')
        model_admin.save_model(request, target, form=None, change=True)

        session.refresh_from_db()
        target.refresh_from_db()
        self.assertIsNotNone(session.revoked_at)
        self.assertTrue(target.check_password('Changed-Password-456!'))

    def test_user_organization_data_normalizes_legacy_inactive_status(self):
        from accounts.serializers import UserSerializer

        Organization.objects.filter(pk=self.organization.pk).update(status='inactive')
        self.company_manager.refresh_from_db()
        payload = UserSerializer(self.company_manager).data

        self.assertEqual(payload['organization_data']['status'], 'suspended')
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.status, 'inactive')

    def test_django_admin_password_change_view_revokes_existing_sessions(self):
        target = User.objects.create_user(
            username='admin-password-view-target',
            password='Original-Password-123!',
            role='personal_user',
            account_type='personal',
        )
        session = UserSession.objects.create(
            user=target,
            expires_at=timezone.now() + timedelta(hours=2),
        )
        self.client.force_login(self.admin)

        response = self.client.post(
            f'/admin/accounts/user/{target.pk}/password/',
            {
                'password1': 'Changed-Password-456!',
                'password2': 'Changed-Password-456!',
            },
        )

        self.assertEqual(response.status_code, 302, getattr(response, 'data', None))
        session.refresh_from_db()
        target.refresh_from_db()
        self.assertIsNotNone(session.revoked_at)
        self.assertTrue(target.check_password('Changed-Password-456!'))


    def test_site_admin_can_create_and_edit_branch_manager_profile(self):
        target_branch = self.second_branch
        replacement_branch = Branch.objects.create(
            organization=self.organization,
            name='Site Admin Replacement Branch',
            code='ROLE-ADMIN-EDIT-BRANCH',
        )
        self.client.force_authenticate(self.admin)
        created_response = self.client.post('/api/users/', {
            'username': 'site-admin-created-branch-manager',
            'password': 'test-password-123',
            'account_type': 'organization',
            'role': 'branch_manager',
            'organization': self.organization.pk,
            'branch': target_branch.pk,
            'first_name': 'مدیر',
            'last_name': 'اولیه',
            'national_id': '0012345678',
            'address': 'نشانی اولیه',
        }, format='json')
        self.assertEqual(created_response.status_code, 201, created_response.data)
        target = User.objects.get(username='site-admin-created-branch-manager')
        self.assertEqual(target.branch_id, target_branch.pk)
        self.assertEqual(target.national_id, '0012345678')
        self.assertEqual(target.address, 'نشانی اولیه')

        updated_response = self.client.patch(
            f'/api/users/{target.pk}/',
            {
                'first_name': 'مدیر ویرایش‌شده',
                'last_name': 'نهایی',
                'email': 'branch.manager@example.test',
                'mobile': '09120000001',
                'national_id': '0098765432',
                'address': 'نشانی ویرایش‌شده',
                'branch': replacement_branch.pk,
            },
            format='json',
        )
        self.assertEqual(updated_response.status_code, 200, updated_response.data)
        target.refresh_from_db()
        self.assertEqual(target.first_name, 'مدیر ویرایش‌شده')
        self.assertEqual(target.last_name, 'نهایی')
        self.assertEqual(target.email, 'branch.manager@example.test')
        self.assertEqual(target.mobile, '09120000001')
        self.assertEqual(target.national_id, '0098765432')
        self.assertEqual(target.address, 'نشانی ویرایش‌شده')
        self.assertEqual(target.organization_id, self.organization.pk)
        self.assertEqual(target.branch_id, replacement_branch.pk)

    def test_company_manager_can_create_and_edit_branch_manager_profile(self):
        target_branch = self.second_branch
        replacement_branch = Branch.objects.create(
            organization=self.organization,
            name='Company Manager Replacement Branch',
            code='ROLE-COMPANY-EDIT-BRANCH',
        )
        self.client.force_authenticate(self.company_manager)
        created_response = self.client.post('/api/users/', {
            'username': 'company-created-branch-manager',
            'password': 'test-password-123',
            'account_type': 'organization',
            'role': 'branch_manager',
            'branch': target_branch.pk,
            'first_name': 'مدیر',
            'last_name': 'شرکت',
            'national_id': '0011122233',
            'address': 'نشانی شرکت',
        }, format='json')
        self.assertEqual(created_response.status_code, 201, created_response.data)
        target = User.objects.get(username='company-created-branch-manager')
        self.assertEqual(target.organization_id, self.organization.pk)
        self.assertEqual(target.branch_id, target_branch.pk)

        updated_response = self.client.patch(
            f'/api/users/{target.pk}/',
            {
                'first_name': 'مدیر شعبه ویرایش‌شده',
                'national_id': '0044455566',
                'address': 'نشانی جدید شعبه',
                'branch': replacement_branch.pk,
            },
            format='json',
        )
        self.assertEqual(updated_response.status_code, 200, updated_response.data)
        target.refresh_from_db()
        self.assertEqual(target.first_name, 'مدیر شعبه ویرایش‌شده')
        self.assertEqual(target.national_id, '0044455566')
        self.assertEqual(target.address, 'نشانی جدید شعبه')
        self.assertEqual(target.organization_id, self.organization.pk)
        self.assertEqual(target.branch_id, replacement_branch.pk)

        rejected = self.client.patch(
            f'/api/users/{target.pk}/',
            {'branch': self.other_branch.pk},
            format='json',
        )
        self.assertEqual(rejected.status_code, 400, rejected.data)
        target.refresh_from_db()
        self.assertEqual(target.branch_id, replacement_branch.pk)
