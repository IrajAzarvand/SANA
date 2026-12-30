from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.test import TestCase
from django.db import connection as django_connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import User
from fleet.models import Device
from organizations.models import Organization, Subscription, SubscriptionDevice
from fleet.customer_access import authorized_devices_for_user
from fleet.views import DeviceViewSet


class MapMatchingWatcherOwnershipTests(TestCase):
    def test_existing_watcher_session_cannot_be_reassigned_to_another_user(self):
        user = User.objects.create_user(
            username='map-watcher-owner',
            password='test-password',
            account_type='personal',
            role='personal_user',
            map_matching_enabled=True,
        )
        today = timezone.localdate()
        device = Device.objects.create(
            imei='860000000009981',
            owner_user=user,
            current_holder_user=user,
        )
        contract = Subscription.objects.create(
            contract_number='MAP-WATCHER-PERSONAL-CONTRACT',
            customer_type='personal',
            user=user,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=30),
            status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=contract,
            device=device,
            start_date=contract.start_date,
            end_date=contract.end_date,
        )
        request = APIRequestFactory().post(
            '/api/devices/map-matching-activity/',
            {'session_id': 'client-supplied-session-id', 'active': True},
            format='json',
        )
        force_authenticate(request, user=user)

        cursor = MagicMock()
        cursor.rowcount = 0
        cursor_context = MagicMock()
        cursor_context.__enter__.return_value = cursor
        cursor_context.__exit__.return_value = False

        with patch('fleet.views.connection', new=MagicMock(cursor=MagicMock(return_value=cursor_context))):
            response = DeviceViewSet.as_view(
                {'post': 'map_matching_activity'}
            )(request)

        self.assertEqual(response.status_code, 409)
        self.assertFalse(response.data['active'])
        sql = cursor.execute.call_args.args[0]
        self.assertIn(
            'WHERE watcher.user_id = EXCLUDED.user_id',
            sql,
        )
        self.assertNotIn('SET user_id = EXCLUDED.user_id', sql)


