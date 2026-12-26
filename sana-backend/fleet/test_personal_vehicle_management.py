from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User
from fleet.models import Vehicle
from organizations.models import Organization, Branch


class PersonalVehicleManagementApiTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.owner = User.objects.create_user(
            username='personal_vehicle_owner',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        self.other_owner = User.objects.create_user(
            username='personal_vehicle_other',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        self.organization = Organization.objects.create(
            name='Personal Vehicle Isolation Org',
            code='PERSONAL-VEHICLE-ISOLATION',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Personal Vehicle Isolation Branch',
            code='PERSONAL-VEHICLE-ISOLATION-BR',
        )
        self.client.force_authenticate(user=self.owner)

    def test_personal_user_can_create_vehicle_owned_by_authenticated_user(self):
        response = self.client.post(
            '/api/vehicles/',
            {'plate': '۱۲الف۳۴۵۶۷'},
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        vehicle = Vehicle.objects.get(pk=response.data['id'])
        self.assertEqual(vehicle.owner_user_id, self.owner.pk)
        self.assertIsNone(vehicle.organization_id)
        self.assertIsNone(vehicle.branch_id)

    def test_personal_user_cannot_assign_vehicle_to_another_owner_or_organization(self):
        response = self.client.post(
            '/api/vehicles/',
            {
                'plate': '۱۲الف۷۶۵۴۳',
                'owner_user': self.other_owner.pk,
                'organization': self.organization.pk,
                'branch': self.branch.pk,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Vehicle.objects.filter(plate='۱۲الف۷۶۵۴۳').exists())

    def test_personal_user_can_edit_only_their_own_vehicle(self):
        vehicle = Vehicle.objects.create(
            owner_user=self.owner,
            plate='۱۲الف۱۱۱۱۱',
        )

        response = self.client.patch(
            f'/api/vehicles/{vehicle.pk}/',
            {'plate': '۱۲الف۲۲۲۲۲'},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.plate, '۱۲الف۲۲۲۲۲')
        self.assertEqual(vehicle.owner_user_id, self.owner.pk)

    def test_personal_user_cannot_edit_another_users_vehicle(self):
        vehicle = Vehicle.objects.create(
            owner_user=self.other_owner,
            plate='۱۲الف۳۳۳۳۳',
        )

        response = self.client.patch(
            f'/api/vehicles/{vehicle.pk}/',
            {'plate': '۱۲الف۴۴۴۴۴'},
            format='json',
        )

        self.assertEqual(response.status_code, 404)
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.plate, '۱۲الف۳۳۳۳۳')

    def test_personal_user_can_archive_own_vehicle(self):
        vehicle = Vehicle.objects.create(
            owner_user=self.owner,
            plate='۱۲الف۶۶۶۶۶',
        )

        response = self.client.post(
            f'/api/vehicles/{vehicle.pk}/archive/',
            {'confirm_plate': vehicle.plate},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        vehicle.refresh_from_db()
        self.assertTrue(vehicle.is_archived)
        self.assertEqual(vehicle.archived_by_id, self.owner.pk)

    def test_personal_user_cannot_archive_another_users_vehicle(self):
        vehicle = Vehicle.objects.create(
            owner_user=self.other_owner,
            plate='۱۲الف۷۷۷۷۷',
        )

        response = self.client.post(
            f'/api/vehicles/{vehicle.pk}/archive/',
            {'confirm_plate': vehicle.plate},
            format='json',
        )

        self.assertEqual(response.status_code, 404)
        vehicle.refresh_from_db()
        self.assertFalse(vehicle.is_archived)

    def test_personal_user_cannot_delete_vehicle(self):
        vehicle = Vehicle.objects.create(
            owner_user=self.owner,
            plate='۱۲الف۵۵۵۵۵',
        )

        response = self.client.delete(f'/api/vehicles/{vehicle.pk}/')

        self.assertEqual(response.status_code, 405)
        self.assertTrue(Vehicle.objects.filter(pk=vehicle.pk).exists())
