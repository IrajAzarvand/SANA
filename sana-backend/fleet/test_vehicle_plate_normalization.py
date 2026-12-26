from django.db import IntegrityError, transaction
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User
from fleet.models import Vehicle
from fleet.plate_normalization import normalize_vehicle_plate
from organizations.models import Organization


class VehiclePlateNormalizationTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name='Vehicle Plate Normalization Org',
            code='VEH-PLATE-NORMALIZATION',
        )
        self.admin = User.objects.create_user(
            username='vehicle-plate-normalization-admin',
            password='test-password',
            role='site_admin',
            account_type='admin',
        )
        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    def test_normalization_only_unifies_digit_and_letter_variants_and_separators(self):
        self.assertEqual(
            normalize_vehicle_plate('۱۲۳۴۵ ي ك - ۶۷'),
            '12345یک67',
        )
        self.assertEqual(
            normalize_vehicle_plate('١٢٣٤٥-ی-ک-٦٧'),
            '12345یک67',
        )
        self.assertNotEqual(
            normalize_vehicle_plate('۱۲۳۴۵ ب ۶۷'),
            normalize_vehicle_plate('۱۲۳۴۵ پ ۶۷'),
        )

    def test_api_rejects_equivalent_plate_with_different_digit_and_separator_styles(self):
        first = self.client.post(
            '/api/vehicles/',
            {'plate': '۱۲۳۴۵ ب ۶۷', 'organization': self.organization.pk},
            format='json',
        )
        self.assertEqual(first.status_code, 201, first.data)

        duplicate = self.client.post(
            '/api/vehicles/',
            {'plate': '١٢٣٤٥-ب-٦٧', 'organization': self.organization.pk},
            format='json',
        )
        self.assertEqual(duplicate.status_code, 400, duplicate.data)
        self.assertIn('plate', duplicate.data)
        self.assertEqual(Vehicle.objects.count(), 1)

    def test_database_unique_constraint_includes_archived_vehicles(self):
        Vehicle.objects.create(
            organization=self.organization,
            plate='۱۲۳۴۵ ب ۶۷',
            is_archived=True,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Vehicle.objects.create(
                    organization=self.organization,
                    plate='12345-ب-67',
                )
        self.assertEqual(Vehicle.objects.count(), 1)

    def test_direct_model_save_generates_normalized_key(self):
        vehicle = Vehicle.objects.create(
            organization=self.organization,
            plate='١٢٣٤٥-ب-٦٧',
        )
        self.assertEqual(vehicle.plate_normalized, '12345ب67')