class MapMatchingWatcherAccessTests(TestCase):
    def test_customer_heartbeat_locks_tenant_before_authorizing_devices(self):
        organization = Organization.objects.create(
            name='Map Watcher Lock Organization',
            code='MAP-WATCHER-LOCK-ORG',
            map_matching_enabled=True,
        )
        user = User.objects.create_user(
            username='map-watcher-lock-main',
            password='test-password',
            account_type='organization',
            role='main_user',
            organization=organization,
        )
        request = APIRequestFactory().post(
            '/api/devices/map-matching-activity/',
            {'session_id': 'tenant-lock-session', 'active': True},
            format='json',
        )
        force_authenticate(request, user=user)

        cursor = MagicMock()
        cursor_context = MagicMock()
        cursor_context.__enter__.return_value = cursor
        cursor_context.__exit__.return_value = False

        with CaptureQueriesContext(django_connection) as captured:
            with (
                patch('fleet.views.map_matching_authorized_devices_for_user', return_value=Device.objects.none()),
                patch('fleet.views.connection', new=MagicMock(cursor=MagicMock(return_value=cursor_context))),
            ):
                response = DeviceViewSet.as_view(
                    {'post': 'map_matching_activity'}
                )(request)

        self.assertEqual(response.status_code, 403)
        self.assertTrue(any(
            'FOR UPDATE' in query['sql'].upper()
            and 'ORGANIZATIONS_ORGANIZATION' in query['sql'].upper()
            for query in captured
        ))

    def test_user_without_authorized_devices_cannot_start_global_matching(self):
        user = User.objects.create_user(
            username='map-watcher-no-device',
            password='test-password',
            account_type='personal',
            role='personal_user',
        )
        self.assertFalse(authorized_devices_for_user(user).exists())
        request = APIRequestFactory().post(
            '/api/devices/map-matching-activity/',
            {'session_id': 'no-device-session', 'active': True},
            format='json',
        )
        force_authenticate(request, user=user)

        cursor = MagicMock()
        cursor_context = MagicMock()
        cursor_context.__enter__.return_value = cursor
        cursor_context.__exit__.return_value = False

        with (
            patch('fleet.views.map_matching_authorized_devices_for_user', return_value=Device.objects.none()) as authorized_scope,
            patch('fleet.views.connection', new=MagicMock(cursor=MagicMock(return_value=cursor_context))),
        ):
            response = DeviceViewSet.as_view(
                {'post': 'map_matching_activity'}
            )(request)

        self.assertEqual(response.status_code, 403)
        authorized_scope.assert_called_once()
        self.assertEqual(authorized_scope.call_args.args[0].pk, user.pk)
        self.assertIn('DELETE FROM gps.map_matching_watchers', cursor.execute.call_args.args[0])

    def test_personal_customer_without_explicit_permission_cannot_start_matching(self):
        user = User.objects.create_user(
            username='map-watcher-permission-disabled',
            password='test-password',
            account_type='personal',
            role='personal_user',
        )
        today = timezone.localdate()
        device = Device.objects.create(
            imei='860000000009984',
            owner_user=user,
            current_holder_user=user,
        )
        contract = Subscription.objects.create(
            contract_number='MAP-WATCHER-PERMISSION-DISABLED',
            customer_type='personal',
            user=user,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=30),
            status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=contract,
            device=device,
            start_date=contract.start_date,
            end_date=contract.end_date,
        )
        request = APIRequestFactory().post(
            '/api/devices/map-matching-activity/',
            {'session_id': 'permission-disabled-session', 'active': True},
            format='json',
        )
        force_authenticate(request, user=user)

        cursor = MagicMock()
        cursor_context = MagicMock()
        cursor_context.__enter__.return_value = cursor
        cursor_context.__exit__.return_value = False

        with patch('fleet.views.connection', new=MagicMock(cursor=MagicMock(return_value=cursor_context))):
            response = DeviceViewSet.as_view(
                {'post': 'map_matching_activity'}
            )(request)

        self.assertEqual(response.status_code, 403)
        self.assertIn('DELETE FROM gps.map_matching_watchers', cursor.execute.call_args.args[0])

    def test_user_can_stop_own_watcher_after_access_has_been_revoked(self):
        user = User.objects.create_user(
            username='map-watcher-stop-revoked',
            password='test-password',
            account_type='personal',
            role='personal_user',
        )
        request = APIRequestFactory().post(
            '/api/devices/map-matching-activity/',
            {'session_id': 'revoked-session', 'active': False},
            format='json',
        )
        force_authenticate(request, user=user)

        cursor = MagicMock()
        cursor_context = MagicMock()
        cursor_context.__enter__.return_value = cursor
        cursor_context.__exit__.return_value = False

        with patch('fleet.views.connection', new=MagicMock(cursor=MagicMock(return_value=cursor_context))):
            response = DeviceViewSet.as_view(
                {'post': 'map_matching_activity'}
            )(request)

        self.assertEqual(response.status_code, 200)
        self.assertIn('DELETE FROM gps.map_matching_watchers', cursor.execute.call_args.args[0])

    def test_watcher_persists_exact_authorized_non_archived_device_ids(self):
        user = User.objects.create_user(
            username='map-watcher-device-scope',
            password='test-password',
            account_type='personal',
            role='personal_user',
            map_matching_enabled=True,
        )
        today = timezone.localdate()
        device = Device.objects.create(
            imei='860000000009982',
            owner_user=user,
            current_holder_user=user,
        )
        contract = Subscription.objects.create(
            contract_number='MAP-WATCHER-DEVICE-SCOPE-CONTRACT',
            customer_type='personal',
            user=user,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=30),
            status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=contract,
            device=device,
            start_date=contract.start_date,
            end_date=contract.end_date,
        )
        request = APIRequestFactory().post(
            '/api/devices/map-matching-activity/',
            {'session_id': 'authorized-device-session', 'active': True},
            format='json',
        )
        force_authenticate(request, user=user)

        cursor = MagicMock()
        cursor.rowcount = 1
        cursor_context = MagicMock()
        cursor_context.__enter__.return_value = cursor
        cursor_context.__exit__.return_value = False

        with patch('fleet.views.connection', new=MagicMock(cursor=MagicMock(return_value=cursor_context))):
            response = DeviceViewSet.as_view(
                {'post': 'map_matching_activity'}
            )(request)

        self.assertEqual(response.status_code, 200)
        sql, params = cursor.execute.call_args.args
        self.assertIn('device_ids', sql)
        self.assertEqual(params, ['authorized-device-session', user.pk, [device.pk]])
