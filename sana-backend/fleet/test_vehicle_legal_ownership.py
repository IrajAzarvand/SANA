from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User
from fleet.models import Vehicle
from organizations.models import Organization


class VehicleLegalOwnershipTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name='Vehicle Legal Owner Organization',
            code='VEH-LEGAL-OWNER-ORG',
        )
        self.personal_owner = User.objects.create_user(
            username='vehicle-legal-personal-owner',
            password='test-password-123',
            role='personal_user',
            account_type='personal',
        )
        self.main_user = User.objects.create_user(
            username='vehicle-legal-main-user',
            password='test-password-123',
            role='main_user',
            account_type='organization',
            organization=self.organization,
        )
        self.admin = User.objects.create_user(
            username='vehicle-legal-site-admin',
            password='test-password-123',
            role='site_admin',
            account_type='admin',
        )
        self.client = APIClient()

    def test_database_rejects_vehicle_without_legal_owner(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Vehicle.objects.create(plate='LEGALOWNER-NONE')

    def test_database_rejects_vehicle_with_both_legal_owners(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Vehicle.objects.create(
                    plate='LEGALOWNER-BOTH',
                    organization=self.organization,
                    owner_user=self.personal_owner,
                )

    def test_database_accepts_personal_vehicle(self):
        vehicle = Vehicle.objects.create(
            plate='LEGALOWNER-PERSONAL',
            owner_user=self.personal_owner,
        )
        self.assertEqual(vehicle.owner_user_id, self.personal_owner.pk)
        self.assertIsNone(vehicle.organization_id)

    def test_database_accepts_company_vehicle(self):
        vehicle = Vehicle.objects.create(
            plate='LEGALOWNER-COMPANY',
            organization=self.organization,
        )
        self.assertEqual(vehicle.organization_id, self.organization.pk)
        self.assertIsNone(vehicle.owner_user_id)

    def test_company_manager_cannot_create_company_vehicle_with_personal_owner(self):
        self.client.force_authenticate(self.main_user)
        response = self.client.post(
            '/api/vehicles/',
            {
                'plate': 'LEGALOWNER-API-BOTH',
                'organization': self.organization.pk,
                'owner_user': self.personal_owner.pk,
            },
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Vehicle.objects.filter(plate='LEGALOWNER-API-BOTH').exists())

    def test_site_admin_cannot_create_vehicle_without_legal_owner(self):
        self.client.force_authenticate(self.admin)
        response = self.client.post(
            '/api/vehicles/',
            {'plate': 'LEGALOWNER-API-NONE'},
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Vehicle.objects.filter(plate='LEGALOWNER-API-NONE').exists())

    def test_site_admin_can_create_vehicle_for_a_personal_customer(self):
        self.client.force_authenticate(self.admin)
        response = self.client.post(
            '/api/vehicles/',
            {
                'plate': 'LEGALOWNER-API-PERSONAL',
                'owner_user': self.personal_owner.pk,
            },
            format='json',
        )
        self.assertEqual(response.status_code, 201, response.data)
        vehicle = Vehicle.objects.get(pk=response.data['id'])
        self.assertEqual(vehicle.owner_user_id, self.personal_owner.pk)
        self.assertIsNone(vehicle.organization_id)

    def test_site_admin_cannot_assign_vehicle_to_non_personal_user_as_personal_owner(self):
        self.client.force_authenticate(self.admin)
        response = self.client.post(
            '/api/vehicles/',
            {
                'plate': 'LEGALOWNER-API-NONPERSONAL',
                'owner_user': self.main_user.pk,
            },
            format='json',
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(
            Vehicle.objects.filter(plate='LEGALOWNER-API-NONPERSONAL').exists()
        )
