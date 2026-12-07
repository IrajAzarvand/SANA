from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import User
from fleet.models import Device, DeviceModel, Vehicle
from fleet.views import DeviceViewSet
from fleet.traccar_api import TraccarAPIError
from organizations.models import Organization, Subscription, SubscriptionDevice


class DeviceSearchAndFilterTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username='device-search-admin',
            password='test-password',
            account_type='admin',
            role='site_admin',
            is_staff=True,
        )
        self.factory = APIRequestFactory()

    def build_view(self, params=None):
        request = self.factory.get('/devices/', params or {})
        force_authenticate(request, user=self.admin)
        view = DeviceViewSet()
        view.action_map = {'get': 'list'}
        view.request = view.initialize_request(request)
        view.action = 'list'
        return view

    @patch('fleet.views.traccar_devices', return_value=[])
    def test_search_matches_vehicle_plate(self, _traccar_devices_mock):
        organization = Organization.objects.create(
            name='Device Search Vehicle Organization',
            code='DEVICE-SEARCH-VEHICLE-ORG',
        )
        vehicle = Vehicle.objects.create(
            plate='12الف345',
            organization=organization,
        )
        matching = Device.objects.create(
            imei='860000000002101',
            vehicle=vehicle,
        )
        Device.objects.create(imei='860000000002102')

        view = self.build_view({'search': 'الف345'})
        results = view.filter_queryset(view.get_queryset())

        self.assertEqual(list(results.values_list('pk', flat=True)), [matching.pk])

    @patch('fleet.views.traccar_current_positions', return_value=[])
    @patch('fleet.views.traccar_devices')
    def test_traccar_reported_model_never_replaces_sana_catalog_model(
        self,
        traccar_devices_mock,
        _positions_mock,
    ):
        catalog_model, _created = DeviceModel.objects.get_or_create(
            manufacturer='Teltonika',
            name='FMB920',
            traccar_version='6.16.0',
            defaults={
                'code': 'FMB920',
                'protocol': 'teltonika',
                'is_verified': True,
            },
        )
        device = Device.objects.create(
            imei='860000000002110',
            device_model=catalog_model,
        )
        traccar_devices_mock.return_value = [{
            'id': 7,
            'uniqueId': device.imei,
            'model': 'Queclink GV300',
        }]

        request = self.factory.get('/devices/')
        force_authenticate(request, user=self.admin)
        response = DeviceViewSet.as_view({'get': 'list'})(request)

        self.assertEqual(response.status_code, 200, response.data)
        device.refresh_from_db()
        self.assertEqual(device.device_model_id, catalog_model.pk)
        row = next(item for item in response.data['results'] if item['id'] == device.pk)
        self.assertEqual(row['device_model_name'], 'FMB920')
        self.assertNotIn('traccar_model', row)

    @patch('fleet.views.traccar_devices')
    def test_search_does_not_depend_on_traccar_reported_model(self, traccar_devices_mock):
        Device.objects.create(imei='860000000002111')
        Device.objects.create(imei='860000000002112')

        view = self.build_view({'search': 'FMB920'})
        results = view.filter_queryset(view.get_queryset())

        self.assertEqual(list(results.values_list('pk', flat=True)), [])
        traccar_devices_mock.assert_not_called()

    def test_warehouse_filter_supports_both_directions(self):
        warehouse = Device.objects.create(
            imei='860000000002121',
            management_status='warehouse',
        )
        installed = Device.objects.create(
            imei='860000000002122',
            management_status='installed',
        )

        warehouse_view = self.build_view({'in_warehouse': 'true'})
        warehouse_results = warehouse_view.get_queryset()
        self.assertEqual(
            list(warehouse_results.values_list('pk', flat=True)),
            [warehouse.pk],
        )

        assigned_view = self.build_view({'in_warehouse': 'false'})
        assigned_results = assigned_view.get_queryset()
        self.assertEqual(
            list(assigned_results.values_list('pk', flat=True)),
            [installed.pk],
        )

    def test_active_filter_uses_current_contract_assignment(self):
        organization = Organization.objects.create(
            name='Device Search Organization',
            code='DEVICE-SEARCH-ORG',
        )
        today = timezone.localdate()
        subscription = Subscription.objects.create(
            contract_number='DEVICE-SEARCH-CONTRACT',
            customer_type='organization',
            organization=organization,
            start_date=today,
            end_date=today + timedelta(days=30),
            status='active',
        )
        active_device = Device.objects.create(imei='860000000002131')
        inactive_device = Device.objects.create(imei='860000000002132')
        SubscriptionDevice.objects.create(
            subscription=subscription,
            device=active_device,
            start_date=today,
            end_date=today + timedelta(days=30),
        )

        active_view = self.build_view({'active': 'true'})
        active_results = active_view.get_queryset()
        self.assertEqual(
            list(active_results.values_list('pk', flat=True)),
            [active_device.pk],
        )

        inactive_view = self.build_view({'active': 'false'})
        inactive_results = inactive_view.get_queryset()
        self.assertEqual(
            set(inactive_results.values_list('pk', flat=True)),
            {inactive_device.pk},
        )

    @patch('fleet.views.traccar_current_positions')
    @patch('fleet.views.traccar_devices')
    def test_device_list_exposes_server_received_time_matched_by_imei(
        self, traccar_devices_mock, positions_mock
    ):
        device = Device.objects.create(imei='860000000002151')
        traccar_devices_mock.return_value = [{
            'id': 17,
            'uniqueId': device.imei,
            'lastUpdate': '2020-01-01T00:00:00Z',
        }]
        positions_mock.return_value = [{
            'deviceId': 17,
            'serverTime': '2026-12-03T11:59:00Z',
            'deviceTime': '2020-01-01T00:00:00Z',
            'fixTime': '2020-01-01T00:00:00Z',
        }]

        request = self.factory.get('/devices/')
        force_authenticate(request, user=self.admin)
        response = DeviceViewSet.as_view({'get': 'list'})(request)

        self.assertEqual(response.status_code, 200, response.data)
        row = next(item for item in response.data['results'] if item['id'] == device.pk)
        self.assertEqual(
            parse_datetime(row['last_data_received_at']),
            parse_datetime('2026-12-03T11:59:00Z'),
        )

    @patch('fleet.views.traccar_current_positions')
    @patch('fleet.views.traccar_devices')
    def test_device_list_does_not_fallback_to_device_time_or_last_update(
        self, traccar_devices_mock, positions_mock
    ):
        device = Device.objects.create(imei='860000000002152')
        traccar_devices_mock.return_value = [{
            'id': 18,
            'uniqueId': device.imei,
            'lastUpdate': '2026-12-03T11:59:00Z',
        }]
        positions_mock.return_value = [{
            'deviceId': 18,
            'deviceTime': '2026-12-03T11:59:00Z',
            'fixTime': '2026-12-03T11:59:00Z',
        }]

        request = self.factory.get('/devices/')
        force_authenticate(request, user=self.admin)
        response = DeviceViewSet.as_view({'get': 'list'})(request)

        self.assertEqual(response.status_code, 200, response.data)
        row = next(item for item in response.data['results'] if item['id'] == device.pk)
        self.assertIsNone(row['last_data_received_at'])

    @patch('fleet.views.traccar_current_positions')
    @patch('fleet.views.traccar_devices')
    def test_device_list_keeps_timestamp_unknown_when_positions_api_fails(
        self, traccar_devices_mock, positions_mock
    ):
        device = Device.objects.create(imei='860000000002153')
        traccar_devices_mock.return_value = [{
            'id': 19,
            'uniqueId': device.imei,
            'lastUpdate': '2026-12-03T11:59:00Z',
        }]
        positions_mock.side_effect = TraccarAPIError('temporary Traccar outage')

        request = self.factory.get('/devices/')
        force_authenticate(request, user=self.admin)
        response = DeviceViewSet.as_view({'get': 'list'})(request)

        self.assertEqual(response.status_code, 200, response.data)
        row = next(item for item in response.data['results'] if item['id'] == device.pk)
        self.assertIsNone(row['last_data_received_at'])

    @patch('fleet.views.traccar_current_positions', return_value=[])
    @patch('fleet.views.traccar_devices', return_value=[])
    def test_device_list_paginates_with_requested_page_size(
        self,
        _traccar_devices_mock,
        _positions_mock,
    ):
        Device.objects.bulk_create([
            Device(imei='860000000002141'),
            Device(imei='860000000002142'),
            Device(imei='860000000002143'),
        ])
        request = self.factory.get('/devices/', {'page_size': 2})
        force_authenticate(request, user=self.admin)
        response = DeviceViewSet.as_view({'get': 'list'})(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['count'], 3)
        self.assertEqual(len(response.data['results']), 2)
        self.assertIsNotNone(response.data['next'])

        second_request = self.factory.get('/devices/', {'page_size': 2, 'page': 2})
        force_authenticate(second_request, user=self.admin)
        second_response = DeviceViewSet.as_view({'get': 'list'})(second_request)

        self.assertEqual(second_response.status_code, 200)
        self.assertEqual(len(second_response.data['results']), 1)
        self.assertIsNone(second_response.data['next'])
