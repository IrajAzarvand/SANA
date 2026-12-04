from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User
from fleet.models import Vehicle
from organizations.models import Organization, Branch


class VehicleCompanyBranchApiTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name='Vehicle Relationship Organization',
            code='VEHICLE-REL-ORG',
        )
        self.other_organization = Organization.objects.create(
            name='Vehicle Relationship Other Organization',
            code='VEHICLE-REL-OTHER',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Vehicle Relationship Branch',
            code='VEHICLE-REL-BR',
        )
        self.other_branch = Branch.objects.create(
            organization=self.other_organization,
            name='Vehicle Relationship Other Branch',
            code='VEHICLE-REL-OTHER-BR',
        )
        self.site_admin = User.objects.create_user(
            username='vehicle-relationship-admin',
            password='test-password',
            role='site_admin',
            account_type='admin',
        )
        self.main_user = User.objects.create_user(
            username='vehicle-relationship-main',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=self.organization,
        )
        self.branch_manager = User.objects.create_user(
            username='vehicle-relationship-branch',
            password='test-password',
            role='branch_manager',
            account_type='organization',
            organization=self.organization,
            branch=self.branch,
        )

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    @staticmethod
    def rows(response):
        return response.data.get('results', response.data) if isinstance(response.data, dict) else response.data

    def test_vehicle_list_exposes_company_and_branch_names(self):
        vehicle = Vehicle.objects.create(
            organization=self.organization,
            branch=self.branch,
            plate='VEH-REL-001',
        )

        response = self.client_for(self.site_admin).get('/api/vehicles/')

        self.assertEqual(response.status_code, 200, response.data)
        row = next(item for item in self.rows(response) if item['id'] == vehicle.pk)
        self.assertEqual(row['organization_name'], self.organization.name)
        self.assertEqual(row['branch_name'], self.branch.name)

    def test_company_manager_sees_only_own_company_and_branch_names(self):
        own_vehicle = Vehicle.objects.create(
            organization=self.organization,
            branch=self.branch,
            plate='VEH-REL-002',
        )
        Vehicle.objects.create(
            organization=self.other_organization,
            branch=self.other_branch,
            plate='VEH-REL-003',
        )

        response = self.client_for(self.main_user).get('/api/vehicles/')

        self.assertEqual(response.status_code, 200, response.data)
        rows = self.rows(response)
        self.assertEqual([row['id'] for row in rows], [own_vehicle.pk])
        self.assertEqual(rows[0]['organization_name'], self.organization.name)
        self.assertEqual(rows[0]['branch_name'], self.branch.name)

    def test_branch_manager_sees_own_company_and_branch_names_only(self):
        vehicle = Vehicle.objects.create(
            organization=self.organization,
            branch=self.branch,
            plate='VEH-REL-004',
        )

        response = self.client_for(self.branch_manager).get('/api/vehicles/')

        self.assertEqual(response.status_code, 200, response.data)
        rows = self.rows(response)
        self.assertEqual([row['id'] for row in rows], [vehicle.pk])
        self.assertEqual(rows[0]['organization_name'], self.organization.name)
        self.assertEqual(rows[0]['branch_name'], self.branch.name)

    def test_site_admin_can_assign_company_without_branch(self):
        response = self.client_for(self.site_admin).post(
            '/api/vehicles/',
            {
                'plate': 'VEH-REL-005',
                'organization': self.organization.pk,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        vehicle = Vehicle.objects.get(pk=response.data['id'])
        self.assertEqual(vehicle.organization_id, self.organization.pk)
        self.assertIsNone(vehicle.branch_id)

    def test_site_admin_selecting_branch_derives_its_company(self):
        response = self.client_for(self.site_admin).post(
            '/api/vehicles/',
            {
                'plate': 'VEH-REL-006',
                'branch': self.branch.pk,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        vehicle = Vehicle.objects.get(pk=response.data['id'])
        self.assertEqual(vehicle.organization_id, self.organization.pk)
        self.assertEqual(vehicle.branch_id, self.branch.pk)

    def test_site_admin_cannot_select_branch_from_another_company(self):
        response = self.client_for(self.site_admin).post(
            '/api/vehicles/',
            {
                'plate': 'VEH-REL-007',
                'organization': self.organization.pk,
                'branch': self.other_branch.pk,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Vehicle.objects.filter(plate='VEH-REL-007').exists())

    def test_site_admin_cannot_assign_vehicle_to_archived_company(self):
        self.organization.status = 'archived'
        self.organization.save(update_fields=['status'])

        response = self.client_for(self.site_admin).post(
            '/api/vehicles/',
            {
                'plate': 'VEH-REL-008',
                'organization': self.organization.pk,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Vehicle.objects.filter(plate='VEH-REL-008').exists())

    def test_site_admin_cannot_change_existing_legal_company(self):
        vehicle = Vehicle.objects.create(
            organization=self.organization,
            plate='VEH-REL-009',
        )

        response = self.client_for(self.site_admin).patch(
            f'/api/vehicles/{vehicle.pk}/',
            {'organization': self.other_organization.pk},
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.organization_id, self.organization.pk)
    def test_site_admin_cannot_assign_vehicle_to_inactive_branch(self):
        self.branch.status = 'inactive'
        self.branch.save(update_fields=['status'])

        response = self.client_for(self.site_admin).post(
            '/api/vehicles/',
            {
                'plate': 'VEH-REL-010',
                'branch': self.branch.pk,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Vehicle.objects.filter(plate='VEH-REL-010').exists())

    def test_site_admin_can_edit_existing_vehicle_after_company_is_deactivated(self):
        self.organization.status = 'inactive'
        self.organization.save(update_fields=['status'])
        vehicle = Vehicle.objects.create(
            organization=self.organization,
            plate='VEH-REL-011',
        )

        response = self.client_for(self.site_admin).patch(
            f'/api/vehicles/{vehicle.pk}/',
            {'plate': 'VEH-REL-011-EDITED'},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.plate, 'VEH-REL-011-EDITED')
        self.assertEqual(vehicle.organization_id, self.organization.pk)
    def test_company_manager_cannot_assign_vehicle_to_inactive_branch(self):
        self.branch.status = 'inactive'
        self.branch.save(update_fields=['status'])

        response = self.client_for(self.main_user).post(
            '/api/vehicles/',
            {
                'plate': 'VEH-REL-012',
                'branch': self.branch.pk,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Vehicle.objects.filter(plate='VEH-REL-012').exists())

    def test_existing_vehicle_on_inactive_branch_remains_editable(self):
        self.branch.status = 'inactive'
        self.branch.save(update_fields=['status'])
        vehicle = Vehicle.objects.create(
            organization=self.organization,
            branch=self.branch,
            plate='VEH-REL-013',
        )

        response = self.client_for(self.site_admin).patch(
            f'/api/vehicles/{vehicle.pk}/',
            {'plate': 'VEH-REL-013-EDITED', 'branch': self.branch.pk},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.plate, 'VEH-REL-013-EDITED')
        self.assertEqual(vehicle.branch_id, self.branch.pk)

