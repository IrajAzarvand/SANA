from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
import sys
from unittest.mock import MagicMock, patch

from django.db import connection as django_connection, transaction
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import User
from fleet.customer_access import authorized_devices_for_user
from fleet.models import Device, DeviceCustomerAccessPeriod
from fleet.views import DeviceViewSet
from organizations.models import Branch, Organization, Subscription, SubscriptionDevice

# Exercise the real GPS worker SQL against the Django test database, not only
# mocked cursor responses. Keep the sibling GPS package import isolated here.
GPS_ROOT = Path(__file__).resolve().parents[2] / 'sana-gps'
if str(GPS_ROOT) not in sys.path:
    sys.path.insert(0, str(GPS_ROOT))
from app.processing.map_matching import (  # noqa: E402
    active_map_matching_device_ids,
    _lock_and_validate_map_matching_device,
)


class _DjangoConnectionPool:
    @contextmanager
    def connection(self):
        django_connection.ensure_connection()
        yield django_connection.connection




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


class MapMatchingWorkerSqlAuthorizationTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with django_connection.cursor() as cursor:
            cursor.execute('CREATE SCHEMA IF NOT EXISTS gps')
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS gps.map_matching_watchers (
                    session_id VARCHAR(100) PRIMARY KEY,
                    user_id BIGINT NOT NULL,
                    device_ids BIGINT[] NOT NULL,
                    expires_at TIMESTAMPTZ NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL
                )
                """
            )

    def setUp(self):
        today = timezone.localdate()
        self.organization_a = Organization.objects.create(
            name='Worker SQL Organization A',
            code='WORKER-SQL-ORG-A',
            map_matching_enabled=True,
        )
        self.organization_b = Organization.objects.create(
            name='Worker SQL Organization B',
            code='WORKER-SQL-ORG-B',
            map_matching_enabled=True,
        )
        self.branch_a = Branch.objects.create(
            organization=self.organization_a,
            name='Worker SQL Branch A',
            code='WORKER-SQL-BR-A',
        )
        self.branch_b = Branch.objects.create(
            organization=self.organization_b,
            name='Worker SQL Branch B',
            code='WORKER-SQL-BR-B',
        )
        self.branch_b2 = Branch.objects.create(
            organization=self.organization_b,
            name='Worker SQL Branch B2',
            code='WORKER-SQL-BR-B2',
        )
        self.branch_manager_a = User.objects.create_user(
            username='worker-sql-branch-a',
            password='test-password',
            account_type='organization',
            role='branch_manager',
            organization=self.organization_a,
            branch=self.branch_a,
        )
        self.branch_manager_b = User.objects.create_user(
            username='worker-sql-branch-b',
            password='test-password',
            account_type='organization',
            role='branch_manager',
            organization=self.organization_b,
            branch=self.branch_b,
        )
        self.main_user_b = User.objects.create_user(
            username='worker-sql-main-b',
            password='test-password',
            account_type='organization',
            role='main_user',
            organization=self.organization_b,
        )
        self.device = Device.objects.create(
            imei='860000000009989',
            organization=self.organization_b,
            branch=self.branch_b,
        )
        self.subscription = Subscription.objects.create(
            contract_number='WORKER-SQL-CONTRACT-B',
            customer_type='organization',
            organization=self.organization_b,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=30),
            status='active',
        )
        assigned_at = timezone.now() - timedelta(hours=1)
        assignment = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=self.device,
            start_date=self.subscription.start_date,
            end_date=self.subscription.end_date,
        )
        # Django TestCase holds an outer transaction, so PostgreSQL
        # CURRENT_TIMESTAMP is earlier than timezone.now() in setUp().
        # Backdate these technical events so the worker's <= CURRENT_TIMESTAMP
        # filters observe the same active assignment/access period as production.
        SubscriptionDevice.objects.filter(pk=assignment.pk).update(
            assigned_at=assigned_at,
        )
        self.access_period = DeviceCustomerAccessPeriod.objects.create(
            device=self.device,
            organization=self.organization_b,
            subscription=self.subscription,
            branch=self.branch_b,
            started_at=assigned_at,
        )
        self.session_id = 'worker-sql-authorization-session'
        self.pool = _DjangoConnectionPool()
        with django_connection.cursor() as cursor:
            cursor.execute(
                """
                DELETE FROM gps.map_matching_watchers
                WHERE session_id = %s
                """,
                [self.session_id],
            )

    def set_watcher(self, user):
        with django_connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO gps.map_matching_watchers
                    (session_id, user_id, device_ids, expires_at, updated_at)
                VALUES (%s, %s, %s::bigint[], CURRENT_TIMESTAMP + INTERVAL '45 seconds', CURRENT_TIMESTAMP)
                ON CONFLICT (session_id) DO UPDATE
                SET user_id = EXCLUDED.user_id,
                    device_ids = EXCLUDED.device_ids,
                    expires_at = EXCLUDED.expires_at,
                    updated_at = CURRENT_TIMESTAMP
                """,
                [self.session_id, user.pk, [self.device.pk]],
            )

    def test_worker_requires_current_tenant_and_branch_access_period(self):
        self.branch_manager_b.refresh_from_db()
        self.branch_b.refresh_from_db()
        self.access_period.refresh_from_db()
        self.assertEqual(self.branch_manager_b.role, 'branch_manager')
        self.assertEqual(self.branch_manager_b.organization_id, self.organization_b.pk)
        self.assertEqual(self.branch_manager_b.branch_id, self.branch_b.pk)
        self.assertEqual(self.branch_b.status, 'active')
        self.assertEqual(self.access_period.organization_id, self.organization_b.pk)
        self.assertEqual(self.access_period.subscription_id, self.subscription.pk)
        self.assertEqual(self.access_period.branch_id, self.branch_b.pk)

        self.set_watcher(self.branch_manager_a)
        self.assertEqual(active_map_matching_device_ids(self.pool), set())

        self.set_watcher(self.branch_manager_b)
        self.assertEqual(
            active_map_matching_device_ids(self.pool),
            {self.device.pk},
        )

        DeviceCustomerAccessPeriod.objects.filter(pk=self.access_period.pk).update(
            branch=self.branch_b2,
        )
        self.assertEqual(
            active_map_matching_device_ids(self.pool),
            set(),
            'A branch manager must not process a device assigned to another branch.',
        )

        self.set_watcher(self.main_user_b)
        self.assertEqual(
            active_map_matching_device_ids(self.pool),
            {self.device.pk},
            'The main user inherits the organization-wide device scope.',
        )

    def test_final_persistence_check_revalidates_branch_and_customer_permission(self):
        self.set_watcher(self.branch_manager_b)
        DeviceCustomerAccessPeriod.objects.filter(pk=self.access_period.pk).update(
            branch=self.branch_b2,
        )
        django_connection.ensure_connection()
        with transaction.atomic():
            self.assertFalse(
                _lock_and_validate_map_matching_device(
                    django_connection.connection,
                    self.device.pk,
                )
            )

        self.set_watcher(self.main_user_b)
        self.assertEqual(
            active_map_matching_device_ids(self.pool),
            {self.device.pk},
            'The preflight query should allow the organization main user across branches.',
        )
        with transaction.atomic():
            self.assertTrue(
                _lock_and_validate_map_matching_device(
                    django_connection.connection,
                    self.device.pk,
                )
            )

        self.organization_b.map_matching_enabled = False
        self.organization_b.save(update_fields=['map_matching_enabled'])
        with transaction.atomic():
            self.assertFalse(
                _lock_and_validate_map_matching_device(
                    django_connection.connection,
                    self.device.pk,
                )
            )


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
