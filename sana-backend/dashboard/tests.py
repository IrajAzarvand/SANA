from django.test import TestCase
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.test import APIClient

from accounts.models import User
from .models import SiteSettings


class SiteSettingsAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='settings_admin',
            password='test-password',
            role='site_admin',
            account_type='admin',
        )
        self.member = User.objects.create_user(
            username='settings_member',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )

    def test_authenticated_user_can_read_default_settings(self):
        self.client.force_authenticate(user=self.member)
        response = self.client.get('/api/site-settings/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['map_provider'], 'leaflet-osm')
        self.assertEqual(response.data['map_refresh_interval_seconds'], 10)
        self.assertTrue(SiteSettings.objects.filter(pk=1).exists())

    def test_only_site_admin_can_change_settings(self):
        self.client.force_authenticate(user=self.member)
        denied = self.client.patch(
            '/api/site-settings/',
            {'map_provider': 'neshan-leaflet'},
            format='json',
        )
        self.assertEqual(denied.status_code, 403)

        self.client.force_authenticate(user=self.admin)
        allowed = self.client.patch(
            '/api/site-settings/',
            {
                'map_provider': 'neshan-leaflet',
                'map_refresh_interval_seconds': 5,
            },
            format='json',
        )
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(allowed.data['map_provider'], 'neshan-leaflet')
        self.assertEqual(allowed.data['map_refresh_interval_seconds'], 5)

    def test_openfreemap_is_rejected_as_an_unsupported_provider(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.patch(
            '/api/site-settings/',
            {'map_provider': 'openfreemap-leaflet'},
            format='json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(SiteSettings.objects.filter(pk=1).exists())

    def test_site_settings_instance_and_queryset_delete_are_blocked(self):
        settings, _ = SiteSettings.objects.get_or_create(pk=1)

        with self.assertRaises(DjangoValidationError):
            settings.delete()
        with self.assertRaises(DjangoValidationError):
            SiteSettings.objects.filter(pk=1).delete()

        self.assertTrue(SiteSettings.objects.filter(pk=1).exists())

    def test_rejects_out_of_range_refresh_interval(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.patch(
            '/api/site-settings/',
            {'map_refresh_interval_seconds': 2},
            format='json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(SiteSettings.objects.filter(pk=1).exists())


    def test_patch_rejects_non_object_request_bodies(self):
        self.client.force_authenticate(user=self.admin)
        for payload in ([], ['map_provider'], None, 'invalid', 5):
            with self.subTest(payload=payload):
                response = self.client.patch(
                    '/api/site-settings/', payload, format='json',
                )
                self.assertEqual(response.status_code, 400)
        self.assertFalse(SiteSettings.objects.filter(pk=1).exists())

    def test_patch_rejects_invalid_provider_types_without_writing(self):
        self.client.force_authenticate(user=self.admin)
        for provider in (None, 1, [], {}, True):
            with self.subTest(provider=provider):
                response = self.client.patch(
                    '/api/site-settings/', {'map_provider': provider}, format='json',
                )
                self.assertEqual(response.status_code, 400)
        self.assertFalse(SiteSettings.objects.filter(pk=1).exists())

    def test_patch_requires_an_integer_refresh_interval(self):
        self.client.force_authenticate(user=self.admin)
        for interval in (5.5, True, '5', None, [], {}):
            with self.subTest(interval=interval):
                response = self.client.patch(
                    '/api/site-settings/',
                    {'map_refresh_interval_seconds': interval},
                    format='json',
                )
                self.assertEqual(response.status_code, 400)
        self.assertFalse(SiteSettings.objects.filter(pk=1).exists())

    def test_patch_validates_all_fields_before_persisting_any_change(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.patch(
            '/api/site-settings/',
            {
                'map_provider': 'neshan-leaflet',
                'map_refresh_interval_seconds': 5.5,
            },
            format='json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(SiteSettings.objects.filter(pk=1).exists())

    def test_patch_rejects_empty_payload(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.patch('/api/site-settings/', {}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(SiteSettings.objects.filter(pk=1).exists())


class AdminDashboardOverviewTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            username='overview_admin',
            password='test-password',
            role='site_admin',
            account_type='admin',
        )
        self.member = User.objects.create_user(
            username='overview_member',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )

    def test_admin_can_read_overview(self):
        from unittest.mock import patch

        self.client.force_authenticate(user=self.admin)
        with patch('dashboard.admin_overview._server_stats', return_value={
            'database': {'status': 'connected', 'size_bytes': 1024},
            'services': {'traccar.service': 'active'},
        }), patch('dashboard.admin_overview.traccar_devices', return_value=[
            {'status': 'online'}, {'status': 'offline'}, {'status': 'online'},
        ]):
            response = self.client.get('/api/dashboard/admin-overview/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['traccar']['registered'], 3)
        self.assertEqual(response.data['traccar']['online'], 2)
        self.assertEqual(response.data['traccar']['offline'], 1)
        self.assertEqual(response.data['server']['database']['status'], 'connected')
        self.assertIn('contracts', response.data)
        self.assertIn('customers', response.data)
        self.assertIn('fleet', response.data)

    def test_non_admin_cannot_read_overview(self):
        self.client.force_authenticate(user=self.member)
        response = self.client.get('/api/dashboard/admin-overview/')
        self.assertEqual(response.status_code, 403)

    def test_inventory_and_active_contract_device_counts_use_current_state(self):
        from datetime import timedelta
        from unittest.mock import patch

        from django.utils import timezone

        from fleet.models import Device
        from organizations.models import Subscription, SubscriptionDevice

        today = timezone.localdate()
        warehouse_device = Device.objects.create(imei='860000000000001', management_status='warehouse')
        expired_link_device = Device.objects.create(imei='860000000000002', management_status='installed')
        subscription = Subscription.objects.create(
            contract_number='TEST-OVERVIEW-001',
            customer_type='personal',
            user=self.member,
            start_date=today - timedelta(days=5),
            end_date=today + timedelta(days=30),
            status='active',
        )
        SubscriptionDevice.objects.bulk_create([
            SubscriptionDevice(
                subscription=subscription,
                device=warehouse_device,
                start_date=today - timedelta(days=1),
                end_date=today + timedelta(days=10),
            ),
            SubscriptionDevice(
                subscription=subscription,
                device=expired_link_device,
                start_date=today - timedelta(days=10),
                end_date=today - timedelta(days=1),
            ),
        ])

        self.client.force_authenticate(user=self.admin)
        with patch('dashboard.admin_overview._server_stats', return_value={
            'database': {'status': 'connected', 'size_bytes': 1024},
            'services': {},
        }), patch('dashboard.admin_overview.traccar_devices', return_value=[]):
            response = self.client.get('/api/dashboard/admin-overview/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['fleet']['warehouse'], 1)
        self.assertEqual(response.data['fleet']['devices_by_management_status']['warehouse'], 1)
        self.assertEqual(response.data['contracts']['active_devices'], 1)


    def test_active_device_count_ignores_future_technical_assignment(self):
        from datetime import timedelta
        from unittest.mock import patch

        from django.utils import timezone
        from fleet.models import Device
        from organizations.models import Subscription, SubscriptionDevice

        today = timezone.localdate()
        now = timezone.now()
        subscription = Subscription.objects.create(
            contract_number='TEST-OVERVIEW-FUTURE-LINK',
            customer_type='personal',
            user=self.member,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=20),
            status='active',
        )
        started_device = Device.objects.create(imei='860000000000011')
        future_device = Device.objects.create(imei='860000000000012')
        SubscriptionDevice.objects.create(
            subscription=subscription,
            device=started_device,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=10),
        )
        future_link = SubscriptionDevice.objects.create(
            subscription=subscription,
            device=future_device,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=10),
        )
        SubscriptionDevice.objects.filter(pk=future_link.pk).update(
            assigned_at=now + timedelta(days=1)
        )

        self.client.force_authenticate(user=self.admin)
        with patch('dashboard.admin_overview._server_stats', return_value={
            'database': {'status': 'connected', 'size_bytes': 1024},
            'services': {},
        }), patch('dashboard.admin_overview.traccar_devices', return_value=[]):
            response = self.client.get('/api/dashboard/admin-overview/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['contracts']['active_devices'], 1)

    def test_contract_metrics_respect_explicit_and_date_derived_status(self):
        from datetime import timedelta
        from unittest.mock import patch

        from django.utils import timezone
        from organizations.models import Subscription

        today = timezone.localdate()
        Subscription.objects.create(
            contract_number='TEST-OVERVIEW-STATUS-ACTIVE',
            customer_type='personal',
            user=self.member,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=20),
            status='active',
        )
        Subscription.objects.create(
            contract_number='TEST-OVERVIEW-STATUS-PENDING',
            customer_type='personal',
            user=self.member,
            start_date=today + timedelta(days=2),
            end_date=today + timedelta(days=20),
            status='active',
        )
        Subscription.objects.create(
            contract_number='TEST-OVERVIEW-STATUS-EXPLICIT-EXPIRED',
            customer_type='personal',
            user=self.member,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=20),
            status='expired',
        )
        Subscription.objects.create(
            contract_number='TEST-OVERVIEW-STATUS-DATE-EXPIRED',
            customer_type='personal',
            user=self.member,
            start_date=today - timedelta(days=20),
            end_date=today - timedelta(days=1),
            status='active',
        )

        self.client.force_authenticate(user=self.admin)
        with patch('dashboard.admin_overview._server_stats', return_value={
            'database': {'status': 'connected', 'size_bytes': 1024},
            'services': {},
        }), patch('dashboard.admin_overview.traccar_devices', return_value=[]):
            response = self.client.get('/api/dashboard/admin-overview/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['contracts']['active'], 1)
        self.assertEqual(response.data['contracts']['pending'], 1)
        self.assertEqual(response.data['contracts']['expired'], 2)


class PersonalDashboardGPSStatusTests(TestCase):
    def setUp(self):
        from datetime import timedelta

        from django.utils import timezone
        from fleet.models import Device, DeviceCustomerAccessPeriod
        from organizations.models import Subscription, SubscriptionDevice

        self.client = APIClient()
        self.user = User.objects.create_user(
            username='personal_dashboard_gps',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        self.other_user = User.objects.create_user(
            username='other_dashboard_gps',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        self.now = timezone.now()
        self.Device = Device
        self.DeviceCustomerAccessPeriod = DeviceCustomerAccessPeriod
        self.Subscription = Subscription
        self.SubscriptionDevice = SubscriptionDevice
        self.timedelta = timedelta

    def make_accessible_device(self, imei, *, user=None, management_status='installed'):
        from django.utils import timezone

        device = self.Device.objects.create(
            imei=imei,
            management_status=management_status,
        )
        customer = user or self.user
        today = timezone.localdate()
        subscription = self.Subscription.objects.create(
            contract_number=f'DASH-{imei}',
            customer_type='personal',
            user=customer,
            start_date=today - self.timedelta(days=5),
            end_date=today + self.timedelta(days=30),
            status='active',
        )
        self.SubscriptionDevice.objects.create(
            subscription=subscription,
            device=device,
            start_date=subscription.start_date,
            end_date=subscription.end_date,
        )
        self.DeviceCustomerAccessPeriod.objects.create(
            device=device,
            user=customer,
            subscription=subscription,
            started_at=self.now - self.timedelta(days=1),
        )
        return device

    def test_personal_stats_separate_live_gps_from_management_status(self):
        from unittest.mock import patch

        moving = self.make_accessible_device('860000000000301', management_status='installed')
        stopped = self.make_accessible_device('860000000000302', management_status='faulty')
        stale = self.make_accessible_device('860000000000303', management_status='installed')
        no_position = self.make_accessible_device('860000000000304', management_status='warehouse')
        other = self.make_accessible_device(
            '860000000000305',
            user=self.other_user,
            management_status='active',
        )

        traccar_devices_data = [
            {'id': 301, 'uniqueId': moving.imei, 'status': 'online'},
            {'id': 302, 'uniqueId': stopped.imei, 'status': 'online'},
            {'id': 303, 'uniqueId': stale.imei, 'status': 'online'},
            {'id': 304, 'uniqueId': no_position.imei, 'status': 'online'},
            {'id': 305, 'uniqueId': other.imei, 'status': 'online'},
        ]
        positions_data = [
            {
                'deviceId': 301,
                'serverTime': self.now.isoformat(),
                'speed': 5,
                'attributes': {'motion': False},
            },
            {
                'deviceId': 302,
                'serverTime': self.now.isoformat(),
                'speed': 0,
                'attributes': {'motion': False},
            },
            {
                'deviceId': 303,
                'serverTime': (self.now - self.timedelta(minutes=6)).isoformat(),
                'speed': 0,
                'attributes': {'motion': False},
            },
            {
                'deviceId': 303,
                'serverTime': (self.now + self.timedelta(minutes=1)).isoformat(),
                'speed': 10,
                'attributes': {'motion': True},
            },
            {
                'deviceId': 305,
                'serverTime': (self.now + self.timedelta(minutes=1)).isoformat(),
                'speed': 10,
                'attributes': {'motion': True},
            },
        ]

        self.client.force_authenticate(user=self.user)
        with patch('dashboard.views.traccar_devices', return_value=traccar_devices_data), patch(
            'dashboard.views.traccar_current_positions',
            return_value=positions_data,
        ):
            response = self.client.get('/api/dashboard/stats/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['devices'], 4)
        gps_status = response.data['gps_status']
        last_position_age_seconds = gps_status.pop('last_position_age_seconds')
        self.assertEqual(gps_status, {
            'available': True,
            'total': 4,
            'online': 2,
            'offline': 2,
            'moving': 1,
            'stopped': 1,
            'last_position_at': self.now,
        })
        self.assertGreaterEqual(last_position_age_seconds, 0)
        self.assertLessEqual(last_position_age_seconds, 300)
        self.assertNotIn('devices_by_management_status', response.data)
        self.assertNotIn('devices_by_status', response.data)

    def test_personal_stats_report_gps_unavailable_without_marking_devices_offline(self):
        from unittest.mock import patch

        from fleet.traccar_api import TraccarAPIError

        self.make_accessible_device('860000000000306')
        self.client.force_authenticate(user=self.user)

        with patch('dashboard.views.traccar_devices', side_effect=TraccarAPIError('unavailable')):
            response = self.client.get('/api/dashboard/stats/')

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data['gps_status']['available'])
        self.assertEqual(response.data['gps_status']['total'], 1)
        self.assertIsNone(response.data['gps_status']['online'])
        self.assertIsNone(response.data['gps_status']['offline'])
        self.assertIsNone(response.data['gps_status']['last_position_at'])
        self.assertIsNone(response.data['gps_status']['last_position_age_seconds'])


    def test_personal_dashboard_excludes_archived_vehicles_and_devices(self):
        from unittest.mock import patch
        from fleet.models import Vehicle

        archived_device = self.make_accessible_device('860000000000307')
        active_vehicle = Vehicle.objects.create(
            plate='12الف112', owner_user=self.user
        )
        archived_device.vehicle = active_vehicle
        archived_device.save(update_fields=['vehicle'])
        archived_device.is_archived = True
        archived_device.save(update_fields=['is_archived'])
        Vehicle.objects.create(
            plate='11الف111', owner_user=self.user, is_archived=True
        )
        self.client.force_authenticate(user=self.user)
        with patch('dashboard.views.traccar_devices', return_value=[]), patch(
            'dashboard.views.traccar_current_positions', return_value=[],
        ):
            response = self.client.get('/api/dashboard/stats/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['vehicles'], 1)
        self.assertEqual(response.data['devices'], 0)
        self.assertEqual(response.data['vehicles_by_status'], {
            'with_device': 0,
            'without_device': 1,
        })
        self.assertTrue(response.data['gps_status']['available'])
        self.assertEqual(response.data['gps_status']['total'], 0)
        self.assertIsNone(response.data['gps_status']['last_position_at'])
        self.assertIsNone(response.data['gps_status']['last_position_age_seconds'])


class MainUserDashboardSubscriptionTests(TestCase):
    def test_main_user_sees_current_active_organization_subscription(self):
        from datetime import timedelta

        from django.utils import timezone
        from organizations.models import Organization, Subscription

        organization = Organization.objects.create(
            name='Main Dashboard Org',
            code='MAIN-DASH-ORG',
        )
        manager = User.objects.create_user(
            username='main_dashboard_manager',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=organization,
        )
        today = timezone.localdate()
        subscription = Subscription.objects.create(
            contract_number='ORG-DASH-CURRENT-001',
            customer_type='organization',
            organization=organization,
            start_date=today - timedelta(days=5),
            end_date=today + timedelta(days=20),
            status='active',
        )

        self.client = APIClient()
        self.client.force_authenticate(user=manager)
        response = self.client.get('/api/dashboard/stats/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['current_subscription'], {
            'contract_number': subscription.contract_number,
            'end_date': subscription.end_date,
            'days_until_expiry': subscription.days_until_expiry,
            'is_expiring_soon': subscription.is_expiring_soon,
        })



class BranchManagerDashboardAccessTests(TestCase):
    def setUp(self):
        from django.utils import timezone
        from accounts.models import User
        from fleet.models import Device, DeviceCustomerAccessPeriod
        from organizations.models import Organization, Branch, Subscription, SubscriptionDevice

        self.client = APIClient()
        self.organization = Organization.objects.create(
            name='Branch Dashboard Org',
            code='BR-DASH-ORG',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Branch Dashboard Branch',
            code='BR-DASH',
        )
        self.manager = User.objects.create_user(
            username='branch_dashboard_manager',
            password='test-password',
            role='branch_manager',
            account_type='organization',
            organization=self.organization,
            branch=self.branch,
        )
        self.now = timezone.now()
        self.Device = Device
        self.DeviceCustomerAccessPeriod = DeviceCustomerAccessPeriod
        self.Subscription = Subscription
        self.SubscriptionDevice = SubscriptionDevice

    def test_dashboard_counts_only_devices_with_current_branch_access(self):
        from datetime import timedelta
        from unittest.mock import patch
        from django.utils import timezone

        active = self.Device.objects.create(
            imei='860000000000901',
            organization=self.organization,
            branch=self.branch,
        )
        ended = self.Device.objects.create(
            imei='860000000000902',
            organization=self.organization,
            branch=self.branch,
        )
        today = timezone.localdate()
        subscription = self.Subscription.objects.create(
            contract_number='BR-DASH-ACTIVE',
            customer_type='organization',
            organization=self.organization,
            start_date=today - timedelta(days=5),
            end_date=today + timedelta(days=30),
            status='active',
        )
        self.SubscriptionDevice.objects.create(
            subscription=subscription,
            device=active,
            start_date=subscription.start_date,
            end_date=subscription.end_date,
        )
        self.DeviceCustomerAccessPeriod.objects.create(
            device=active,
            organization=self.organization,
            branch=self.branch,
            subscription=subscription,
            started_at=self.now - timedelta(days=1),
        )
        self.DeviceCustomerAccessPeriod.objects.create(
            device=ended,
            organization=self.organization,
            branch=self.branch,
            started_at=self.now - timedelta(days=3),
            ended_at=self.now - timedelta(days=1),
        )

        self.client.force_authenticate(user=self.manager)
        with patch('dashboard.views.traccar_devices', return_value=[
            {'id': 901, 'uniqueId': active.imei, 'status': 'online'},
        ]), patch('dashboard.views.traccar_current_positions', return_value=[]):
            response = self.client.get('/api/dashboard/stats/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['devices'], 1)
        self.assertEqual(response.data['gps_status']['total'], 1)
        self.assertIsNone(response.data['current_subscription'])


class MainUserDashboardLegacyUserCountTests(TestCase):
    def test_dashboard_counts_legacy_branch_manager_through_branch_organization(self):
        from accounts.models import User
        from organizations.models import Branch, Organization

        organization = Organization.objects.create(
            name='Legacy User Count Org',
            code='LEGACY-USER-COUNT',
        )
        manager = User.objects.create_user(
            username='legacy_count_main_user',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=organization,
        )
        branch = Branch.objects.create(
            organization=organization,
            name='Legacy Count Branch',
            code='LEGACY-COUNT-BR',
        )
        User.objects.create_user(
            username='legacy_count_branch_manager',
            password='test-password',
            role='branch_manager',
            account_type='organization',
            branch=branch,
        )
        conflicting_organization = Organization.objects.create(
            name='Conflicting User Count Org',
            code='CONFLICT-USER-COUNT',
        )
        conflicting_branch = Branch.objects.create(
            organization=organization,
            name='Conflicting Assignment Branch',
            code='CONFLICT-USER-COUNT-BR',
        )
        User.objects.create_user(
            username='conflicting_count_branch_manager',
            password='test-password',
            role='branch_manager',
            account_type='organization',
            organization=conflicting_organization,
            branch=conflicting_branch,
        )

        self.client = APIClient()
        self.client.force_authenticate(user=manager)
        response = self.client.get('/api/dashboard/stats/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['users'], 2)


class MainUserDashboardDeviceAccessTests(TestCase):
    def test_dashboard_counts_only_devices_with_active_organization_access(self):
        from datetime import timedelta
        from unittest.mock import patch
        from django.utils import timezone
        from accounts.models import User
        from fleet.models import Device, DeviceCustomerAccessPeriod
        from organizations.models import Organization, Subscription, SubscriptionDevice

        organization = Organization.objects.create(
            name='Main Device Access Org',
            code='MAIN-DEVICE-ACCESS',
        )
        manager = User.objects.create_user(
            username='main_device_access_manager',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=organization,
        )
        now = timezone.now()
        active_device = Device.objects.create(
            imei='860000000000961',
            organization=organization,
        )
        stale_device = Device.objects.create(
            imei='860000000000962',
            organization=organization,
        )
        subscription = Subscription.objects.create(
            contract_number='MAIN-DEVICE-ACCESS-CONTRACT',
            customer_type='organization',
            organization=organization,
            start_date=timezone.localdate() - timedelta(days=5),
            end_date=timezone.localdate() + timedelta(days=30),
            status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=subscription,
            device=active_device,
            start_date=subscription.start_date,
            end_date=subscription.end_date,
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=active_device,
            organization=organization,
            subscription=subscription,
            started_at=now - timedelta(days=1),
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=stale_device,
            organization=organization,
            started_at=now - timedelta(days=3),
            ended_at=now - timedelta(days=1),
        )

        self.client = APIClient()
        self.client.force_authenticate(user=manager)
        with patch('dashboard.views.traccar_devices', return_value=[]), patch(
            'dashboard.views.traccar_current_positions',
            return_value=[],
        ):
            response = self.client.get('/api/dashboard/stats/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['devices'], 1)
        self.assertEqual(response.data['gps_status']['total'], 1)


class MainUserDashboardBranchPerformanceTests(TestCase):
    def test_branch_metrics_are_tenant_scoped_exclude_archived_and_share_one_gps_snapshot(self):
        from datetime import timedelta
        from unittest.mock import patch
        from django.utils import timezone
        from fleet.models import Device, DeviceCustomerAccessPeriod, Driver, Vehicle
        from organizations.models import Branch, Organization, Subscription, SubscriptionDevice

        organization = Organization.objects.create(
            name='Branch Performance Org',
            code='BR-PERF-ORG',
        )
        other_organization = Organization.objects.create(
            name='Other Branch Performance Org',
            code='BR-PERF-OTHER',
        )
        first_branch = Branch.objects.create(
            organization=organization, name='North Branch', code='NORTH'
        )
        second_branch = Branch.objects.create(
            organization=organization, name='South Branch', code='SOUTH'
        )
        manager = User.objects.create_user(
            username='branch_performance_manager',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=organization,
        )
        first_vehicle = Vehicle.objects.create(
            plate='12الف345', organization=organization, branch=first_branch
        )
        Vehicle.objects.create(
            plate='13الف345', organization=organization, branch=first_branch,
            is_archived=True,
        )
        Vehicle.objects.create(
            plate='14الف345', organization=other_organization, branch=first_branch
        )
        Driver.objects.create(
            first_name='Active', last_name='Driver', mobile='09120000011',
            organization=organization, branch=first_branch,
        )
        Driver.objects.create(
            first_name='Archived', last_name='Driver', mobile='09120000012',
            organization=organization, branch=first_branch, is_archived=True,
        )
        today = timezone.localdate()
        now = timezone.now()
        subscription = Subscription.objects.create(
            contract_number='BR-PERF-CONTRACT',
            customer_type='organization',
            organization=organization,
            start_date=today - timedelta(days=5),
            end_date=today + timedelta(days=30),
            status='active',
        )
        first_device = Device.objects.create(
            imei='860000000001101', organization=organization,
            branch=first_branch, vehicle=first_vehicle,
        )
        second_device = Device.objects.create(
            imei='860000000001102', organization=organization,
            branch=second_branch,
        )
        for device, branch_obj in (
            (first_device, first_branch), (second_device, second_branch)
        ):
            SubscriptionDevice.objects.create(
                subscription=subscription, device=device,
                start_date=subscription.start_date, end_date=subscription.end_date,
            )
            DeviceCustomerAccessPeriod.objects.create(
                device=device, organization=organization, branch=branch_obj,
                subscription=subscription, started_at=now - timedelta(days=1),
            )

        self.client = APIClient()
        self.client.force_authenticate(user=manager)
        with patch('dashboard.views.traccar_devices', return_value=[
            {'id': 1101, 'uniqueId': first_device.imei, 'status': 'online'},
            {'id': 1102, 'uniqueId': second_device.imei, 'status': 'offline'},
        ]) as devices_mock, patch('dashboard.views.traccar_current_positions', return_value=[
            {
                'deviceId': 1101, 'serverTime': now.isoformat(),
                'speed': 0, 'attributes': {'motion': False},
            },
        ]) as positions_mock:
            response = self.client.get('/api/dashboard/stats/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['vehicles'], 1)
        self.assertEqual(response.data['drivers'], 1)
        self.assertEqual(devices_mock.call_count, 1)
        self.assertEqual(positions_mock.call_count, 1)
        branches = {item['code']: item for item in response.data['branch_performance']}
        self.assertEqual(set(branches), {'NORTH', 'SOUTH'})
        self.assertEqual(branches['NORTH']['vehicles'], 1)
        self.assertEqual(branches['NORTH']['drivers'], 1)
        self.assertEqual(branches['NORTH']['devices'], 1)
        self.assertEqual(branches['NORTH']['gps_status']['online'], 1)
        self.assertEqual(branches['SOUTH']['vehicles'], 0)
        self.assertEqual(branches['SOUTH']['devices'], 1)
        self.assertEqual(branches['SOUTH']['gps_status']['offline'], 1)

    def test_archived_device_does_not_make_branch_vehicle_count_as_equipped(self):
        from datetime import timedelta
        from django.utils import timezone
        from fleet.models import Device, DeviceCustomerAccessPeriod, Vehicle
        from organizations.models import Branch, Organization, Subscription, SubscriptionDevice

        organization = Organization.objects.create(
            name='Archived Branch Device Org', code='ARCHIVED-BR-DEVICE'
        )
        branch = Branch.objects.create(
            organization=organization, name='Archived Device Branch', code='ARCHIVED-BR'
        )
        manager = User.objects.create_user(
            username='archived_branch_device_manager', password='test-password',
            role='main_user', account_type='organization', organization=organization,
        )
        vehicle = Vehicle.objects.create(
            plate='19الف119', organization=organization, branch=branch,
        )
        device = Device.objects.create(
            imei='860000000001299', organization=organization, branch=branch,
            vehicle=vehicle, is_archived=True,
        )
        today = timezone.localdate()
        now = timezone.now()
        subscription = Subscription.objects.create(
            contract_number='ARCHIVED-BR-DEVICE-CONTRACT',
            customer_type='organization', organization=organization,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=20), status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=subscription, device=device,
            start_date=subscription.start_date, end_date=subscription.end_date,
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=device, organization=organization, branch=branch,
            subscription=subscription, started_at=now - timedelta(hours=1),
        )

        self.client = APIClient()
        self.client.force_authenticate(user=manager)
        response = self.client.get('/api/dashboard/stats/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['devices'], 0)
        self.assertEqual(response.data['branch_performance'][0]['devices'], 0)
        self.assertEqual(response.data['branch_performance'][0]['vehicles_by_status'], {
            'with_device': 0,
            'without_device': 1,
        })

    def test_inactive_branch_remains_visible_to_company_manager_with_consistent_device_counts(self):
        from datetime import timedelta
        from django.utils import timezone
        from fleet.models import Device, DeviceCustomerAccessPeriod, Vehicle
        from organizations.models import Branch, Organization, Subscription, SubscriptionDevice

        organization = Organization.objects.create(
            name='Inactive Branch Metrics Org', code='INACTIVE-BR-METRICS'
        )
        branch = Branch.objects.create(
            organization=organization, name='Inactive Metrics Branch',
            code='INACTIVE-METRICS', status='inactive',
        )
        manager = User.objects.create_user(
            username='inactive_branch_metrics_manager', password='test-password',
            role='main_user', account_type='organization', organization=organization,
        )
        vehicle = Vehicle.objects.create(
            plate='20الف120', organization=organization, branch=branch,
        )
        device = Device.objects.create(
            imei='860000000001298', organization=organization,
            branch=branch, vehicle=vehicle,
        )
        today = timezone.localdate()
        now = timezone.now()
        subscription = Subscription.objects.create(
            contract_number='INACTIVE-BR-METRICS-CONTRACT',
            customer_type='organization', organization=organization,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=20), status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=subscription, device=device,
            start_date=subscription.start_date, end_date=subscription.end_date,
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=device, organization=organization, branch=branch,
            subscription=subscription, started_at=now - timedelta(hours=1),
        )

        self.client = APIClient()
        self.client.force_authenticate(user=manager)
        response = self.client.get('/api/dashboard/stats/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['devices'], 1)
        branch_data = response.data['branch_performance'][0]
        self.assertEqual(branch_data['status'], 'inactive')
        self.assertEqual(branch_data['devices'], 1)
        self.assertEqual(branch_data['vehicles_by_status'], {
            'with_device': 1,
            'without_device': 0,
        })

    def test_branch_metric_query_count_does_not_grow_with_branch_count(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from organizations.models import Branch, Organization

        organization = Organization.objects.create(
            name='Branch Query Count Org', code='BR-QUERY-COUNT'
        )
        manager = User.objects.create_user(
            username='branch_query_count_manager', password='test-password',
            role='main_user', account_type='organization', organization=organization,
        )
        Branch.objects.create(
            organization=organization, name='First Query Branch', code='QUERY-1'
        )
        self.client = APIClient()
        self.client.force_authenticate(user=manager)

        with CaptureQueriesContext(connection) as one_branch_queries:
            first_response = self.client.get('/api/dashboard/stats/')
        self.assertEqual(first_response.status_code, 200)

        Branch.objects.create(
            organization=organization, name='Second Query Branch', code='QUERY-2'
        )
        with CaptureQueriesContext(connection) as two_branch_queries:
            second_response = self.client.get('/api/dashboard/stats/')
        self.assertEqual(second_response.status_code, 200)

        self.assertEqual(
            len(two_branch_queries),
            len(one_branch_queries),
            'Adding a branch must not add per-branch database queries.',
        )

    def test_traccar_outage_is_fetched_once_for_all_branch_metrics(self):
        from datetime import timedelta
        from unittest.mock import patch
        from django.utils import timezone
        from fleet.models import Device, DeviceCustomerAccessPeriod
        from fleet.traccar_api import TraccarAPIError
        from organizations.models import Branch, Organization, Subscription, SubscriptionDevice

        organization = Organization.objects.create(
            name='Branch Outage Org', code='BR-OUTAGE-ORG'
        )
        branches = [
            Branch.objects.create(organization=organization, name=f'Branch {i}', code=f'OUT-{i}')
            for i in (1, 2)
        ]
        manager = User.objects.create_user(
            username='branch_outage_manager', password='test-password',
            role='main_user', account_type='organization', organization=organization,
        )
        today = timezone.localdate()
        now = timezone.now()
        subscription = Subscription.objects.create(
            contract_number='BR-OUTAGE-CONTRACT', customer_type='organization',
            organization=organization, start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=20), status='active',
        )
        for index, branch_obj in enumerate(branches, start=1):
            device = Device.objects.create(
                imei=f'86000000000120{index}', organization=organization, branch=branch_obj,
            )
            SubscriptionDevice.objects.create(
                subscription=subscription, device=device,
                start_date=subscription.start_date, end_date=subscription.end_date,
            )
            DeviceCustomerAccessPeriod.objects.create(
                device=device, organization=organization, branch=branch_obj,
                subscription=subscription, started_at=now - timedelta(hours=1),
            )

        self.client = APIClient()
        self.client.force_authenticate(user=manager)
        with patch(
            'dashboard.views.traccar_devices',
            side_effect=TraccarAPIError('unavailable'),
        ) as devices_mock, patch('dashboard.views.traccar_current_positions') as positions_mock:
            response = self.client.get('/api/dashboard/stats/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(devices_mock.call_count, 1)
        self.assertEqual(positions_mock.call_count, 0)
        self.assertFalse(response.data['gps_status']['available'])
        for branch_data in response.data['branch_performance']:
            self.assertFalse(branch_data['gps_status']['available'])


class BranchManagerDashboardTenantScopeTests(TestCase):
    def test_dashboard_counts_only_vehicles_and_drivers_from_branch_organization(self):
        from unittest.mock import patch
        from accounts.models import User
        from fleet.models import Device, Driver, Vehicle
        from organizations.models import Branch, Organization

        organization = Organization.objects.create(
            name='Dashboard Branch Tenant',
            code='DASH-BR-OWN',
        )
        other_organization = Organization.objects.create(
            name='Dashboard Foreign Tenant',
            code='DASH-BR-OTHER',
        )
        branch = Branch.objects.create(
            organization=organization,
            name='Dashboard Scoped Branch',
            code='DASH-BR',
        )
        manager = User.objects.create_user(
            username='dashboard_branch_tenant',
            password='test-password',
            role='branch_manager',
            account_type='organization',
            organization=organization,
            branch=branch,
        )
        own_vehicle = Vehicle.objects.create(
            plate='66ج666',
            organization=organization,
            branch=branch,
        )
        Device.objects.create(
            imei='860000000000971',
            organization=organization,
            branch=branch,
            vehicle=own_vehicle,
        )
        Vehicle.objects.create(
            plate='77د777',
            organization=other_organization,
            branch=branch,
        )
        Driver.objects.create(
            first_name='Own',
            last_name='Driver',
            mobile='09120000003',
            organization=organization,
            branch=branch,
        )
        Vehicle.objects.create(
            plate='55الف555',
            organization=organization,
            branch=branch,
            is_archived=True,
        )
        Driver.objects.create(
            first_name='Archived',
            last_name='Driver',
            mobile='09120000005',
            organization=organization,
            branch=branch,
            is_archived=True,
        )
        Driver.objects.create(
            first_name='Foreign',
            last_name='Driver',
            mobile='09120000004',
            organization=other_organization,
            branch=branch,
        )

        self.client = APIClient()
        self.client.force_authenticate(user=manager)
        with patch('dashboard.views.traccar_devices', return_value=[]), patch(
            'dashboard.views.traccar_current_positions',
            return_value=[],
        ):
            response = self.client.get('/api/dashboard/stats/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['vehicles'], 1)
        self.assertEqual(response.data['drivers'], 1)
        self.assertEqual(response.data['vehicles_by_status'], {
            'with_device': 0,
            'without_device': 1,
        })
 
    def test_branch_manager_dashboard_excludes_archived_authorized_devices(self):
        from datetime import timedelta
        from django.utils import timezone
        from accounts.models import User
        from fleet.models import Device, DeviceCustomerAccessPeriod
        from organizations.models import Branch, Organization, Subscription, SubscriptionDevice

        organization = Organization.objects.create(
            name='Archived Branch Manager Device Org', code='ARCHIVED-BM-DEVICE'
        )
        branch = Branch.objects.create(
            organization=organization, name='Archived BM Branch', code='ARCHIVED-BM'
        )
        manager = User.objects.create_user(
            username='archived_branch_manager_device', password='test-password',
            role='branch_manager', account_type='organization',
            organization=organization, branch=branch,
        )
        device = Device.objects.create(
            imei='860000000001297', organization=organization,
            branch=branch, is_archived=True,
        )
        today = timezone.localdate()
        now = timezone.now()
        subscription = Subscription.objects.create(
            contract_number='ARCHIVED-BM-DEVICE-CONTRACT',
            customer_type='organization', organization=organization,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=20), status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=subscription, device=device,
            start_date=subscription.start_date, end_date=subscription.end_date,
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=device, organization=organization, branch=branch,
            subscription=subscription, started_at=now - timedelta(hours=1),
        )

        self.client = APIClient()
        self.client.force_authenticate(user=manager)
        response = self.client.get('/api/dashboard/stats/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['devices'], 0)
        self.assertEqual(response.data['gps_status']['total'], 0)

    def test_conflicting_direct_organization_binding_fails_closed(self):
        from datetime import timedelta
        from unittest.mock import patch
        from django.utils import timezone
        from accounts.models import User
        from fleet.models import Device, DeviceCustomerAccessPeriod, Driver, Vehicle
        from organizations.models import Branch, Organization, Subscription, SubscriptionDevice

        organization = Organization.objects.create(
            name='Dashboard Conflict Branch Tenant',
            code='DASH-CONFLICT-BR',
        )
        other_organization = Organization.objects.create(
            name='Dashboard Conflict Direct Tenant',
            code='DASH-CONFLICT-DIRECT',
        )
        branch = Branch.objects.create(
            organization=organization,
            name='Dashboard Conflict Branch',
            code='DASH-CONFLICT-BR-01',
        )
        manager = User.objects.create_user(
            username='dashboard_conflicting_branch_manager',
            password='test-password',
            role='branch_manager',
            account_type='organization',
            organization=other_organization,
            branch=branch,
        )
        vehicle = Vehicle.objects.create(
            plate='88الف888',
            organization=organization,
            branch=branch,
        )
        Driver.objects.create(
            first_name='Conflicting',
            last_name='Tenant Driver',
            mobile='09120000088',
            organization=organization,
            branch=branch,
        )
        device = Device.objects.create(
            imei='860000000000988',
            organization=organization,
            branch=branch,
            vehicle=vehicle,
        )
        today = timezone.localdate()
        contract = Subscription.objects.create(
            contract_number='DASH-CONFLICT-CONTRACT',
            customer_type='organization',
            organization=organization,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=20),
            status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=contract,
            device=device,
            start_date=contract.start_date,
            end_date=contract.end_date,
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=device,
            organization=organization,
            branch=branch,
            subscription=contract,
            started_at=timezone.now() - timedelta(days=1),
        )

        self.client = APIClient()
        self.client.force_authenticate(user=manager)
        with patch('dashboard.views.traccar_devices', return_value=[]), patch(
            'dashboard.views.traccar_current_positions', return_value=[],
        ):
            response = self.client.get('/api/dashboard/stats/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['vehicles'], 0)
        self.assertEqual(response.data['devices'], 0)
        self.assertEqual(response.data['drivers'], 0)



class AdminDashboardSystemStatsTests(TestCase):
    def test_cpu_usage_excludes_guest_counters_already_in_user_time(self):
        from unittest.mock import patch

        from dashboard.admin_overview import _cpu_stats

        with patch(
            'dashboard.admin_overview.Path.read_text',
            side_effect=[
                'cpu 100 0 50 850 0 0 0 0 100 0\n',
                'cpu 200 0 100 900 0 0 0 0 200 0\n',
            ],
        ), patch('dashboard.admin_overview.time.sleep'), patch(
            'dashboard.admin_overview.os.getloadavg',
            return_value=(1.25, 0.75, 0.5),
        ):
            stats = _cpu_stats()

        self.assertEqual(stats['usage_percent'], 75.0)
        self.assertEqual(stats['load_average'], [1.25, 0.75, 0.5])
