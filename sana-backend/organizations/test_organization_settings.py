from django.contrib import admin as django_admin
from django.test import RequestFactory
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User
from organizations.admin import BranchAdmin
from organizations.models import Branch, Organization


class OrganizationSettingsAPITests(APITestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name='شرکت اول',
            code='ORG-SETTINGS-01',
            registration_number='1001',
            economy_code='2001',
            phone='02111111111',
        )
        self.other_organization = Organization.objects.create(
            name='شرکت دوم',
            code='ORG-SETTINGS-02',
        )
        self.admin = User.objects.create_user(
            username='settings-admin',
            password='Password-123456',
            account_type='admin',
            role='site_admin',
        )
        self.manager = User.objects.create_user(
            username='settings-manager',
            password='Password-123456',
            account_type='organization',
            role='main_user',
            organization=self.organization,
        )
        self.other_manager = User.objects.create_user(
            username='settings-other-manager',
            password='Password-123456',
            account_type='organization',
            role='main_user',
            organization=self.other_organization,
        )
        self.branch_manager = User.objects.create_user(
            username='settings-branch-manager',
            password='Password-123456',
            account_type='organization',
            role='branch_manager',
            organization=self.organization,
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='شعبه اول',
            code='ORG-SETTINGS-BRANCH-01',
        )
        self.detail_url = reverse('organization-detail', args=[self.organization.id])
        self.other_detail_url = reverse('organization-detail', args=[self.other_organization.id])

    def test_organization_manager_can_update_only_own_organization_details(self):
        self.client.force_authenticate(self.manager)
        response = self.client.patch(self.detail_url, {
            'name': 'نام جدید شرکت',
            'registration_number': '3003',
            'economy_code': '4004',
            'phone': '02122222222',
            'email': 'office@example.com',
            'website': 'https://example.com',
            'address': 'نشانی جدید',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.name, 'نام جدید شرکت')
        self.assertEqual(self.organization.registration_number, '3003')
        self.assertEqual(self.organization.economy_code, '4004')
        self.assertEqual(self.organization.phone, '02122222222')
        self.assertEqual(self.organization.email, 'office@example.com')
        self.assertEqual(self.organization.website, 'https://example.com')
        self.assertEqual(self.organization.address, 'نشانی جدید')

    def test_organization_manager_cannot_read_or_update_another_organization(self):
        self.client.force_authenticate(self.manager)
        response = self.client.patch(self.other_detail_url, {'name': 'غیرمجاز'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.other_organization.refresh_from_db()
        self.assertEqual(self.other_organization.name, 'شرکت دوم')

    def test_site_admin_can_update_selected_organization(self):
        self.client.force_authenticate(self.admin)
        response = self.client.patch(self.other_detail_url, {'name': 'ویرایش ادمین'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.other_organization.refresh_from_db()
        self.assertEqual(self.other_organization.name, 'ویرایش ادمین')

    def test_branch_manager_cannot_update_organization(self):
        self.client.force_authenticate(self.branch_manager)
        response = self.client.patch(self.detail_url, {'name': 'تغییر غیرمجاز'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.name, 'شرکت اول')

    def test_organization_code_and_status_are_read_only_in_settings(self):
        self.client.force_authenticate(self.manager)
        response = self.client.patch(self.detail_url, {
            'name': 'نام مجاز',
            'code': 'CHANGED-CODE',
            'status': 'suspended',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.name, 'نام مجاز')
        self.assertEqual(self.organization.code, 'ORG-SETTINGS-01')
        self.assertEqual(self.organization.status, 'active')

    def test_unauthenticated_user_cannot_update_organization(self):
        response = self.client.patch(self.detail_url, {'name': 'بدون ورود'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.name, 'شرکت اول')


class BranchTenantAssignmentAPITests(APITestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name='شرکت مبدأ', code='BRANCH-TENANT-SOURCE'
        )
        self.other_organization = Organization.objects.create(
            name='شرکت مقصد', code='BRANCH-TENANT-TARGET'
        )
        self.admin = User.objects.create_user(
            username='branch-tenant-admin', password='Password-123456',
            role='site_admin', account_type='admin',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='شعبه دارای هویت سازمانی',
            code='BRANCH-TENANT-IMMUTABLE',
        )
        self.branch_manager = User.objects.create_user(
            username='branch-tenant-manager', password='Password-123456',
            role='branch_manager', account_type='organization',
            organization=self.organization, branch=self.branch,
        )

    def test_site_admin_cannot_reassign_existing_branch_to_another_organization(self):
        self.client.force_authenticate(self.admin)
        response = self.client.patch(
            reverse('branch-detail', args=[self.branch.pk]),
            {'organization': self.other_organization.pk},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('organization', response.data)
        self.branch.refresh_from_db()
        self.branch_manager.refresh_from_db()
        self.assertEqual(self.branch.organization_id, self.organization.pk)
        self.assertEqual(self.branch_manager.organization_id, self.organization.pk)
        self.assertEqual(self.branch_manager.branch_id, self.branch.pk)

    def test_branch_parent_organization_is_read_only_in_django_admin(self):
        request = RequestFactory().get('/admin/organizations/branch/')
        request.user = self.admin
        model_admin = BranchAdmin(Branch, django_admin.site)

        self.assertIn('organization', model_admin.get_readonly_fields(request, self.branch))
        self.assertNotIn('organization', model_admin.get_readonly_fields(request, None))
