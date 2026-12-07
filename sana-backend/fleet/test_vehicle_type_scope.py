from django.test import TestCase
from django.core.exceptions import ValidationError
from rest_framework.test import APIClient

from accounts.models import User
from fleet.models import VehicleType, Vehicle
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
            account_type='admin',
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


    def test_site_admin_can_archive_and_restore_vehicle_type(self):
        client = APIClient()
        client.force_authenticate(user=self.site_admin)

        archive_response = client.post(f'/api/vehicle-types/{self.own_type.pk}/archive/')
        self.assertEqual(archive_response.status_code, 200, archive_response.data)
        self.own_type.refresh_from_db()
        self.assertTrue(self.own_type.is_archived)
        self.assertIsNotNone(self.own_type.archived_at)
        self.assertEqual(self.own_type.archived_by_id, self.site_admin.pk)

        default_list = client.get('/api/vehicle-types/')
        archived_list = client.get('/api/vehicle-types/?include_archived=true')
        self.assertNotIn(self.own_type.pk, {row['id'] for row in self.rows(default_list)})
        self.assertIn(self.own_type.pk, {row['id'] for row in self.rows(archived_list)})

        restore_response = client.post(f'/api/vehicle-types/{self.own_type.pk}/restore/')
        self.assertEqual(restore_response.status_code, 200, restore_response.data)
        self.own_type.refresh_from_db()
        self.assertFalse(self.own_type.is_archived)
        self.assertIsNotNone(self.own_type.restored_at)
        self.assertEqual(self.own_type.restored_by_id, self.site_admin.pk)

    def test_vehicle_type_delete_endpoint_is_disabled(self):
        client = APIClient()
        client.force_authenticate(user=self.site_admin)
        response = client.delete(f'/api/vehicle-types/{self.own_type.pk}/')
        self.assertEqual(response.status_code, 405, response.data)
        self.assertTrue(VehicleType.objects.filter(pk=self.own_type.pk).exists())

    def test_archived_vehicle_type_cannot_be_selected_for_new_vehicle(self):
        client = APIClient()
        client.force_authenticate(user=self.site_admin)
        archive_response = client.post(f'/api/vehicle-types/{self.own_type.pk}/archive/')
        self.assertEqual(archive_response.status_code, 200, archive_response.data)

        response = client.post(
            '/api/vehicles/',
            {
                'plate': 'VTARCHIVE01',
                'organization': self.organization.pk,
                'vehicle_type': self.own_type.pk,
            },
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Vehicle.objects.filter(plate='VTARCHIVE01').exists())

    def test_existing_vehicle_keeps_archived_type_reference(self):
        vehicle = Vehicle.objects.create(
            organization=self.organization,
            vehicle_type=self.own_type,
            plate='VTARCHIVE02',
        )
        client = APIClient()
        client.force_authenticate(user=self.site_admin)
        archive_response = client.post(f'/api/vehicle-types/{self.own_type.pk}/archive/')
        self.assertEqual(archive_response.status_code, 200, archive_response.data)

        update_response = client.patch(
            f'/api/vehicles/{vehicle.pk}/',
            {'plate': 'VTARCHIVE03'},
            format='json',
        )
        self.assertEqual(update_response.status_code, 200, update_response.data)
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.vehicle_type_id, self.own_type.pk)

    def test_vehicle_type_instance_and_queryset_hard_delete_are_blocked(self):
        with self.assertRaises(ValidationError):
            self.own_type.delete()
        with self.assertRaises(ValidationError):
            VehicleType.objects.filter(pk=self.own_type.pk).delete()
        self.assertTrue(VehicleType.objects.filter(pk=self.own_type.pk).exists())


    def test_company_manager_cannot_archive_shared_vehicle_type(self):
        client = APIClient()
        client.force_authenticate(user=self.main_user)

        response = client.post(f'/api/vehicle-types/{self.shared_type.pk}/archive/')

        self.assertEqual(response.status_code, 403, response.data)
        self.shared_type.refresh_from_db()
        self.assertFalse(self.shared_type.is_archived)

    def test_company_manager_can_archive_own_vehicle_type(self):
        client = APIClient()
        client.force_authenticate(user=self.main_user)

        response = client.post(f'/api/vehicle-types/{self.own_type.pk}/archive/')

        self.assertEqual(response.status_code, 200, response.data)
        self.own_type.refresh_from_db()
        self.assertTrue(self.own_type.is_archived)
        self.assertEqual(self.own_type.archived_by_id, self.main_user.pk)
