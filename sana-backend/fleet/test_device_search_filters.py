from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import User
from fleet.models import Device, Vehicle
from fleet.views import DeviceViewSet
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

    def build_view(self, params=None, user=None):
        request = self.factory.get('/devices/', params or {})
        force_authenticate(request, user=user or self.admin)
        view = DeviceViewSet()
        view.action_map = {'get': 'list'}
        view.request = view.initialize_request(request)
        view.action = 'list'
        return view

    @patch('fleet.views.traccar_devices', return_value=[])
    def test_search_matches_vehicle_plate(self, _traccar_devices_mock):
        vehicle = Vehicle.objects.create(plate='12الف345')
        matching = Device.objects.create(
            imei='860000000002101',
            vehicle=vehicle,
        )
        Device.objects.create(imei='860000000002102')

        view = self.build_view({'search': 'الف345'})
        results = view.filter_queryset(view.get_queryset())

        self.assertEqual(list(results.values_list('pk', flat=True)), [matching.pk])

    @patch('fleet.views.traccar_devices')
    def test_search_matches_transient_traccar_model(self, traccar_devices_mock):
        matching = Device.objects.create(imei='860000000002111')
        Device.objects.create(imei='860000000002112')
        traccar_devices_mock.return_value = [
            {'uniqueId': matching.imei, 'model': 'Teltonika FMB920'},
            {'uniqueId': '860000000002112', 'model': 'Queclink GV300'},
        ]

        view = self.build_view({'search': 'FMB920'})
        results = view.filter_queryset(view.get_queryset())

        self.assertEqual(list(results.values_list('pk', flat=True)), [matching.pk])
        traccar_devices_mock.assert_called_once()

    @patch('fleet.views.traccar_devices', return_value=[])
    def test_personal_customer_can_search_only_their_authorized_devices(self, _traccar_devices_mock):
        personal_user = User.objects.create_user(
            username='device-search-personal',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        other_user = User.objects.create_user(
            username='device-search-other-personal',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        today = timezone.localdate()
        own_device = Device.objects.create(
            imei='860000000002151',
            owner_user=personal_user,
        )
        other_device = Device.objects.create(
            imei='860000000002152',
            owner_user=other_user,
        )
        own_contract = Subscription.objects.create(
            contract_number='DEVICE-SEARCH-PERSONAL-OWN',
            customer_type='personal',
            user=personal_user,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=30),
            status='active',
        )
        other_contract = Subscription.objects.create(
            contract_number='DEVICE-SEARCH-PERSONAL-OTHER',
            customer_type='personal',
            user=other_user,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=30),
            status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=own_contract,
            device=own_device,
            start_date=own_contract.start_date,
            end_date=own_contract.end_date,
        )
        SubscriptionDevice.objects.create(
            subscription=other_contract,
            device=other_device,
            start_date=other_contract.start_date,
            end_date=other_contract.end_date,
        )

        view = self.build_view({'search': own_device.imei}, user=personal_user)
        results = view.filter_queryset(view.get_queryset())

        self.assertEqual(list(results.values_list('pk', flat=True)), [own_device.pk])
        _traccar_devices_mock.assert_called_once()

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
