from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User
from fleet.models import DeviceModel
from fleet.serializers import DeviceSerializer


class TraccarCatalogVersionTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username='traccar-catalog-admin', password='test-password',
            role='site_admin', account_type='admin', is_staff=True, is_superuser=True,
        )
        self.client = APIClient()
        self.client.force_authenticate(self.admin)

    def test_device_model_picker_only_returns_verified_616_models(self):
        pinned = DeviceModel.objects.create(
            manufacturer='Pinned Maker', name='Model 616', code='PIN-616',
            protocol='gps103', port=5001, traccar_version='6.16.0', is_verified=True,
        )
        DeviceModel.objects.create(
            manufacturer='Current Maker', name='Newer Model', code='CUR-NEW',
            protocol='newproto', port=5999, traccar_version='official-current', is_verified=True,
        )
        response = self.client.get('/api/device-models/')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual([row['id'] for row in response.data], [pinned.pk])

    def test_serializer_rejects_current_catalog_even_if_legacy_row_is_marked_verified(self):
        model = DeviceModel.objects.create(
            manufacturer='Current Maker', name='Unpinned Model', code='CUR-UNPINNED',
            protocol='newproto', port=5999, traccar_version='official-current', is_verified=True,
        )
        serializer = DeviceSerializer(data={'imei': '860000000009994', 'device_model': model.pk})
        self.assertFalse(serializer.is_valid())
        self.assertIn('device_model', serializer.errors)

    def test_serializer_accepts_explicitly_verified_616_model(self):
        model = DeviceModel.objects.create(
            manufacturer='Pinned Maker', name='Verified Model', code='PIN-VERIFIED',
            protocol='gps103', port=5001, traccar_version='6.16.0', is_verified=True,
        )
        serializer = DeviceSerializer(data={'imei': '860000000009995', 'device_model': model.pk})
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_catalog_sync_does_not_unverify_pinned_models_or_verify_rolling_catalog(self):
        pinned = DeviceModel.objects.create(
            manufacturer='Pinned Maker', name='Existing 616', code='PIN-EXIST',
            protocol='gps103', port=5001, traccar_version='6.16.0', is_verified=False,
        )
        candidate = {
            'manufacturer': 'Rolling Maker', 'name': 'Rolling Model',
            'protocol': 'newproto', 'port': 5999, 'code': 'ROLLING-MODEL',
            'source_url': 'https://www.traccar.org/devices/',
            'traccar_version': 'official-current', 'is_verified': False,
        }
        with patch('fleet.management.commands.sync_traccar_device_catalog.fetch_catalog', return_value=[candidate]):
            call_command('sync_traccar_device_catalog')
        pinned.refresh_from_db()
        imported = DeviceModel.objects.get(manufacturer='Rolling Maker', name='Rolling Model', traccar_version='official-current')
        self.assertTrue(pinned.is_verified)
        self.assertFalse(imported.is_verified)
