from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User
from fleet.models import VehicleType
from organizations.models import Organization, Branch


class VehicleTypeCatalogScopeTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name='Vehicle Type Own Organization',
            code='VT-OWN',
        )
        self.other_organization = Organization.objects.create(
            name='Vehicle Type Other Organization',
            code='VT-OTHER',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Vehicle Type Branch',
            code='VT-BRANCH',
        )
        self.main_user = User.objects.create_user(
            username='vehicle-type-main',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=self.organization,
        )
        self.branch_manager = User.objects.create_user(
            username='vehicle-type-branch',
            password='test-password',
            role='branch_manager',
            account_type='organization',
            organization=self.organization,
            branch=self.branch,
        )
        self.personal_user = User.objects.create_user(
            username='vehicle-type-personal',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        self.site_admin = User.objects.create_user(
            username='vehicle-type-admin',
            password='test-password',
            role='site_admin',
            account_type='organization',
        )

        self.shared_type = VehicleType.objects.create(name='Shared Sedan')
        self.own_type = VehicleType.objects.create(
            name='Own Fleet Bus',
            organization=self.organization,
        )
        self.other_type = VehicleType.objects.create(
            name='Foreign Fleet Truck',
            organization=self.other_organization,
        )

    @staticmethod
    def rows(response):
        if isinstance(response.data, dict):
            return response.data.get('results', response.data)
        return response.data

    def get_as(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        response = client.get('/api/vehicle-types/')
        self.assertEqual(response.status_code, 200, response.data)
        return self.rows(response)

    def test_company_manager_sees_shared_and_own_types_but_not_foreign_types(self):
        rows = self.get_as(self.main_user)
        self.assertEqual(
            {row['id'] for row in rows},
            {self.shared_type.pk, self.own_type.pk},
        )

    def test_personal_customer_sees_only_shared_types(self):
        rows = self.get_as(self.personal_user)
        self.assertEqual([row['id'] for row in rows], [self.shared_type.pk])

    def test_branch_manager_sees_only_own_organization_types(self):
        rows = self.get_as(self.branch_manager)
        self.assertEqual([row['id'] for row in rows], [self.own_type.pk])
        self.assertIsNone(rows[0]['organization'])

    def test_site_admin_sees_all_types(self):
        rows = self.get_as(self.site_admin)
        self.assertEqual(
            {row['id'] for row in rows},
            {self.shared_type.pk, self.own_type.pk, self.other_type.pk},
        )

    def test_company_manager_can_create_type_only_for_own_organization(self):
        client = APIClient()
        client.force_authenticate(user=self.main_user)

        own_response = client.post(
            '/api/vehicle-types/',
            {'name': 'New Own Type'},
            format='json',
        )
        self.assertEqual(own_response.status_code, 201, own_response.data)
        self.assertEqual(
            VehicleType.objects.get(pk=own_response.data['id']).organization_id,
            self.organization.pk,
        )

        foreign_response = client.post(
            '/api/vehicle-types/',
            {
                'name': 'Foreign Type Attempt',
                'organization': self.other_organization.pk,
            },
            format='json',
        )
        self.assertEqual(foreign_response.status_code, 400, foreign_response.data)
        self.assertFalse(
            VehicleType.objects.filter(name='Foreign Type Attempt').exists()
        )

    def test_personal_customer_and_branch_manager_cannot_mutate_catalog(self):
        for user, username in (
            (self.personal_user, 'personal'),
            (self.branch_manager, 'branch'),
        ):
            with self.subTest(role=username):
                client = APIClient()
                client.force_authenticate(user=user)
                response = client.post(
                    '/api/vehicle-types/',
                    {'name': f'{username} forbidden type'},
                    format='json',
                )
                self.assertEqual(response.status_code, 403, response.data)
