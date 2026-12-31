from datetime import date, datetime, timedelta
from types import SimpleNamespace
from urllib.error import HTTPError, URLError
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework.test import APIRequestFactory, force_authenticate
from rest_framework.request import Request

from accounts.models import User
from organizations.models import Branch, Organization, Subscription, SubscriptionDevice
from .models import Device, DeviceAlertState, DeviceCustomerAccessPeriod, DeviceLifecycleEvent, PersonalAlertPreference, Vehicle
from types import SimpleNamespace

from .traccar_api import TraccarAPIError, traccar_device_events, traccar_device_positions, traccar_positions_for_devices, traccar_devices
from .views import (
    DeviceViewSet,
    DeviceLifecycleEventViewSet,
    normalize_traccar_history_positions,
    parse_report_history_cursor,
    traccar_history_device_id,
    traccar_position_protocol,
    traccar_position_timestamp,
    traccar_connection_status,
    paginate_alert_results,
)
from .serializers import BranchManagerDeviceSerializer, DeviceListSerializer
from .views import VehicleViewSet


class TraccarConnectionStatusTests(SimpleTestCase):
    def setUp(self):
        self.now = parse_datetime("2026-12-03T12:00:00Z")
        self.device = {"status": "online"}
        self.position = {
            "serverTime": "2026-12-03T11:59:00Z",
            "speed": 0,
            "latitude": 35.7,
            "longitude": 51.4,
            "attributes": {},
        }

    def test_fresh_position_and_online_device_is_stopped(self):
        self.assertEqual(
            traccar_connection_status(self.device, self.position, self.now, True),
            "stopped",
        )

    def test_fresh_position_with_motion_is_moving(self):
        position = {**self.position, "attributes": {"motion": True}}
        self.assertEqual(
            traccar_connection_status(self.device, position, self.now, True),
            "moving",
        )

    def test_stale_position_does_not_override_online_connection_state(self):
        position = {**self.position, "serverTime": "2026-12-03T11:50:00Z"}
        self.assertEqual(
            traccar_connection_status(self.device, position, self.now, True),
            "unknown",
        )

    def test_traccar_offline_without_position_is_offline(self):
        self.assertEqual(
            traccar_connection_status({"status": "offline"}, None, self.now, False),
            "offline",
        )

    def test_missing_server_time_is_unknown_and_never_uses_device_clock(self):
        position = {**self.position, "serverTime": None, "deviceTime": "2026-12-03T11:59:00Z"}
        self.assertEqual(
            traccar_connection_status(self.device, position, self.now, True),
            "unknown",
        )

    def test_traccar_api_failure_is_not_classified_as_offline(self):
        self.assertEqual(
            traccar_connection_status(None, None, self.now, False),
            "unknown",
        )


class TraccarBulkPositionHistoryTests(SimpleTestCase):
    @patch("fleet.traccar_api.traccar_request")
    def test_bulk_position_history_uses_repeated_device_id_parameters(self, request):
        request.return_value = [
            {"id": 1, "deviceId": 10},
            {"id": 2, "deviceId": 20},
        ]

        result = traccar_positions_for_devices(
            [20, 10, 20],
            "2026-12-31T10:00:00Z",
            "2026-12-31T10:05:00Z",
        )

        self.assertEqual(result, request.return_value)
        request.assert_called_once_with(
            "reports/route",
            params={
                "deviceId": [10, 20],
                "from": "2026-12-31T10:00:00Z",
                "to": "2026-12-31T10:05:00Z",
            },
        )

    @patch("fleet.traccar_api.traccar_request")
    def test_bulk_position_history_skips_empty_device_lists(self, request):
        self.assertEqual(
            traccar_positions_for_devices([], "2026-12-31T10:00:00Z", "2026-12-31T10:05:00Z"),
            [],
        )
        request.assert_not_called()


class TraccarHistoryDeviceIdCacheTests(SimpleTestCase):
    @patch("fleet.views.traccar_device_by_unique_id")
    @patch("fleet.views.cache")
    def test_cached_device_id_avoids_repeated_traccar_lookup(self, cache_mock, lookup):
        cache_mock.get.return_value = 42
        self.assertEqual(traccar_history_device_id("860000000000107"), 42)
        lookup.assert_not_called()
        cache_mock.get.assert_called_once_with(
            "sana:traccar:history-device-id:860000000000107"
        )

    @patch("fleet.views.traccar_device_by_unique_id")
    @patch("fleet.views.cache")
    def test_device_id_lookup_is_cached_for_short_period(self, cache_mock, lookup):
        cache_mock.get.return_value = None
        lookup.return_value = {"id": 42, "uniqueId": "860000000000107"}
        self.assertEqual(traccar_history_device_id("860000000000107"), 42)
        lookup.assert_called_once_with("860000000000107")
        cache_mock.set.assert_called_once_with(
            "sana:traccar:history-device-id:860000000000107", 42, timeout=120
        )

    @patch("fleet.views.traccar_device_by_unique_id")
    @patch("fleet.views.cache")
    def test_missing_traccar_device_is_not_cached(self, cache_mock, lookup):
        cache_mock.get.return_value = None
        lookup.return_value = None
        self.assertIsNone(traccar_history_device_id("860000000000107"))
        cache_mock.set.assert_not_called()

    @patch("fleet.views.traccar_device_by_unique_id")
    @patch("fleet.views.cache")
    def test_invalid_upstream_device_ids_fail_closed_and_are_not_cached(self, cache_mock, lookup):
        cache_mock.get.return_value = None
        for raw_id in ("invalid", 0, -1, True, 1.5, "01"):
            with self.subTest(raw_id=raw_id):
                lookup.return_value = {"id": raw_id, "uniqueId": "860000000000107"}
                with self.assertRaises(TraccarAPIError):
                    traccar_history_device_id("860000000000107")
        cache_mock.set.assert_not_called()

    @patch("fleet.views.traccar_device_by_unique_id")
    @patch("fleet.views.cache")
    def test_invalid_cached_device_id_is_discarded_and_refetched(self, cache_mock, lookup):
        cache_mock.get.return_value = "invalid"
        lookup.return_value = {"id": 42, "uniqueId": "860000000000107"}

        self.assertEqual(traccar_history_device_id("860000000000107"), 42)

        cache_mock.delete.assert_called_once_with(
            "sana:traccar:history-device-id:860000000000107"
        )
        lookup.assert_called_once_with("860000000000107")
        cache_mock.set.assert_called_once_with(
            "sana:traccar:history-device-id:860000000000107", 42, timeout=120
        )


@override_settings(
    TRACCAR_API_URL="http://127.0.0.1:8082/api",
    TRACCAR_API_USERNAME="reader",
    TRACCAR_API_PASSWORD="test-secret",
)
class TraccarAPIClientTests(SimpleTestCase):
    @patch("fleet.traccar_api.urlopen")
    def test_devices_request_uses_basic_auth_and_parses_json(self, urlopen):
        response = MagicMock()
        response.read.return_value = b'[{"id": 7, "uniqueId": "352016703005868"}]'
        response.__enter__.return_value = response
        urlopen.return_value = response

        result = traccar_devices()

        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:8082/api/devices")
        self.assertTrue(request.get_header("Authorization").startswith("Basic "))
        self.assertEqual(result[0]["uniqueId"], "352016703005868")

    @patch("fleet.traccar_api.urlopen")
    def test_history_request_includes_device_and_time_range(self, urlopen):
        response = MagicMock()
        response.read.return_value = b'[]'
        response.__enter__.return_value = response
        urlopen.return_value = response

        result = traccar_device_positions(
            42, "2026-10-21T07:00:00Z", "2026-10-21T08:00:00Z"
        )

        url = urlopen.call_args.args[0].full_url
        self.assertIn("deviceId=42", url)
        self.assertIn("from=2026-10-21T07%3A00%3A00Z", url)
        self.assertIn("to=2026-10-21T08%3A00%3A00Z", url)
        self.assertNotIn("limit=", url)
        self.assertNotIn("offset=", url)
        self.assertEqual(result, [])

    @patch("fleet.traccar_api.urlopen")
    def test_device_lookup_filters_by_unique_id(self, urlopen):
        response = MagicMock()
        response.read.return_value = b'[{"id": 42, "uniqueId": "860000000000107"}]'
        response.__enter__.return_value = response
        urlopen.return_value = response

        from .traccar_api import traccar_device_by_unique_id
        result = traccar_device_by_unique_id("860000000000107")

        self.assertEqual(result["id"], 42)
        self.assertIn("uniqueId=860000000000107", urlopen.call_args.args[0].full_url)

    @patch("fleet.traccar_api.urlopen")
    def test_events_request_uses_device_and_time_range(self, urlopen):
        response = MagicMock()
        response.read.return_value = b'[{"id": 9, "type": "deviceOffline"}]'
        response.__enter__.return_value = response
        urlopen.return_value = response

        result = traccar_device_events(
            42, "2026-11-01T00:00:00Z", "2026-11-02T00:00:00Z"
        )

        url = urlopen.call_args.args[0].full_url
        self.assertIn("/reports/events?", url)
        self.assertIn("deviceId=42", url)
        self.assertIn("from=2026-11-01T00%3A00%3A00Z", url)
        self.assertIn("to=2026-11-02T00%3A00%3A00Z", url)
        self.assertEqual(result[0]["type"], "deviceOffline")

    @override_settings(
        TRACCAR_API_URL="http://127.0.0.1:8082/api",
        TRACCAR_API_USERNAME="",
        TRACCAR_API_PASSWORD="",
    )
    def test_missing_credentials_fail_closed(self):
        with self.assertRaises(TraccarAPIError):
            traccar_devices()



    @patch("fleet.traccar_api.urlopen")
    def test_events_request_supports_multiple_device_ids(self, urlopen):
        response = MagicMock()
        response.read.return_value = b'[]'
        response.__enter__.return_value = response
        urlopen.return_value = response

        traccar_device_events(
            [42, 43], "2026-11-01T00:00:00Z", "2026-11-02T00:00:00Z"
        )

        url = urlopen.call_args.args[0].full_url
        self.assertIn("deviceId=42", url)
        self.assertIn("deviceId=43", url)


class DeviceListSerializerPrefetchTests(SimpleTestCase):
    def setUp(self):
        self.serializer = DeviceListSerializer()

    def test_raw_traccar_model_is_not_part_of_device_list_response(self):
        self.assertNotIn('traccar_model', self.serializer.fields)

    def test_branch_manager_serializer_exposes_live_protocol_as_read_only(self):
        field = BranchManagerDeviceSerializer().fields['traccar_protocol']
        self.assertTrue(field.read_only)
        self.assertIsNone(field.get_attribute(SimpleNamespace(
            traccar_protocol=None
        )))
        self.assertNotIn('subscription_start_date', BranchManagerDeviceSerializer().fields)
        self.assertNotIn('subscription_end_date', BranchManagerDeviceSerializer().fields)

    def test_live_traccar_protocol_is_exposed_for_device_list(self):
        device = SimpleNamespace(traccar_protocol='teltonika')
        self.assertEqual(
            self.serializer.get_traccar_protocol(device),
            'teltonika',
        )

    def test_live_traccar_protocol_is_empty_when_no_position_protocol_exists(self):
        device = SimpleNamespace()
        self.assertIsNone(self.serializer.get_traccar_protocol(device))

    def test_active_subscription_link_uses_prefetched_links_and_is_cached(self):
        now = timezone.now()
        active_link = SimpleNamespace(
            assigned_at=now,
            pk=12,
            unassigned_at=None,
            subscription_id=12,
        )
        older_link = SimpleNamespace(
            assigned_at=now - timedelta(seconds=1),
            pk=8,
            unassigned_at=None,
            subscription_id=8,
        )
        device = SimpleNamespace(
            management_status='active',
            _prefetched_subscription_links=[active_link, older_link],
        )

        self.assertIs(self.serializer._active_subscription_link(device), active_link)
        self.assertIs(self.serializer._active_subscription_link(device), active_link)

    def test_organization_device_uses_contract_from_its_active_access_period(self):
        today = timezone.localdate()
        now = timezone.now()
        authorized_subscription = SimpleNamespace(
            id=8,
            status='active',
            computed_status='active',
            start_date=today,
            end_date=today + timedelta(days=30),
            contract_number='ORG-OLDER-AUTHORIZED',
        )
        newer_subscription = SimpleNamespace(
            id=12,
            status='active',
            computed_status='active',
            start_date=today,
            end_date=today + timedelta(days=30),
            contract_number='ORG-NEWER-UNAUTHORIZED',
        )
        authorized_link = SimpleNamespace(
            assigned_at=now - timedelta(minutes=2),
            pk=1,
            unassigned_at=None,
            start_date=today,
            end_date=today + timedelta(days=30),
            subscription_id=8,
            is_active=True,
            subscription=authorized_subscription,
        )
        newer_link = SimpleNamespace(
            assigned_at=now - timedelta(minutes=1),
            pk=2,
            unassigned_at=None,
            start_date=today,
            end_date=today + timedelta(days=30),
            subscription_id=12,
            is_active=True,
            subscription=newer_subscription,
        )
        device = SimpleNamespace(
            management_status='active',
            _prefetched_subscription_links=[newer_link, authorized_link],
            _active_customer_access_periods=[
                SimpleNamespace(subscription_id=8),
            ],
        )
        serializer = DeviceListSerializer(context={
            'request': SimpleNamespace(user=SimpleNamespace(
                is_site_admin=False,
                is_personal_user=False,
                is_main_user=True,
                is_branch_manager=False,
                organization_id=1,
                pk=1,
            )),
        })

        self.assertIs(
            serializer._display_subscription_link(device),
            authorized_link,
        )
        self.assertEqual(
            serializer.get_subscription_number(device),
            'ORG-OLDER-AUTHORIZED',
        )

    def test_historical_subscription_links_are_not_displayed_as_current_contract(self):
        latest = SimpleNamespace(assigned_at=timezone.now(),
            pk=1,
            unassigned_at=object(), subscription_id=12)
        older = SimpleNamespace(assigned_at=timezone.now(),
            pk=1,
            unassigned_at=object(), subscription_id=8)
        device = SimpleNamespace(
            management_status='warehouse',
            _prefetched_subscription_links=[latest, older],
        )

        self.assertIsNone(self.serializer._display_subscription_link(device))
        self.assertIsNone(self.serializer._display_subscription_link(device))

    def test_ended_or_unassigned_contract_is_not_displayed(self):
        subscription = SimpleNamespace(status='active', computed_status='active')
        ended_link = SimpleNamespace(
            assigned_at=timezone.now(),
            pk=1,
            unassigned_at=object(),
            is_active=False,
            subscription=subscription,
        )
        device = SimpleNamespace(
            management_status='active',
            _prefetched_subscription_links=[ended_link],
        )

        self.assertIsNone(self.serializer._display_subscription_link(device))

    def test_expired_contract_is_not_displayed_even_if_assignment_is_open(self):
        subscription = SimpleNamespace(status='expired', computed_status='expired')
        link = SimpleNamespace(
            assigned_at=timezone.now(),
            pk=1,
            unassigned_at=None,
            is_active=False,
            subscription=subscription,
        )
        device = SimpleNamespace(
            management_status='active',
            _prefetched_subscription_links=[link],
        )

        self.assertIsNone(self.serializer._display_subscription_link(device))

    def test_current_valid_contract_is_displayed(self):
        subscription = SimpleNamespace(
            id=12,
            contract_number='ORG-1405-0012',
            status='active',
            computed_status='active',
        )
        link = SimpleNamespace(
            assigned_at=timezone.now(),
            pk=1,
            unassigned_at=None,
            is_active=True,
            subscription=subscription,
        )
        device = SimpleNamespace(
            management_status='active',
            _prefetched_subscription_links=[link],
        )

        self.assertIs(self.serializer._display_subscription_link(device), link)
        self.assertEqual(self.serializer.get_subscription_number(device), 'ORG-1405-0012')

    def test_current_contract_exposes_device_assignment_dates(self):
        today = timezone.localdate()
        subscription = SimpleNamespace(
            id=31,
            contract_number='DEVICE-DATE-WINDOW',
            status='active',
            computed_status='active',
        )
        link = SimpleNamespace(
            assigned_at=timezone.now(),
            pk=31,
            unassigned_at=None,
            is_active=True,
            start_date=today - timedelta(days=3),
            end_date=today + timedelta(days=17),
            subscription=subscription,
        )
        device = SimpleNamespace(
            management_status='installed',
            _prefetched_subscription_links=[link],
        )

        self.assertEqual(self.serializer.get_subscription_start_date(device), link.start_date)
        self.assertEqual(self.serializer.get_subscription_end_date(device), link.end_date)

    def test_missing_current_contract_has_no_assignment_dates(self):
        device = SimpleNamespace(
            management_status='warehouse',
            _prefetched_subscription_links=[],
        )

        self.assertIsNone(self.serializer.get_subscription_start_date(device))
        self.assertIsNone(self.serializer.get_subscription_end_date(device))

    def test_legacy_replacement_operation_does_not_create_a_current_contract(self):
        operation = SimpleNamespace(subscription_id=12)
        device = SimpleNamespace(
            management_status='faulty',
            _prefetched_subscription_links=[],
            _prefetched_replacement_source_operations=[operation],
            _prefetched_replacement_target_operations=[],
        )

        self.assertIsNone(self.serializer._display_subscription_link(device))

    def test_current_replacement_operation_matches_active_subscription(self):
        active_link = SimpleNamespace(assigned_at=timezone.now(),
            pk=1,
            unassigned_at=None, subscription_id=12)
        old_operation = SimpleNamespace(
            operation_type='return_for_repair',
            subscription_id=8,
        )
        current_operation = SimpleNamespace(
            operation_type='return_for_repair',
            subscription_id=12,
        )
        device = SimpleNamespace(
            management_status='installed',
            _prefetched_subscription_links=[active_link],
            _prefetched_replacement_target_operations=[
                old_operation, current_operation,
            ],
        )

        self.assertIs(
            self.serializer._current_replacement_operation(device),
            current_operation,
        )

    def test_warehouse_and_data_status_reuse_prefetched_active_link(self):
        subscription = SimpleNamespace(status='active', computed_status='active')
        active_link = SimpleNamespace(
            assigned_at=timezone.now(),
            pk=1,
            unassigned_at=None, is_active=True, subscription=subscription
        )
        device = SimpleNamespace(
            management_status='active',
            _prefetched_subscription_links=[active_link],
            _prefetched_replacement_target_operations=[],
        )

        self.assertFalse(self.serializer.get_is_in_warehouse(device))
        self.assertTrue(self.serializer.get_data_active(device))
        self.assertEqual(self.serializer.get_management_status(device), 'active')

    def test_data_service_is_inactive_when_contract_is_suspended_or_expired(self):
        for contract_status in ('suspended', 'cancelled', 'expired', 'pending'):
            with self.subTest(contract_status=contract_status):
                subscription = SimpleNamespace(status=contract_status, computed_status=contract_status)
                active_link = SimpleNamespace(
                    assigned_at=timezone.now(),
            pk=1,
            unassigned_at=None, is_active=True, subscription=subscription
                )
                device = SimpleNamespace(
                    management_status='active',
                    _prefetched_subscription_links=[active_link],
                    _prefetched_replacement_target_operations=[],
                )
                self.assertFalse(self.serializer.get_data_active(device))

    def test_inactive_reason_reports_missing_contract(self):
        device = SimpleNamespace(
            management_status='warehouse',
            _prefetched_subscription_links=[],
        )
        self.assertEqual(
            self.serializer.get_data_inactive_reason(device),
            'دستگاه به هیچ قراردادی متصل نیست',
        )

    @patch('fleet.serializers.timezone.localdate', return_value=date(2026, 11, 6))
    def test_inactive_reason_reports_assignment_date_before_contract_status(self, _today):
        link = SimpleNamespace(
            assigned_at=timezone.now(),
            pk=1,
            unassigned_at=None,
            is_active=False,
            start_date=date(2026, 11, 7),
            end_date=date(2026, 12, 1),
            subscription=SimpleNamespace(status='suspended', computed_status='suspended'),
        )
        device = SimpleNamespace(
            management_status='active',
            _prefetched_subscription_links=[link],
        )
        self.assertEqual(
            self.serializer.get_data_inactive_reason(device),
            'تاریخ شروع تخصیص دستگاه هنوز نرسیده',
        )

    def test_inactive_reason_reports_contract_status_before_management_status(self):
        link = SimpleNamespace(
            assigned_at=timezone.now(),
            pk=1,
            unassigned_at=None,
            is_active=True,
            subscription=SimpleNamespace(status='suspended', computed_status='suspended'),
        )
        device = SimpleNamespace(
            management_status='faulty',
            _prefetched_subscription_links=[link],
        )
        self.assertEqual(
            self.serializer.get_data_inactive_reason(device),
            'قرارداد تعلیق شده است',
        )

    def test_inactive_reason_reports_management_status(self):
        link = SimpleNamespace(
            assigned_at=timezone.now(),
            pk=1,
            unassigned_at=None,
            is_active=True,
            subscription=SimpleNamespace(status='active', computed_status='active'),
        )
        device = SimpleNamespace(
            management_status='faulty',
            _prefetched_subscription_links=[link],
        )
        self.assertEqual(
            self.serializer.get_data_inactive_reason(device),
            'دستگاه خراب است',
        )

    def test_customer_name_prefers_current_contract_customer(self):
        subscription = SimpleNamespace(
            status='active',
            computed_status='active',
            get_customer_name=lambda: 'مشتری قرارداد'
        )
        active_link = SimpleNamespace(
            assigned_at=timezone.now(),
            pk=1,
            unassigned_at=None, is_active=True, subscription=subscription
        )
        device = SimpleNamespace(
            _prefetched_subscription_links=[active_link],
            current_holder_organization=None,
            current_holder_user=None,
            organization=None,
            owner_user=None,
        )

        self.assertEqual(
            self.serializer.get_customer_name(device),
            'مشتری قرارداد',
        )


class TraccarPositionTimestampTests(SimpleTestCase):
    def test_position_protocol_is_normalized_from_traccar_decoder_metadata(self):
        self.assertEqual(
            traccar_position_protocol({"protocol": "  Teltonika  "}),
            "teltonika",
        )

    def test_missing_position_protocol_remains_unknown(self):
        self.assertEqual(traccar_position_protocol({"protocol": ""}), "")

    def test_server_time_is_preferred_over_unreliable_device_clock(self):
        position = {
            "serverTime": "2026-10-31T08:00:00Z",
            "fixTime": "2026-10-31T07:58:00Z",
            "deviceTime": "2026-10-31T07:57:00Z",
        }

        result = traccar_position_timestamp(position)

        self.assertEqual(result.isoformat(), "2026-10-31T08:00:00+00:00")

    def test_missing_server_time_does_not_fall_back_to_device_clock(self):
        position = {
            "fixTime": "2026-10-31T07:58:00Z",
            "deviceTime": "2026-10-31T07:57:00Z",
        }

        self.assertIsNone(traccar_position_timestamp(position))


@override_settings(
    TRACCAR_API_URL="http://127.0.0.1:8082/api",
    TRACCAR_API_USERNAME="reader",
    TRACCAR_API_PASSWORD="test-secret",
)
class TraccarAPIClientFailureTests(SimpleTestCase):
    @patch("fleet.traccar_api.urlopen")
    def test_http_error_is_converted_to_safe_api_error(self, urlopen):
        urlopen.side_effect = HTTPError(
            "http://127.0.0.1:8082/api/devices", 401, "Unauthorized", {}, None
        )

        with self.assertRaisesRegex(TraccarAPIError, "HTTP 401"):
            traccar_devices()

    @patch("fleet.traccar_api.urlopen")
    def test_invalid_json_is_converted_to_api_error(self, urlopen):
        response = MagicMock()
        response.read.return_value = b"{not-json"
        response.__enter__.return_value = response
        urlopen.return_value = response

        with self.assertRaisesRegex(TraccarAPIError, "JSONDecodeError"):
            traccar_devices()

    @patch("fleet.traccar_api.urlopen")
    def test_invalid_utf8_is_converted_to_api_error(self, urlopen):
        response = MagicMock()
        response.read.return_value = b"\xff"
        response.__enter__.return_value = response
        urlopen.return_value = response

        with self.assertRaisesRegex(TraccarAPIError, "UnicodeDecodeError"):
            traccar_devices()

    @patch("fleet.traccar_api.urlopen")
    def test_network_error_is_converted_to_api_error(self, urlopen):
        urlopen.side_effect = URLError("connection refused")

        with self.assertRaisesRegex(TraccarAPIError, "URLError"):
            traccar_devices()

 

class TraccarHistoryIntegrityTests(SimpleTestCase):
    def setUp(self):
        self.start = parse_datetime("2026-11-01T00:00:00Z")
        self.end = parse_datetime("2026-11-02T00:00:00Z")

    def position(
        self, point_id, fix_time, latitude=35.7, longitude=51.4,
        server_time=None, **extra,
    ):
        return {
            "id": point_id,
            "fixTime": fix_time,
            "serverTime": server_time,
            "latitude": latitude,
            "longitude": longitude,
            **extra,
        }

    def test_history_is_sorted_by_fix_time_not_server_time_and_deduplicates_ids(self):
        positions = [
            self.position(
                12, "2026-11-01T10:02:00Z",
                server_time="2026-11-01T10:00:00Z",
            ),
            self.position(
                11, "2026-11-01T10:01:00Z",
                server_time="2026-11-01T10:03:00Z",
            ),
            self.position(
                11, "2026-11-01T10:01:00Z",
                latitude=0, longitude=0, server_time="2026-11-01T10:04:00Z",
            ),
        ]

        result = normalize_traccar_history_positions(positions, self.start, self.end)

        self.assertEqual([row[1] for row in result], [11, 12])
        self.assertEqual(result[0][3:], (35.7, 51.4))

    def test_history_keeps_invalid_coordinates_as_route_break_markers(self):
        positions = [
            self.position(1, None, server_time="2026-11-01T10:00:00Z"),
            self.position(2, "2026-11-01T10:00:00Z", latitude=91),
            self.position(3, "2026-11-01T10:00:00Z", longitude=181),
            self.position(4, "2026-11-01T10:00:00Z", latitude=float("nan")),
            self.position(5, "2026-11-03T10:00:00Z"),
        ]

        result = normalize_traccar_history_positions(positions, self.start, self.end)

        self.assertEqual([row[1] for row in result], [2, 3, 4])
        self.assertTrue(all(row[3:] == (None, None) for row in result))

    def test_history_keeps_traccar_invalid_fix_as_route_break_marker(self):
        positions = [
            self.position(1, "2026-11-01T10:00:00Z", valid=False),
            self.position(2, "2026-11-01T10:01:00Z", valid=True),
        ]

        result = normalize_traccar_history_positions(positions, self.start, self.end)

        self.assertEqual([row[1] for row in result], [1, 2])
        self.assertEqual(result[0][3:], (None, None))
        self.assertEqual(result[1][3:], (35.7, 51.4))

    def test_history_keeps_valid_fix_time_when_server_time_is_missing(self):
        positions = [
            self.position(1, "2026-11-01T10:00:00Z", server_time=None),
        ]

        result = normalize_traccar_history_positions(positions, self.start, self.end)

        self.assertEqual([row[1] for row in result], [1])

    def test_history_cursor_uses_fix_time_and_position_id_as_tiebreaker(self):
        cursor_time = parse_datetime("2026-11-01T10:00:00Z")
        positions = [
            self.position(10, "2026-11-01T10:00:00Z", server_time="2026-11-01T10:02:00Z"),
            self.position(
                11, "2026-11-01T10:00:00Z",
                server_time="2026-11-01T09:59:00Z", valid=False,
            ),
            self.position(12, "2026-11-01T10:01:00Z", server_time="2026-11-01T09:58:00Z"),
        ]

        result = normalize_traccar_history_positions(
            positions, self.start, self.end, cursor_time=cursor_time, cursor_id=10,
        )

        self.assertEqual([row[1] for row in result], [11, 12])
        self.assertEqual(result[0][3:], (None, None))
        self.assertEqual(result[1][3:], (35.7, 51.4))

    def test_cursor_rejects_invalid_or_incomplete_values(self):
        for raw_time, raw_id in (
            ("not-a-date", "12"),
            ("2026-11-01T10:00:00Z", "bad"),
            ("2026-11-01T10:00:00Z", "0"),
            (None, "12"),
        ):
            with self.subTest(raw_time=raw_time, raw_id=raw_id):
                with self.assertRaises(ValueError):
                    parse_report_history_cursor(raw_time, raw_id)

    def test_empty_cursor_is_valid_for_first_page(self):
        self.assertEqual(parse_report_history_cursor(None, None), (None, 0))


class ReportHistoryRequestSecurityTests(SimpleTestCase):
    def test_non_numeric_device_id_is_rejected_before_queryset_access(self):
        factory = APIRequestFactory()
        request = factory.get("/api/devices/report-history/", {"device_id": "not-an-id"})
        force_authenticate(
            request,
            user=SimpleNamespace(pk=1, is_authenticated=True, is_site_admin=True),
        )

        response = DeviceViewSet.as_view({"get": "report_history"})(request)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["detail"], "شناسه دستگاه نامعتبر است.")

    def test_non_positive_device_id_is_rejected_before_queryset_access(self):
        factory = APIRequestFactory()
        request = factory.get("/api/devices/report-history/", {"device_id": "0"})
        force_authenticate(
            request,
            user=SimpleNamespace(pk=1, is_authenticated=True, is_site_admin=True),
        )

        response = DeviceViewSet.as_view({"get": "report_history"})(request)

        self.assertEqual(response.status_code, 400)

    @patch("fleet.views.traccar_history_device_id")
    def test_invalid_traccar_device_id_returns_service_unavailable(self, lookup):
        lookup.side_effect = TraccarAPIError("Traccar returned an invalid device ID")
        device = SimpleNamespace(
            pk=7, imei="860000000000107", vehicle_id=None, vehicle=None,
        )
        queryset = MagicMock()
        queryset.filter.return_value.select_related.return_value.first.return_value = device
        view = DeviceViewSet()
        view.action_map = {"get": "report_history"}
        view.get_queryset = MagicMock(return_value=queryset)
        request = view.initialize_request(APIRequestFactory().get(
            "/api/devices/report-history/",
            {
                "device_id": "7",
                "from": "2026-12-01T00:00:00Z",
                "to": "2026-12-01T01:00:00Z",
            },
        ))
        request.user = SimpleNamespace(pk=1, is_site_admin=True)

        response = view.report_history(request)

        self.assertEqual(response.status_code, 503)
        self.assertIn("Traccar", response.data["detail"])
        lookup.assert_called_once_with(device.imei)




class PersonalAlertPreferencesSecurityTests(SimpleTestCase):
    def test_alert_preferences_endpoint_is_not_available_to_non_personal_roles(self):
        request = APIRequestFactory().get('/api/devices/alert-preferences/')
        force_authenticate(
            request,
            user=SimpleNamespace(
                pk=1,
                is_authenticated=True,
                is_personal_user=False,
                is_site_admin=False,
                is_main_user=False,
                is_branch_manager=False,
            ),
        )

        response = DeviceViewSet.as_view({'get': 'alert_preferences'})(request)

        self.assertEqual(response.status_code, 403)
        self.assertIn('اجازه مدیریت تنظیمات اعلان‌ها', response.data['detail'])



class AllRoleAlertPreferencesTests(TestCase):
    def test_each_supported_role_can_manage_only_its_own_preferences(self):
        for role in ('site_admin', 'main_user', 'branch_manager', 'personal_user'):
            with self.subTest(role=role):
                user = User.objects.create_user(
                    username=f'{role}_own_alert_preferences',
                    password='test-password',
                    role=role,
                    account_type=(
                        'admin' if role == 'site_admin'
                        else 'organization' if role in ('main_user', 'branch_manager')
                        else 'personal'
                    ),
                )
                get_request = APIRequestFactory().get('/api/devices/alert-preferences/')
                force_authenticate(get_request, user=user)
                initial = DeviceViewSet.as_view({'get': 'alert_preferences'})(get_request)
                self.assertEqual(initial.status_code, 200)
                self.assertEqual(initial.data, {'disabled_event_types': []})

                put_request = APIRequestFactory().put(
                    '/api/devices/alert-preferences/',
                    {'disabled_event_types': ['ignitionOn', 'deviceOffline']},
                    format='json',
                )
                force_authenticate(put_request, user=user)
                updated = DeviceViewSet.as_view({'put': 'alert_preferences'})(put_request)
                self.assertEqual(updated.status_code, 200)
                self.assertEqual(
                    PersonalAlertPreference.objects.get(user=user).disabled_event_types,
                    ['deviceOffline', 'ignitionOn'],
                )



class BranchManagerAlertPreferencesTests(TestCase):
    def test_legacy_maintenance_preference_is_hidden_and_cannot_be_saved(self):
        from rest_framework.test import APIClient

        organization = Organization.objects.create(
            name='Branch Maintenance Preference Org',
            code='BR-MAINT-PREF',
        )
        branch = Branch.objects.create(
            organization=organization,
            name='Branch Maintenance Preference',
            code='BR-MAINT-PREF',
        )
        manager = User.objects.create_user(
            username='branch_maintenance_preference',
            password='test-password',
            role='branch_manager',
            account_type='organization',
            organization=organization,
            branch=branch,
        )
        PersonalAlertPreference.objects.create(
            user=manager,
            disabled_event_types=['maintenance', 'deviceOffline'],
        )
        client = APIClient()
        client.force_authenticate(user=manager)

        response = client.get('/api/devices/alert-preferences/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {'disabled_event_types': ['deviceOffline']})

        rejected = client.put(
            '/api/devices/alert-preferences/',
            {'disabled_event_types': ['maintenance']},
            format='json',
        )
        self.assertEqual(rejected.status_code, 400)

    def test_branch_manager_can_read_and_update_own_alert_preferences(self):
        from rest_framework.test import APIClient

        organization = Organization.objects.create(
            name='Branch Alert Preferences Org',
            code='BR-ALERT-PREF',
        )
        branch = Branch.objects.create(
            organization=organization,
            name='Branch Alert Preferences',
            code='BR-ALERT-PREF',
        )
        manager = User.objects.create_user(
            username='branch_alert_preferences',
            password='test-password',
            role='branch_manager',
            account_type='organization',
            organization=organization,
            branch=branch,
        )
        client = APIClient()
        client.force_authenticate(user=manager)

        initial = client.get('/api/devices/alert-preferences/')
        self.assertEqual(initial.status_code, 200)
        self.assertEqual(initial.data, {'disabled_event_types': []})

        updated = client.put(
            '/api/devices/alert-preferences/',
            {'disabled_event_types': ['deviceOffline', 'deviceOverspeed']},
            format='json',
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(
            updated.data['disabled_event_types'],
            ['deviceOffline', 'deviceOverspeed'],
        )


class AlertsEndpointUnsupportedRoleTests(SimpleTestCase):
    def test_alerts_endpoint_rejects_unsupported_roles(self):
        request = APIRequestFactory().get('/api/devices/alerts/')
        force_authenticate(
            request,
            user=SimpleNamespace(
                pk=1,
                is_authenticated=True,
                is_personal_user=False,
                is_site_admin=False,
                is_main_user=False,
                is_branch_manager=False,
            ),
        )

        response = DeviceViewSet.as_view({'get': 'alerts'})(request)

        self.assertEqual(response.status_code, 403)
        self.assertIn('اجازه مشاهده هشدارها', response.data['detail'])





class OrganizationDeviceAccessQueryTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(name='Access Test Org', code='ACCESS-TEST')
        self.branch = Branch.objects.create(organization=self.organization, name='Branch A', code='A')
        self.other_branch = Branch.objects.create(organization=self.organization, name='Branch B', code='B')
        self.main_user = User.objects.create_user(
            username='access_test_main', password='test-password',
            role='main_user', account_type='organization', organization=self.organization,
        )
        self.branch_user = User.objects.create_user(
            username='access_test_branch', password='test-password',
            role='branch_manager', account_type='organization',
            organization=self.organization, branch=self.branch,
        )
        self.now = timezone.now()

    def make_device_access(self, imei, branch, started_at):
        device = Device.objects.create(imei=imei, organization=self.organization, branch=branch, management_status='active')
        today = timezone.localdate()
        subscription = Subscription.objects.create(
            contract_number=f'ACCESS-{imei}',
            customer_type='organization',
            organization=self.organization,
            start_date=today - timedelta(days=5),
            end_date=today + timedelta(days=30),
            status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=subscription,
            device=device,
            start_date=subscription.start_date,
            end_date=subscription.end_date,
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=device, organization=self.organization, branch=branch,
            subscription=subscription, started_at=started_at,
        )
        return device



    def test_organization_and_branch_lists_exclude_future_access_periods(self):
        current_org_device = self.make_device_access(
            '860000000000201', self.branch, self.now - timedelta(days=1),
        )
        future_org_device = self.make_device_access(
            '860000000000202', self.branch, self.now + timedelta(days=1),
        )
        current_other_branch = self.make_device_access(
            '860000000000203', self.other_branch, self.now - timedelta(days=1),
        )
        future_branch_device = self.make_device_access(
            '860000000000204', self.branch, self.now + timedelta(days=2),
        )

        main_request = APIRequestFactory().get('/api/devices/')
        force_authenticate(main_request, user=self.main_user)
        main_view = DeviceViewSet()
        main_view.action_map = {'get': 'list'}
        main_view.request = main_view.initialize_request(main_request)
        main_visible = set(main_view.get_queryset().values_list('id', flat=True))
        self.assertEqual(main_visible, {
            current_org_device.id, current_other_branch.id,
        })

        branch_request = APIRequestFactory().get('/api/devices/')
        force_authenticate(branch_request, user=self.branch_user)
        branch_view = DeviceViewSet()
        branch_view.action_map = {'get': 'list'}
        branch_view.request = branch_view.initialize_request(branch_request)
        branch_visible = set(branch_view.get_queryset().values_list('id', flat=True))
        self.assertEqual(branch_visible, {current_org_device.id})


class PersonalDeviceAccessQueryTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='personal_device_access',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        self.other_user = User.objects.create_user(
            username='other_personal_device_access',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        self.now = timezone.now()

    def make_device(self, imei, user, started_at, ended_at=None):
        device = Device.objects.create(
            imei=imei,
            owner_user=user,
            management_status='active',
        )
        today = timezone.localdate()
        link_start = timezone.localdate(started_at)
        link_end = timezone.localdate(ended_at) if ended_at else today + timedelta(days=30)
        subscription = Subscription.objects.create(
            contract_number=f'PERSONAL-{imei}',
            customer_type='personal',
            user=user,
            start_date=today - timedelta(days=5),
            end_date=today + timedelta(days=30),
            status='active',
        )
        link = SubscriptionDevice.objects.create(
            subscription=subscription,
            device=device,
            start_date=link_start,
            end_date=link_end,
        )
        link_update = {'assigned_at': started_at}
        if ended_at and ended_at < timezone.now():
            link_update['unassigned_at'] = ended_at
        SubscriptionDevice.objects.filter(pk=link.pk).update(**link_update)
        DeviceCustomerAccessPeriod.objects.create(
            device=device,
            user=user,
            subscription=subscription,
            started_at=started_at,
            ended_at=ended_at,
        )
        return device

    def test_personal_device_list_contains_only_current_access_periods(self):
        active = self.make_device(
            '860000000000101',
            self.user,
            self.now - timedelta(days=1),
        )
        ending_later = self.make_device(
            '860000000000102',
            self.user,
            self.now - timedelta(days=2),
            self.now + timedelta(days=1),
        )
        self.make_device(
            '860000000000103',
            self.user,
            self.now + timedelta(days=1),
        )
        self.make_device(
            '860000000000104',
            self.user,
            self.now - timedelta(days=2),
            self.now - timedelta(seconds=1),
        )
        self.make_device(
            '860000000000105',
            self.other_user,
            self.now - timedelta(days=1),
        )

        request = APIRequestFactory().get('/api/devices/')
        force_authenticate(request, user=self.user)
        view = DeviceViewSet()
        view.action_map = {'get': 'list'}
        view.request = view.initialize_request(request)

        visible_ids = set(view.get_queryset().values_list('id', flat=True))

        self.assertEqual(visible_ids, {active.id, ending_later.id})

    def test_personal_device_list_includes_current_active_contract_links_without_access_period(self):
        today = timezone.localdate()
        device = Device.objects.create(
            imei='860000000000106',
            management_status='installed',
        )
        subscription = Subscription.objects.create(
            contract_number='PERSONAL-ACCESS-TEST-001',
            customer_type='personal',
            user=self.user,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=30),
            status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=subscription,
            device=device,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=30),
        )

        request = APIRequestFactory().get('/api/devices/')
        force_authenticate(request, user=self.user)
        view = DeviceViewSet()
        view.action_map = {'get': 'list'}
        view.request = view.initialize_request(request)

        visible_ids = set(view.get_queryset().values_list('id', flat=True))

        self.assertEqual(visible_ids, {device.id})
        self.assertFalse(DeviceCustomerAccessPeriod.objects.filter(device=device).exists())


    @patch('fleet.views.traccar_device_positions')
    @patch('fleet.views.traccar_device_by_unique_id')
    def test_report_history_paginates_from_last_fix_time_without_refetching_earlier_rows(
        self, lookup_device, fetch_positions
    ):
        today = timezone.localdate()
        device = Device.objects.create(
            imei='860000000000110',
            management_status='installed',
        )
        subscription = Subscription.objects.create(
            contract_number='PERSONAL-REPORT-PAGING-TEST-001',
            customer_type='personal',
            user=self.user,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=2),
            status='active',
        )
        link = SubscriptionDevice.objects.create(
            subscription=subscription,
            device=device,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=2),
        )
        SubscriptionDevice.objects.filter(pk=link.pk).update(
            assigned_at=timezone.now() - timedelta(minutes=1)
        )
        lookup_device.return_value = {'id': 42}

        base_time = timezone.now().replace(microsecond=0)
        first_page = [
            {
                'id': index + 1,
                'fixTime': (base_time + timedelta(seconds=index)).isoformat(),
                'serverTime': (base_time + timedelta(seconds=index)).isoformat(),
                'latitude': 91,
                'longitude': 0,
            }
            for index in range(5001)
        ]
        fetch_positions.side_effect = [
            first_page,
            first_page[4999:],
        ]

        query_start = base_time.isoformat().replace('+00:00', 'Z')
        query_end = timezone.make_aware(
            datetime.combine(today, datetime.max.time())
        ).isoformat()
        first_request = APIRequestFactory().get(
            '/api/devices/report-history/',
            {
                'device_id': str(device.pk),
                'from': query_start,
                'to': query_end,
            },
        )
        force_authenticate(first_request, user=self.user)
        first_response = DeviceViewSet.as_view({'get': 'report_history'})(first_request)

        self.assertEqual(first_response.status_code, 200, first_response.data)
        self.assertEqual(first_response.data['next_cursor']['cursor_id'], 5000)
        self.assertEqual(fetch_positions.call_args.kwargs, {})

        cursor = first_response.data['next_cursor']
        second_request = APIRequestFactory().get(
            '/api/devices/report-history/',
            {
                'device_id': str(device.pk),
                'from': query_start,
                'to': query_end,
                **cursor,
            },
        )
        force_authenticate(second_request, user=self.user)
        second_response = DeviceViewSet.as_view({'get': 'report_history'})(second_request)

        self.assertEqual(second_response.status_code, 200)
        self.assertIsNone(second_response.data['next_cursor'])
        self.assertEqual(fetch_positions.call_count, 2)
        self.assertEqual(
            fetch_positions.call_args_list[1].args[1],
            cursor['cursor_fix_time'].replace('+00:00', 'Z'),
        )

    @override_settings(TRACCAR_REPORT_MAX_POSITIONS=2)
    @patch('fleet.views.traccar_device_positions')
    @patch('fleet.views.traccar_device_by_unique_id')
    def test_report_history_detects_configured_traccar_response_cap(
        self, lookup_device, fetch_positions
    ):
        today = timezone.localdate()
        device = Device.objects.create(
            imei='860000000000111',
            management_status='installed',
        )
        subscription = Subscription.objects.create(
            contract_number='PERSONAL-REPORT-CAP-TEST-001',
            customer_type='personal',
            user=self.user,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=2),
            status='active',
        )
        link = SubscriptionDevice.objects.create(
            subscription=subscription,
            device=device,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=2),
        )
        SubscriptionDevice.objects.filter(pk=link.pk).update(
            assigned_at=timezone.now() - timedelta(minutes=1)
        )
        lookup_device.return_value = {'id': 42}
        base_time = timezone.now().replace(microsecond=0)
        fetch_positions.return_value = [
            {
                'id': position_id,
                'fixTime': (base_time + timedelta(seconds=position_id)).isoformat(),
                # Receipt order is intentionally reversed; report order must follow fixTime.
                'serverTime': (base_time - timedelta(hours=position_id)).isoformat(),
                'latitude': 35.7,
                'longitude': 51.4,
            }
            for position_id in (1, 2)
        ]

        request = APIRequestFactory().get(
            '/api/devices/report-history/',
            {
                'device_id': str(device.pk),
                'from': base_time.isoformat().replace('+00:00', 'Z'),
                'to': timezone.make_aware(
                    datetime.combine(today, datetime.max.time())
                ).isoformat(),
            },
        )
        force_authenticate(request, user=self.user)
        response = DeviceViewSet.as_view({'get': 'report_history'})(request)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['next_cursor']['cursor_id'], 2)
        self.assertEqual(
            [point['id'] for point in response.data['points']],
            [1, 2],
        )
        self.assertEqual(
            response.data['points'][0]['device_time'],
            (base_time + timedelta(seconds=1)).isoformat(),
        )
        self.assertEqual(
            response.data['points'][0]['server_received_at'],
            (base_time - timedelta(hours=1)).isoformat(),
        )
        self.assertIsNone(response.data['points'][0]['matched_latitude'])
        self.assertIsNone(response.data['points'][0]['matched_longitude'])

        # A saturated Traccar response that cannot move beyond the cursor must
        # fail explicitly instead of presenting a truncated report as complete.
        cursor = response.data['next_cursor']
        next_request = APIRequestFactory().get(
            '/api/devices/report-history/',
            {
                'device_id': str(device.pk),
                'from': base_time.isoformat().replace('+00:00', 'Z'),
                'to': timezone.make_aware(
                    datetime.combine(today, datetime.max.time())
                ).isoformat(),
                **cursor,
            },
        )
        force_authenticate(next_request, user=self.user)
        next_response = DeviceViewSet.as_view({'get': 'report_history'})(next_request)

        self.assertEqual(next_response.status_code, 422)
        self.assertIn('سقف تعداد موقعیت‌های یک گزارش', next_response.data['detail'])

    def test_personal_report_history_accepts_current_contract_link_without_access_period(self):
        today = timezone.localdate()
        device = Device.objects.create(
            imei='860000000000107',
            management_status='installed',
        )
        subscription = Subscription.objects.create(
            contract_number='PERSONAL-REPORT-TEST-001',
            customer_type='personal',
            user=self.user,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=20),
            status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=subscription,
            device=device,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=20),
        )

        request = APIRequestFactory().get(
            '/api/devices/report-history/',
            {'device_id': str(device.pk), 'metadata': 'true'},
        )
        force_authenticate(request, user=self.user)
        response = DeviceViewSet.as_view({'get': 'report_history'})(request)

        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(response.data['range_start'])
        self.assertIsNotNone(response.data['range_end'])
        self.assertFalse(response.data['unrestricted'])

    def test_personal_report_range_uses_contract_dates_and_caps_at_today(self):
        today = timezone.localdate()
        contract_start = today - timedelta(days=12)
        contract_end = today + timedelta(days=18)
        device_start = today - timedelta(days=10)
        device_end = today + timedelta(days=15)
        access_start = timezone.make_aware(
            datetime.combine(today - timedelta(days=2), datetime.min.time())
        )
        access_end = timezone.make_aware(
            datetime.combine(today + timedelta(days=3), datetime.max.time())
        )
        device = Device.objects.create(
            imei='860000000000109',
            management_status='installed',
        )
        subscription = Subscription.objects.create(
            contract_number='PERSONAL-REPORT-RANGE-TEST-001',
            customer_type='personal',
            user=self.user,
            start_date=contract_start,
            end_date=contract_end,
            status='active',
        )
        link = SubscriptionDevice.objects.create(
            subscription=subscription,
            device=device,
            start_date=device_start,
            end_date=device_end,
        )
        link.refresh_from_db()
        DeviceCustomerAccessPeriod.objects.create(
            device=device,
            user=self.user,
            subscription=subscription,
            started_at=access_start,
            ended_at=access_end,
        )

        request = APIRequestFactory().get(
            '/api/devices/report-history/',
            {'device_id': str(device.pk), 'metadata': 'true'},
        )
        force_authenticate(request, user=self.user)
        response = DeviceViewSet.as_view({'get': 'report_history'})(request)

        self.assertEqual(response.status_code, 200)
        expected_start = max(
            timezone.make_aware(
                datetime.combine(device_start, datetime.min.time())
            ),
            link.assigned_at,
        )
        self.assertEqual(
            parse_datetime(response.data['range_start']),
            expected_start,
        )
        self.assertEqual(
            parse_datetime(response.data['range_end']).date(),
            today,
        )

    def test_personal_report_history_rejects_access_period_without_contract_link(self):
        device = self.make_device(
            '860000000000108',
            self.user,
            self.now - timedelta(days=3),
        )
        # An open access row without a current contract-device link grants nothing.
        device.subscription_links.update(unassigned_at=self.now)

        request = APIRequestFactory().get(
            '/api/devices/report-history/',
            {'device_id': str(device.pk), 'metadata': 'true'},
        )
        force_authenticate(request, user=self.user)
        response = DeviceViewSet.as_view({'get': 'report_history'})(request)

        # The device is excluded from the authorized queryset before report access checks.
        self.assertEqual(response.status_code, 404)
        self.assertEqual(
            response.data['detail'],
            'دستگاه یافت نشد یا مجوز مشاهده آن را ندارید.',
        )


class PersonalTraccarAlertsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='personal_traccar_alerts',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        self.other_user = User.objects.create_user(
            username='other_personal_traccar_alerts',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        today = timezone.localdate()
        self.device = Device.objects.create(
            imei='860000000000301',
            management_status='active',
        )
        self.subscription = Subscription.objects.create(
            contract_number='PERSONAL-ALERTS-TEST-001',
            customer_type='personal',
            user=self.user,
            start_date=today - timedelta(days=20),
            end_date=today + timedelta(days=20),
            status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=self.device,
            start_date=today - timedelta(days=20),
            end_date=today + timedelta(days=20),
        )
        # Keep the technical assignment boundary earlier than the event fixtures.
        SubscriptionDevice.objects.filter(
            subscription=self.subscription, device=self.device
        ).update(assigned_at=timezone.now() - timedelta(days=1))

    def test_personal_user_can_read_and_update_only_own_alert_preferences(self):
        request = APIRequestFactory().get('/api/devices/alert-preferences/')
        force_authenticate(request, user=self.user)
        initial = DeviceViewSet.as_view({'get': 'alert_preferences'})(request)
        self.assertEqual(initial.status_code, 200)
        self.assertEqual(initial.data, {'disabled_event_types': []})

        update_request = APIRequestFactory().put(
            '/api/devices/alert-preferences/',
            {'disabled_event_types': ['deviceOffline', 'deviceOverspeed']},
            format='json',
        )
        force_authenticate(update_request, user=self.user)
        updated = DeviceViewSet.as_view({'put': 'alert_preferences'})(update_request)
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(
            updated.data['disabled_event_types'],
            ['deviceOffline', 'deviceOverspeed'],
        )
        self.assertEqual(
            PersonalAlertPreference.objects.get(user=self.user).disabled_event_types,
            ['deviceOffline', 'deviceOverspeed'],
        )

        other_request = APIRequestFactory().get('/api/devices/alert-preferences/')
        force_authenticate(other_request, user=self.other_user)
        other_response = DeviceViewSet.as_view({'get': 'alert_preferences'})(other_request)
        self.assertEqual(other_response.status_code, 200)
        self.assertEqual(other_response.data, {'disabled_event_types': []})
        self.assertFalse(PersonalAlertPreference.objects.filter(user=self.other_user).exists())

    def test_personal_alert_preferences_reject_invalid_types_and_payloads(self):
        invalid_payloads = [
            {'disabled_event_types': 'deviceOffline'},
            {'disabled_event_types': ['not-a-traccar-event']},
            {'disabled_event_types': ['maintenance']},
            {'disabled_event_types': [1]},
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                request = APIRequestFactory().put(
                    '/api/devices/alert-preferences/', payload, format='json'
                )
                force_authenticate(request, user=self.user)
                response = DeviceViewSet.as_view({'put': 'alert_preferences'})(request)
                self.assertEqual(response.status_code, 400)
        self.assertFalse(PersonalAlertPreference.objects.filter(user=self.user).exists())

    @patch('fleet.views.traccar_device_events')
    @patch('fleet.views.traccar_devices')
    def test_disabled_personal_alert_type_is_hidden_and_excluded_from_unread_counts(
        self, list_devices, fetch_events
    ):
        PersonalAlertPreference.objects.create(
            user=self.user,
            disabled_event_types=['deviceOffline'],
        )
        event_time = timezone.now().replace(microsecond=0)
        list_devices.return_value = [{'id': 42, 'uniqueId': self.device.imei}]
        fetch_events.return_value = [{
            'id': 711,
            'deviceId': 42,
            'type': 'deviceOffline',
            'eventTime': event_time.isoformat(),
            'attributes': {},
        }]
        request = APIRequestFactory().get('/api/devices/alerts/')
        force_authenticate(request, user=self.user)

        response = DeviceViewSet.as_view({'get': 'alerts'})(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['results'], [])
        self.assertEqual(response.data['counts']['unread_total'], 0)
        self.assertEqual(response.data['counts']['all_total'], 0)
        state = DeviceAlertState.objects.get(
            user=self.user, device=self.device, traccar_event_id='711'
        )
        self.assertEqual(state.status, 'unread')

    @patch('fleet.views.traccar_device_events')
    @patch('fleet.views.traccar_devices')
    def test_get_returns_real_traccar_events_for_contract_device(
        self, list_devices, fetch_events
    ):
        event_time = timezone.now().replace(microsecond=0)
        list_devices.return_value = [{'id': 42, 'uniqueId': self.device.imei}]
        fetch_events.return_value = [{
            'id': 701,
            'deviceId': 42,
            'type': 'deviceOffline',
            'eventTime': event_time.isoformat(),
            'attributes': {},
        }]
        request = APIRequestFactory().get('/api/devices/alerts/')
        force_authenticate(request, user=self.user)

        response = DeviceViewSet.as_view({'get': 'alerts'})(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['counts']['unread'], 1)
        self.assertEqual(response.data['results'][0]['id'], '701')
        self.assertEqual(response.data['results'][0]['status'], 'unread')
        self.assertEqual(fetch_events.call_args.args[0], [42])

    @patch('fleet.views.traccar_device_events')
    @patch('fleet.views.traccar_devices')
    def test_alert_response_exposes_traccar_event_metadata_and_all_attributes(
        self, list_devices, fetch_events
    ):
        event_time = timezone.now().replace(microsecond=0)
        attributes = {
            'alarm': 'sos',
            'ignition': True,
            'sat': 12,
            'io200': 0,
            'customProtocolValue': {'nested': ['raw', 7]},
        }
        list_devices.return_value = [{'id': 42, 'uniqueId': self.device.imei}]
        fetch_events.return_value = [{
            'id': 707,
            'deviceId': 42,
            'type': 'alarm',
            'eventTime': event_time.isoformat(),
            'positionId': 9001,
            'geofenceId': 17,
            'maintenanceId': 23,
            'attributes': attributes,
        }]
        request = APIRequestFactory().get('/api/devices/alerts/')
        force_authenticate(request, user=self.user)

        response = DeviceViewSet.as_view({'get': 'alerts'})(request)

        self.assertEqual(response.status_code, 200)
        event = response.data['results'][0]
        self.assertEqual(event['traccar_device_id'], 42)
        self.assertEqual(event['position_id'], 9001)
        self.assertEqual(event['geofence_id'], 17)
        self.assertEqual(event['maintenance_id'], 23)
        self.assertEqual(event['attributes'], attributes)
        state = DeviceAlertState.objects.get(
            user=self.user, device=self.device, traccar_event_id='707'
        )
        self.assertFalse(hasattr(state, 'attributes'))

    @patch('fleet.views.traccar_device_events')
    @patch('fleet.views.traccar_devices')
    def test_maintenance_events_and_legacy_states_are_excluded(
        self, list_devices, fetch_events
    ):
        event_time = timezone.now().replace(microsecond=0)
        legacy_state = DeviceAlertState.objects.create(
            user=self.user,
            device=self.device,
            event_key=f'gps:{self.device.pk}:706',
            notification_type='gps',
            traccar_event_id='706',
            event_type='maintenance',
            event_time=event_time,
            status='unread',
        )
        list_devices.return_value = [{'id': 42, 'uniqueId': self.device.imei}]
        fetch_events.return_value = [{
            'id': 706,
            'deviceId': 42,
            'type': 'maintenance',
            'eventTime': event_time.isoformat(),
            'attributes': {},
        }]

        request = APIRequestFactory().get('/api/devices/alerts/')
        force_authenticate(request, user=self.user)
        response = DeviceViewSet.as_view({'get': 'alerts'})(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['results'], [])
        self.assertEqual(response.data['counts']['all_total'], 0)
        self.assertEqual(response.data['counts']['unread_total'], 0)

        mark_all_request = APIRequestFactory().post(
            '/api/devices/alerts/', {'mark_all': True}, format='json'
        )
        force_authenticate(mark_all_request, user=self.user)
        mark_all_response = DeviceViewSet.as_view({'post': 'alerts'})(mark_all_request)
        self.assertEqual(mark_all_response.status_code, 200)
        self.assertEqual(mark_all_response.data['updated'], 0)

        legacy_state.refresh_from_db()
        self.assertEqual(legacy_state.status, 'unread')

        mark_one_request = APIRequestFactory().post(
            '/api/devices/alerts/',
            {'device_id': self.device.pk, 'event_id': '706', 'status': 'read'},
            format='json',
        )
        force_authenticate(mark_one_request, user=self.user)
        mark_one_response = DeviceViewSet.as_view({'post': 'alerts'})(mark_one_request)
        self.assertEqual(mark_one_response.status_code, 404)

    @patch('fleet.views.traccar_device_events')
    @patch('fleet.views.traccar_devices')
    def test_refresh_preserves_existing_user_workflow_state(
        self, list_devices, fetch_events
    ):
        event_time = timezone.now().replace(microsecond=0)
        read_at = event_time - timedelta(minutes=5)
        DeviceAlertState.objects.create(
            user=self.user,
            device=self.device,
            event_key=f'gps:{self.device.pk}:704',
            notification_type='gps',
            traccar_event_id='704',
            event_type='deviceOffline',
            event_time=event_time,
            status='read',
            read_at=read_at,
        )
        list_devices.return_value = [{'id': 42, 'uniqueId': self.device.imei}]
        fetch_events.return_value = [{
            'id': 704,
            'deviceId': 42,
            'type': 'deviceOffline',
            'eventTime': event_time.isoformat(),
            'attributes': {},
        }]
        request = APIRequestFactory().get('/api/devices/alerts/')
        force_authenticate(request, user=self.user)

        response = DeviceViewSet.as_view({'get': 'alerts'})(request)

        self.assertEqual(response.status_code, 200)
        state = DeviceAlertState.objects.get(
            user=self.user, device=self.device, traccar_event_id='704'
        )
        self.assertEqual(state.status, 'read')
        self.assertEqual(state.read_at, read_at)
        self.assertEqual(response.data['results'][0]['status'], 'read')

    @patch('fleet.views.traccar_device_events')
    @patch('fleet.views.traccar_devices')
    def test_online_event_resolves_previous_offline_event(
        self, list_devices, fetch_events
    ):
        offline_time = timezone.now() - timedelta(hours=2)
        online_time = timezone.now()
        list_devices.return_value = [{'id': 42, 'uniqueId': self.device.imei}]
        fetch_events.return_value = [
            {'id': 702, 'deviceId': 42, 'type': 'deviceOffline', 'eventTime': offline_time.isoformat()},
            {'id': 703, 'deviceId': 42, 'type': 'deviceOnline', 'eventTime': online_time.isoformat()},
        ]
        request = APIRequestFactory().get('/api/devices/alerts/')
        force_authenticate(request, user=self.user)

        response = DeviceViewSet.as_view({'get': 'alerts'})(request)

        offline_alert = next(
            item for item in response.data['results'] if item['id'] == '702'
        )
        state = DeviceAlertState.objects.get(
            user=self.user, device=self.device, traccar_event_id='702'
        )
        self.assertEqual(offline_alert['status'], 'unread')
        self.assertTrue(offline_alert['is_resolved'])
        self.assertEqual(offline_alert['resolved_at'], online_time)
        self.assertEqual(state.status, 'unread')
        self.assertIsNone(state.read_at)
        self.assertIsNone(state.reviewed_at)
        self.assertEqual(state.resolved_at, online_time)

    @patch('fleet.views.traccar_device_events')
    @patch('fleet.views.traccar_devices')
    def test_online_event_preserves_existing_read_state_and_timestamp(
        self, list_devices, fetch_events
    ):
        offline_time = timezone.now() - timedelta(hours=2)
        online_time = timezone.now()
        read_at = offline_time + timedelta(minutes=5)
        DeviceAlertState.objects.create(
            user=self.user,
            device=self.device,
            event_key=f'gps:{self.device.pk}:705',
            notification_type='gps',
            traccar_event_id='705',
            event_type='deviceOffline',
            event_time=offline_time,
            status='read',
            read_at=read_at,
        )
        list_devices.return_value = [{'id': 42, 'uniqueId': self.device.imei}]
        fetch_events.return_value = [
            {'id': 705, 'deviceId': 42, 'type': 'deviceOffline', 'eventTime': offline_time.isoformat()},
            {'id': 706, 'deviceId': 42, 'type': 'deviceOnline', 'eventTime': online_time.isoformat()},
        ]
        request = APIRequestFactory().get('/api/devices/alerts/')
        force_authenticate(request, user=self.user)

        response = DeviceViewSet.as_view({'get': 'alerts'})(request)

        self.assertEqual(response.status_code, 200)
        offline_alert = next(
            item for item in response.data['results'] if item['id'] == '705'
        )
        state = DeviceAlertState.objects.get(
            user=self.user, device=self.device, traccar_event_id='705'
        )
        self.assertEqual(offline_alert['status'], 'read')
        self.assertTrue(offline_alert['is_resolved'])
        self.assertEqual(state.status, 'read')
        self.assertEqual(state.read_at, read_at)
        self.assertEqual(state.resolved_at, online_time)

    def test_manual_resolution_preserves_unread_and_read_workflow_state(self):
        unread_state = DeviceAlertState.objects.create(
            user=self.user,
            device=self.device,
            event_key=f'gps:{self.device.pk}:manual-unread',
            notification_type='gps',
            traccar_event_id='manual-unread',
            event_type='deviceOffline',
            event_time=timezone.now() - timedelta(minutes=10),
            status='unread',
        )
        request = APIRequestFactory().post(
            '/api/devices/alerts/',
            {'device_id': self.device.pk, 'event_id': 'manual-unread', 'status': 'resolved'},
            format='json',
        )
        force_authenticate(request, user=self.user)

        response = DeviceViewSet.as_view({'post': 'alerts'})(request)

        self.assertEqual(response.status_code, 200)
        unread_state.refresh_from_db()
        self.assertEqual(unread_state.status, 'unread')
        self.assertIsNone(unread_state.read_at)
        self.assertIsNone(unread_state.reviewed_at)
        self.assertIsNotNone(unread_state.resolved_at)
        self.assertTrue(response.data['is_resolved'])

        read_at = timezone.now() - timedelta(minutes=4)
        read_state = DeviceAlertState.objects.create(
            user=self.user,
            device=self.device,
            event_key=f'gps:{self.device.pk}:manual-read',
            notification_type='gps',
            traccar_event_id='manual-read',
            event_type='deviceOffline',
            event_time=timezone.now() - timedelta(minutes=10),
            status='read',
            read_at=read_at,
        )
        request = APIRequestFactory().post(
            '/api/devices/alerts/',
            {'device_id': self.device.pk, 'event_id': 'manual-read', 'status': 'resolved'},
            format='json',
        )
        force_authenticate(request, user=self.user)

        response = DeviceViewSet.as_view({'post': 'alerts'})(request)

        self.assertEqual(response.status_code, 200)
        read_state.refresh_from_db()
        self.assertEqual(read_state.status, 'read')
        self.assertEqual(read_state.read_at, read_at)
        self.assertIsNone(read_state.reviewed_at)
        self.assertIsNotNone(read_state.resolved_at)
        self.assertTrue(response.data['is_resolved'])

    def test_post_cannot_change_alert_state_for_another_customers_device(self):
        today = timezone.localdate()
        other_device = Device.objects.create(
            imei='860000000000302',
            management_status='active',
        )
        other_subscription = Subscription.objects.create(
            contract_number='PERSONAL-ALERTS-TEST-002',
            customer_type='personal',
            user=self.other_user,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=2),
            status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=other_subscription,
            device=other_device,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=2),
        )
        request = APIRequestFactory().post(
            '/api/devices/alerts/',
            {'device_id': other_device.pk, 'event_id': '999', 'status': 'resolved'},
            format='json',
        )
        force_authenticate(request, user=self.user)

        response = DeviceViewSet.as_view({'post': 'alerts'})(request)

        self.assertEqual(response.status_code, 404)



    @patch('fleet.views.traccar_device_events')
    @patch('fleet.views.traccar_devices')
    def test_unread_total_includes_persisted_alerts_older_than_default_feed_window(
        self, list_devices, fetch_events
    ):
        now = timezone.now()
        old_start = timezone.localdate(now) - timedelta(days=90)
        Subscription.objects.filter(pk=self.subscription.pk).update(start_date=old_start)
        SubscriptionDevice.objects.filter(
            subscription=self.subscription, device=self.device
        ).update(start_date=old_start, assigned_at=now - timedelta(days=90))

        old_event_time = now - timedelta(days=45)
        DeviceAlertState.objects.create(
            user=self.user,
            device=self.device,
            event_key=f'gps:{self.device.pk}:older-than-feed',
            notification_type='gps',
            traccar_event_id='older-than-feed',
            event_type='deviceOffline',
            event_time=old_event_time,
            status='unread',
        )

        current_event_time = now - timedelta(days=5)
        list_devices.return_value = [{'id': 42, 'uniqueId': self.device.imei}]
        fetch_events.return_value = [{
            'id': 710,
            'deviceId': 42,
            'type': 'deviceOffline',
            'eventTime': current_event_time.isoformat(),
            'attributes': {},
        }]
        request = APIRequestFactory().get('/api/devices/alerts/')
        force_authenticate(request, user=self.user)

        response = DeviceViewSet.as_view({'get': 'alerts'})(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data['results']), 1)
        self.assertEqual(response.data['counts']['unread'], 1)
        self.assertEqual(response.data['counts']['unread_total'], 2)
        self.assertEqual(response.data['counts']['all_total'], 2)

    def test_bulk_mark_all_read_only_updates_alerts_for_accessible_devices(self):
        other_device = Device.objects.create(
            imei='860000000000399',
            management_status='active',
        )
        event_time = timezone.now()
        old_start = timezone.localdate(event_time) - timedelta(days=90)
        Subscription.objects.filter(pk=self.subscription.pk).update(start_date=old_start)
        SubscriptionDevice.objects.filter(
            subscription=self.subscription, device=self.device
        ).update(start_date=old_start, assigned_at=event_time - timedelta(days=90))
        own_state = DeviceAlertState.objects.create(
            user=self.user,
            device=self.device,
            traccar_event_id='own-event',
            event_key=f'gps:{self.device.pk}:own-event',
            event_type='deviceOffline',
            event_time=event_time,
        )
        old_state = DeviceAlertState.objects.create(
            user=self.user,
            device=self.device,
            traccar_event_id='old-own-event',
            event_key=f'gps:{self.device.pk}:old-own-event',
            event_type='deviceOffline',
            event_time=event_time - timedelta(days=45),
        )
        outside_state = DeviceAlertState.objects.create(
            user=self.user,
            device=other_device,
            traccar_event_id='outside-event',
            event_key=f'gps:{other_device.pk}:outside-event',
            event_type='deviceOffline',
            event_time=event_time,
        )

        request = APIRequestFactory().post(
            '/api/devices/alerts/',
            {'mark_all': True},
            format='json',
        )
        force_authenticate(request, user=self.user)
        response = DeviceViewSet.as_view({'post': 'alerts'})(request)

        self.assertEqual(response.status_code, 200)
        own_state.refresh_from_db()
        old_state.refresh_from_db()
        outside_state.refresh_from_db()
        self.assertEqual(own_state.status, 'read')
        self.assertEqual(old_state.status, 'read')
        self.assertEqual(outside_state.status, 'unread')
        self.assertEqual(response.data['unread_total'], 0)


    def test_alert_update_rejects_malformed_and_out_of_range_device_ids(self):
        invalid_ids = (
            'abc',
            ' 1 ',
            '0',
            '-1',
            '1.5',
            str((2 ** 63)),
        )
        for raw_device_id in invalid_ids:
            with self.subTest(device_id=raw_device_id):
                request = APIRequestFactory().post(
                    '/api/devices/alerts/',
                    {
                        'device_id': raw_device_id,
                        'event_id': '701',
                        'status': 'read',
                    },
                    format='json',
                )
                force_authenticate(request, user=self.user)

                response = DeviceViewSet.as_view({'post': 'alerts'})(request)

                self.assertEqual(response.status_code, 400, response.data)

    def test_alert_endpoints_reject_non_object_json_payloads(self):
        requests = (
            (
                '/api/devices/alerts/',
                'post',
                DeviceViewSet.as_view({'post': 'alerts'}),
            ),
            (
                '/api/devices/alert-preferences/',
                'put',
                DeviceViewSet.as_view({'put': 'alert_preferences'}),
            ),
        )
        for path, method, view in requests:
            with self.subTest(path=path):
                request = getattr(APIRequestFactory(), method)(
                    path, [1, 2, 3], format='json'
                )
                force_authenticate(request, user=self.user)

                response = view(request)

                self.assertEqual(response.status_code, 400, response.data)


class PersonalLifecycleEventAccessTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='personal_lifecycle_access',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        self.other_user = User.objects.create_user(
            username='other_personal_lifecycle_access',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        self.admin = User.objects.create_user(
            username='lifecycle_admin_access',
            password='test-password',
            role='site_admin',
            account_type='admin',
            is_staff=True,
            is_superuser=True,
        )
        self.today = timezone.localdate()
        self.now = timezone.now()

    def make_contract_event(self, *, user, imei, event_date=None):
        device = Device.objects.create(
            imei=imei,
            management_status='installed',
        )
        subscription = Subscription.objects.create(
            contract_number=f'PERSONAL-LIFECYCLE-{imei[-4:]}',
            customer_type='personal',
            user=user,
            start_date=self.today - timedelta(days=2),
            end_date=self.today + timedelta(days=20),
            status='active',
        )
        link = SubscriptionDevice.objects.create(
            subscription=subscription,
            device=device,
            start_date=self.today - timedelta(days=1),
            end_date=self.today + timedelta(days=20),
        )
        event = DeviceLifecycleEvent.objects.create(
            device=device,
            event_type='assigned_to_contract',
            event_date=event_date or timezone.now(),
            subscription=subscription,
        )
        return device, link, event

    def get_visible_event_ids(self, user):
        request = APIRequestFactory().get('/api/device-lifecycle-events/')
        force_authenticate(request, user=user)
        view = DeviceLifecycleEventViewSet()
        view.action_map = {'get': 'list'}
        view.request = view.initialize_request(request)
        return set(view.get_queryset().values_list('id', flat=True))

    def test_personal_user_cannot_see_internal_lifecycle_events(self):
        _, _, event = self.make_contract_event(
            user=self.user,
            imei='860000000000201',
        )

        self.assertFalse(
            DeviceCustomerAccessPeriod.objects.filter(device=event.device).exists()
        )
        self.assertEqual(self.get_visible_event_ids(self.user), set())

    def test_site_admin_can_see_lifecycle_events(self):
        _, _, event = self.make_contract_event(
            user=self.user,
            imei='860000000000205',
        )

        self.assertEqual(self.get_visible_event_ids(self.admin), {event.id})

    def test_personal_user_cannot_see_another_users_contract_events(self):
        self.make_contract_event(
            user=self.user,
            imei='860000000000202',
        )
        self.make_contract_event(
            user=self.other_user,
            imei='860000000000203',
        )

        self.assertEqual(self.get_visible_event_ids(self.user), set())

    def test_contract_event_is_hidden_after_device_assignment_ended(self):
        _, link, event = self.make_contract_event(
            user=self.user,
            imei='860000000000204',
        )
        link.assigned_at = event.event_date - timedelta(minutes=2)
        link.unassigned_at = event.event_date - timedelta(minutes=1)
        link.save(update_fields=['assigned_at', 'unassigned_at'])

        self.assertEqual(self.get_visible_event_ids(self.user), set())


class LiveMapDeviceCoverageTests(SimpleTestCase):
    def setUp(self):
        cache.delete('sana:traccar:live-snapshot:v1')
        self.contract_links_query = MagicMock()
        self.contract_links_query.select_related.return_value = MagicMock()
        self.contract_links_query.select_related.return_value.order_by.return_value = []
        self.contract_links_patch = patch("fleet.views.SubscriptionDevice.objects.filter", return_value=self.contract_links_query)
        self.contract_links_patch.start()

    def tearDown(self):
        self.contract_links_patch.stop()
        cache.delete('sana:traccar:live-snapshot:v1')

    @patch("fleet.views.traccar_current_positions", return_value=[])
    @patch(
        "fleet.views.traccar_devices",
        return_value=[{
            "id": 17,
            "uniqueId": "352016703005868",
            "status": "online",
            "lastUpdate": "2026-11-16T18:00:00Z",
        }],
    )
    @patch(
        "fleet.views.timezone.now",
        return_value=parse_datetime("2026-11-16T18:01:00Z"),
    )
    def test_map_returns_authorized_devices_without_positions_as_unknown(
        self, _now, _traccar_devices, _positions
    ):
        first = SimpleNamespace(
            pk=1, imei="352016703005868", vehicle_id=None, vehicle=None
        )
        second = SimpleNamespace(
            pk=2, imei="352016703005869", vehicle_id=None, vehicle=None
        )
        queryset = MagicMock()
        queryset.filter.return_value.select_related.return_value = [first, second]

        view = DeviceViewSet()
        view.get_queryset = MagicMock(return_value=queryset)
        view.filter_queryset = MagicMock(return_value=queryset)

        response = view.map_positions(SimpleNamespace())
        queryset.filter.assert_called_once_with(is_archived=False)

        self.assertEqual(len(response.data), 2)
        self.assertEqual(
            [item["device_id"] for item in response.data],
            [1, 2],
        )
        self.assertEqual(
            [item["status"] for item in response.data],
            ["unknown", "unknown"],
        )
        self.assertTrue(all(item["latitude"] is None for item in response.data))
        self.assertTrue(all(item["longitude"] is None for item in response.data))
        self.assertTrue(all(item["has_position"] is False for item in response.data))


    @patch("fleet.views.traccar_current_positions", return_value=[])
    @patch("fleet.views.traccar_devices", return_value=[])
    def test_map_exposes_only_own_company_branch_metadata(
        self, _traccar_devices, _positions
    ):
        own_branch = SimpleNamespace(organization_id=42, name="شعبه خودی")
        foreign_branch = SimpleNamespace(organization_id=99, name="شعبه شرکت دیگر")
        devices = [
            SimpleNamespace(
                pk=1, imei="352016703005861", vehicle_id=None, vehicle=None,
                branch_id=10, branch=own_branch,
            ),
            SimpleNamespace(
                pk=2, imei="352016703005862", vehicle_id=None, vehicle=None,
                branch_id=20, branch=foreign_branch,
            ),
            SimpleNamespace(
                pk=3, imei="352016703005863", vehicle_id=None, vehicle=None,
                branch_id=None, branch=None,
            ),
        ]
        queryset = MagicMock()
        queryset.filter.return_value.select_related.return_value = devices
        view = DeviceViewSet()
        view.get_queryset = MagicMock(return_value=queryset)
        view.filter_queryset = MagicMock(return_value=queryset)
        request = SimpleNamespace(
            user=SimpleNamespace(is_main_user=True, organization_id=42)
        )

        response = view.map_positions(request)

        self.assertTrue(all("customer_type" not in item for item in response.data))
        self.assertEqual(
            [(item["branch_id"], item["branch_name"]) for item in response.data],
            [(10, "شعبه خودی"), (None, None), (None, "بدون شعبه")],
        )

    def test_map_exposes_branch_metadata_to_site_admin_and_own_branch_manager(self):
        branch = SimpleNamespace(organization_id=42, name="شعبه خودی")
        device = SimpleNamespace(
            pk=1,
            imei="352016703005861",
            vehicle_id=None,
            vehicle=None,
            branch_id=10,
            branch=branch,
        )
        queryset = MagicMock()
        queryset.filter.return_value.select_related.return_value = [device]
        view = DeviceViewSet()
        view.get_queryset = MagicMock(return_value=queryset)
        view.filter_queryset = MagicMock(return_value=queryset)

        users = (
            SimpleNamespace(
                is_site_admin=True,
                is_main_user=False,
                is_branch_manager=False,
                organization_id=None,
                branch_id=None,
                branch=None,
            ),
            SimpleNamespace(
                is_site_admin=False,
                is_main_user=False,
                is_branch_manager=True,
                organization_id=None,
                branch_id=10,
                branch=branch,
            ),
        )
        for user in users:
            with self.subTest(role="site_admin" if user.is_site_admin else "branch_manager"):
                with (
                    patch("fleet.views.traccar_devices", return_value=[]),
                    patch("fleet.views.traccar_current_positions", return_value=[]),
                ):
                    response = view.map_positions(SimpleNamespace(user=user))
                self.assertEqual(response.data[0]["branch_id"], 10)
                self.assertEqual(response.data[0]["branch_name"], "شعبه خودی")

    def test_site_admin_receives_customer_ownership_metadata_for_map_grouping(self):
        organization = SimpleNamespace(pk=42, name="شرکت نمونه")
        personal_owner = SimpleNamespace(
            pk=77,
            first_name="مشتری",
            last_name="شخصی",
            full_name="مشتری شخصی",
            username="personal-customer",
        )
        branch = SimpleNamespace(organization_id=42, name="شعبه مرکزی")
        devices = [
            SimpleNamespace(
                pk=1, imei="352016703005861", vehicle_id=None, vehicle=None,
                organization_id=42, organization=organization,
                owner_user_id=None, owner_user=None,
                branch_id=10, branch=branch,
            ),
            SimpleNamespace(
                pk=2, imei="352016703005862", vehicle_id=None, vehicle=None,
                organization_id=None, organization=None,
                owner_user_id=77, owner_user=personal_owner,
                branch_id=None, branch=None,
            ),
            SimpleNamespace(
                pk=3, imei="352016703005863", vehicle_id=None, vehicle=None,
                organization_id=None, organization=None,
                owner_user_id=None, owner_user=None,
                branch_id=None, branch=None,
            ),
        ]
        queryset = MagicMock()
        queryset.filter.return_value.select_related.return_value = devices
        view = DeviceViewSet()
        view.get_queryset = MagicMock(return_value=queryset)
        view.filter_queryset = MagicMock(return_value=queryset)
        admin = SimpleNamespace(
            is_site_admin=True,
            is_main_user=False,
            is_branch_manager=False,
            organization_id=None,
            branch_id=None,
            branch=None,
        )

        with (
            patch("fleet.views.traccar_devices", return_value=[]),
            patch("fleet.views.traccar_current_positions", return_value=[]),
        ):
            response = view.map_positions(SimpleNamespace(user=admin))

        self.assertEqual(
            [
                (
                    item["customer_type"],
                    item["contract_status"],
                    item["organization_id"],
                    item["organization_name"],
                    item["owner_user_id"],
                    item["owner_name"],
                    item["owner_username"],
                )
                for item in response.data
            ],
            [
                ("no_contract", None, None, None, None, None, None),
                ("no_contract", None, None, None, None, None, None),
                ("no_contract", None, None, None, None, None, None),
            ],
        )

    def test_site_admin_uses_current_contract_before_newer_historical_contract(self):
        today = timezone.localdate()
        organization = SimpleNamespace(pk=42, name="شرکت قراردادی")
        active_subscription = SimpleNamespace(customer_type="organization", organization=organization, user=None, computed_status="active")
        expired_subscription = SimpleNamespace(customer_type="personal", organization=None, user=SimpleNamespace(pk=77, full_name="مشتری قدیمی", username="old-customer"), computed_status="expired")
        current_link = SimpleNamespace(device_id=1, assigned_at=timezone.now() - timedelta(days=2), unassigned_at=None, start_date=today - timedelta(days=2), end_date=today + timedelta(days=20), subscription=active_subscription)
        historical_link = SimpleNamespace(device_id=1, assigned_at=timezone.now(), unassigned_at=timezone.now(), start_date=today - timedelta(days=30), end_date=today - timedelta(days=10), subscription=expired_subscription)
        self.contract_links_query.select_related.return_value.order_by.return_value = [historical_link, current_link]
        device = SimpleNamespace(pk=1, imei="352016703005861", vehicle_id=None, vehicle=None, organization_id=None, organization=None, owner_user_id=None, owner_user=None, branch_id=None, branch=None)
        queryset = MagicMock()
        queryset.filter.return_value.select_related.return_value = [device]
        view = DeviceViewSet()
        view.get_queryset = MagicMock(return_value=queryset)
        view.filter_queryset = MagicMock(return_value=queryset)
        admin = SimpleNamespace(is_site_admin=True, is_main_user=False, is_branch_manager=False, organization_id=None, branch_id=None, branch=None)
        with patch("fleet.views.traccar_devices", return_value=[]), patch("fleet.views.traccar_current_positions", return_value=[]):
            response = view.map_positions(SimpleNamespace(user=admin))
        self.assertEqual(response.data[0]["customer_type"], "organization")
        self.assertEqual(response.data[0]["contract_status"], "active")
        self.assertEqual(response.data[0]["organization_id"], 42)
        self.assertEqual(response.data[0]["organization_name"], "شرکت قراردادی")
        self.assertIsNone(response.data[0]["owner_user_id"])

    def test_site_admin_uses_latest_contract_for_non_active_statuses(self):
        today = timezone.localdate()
        statuses = ("expired", "suspended", "cancelled", "pending")
        links = []
        expected_customers = {}
        for index, status in enumerate(statuses, start=1):
            user = SimpleNamespace(pk=100 + index, full_name=f"مشتری {status}", username=f"customer-{status}")
            subscription = SimpleNamespace(customer_type="personal", organization=None, user=user, computed_status=status)
            link = SimpleNamespace(
                device_id=index,
                assigned_at=timezone.now() - timedelta(days=index),
                unassigned_at=timezone.now() if status != "pending" else None,
                start_date=today + timedelta(days=1) if status == "pending" else today - timedelta(days=30),
                end_date=today - timedelta(days=1) if status == "expired" else today + timedelta(days=30),
                subscription=subscription,
            )
            links.append(link)
            expected_customers[index] = (status, user.pk, user.username)

        self.contract_links_query.select_related.return_value.order_by.return_value = links
        devices = [
            SimpleNamespace(
                pk=index, imei=f"3520167030058{index:02d}", vehicle_id=None,
                vehicle=None, organization_id=None, organization=None,
                owner_user_id=None, owner_user=None, branch_id=None, branch=None,
            )
            for index in range(1, len(statuses) + 1)
        ]
        queryset = MagicMock()
        queryset.filter.return_value.select_related.return_value = devices
        view = DeviceViewSet()
        view.get_queryset = MagicMock(return_value=queryset)
        view.filter_queryset = MagicMock(return_value=queryset)
        admin = SimpleNamespace(is_site_admin=True, is_main_user=False, is_branch_manager=False, organization_id=None, branch_id=None, branch=None)

        with patch("fleet.views.traccar_devices", return_value=[]), patch("fleet.views.traccar_current_positions", return_value=[]):
            response = view.map_positions(SimpleNamespace(user=admin))

        self.assertEqual(len(response.data), len(statuses))
        for item in response.data:
            expected_status, expected_user_id, expected_username = expected_customers[item["device_id"]]
            self.assertEqual(item["customer_type"], "personal")
            self.assertEqual(item["contract_status"], expected_status)
            self.assertEqual(item["owner_user_id"], expected_user_id)
            self.assertEqual(item["owner_username"], expected_username)

    def test_site_admin_marks_device_without_contract_history_separately(self):
        device = SimpleNamespace(pk=9, imei="352016703005869", vehicle_id=None, vehicle=None, organization_id=42, organization=SimpleNamespace(pk=42, name="مالک صریح"), owner_user_id=None, owner_user=None, branch_id=None, branch=None)
        queryset = MagicMock()
        queryset.filter.return_value.select_related.return_value = [device]
        view = DeviceViewSet()
        view.get_queryset = MagicMock(return_value=queryset)
        view.filter_queryset = MagicMock(return_value=queryset)
        admin = SimpleNamespace(is_site_admin=True, is_main_user=False, is_branch_manager=False, organization_id=None, branch_id=None, branch=None)
        with patch("fleet.views.traccar_devices", return_value=[]), patch("fleet.views.traccar_current_positions", return_value=[]):
            response = view.map_positions(SimpleNamespace(user=admin))
        self.assertEqual(response.data[0]["customer_type"], "no_contract")
        self.assertIsNone(response.data[0]["organization_id"])

    def test_map_does_not_expose_branch_metadata_to_other_roles(self):
        device = SimpleNamespace(
            pk=1,
            imei="352016703005861",
            vehicle_id=None,
            vehicle=None,
            branch_id=10,
            branch=SimpleNamespace(organization_id=42, name="شعبه خودی"),
        )
        queryset = MagicMock()
        queryset.filter.return_value.select_related.return_value = [device]
        view = DeviceViewSet()
        view.get_queryset = MagicMock(return_value=queryset)
        view.filter_queryset = MagicMock(return_value=queryset)
        request = SimpleNamespace(
            user=SimpleNamespace(is_main_user=False, organization_id=42)
        )

        with (
            patch("fleet.views.traccar_devices", return_value=[]),
            patch("fleet.views.traccar_current_positions", return_value=[]),
        ):
            response = view.map_positions(request)

        self.assertIsNone(response.data[0]["branch_id"])
        self.assertIsNone(response.data[0]["branch_name"])

    def test_map_reports_traccar_offline_status_without_a_valid_position(self):
        now = parse_datetime("2026-12-03T12:00:00Z")
        status = traccar_connection_status(
            {"status": "offline"},
            None,
            now,
            False,
        )
        self.assertEqual(status, "offline")

    def test_map_reuses_short_lived_traccar_snapshot_across_viewers(self):
        device = SimpleNamespace(
            pk=1, imei="352016703005868", vehicle_id=None, vehicle=None
        )
        queryset = MagicMock()
        queryset.filter.return_value.select_related.return_value = [device]
        view = DeviceViewSet()
        view.get_queryset = MagicMock(return_value=queryset)
        view.filter_queryset = MagicMock(return_value=queryset)
        request = SimpleNamespace(user=SimpleNamespace(is_site_admin=True))

        with (
            patch("fleet.views.traccar_devices", return_value=[{
                "id": 17,
                "uniqueId": "352016703005868",
                "status": "online",
            }]) as devices_mock,
            patch("fleet.views.traccar_current_positions", return_value=[]) as positions_mock,
        ):
            first_response = view.map_positions(request)
            second_response = view.map_positions(request)

        self.assertEqual(len(first_response.data), 1)
        self.assertEqual(len(second_response.data), 1)
        devices_mock.assert_called_once()
        positions_mock.assert_called_once()

    def test_live_map_excludes_archived_devices_for_all_four_roles(self):
        for role in ('site_admin', 'main_user', 'branch_manager', 'personal_user'):
            with self.subTest(role=role):
                queryset = MagicMock()
                queryset.filter.return_value.select_related.return_value = []

                view = DeviceViewSet()
                view.get_queryset = MagicMock(return_value=queryset)
                view.filter_queryset = MagicMock(return_value=queryset)
                user = SimpleNamespace(
                    is_site_admin=role == 'site_admin',
                    is_main_user=role == 'main_user',
                    is_branch_manager=role == 'branch_manager',
                    is_personal_user=role == 'personal_user',
                )

                response = view.map_positions(SimpleNamespace(user=user))

                self.assertEqual(response.data, [])
                queryset.filter.assert_called_once_with(is_archived=False)


    @patch(
        "fleet.views.timezone.now",
        return_value=parse_datetime("2026-12-03T12:00:00Z"),
    )
    @patch("fleet.views.traccar_current_positions")
    @patch(
        "fleet.views.traccar_devices",
        return_value=[{
            "id": 27,
            "uniqueId": "352016703005868",
            "status": "online",
            "lastUpdate": "2020-01-01T00:00:00Z",
        }],
    )
    def test_map_selects_newest_gps_fix_not_newest_server_receipt(
        self, _traccar_devices, positions_mock, _now
    ):
        device = SimpleNamespace(
            pk=1, imei="352016703005868", vehicle_id=None, vehicle=None
        )
        queryset = MagicMock()
        queryset.filter.return_value.select_related.return_value = [device]
        view = DeviceViewSet()
        view.get_queryset = MagicMock(return_value=queryset)
        view.filter_queryset = MagicMock(return_value=queryset)
        positions_mock.return_value = [
            {
                "deviceId": 27,
                "serverTime": "2026-12-03T11:58:00Z",
                "deviceTime": "2026-12-03T11:59:00Z",
                "fixTime": "2026-12-03T11:59:00Z",
                "latitude": 35.7,
                "longitude": 51.4,
                "valid": True,
                "speed": 0,
            },
            {
                "deviceId": 27,
                "serverTime": "2026-12-03T11:59:00Z",
                "deviceTime": "2026-12-03T11:58:00Z",
                "fixTime": "2026-12-03T11:58:00Z",
                "latitude": 35.8,
                "longitude": 51.5,
                "valid": True,
                "speed": 0,
            },
        ]

        response = view.map_positions(SimpleNamespace())

        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["latitude"], 35.7)
        self.assertEqual(response.data[0]["device_time"], "2026-12-03T11:59:00Z")
        self.assertEqual(
            parse_datetime(response.data[0]["last_seen"]),
            parse_datetime("2026-12-03T11:58:00Z"),
        )

    def test_stale_fix_keeps_last_known_coordinates_but_reports_online_connection(self):
        now = parse_datetime("2026-12-24T12:00:00Z")
        device = SimpleNamespace(
            pk=1, imei="352016703005868", vehicle_id=None, vehicle=None
        )
        queryset = MagicMock()
        queryset.filter.return_value.select_related.return_value = [device]
        view = DeviceViewSet()
        view.get_queryset = MagicMock(return_value=queryset)
        view.filter_queryset = MagicMock(return_value=queryset)

        position = {
            "deviceId": 27,
            "serverTime": "2026-12-24T11:59:00Z",
            "deviceTime": "2026-12-12T10:00:00Z",
            "fixTime": "2026-12-12T10:00:00Z",
            "latitude": 35.7,
            "longitude": 51.4,
            "valid": True,
            "speed": 42,
            "attributes": {"motion": True},
        }
        with (
            patch("fleet.views.traccar_live_snapshot", return_value=(
                [{"id": 27, "uniqueId": "352016703005868", "status": "online"}],
                [position],
            )),
            patch("fleet.views.timezone.now", return_value=now),
        ):
            response = view.map_positions(SimpleNamespace(
                user=SimpleNamespace(is_site_admin=True)
            ))

        item = response.data[0]
        self.assertEqual((item["latitude"], item["longitude"]), (35.7, 51.4))
        self.assertTrue(item["has_position"])
        self.assertFalse(item["position_is_current"])
        self.assertEqual(item["gps_fix_status"], "stale")
        self.assertEqual(item["connection_status"], "online")
        self.assertEqual(item["status"], "unknown")
        self.assertEqual(item["speed"], 77.8)

    @patch(
        "fleet.views.timezone.now",
        return_value=parse_datetime("2026-12-03T12:00:00Z"),
    )
    @patch(
        "fleet.views.traccar_current_positions",
        return_value=[{
            "deviceId": 28,
            "serverTime": None,
            "deviceTime": "2026-12-03T11:59:00Z",
            "fixTime": "2026-12-03T11:59:00Z",
            "latitude": 35.7,
            "longitude": 51.4,
            "valid": True,
            "speed": 0,
        }],
    )
    @patch(
        "fleet.views.traccar_devices",
        return_value=[{
            "id": 28,
            "uniqueId": "352016703005869",
            "status": "online",
            "lastUpdate": "2026-12-03T11:59:00Z",
        }],
    )
    def test_map_does_not_fallback_to_device_time_or_last_update(
        self, _traccar_devices, _positions, _now
    ):
        device = SimpleNamespace(
            pk=2, imei="352016703005869", vehicle_id=None, vehicle=None
        )
        queryset = MagicMock()
        queryset.filter.return_value.select_related.return_value = [device]
        view = DeviceViewSet()
        view.get_queryset = MagicMock(return_value=queryset)
        view.filter_queryset = MagicMock(return_value=queryset)

        response = view.map_positions(SimpleNamespace())

        self.assertEqual(len(response.data), 1)
        self.assertIsNone(response.data[0]["last_seen"])
        self.assertEqual(response.data[0]["status"], "unknown")


    def test_map_includes_visible_vehicle_branch_and_active_driver_metadata(self):
        branch = SimpleNamespace(organization_id=42, name="شعبه مرکزی")
        vehicle = SimpleNamespace(
            plate="۱۲الف۳۴۵",
            organization_id=42,
            branch_id=10,
        )
        device = SimpleNamespace(
            pk=7,
            imei="352016703005868",
            vehicle_id=9,
            vehicle=vehicle,
            branch_id=10,
            branch=branch,
        )
        # Use a normal class so str(driver) follows the model's __str__ contract.
        class TestDriver:
            def __str__(self):
                return "علی رضایی"

        assignment = SimpleNamespace(vehicle_id=9, driver=TestDriver())
        queryset = MagicMock()
        queryset.filter.return_value.select_related.return_value = [device]
        view = DeviceViewSet()
        view.get_queryset = MagicMock(return_value=queryset)
        view.filter_queryset = MagicMock(return_value=queryset)
        assignment_query = MagicMock()
        assignment_query.select_related.return_value.order_by.return_value = [assignment]

        with (
            patch("fleet.views.DriverVehicleAssignment.objects.filter", return_value=assignment_query) as assignments,
            patch("fleet.views.traccar_devices", return_value=[]),
            patch("fleet.views.traccar_current_positions", return_value=[]),
        ):
            response = view.map_positions(SimpleNamespace(
                user=SimpleNamespace(
                    is_site_admin=False,
                    is_main_user=True,
                    is_branch_manager=False,
                    is_personal_user=False,
                    is_authenticated=True,
                    organization_id=42,
                )
            ))

        self.assertEqual(response.data[0]["vehicle_plate"], "۱۲الف۳۴۵")
        self.assertEqual(response.data[0]["driver_name"], "علی رضایی")
        self.assertEqual(response.data[0]["branch_name"], "شعبه مرکزی")
        assignments.assert_called_once_with(
            vehicle_id__in={9},
            ended_at__isnull=True,
            driver__is_archived=False,
        )

    def test_map_does_not_expose_driver_for_vehicle_outside_user_scope(self):
        vehicle = SimpleNamespace(
            plate="۱۲الف۳۴۵",
            organization_id=99,
            branch_id=20,
        )
        device = SimpleNamespace(
            pk=8,
            imei="352016703005869",
            vehicle_id=10,
            vehicle=vehicle,
            branch_id=None,
            branch=None,
        )
        queryset = MagicMock()
        queryset.filter.return_value.select_related.return_value = [device]
        view = DeviceViewSet()
        view.get_queryset = MagicMock(return_value=queryset)
        view.filter_queryset = MagicMock(return_value=queryset)

        with (
            patch("fleet.views.DriverVehicleAssignment.objects.filter") as assignments,
            patch("fleet.views.traccar_devices", return_value=[]),
            patch("fleet.views.traccar_current_positions", return_value=[]),
        ):
            response = view.map_positions(SimpleNamespace(
                user=SimpleNamespace(
                    is_site_admin=False,
                    is_main_user=True,
                    is_branch_manager=False,
                    is_personal_user=False,
                    organization_id=42,
                )
            ))

        self.assertIsNone(response.data[0]["vehicle_plate"])
        self.assertIsNone(response.data[0]["driver_name"])
        assignments.assert_not_called()


class OrganizationAndAdminAlertsAccessTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name='Alerts Access Organization',
            code='ALERTS-ACCESS-ORG',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Alerts Branch',
            code='ALERTS-BR',
        )
        self.other_branch = Branch.objects.create(
            organization=self.organization,
            name='Other Alerts Branch',
            code='ALERTS-BR-2',
        )
        self.main_user = User.objects.create_user(
            username='alerts-main-user',
            password='test-password',
            account_type='organization',
            role='main_user',
            organization=self.organization,
        )
        self.branch_user = User.objects.create_user(
            username='alerts-branch-user',
            password='test-password',
            account_type='organization',
            role='branch_manager',
            organization=self.organization,
            branch=self.branch,
        )
        self.admin = User.objects.create_user(
            username='alerts-site-admin',
            password='test-password',
            account_type='admin',
            role='site_admin',
            is_staff=True,
            is_superuser=True,
        )

    def make_access_device(self, imei, branch):
        device = Device.objects.create(
            imei=imei, organization=self.organization, branch=branch,
            management_status='active',
        )
        today = timezone.localdate()
        subscription = Subscription.objects.create(
            contract_number=f'ALERT-{imei}',
            customer_type='organization',
            organization=self.organization,
            start_date=today - timedelta(days=5),
            end_date=today + timedelta(days=30),
            status='active',
        )
        link = SubscriptionDevice.objects.create(
            subscription=subscription,
            device=device,
            start_date=subscription.start_date,
            end_date=subscription.end_date,
        )
        SubscriptionDevice.objects.filter(pk=link.pk).update(
            assigned_at=timezone.now() - timedelta(days=2)
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=device,
            organization=self.organization,
            branch=branch,
            subscription=subscription,
            started_at=timezone.now() - timedelta(days=2),
        )
        return device

    @patch('fleet.views.traccar_device_events')
    @patch('fleet.views.traccar_devices')
    def test_organization_user_receives_traccar_alerts_for_authorized_devices(
        self, list_devices, fetch_events
    ):
        device = self.make_access_device('860000000000801', self.branch)
        list_devices.return_value = [{'id': 8801, 'uniqueId': device.imei}]
        event_time = timezone.now().replace(microsecond=0)
        fetch_events.return_value = [{
            'id': 8802,
            'deviceId': 8801,
            'type': 'deviceOffline',
            'eventTime': event_time.isoformat(),
            'attributes': {},
        }]
        request = APIRequestFactory().get('/api/devices/alerts/')
        force_authenticate(request, user=self.main_user)

        response = DeviceViewSet.as_view({'get': 'alerts'})(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['results'][0]['device_id'], device.pk)
        self.assertEqual(response.data['results'][0]['status'], 'unread')

    @patch('fleet.views.traccar_device_events')
    @patch('fleet.views.traccar_devices')
    def test_branch_manager_does_not_receive_other_branch_device_alerts(
        self, list_devices, fetch_events
    ):
        self.make_access_device('860000000000802', self.other_branch)
        request = APIRequestFactory().get('/api/devices/alerts/')
        force_authenticate(request, user=self.branch_user)

        response = DeviceViewSet.as_view({'get': 'alerts'})(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['results'], [])
        list_devices.assert_not_called()
        fetch_events.assert_not_called()

    @patch('fleet.views.traccar_device_events')
    @patch('fleet.views.traccar_devices')
    def test_site_admin_receives_traccar_alerts_without_customer_access_period(
        self, list_devices, fetch_events
    ):
        device = Device.objects.create(
            imei='860000000000803',
            management_status='warehouse',
        )
        list_devices.return_value = [{'id': 8803, 'uniqueId': device.imei}]
        event_time = timezone.now().replace(microsecond=0)
        fetch_events.return_value = [{
            'id': 8804,
            'deviceId': 8803,
            'type': 'deviceOffline',
            'eventTime': event_time.isoformat(),
            'attributes': {},
        }]
        request = APIRequestFactory().get('/api/devices/alerts/')
        force_authenticate(request, user=self.admin)

        response = DeviceViewSet.as_view({'get': 'alerts'})(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['results'][0]['device_id'], device.pk)


class FutureContractDeviceAssignmentTests(TestCase):
    def test_personal_device_list_hides_future_created_contract_link(self):
        user = User.objects.create_user(
            username='personal_future_link_list',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        today = timezone.localdate()
        now = timezone.now()
        device = Device.objects.create(
            imei='860000000001301',
            management_status='installed',
        )
        subscription = Subscription.objects.create(
            contract_number='PERSONAL-FUTURE-LINK-LIST',
            customer_type='personal',
            user=user,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=20),
            status='active',
        )
        link = SubscriptionDevice.objects.create(
            subscription=subscription,
            device=device,
            start_date=today - timedelta(days=2),
            end_date=today + timedelta(days=20),
        )
        SubscriptionDevice.objects.filter(pk=link.pk).update(
            assigned_at=now + timedelta(minutes=10)
        )

        request = APIRequestFactory().get('/api/devices/')
        force_authenticate(request, user=user)
        view = DeviceViewSet()
        view.action_map = {'get': 'list'}
        view.request = view.initialize_request(request)

        self.assertNotIn(device.pk, set(view.get_queryset().values_list('id', flat=True)))


class OrganizationReportContractLinkConsistencyTests(TestCase):
    def test_report_history_uses_contract_from_the_exact_access_period(self):
        organization = Organization.objects.create(
            name='Report Contract Consistency Organization',
            code='REPORT-CONTRACT-CONSISTENCY',
        )
        branch = Branch.objects.create(
            organization=organization,
            name='Report Contract Consistency Branch',
            code='REPORT-CONTRACT-CONSISTENCY-BR',
        )
        manager = User.objects.create_user(
            username='report_contract_consistency_manager',
            password='test-password',
            role='branch_manager',
            account_type='organization',
            organization=organization,
            branch=branch,
        )
        device = Device.objects.create(
            imei='860000000001302',
            organization=organization,
            branch=branch,
            management_status='installed',
        )
        today = timezone.localdate()
        now = timezone.now()
        first_contract = Subscription.objects.create(
            contract_number='REPORT-CONTRACT-OLDER',
            customer_type='organization',
            organization=organization,
            start_date=today - timedelta(days=12),
            end_date=today + timedelta(days=20),
            status='active',
        )
        second_contract = Subscription.objects.create(
            contract_number='REPORT-CONTRACT-NEWER',
            customer_type='organization',
            organization=organization,
            start_date=today - timedelta(days=3),
            end_date=today + timedelta(days=30),
            status='active',
        )
        # Create the older, already-ended assignment first so the later
        # open assignment remains a non-overlapping interval.
        second_link = SubscriptionDevice.objects.create(
            subscription=second_contract,
            device=device,
            start_date=second_contract.start_date,
            end_date=second_contract.end_date,
        )
        SubscriptionDevice.objects.filter(pk=second_link.pk).update(
            assigned_at=now - timedelta(days=12),
            unassigned_at=now - timedelta(days=11),
        )
        first_link = SubscriptionDevice.objects.create(
            subscription=first_contract,
            device=device,
            start_date=first_contract.start_date,
            end_date=first_contract.end_date,
        )
        SubscriptionDevice.objects.filter(pk=first_link.pk).update(
            assigned_at=now - timedelta(days=10)
        )

        # The closed link belongs to an older assignment event. The first
        # contract is therefore still the latest started assignment and must
        # remain the exact contract backing this access period.
        access_started_at = now - timedelta(days=8)
        DeviceCustomerAccessPeriod.objects.create(
            device=device,
            organization=organization,
            branch=branch,
            subscription=first_contract,
            started_at=access_started_at,
        )

        request = APIRequestFactory().get(
            '/api/devices/report-history/',
            {'device_id': str(device.pk), 'metadata': 'true'},
        )
        force_authenticate(request, user=manager)
        response = DeviceViewSet.as_view({'get': 'report_history'})(request)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['range_start'], access_started_at.isoformat())
        self.assertEqual(
            response.data['range_end'],
            timezone.make_aware(
                datetime.combine(timezone.localdate(), datetime.max.time())
            ).isoformat(),
        )


class VehicleBranchCompanyBoundaryTests(TestCase):
    def setUp(self):
        self.company_a = Organization.objects.create(name='Company A', code='COMP-A')
        self.company_b = Organization.objects.create(name='Company B', code='COMP-B')
        self.branch_a = Branch.objects.create(
            organization=self.company_a, name='Branch A', code='A-1'
        )
        self.branch_a2 = Branch.objects.create(
            organization=self.company_a, name='Branch A2', code='A-2'
        )
        self.branch_b = Branch.objects.create(
            organization=self.company_b, name='Branch B', code='B-1'
        )
        self.company_manager = User.objects.create_user(
            username='vehicle_company_manager',
            password='test-password',
            role='main_user',
            organization=self.company_a,
        )
        self.site_admin = User.objects.create_user(
            username='vehicle_site_admin',
            password='test-password',
            role='site_admin',
        )
        self.factory = APIRequestFactory()

    def get_vehicle_device_assignment(self, user, vehicle):
        request = self.factory.get(f'/api/vehicles/{vehicle.pk}/device-assignment/')
        force_authenticate(request, user=user)
        return VehicleViewSet.as_view({'get': 'device_assignment'})(
            request, pk=vehicle.pk
        )

    def post_vehicle_device_assignment(self, user, vehicle, payload):
        request = self.factory.post(
            f'/api/vehicles/{vehicle.pk}/device-assignment/',
            payload,
            format='json',
        )
        force_authenticate(request, user=user)
        return VehicleViewSet.as_view({'post': 'device_assignment'})(
            request, pk=vehicle.pk
        )

    def post_vehicle(self, user, payload):
        request = self.factory.post('/api/vehicles/', payload, format='json')
        force_authenticate(request, user=user)
        return VehicleViewSet.as_view({'post': 'create'})(request)

    def put_vehicle(self, user, vehicle, payload):
        request = self.factory.put(
            f'/api/vehicles/{vehicle.pk}/', payload, format='json'
        )
        force_authenticate(request, user=user)
        return VehicleViewSet.as_view({'put': 'update'})(
            request, pk=vehicle.pk
        )

    def patch_vehicle(self, user, vehicle, payload):
        request = self.factory.patch(
            f'/api/vehicles/{vehicle.pk}/', payload, format='json'
        )
        force_authenticate(request, user=user)
        return VehicleViewSet.as_view({'patch': 'partial_update'})(
            request, pk=vehicle.pk
        )

    def test_vehicle_device_assignment_lists_only_unattached_devices_for_its_customer(self):
        today = timezone.localdate()
        contract_a = Subscription.objects.create(
            contract_number='VEHICLE-ASSIGN-A',
            customer_type='organization',
            organization=self.company_a,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=30),
            status='active',
        )
        contract_b = Subscription.objects.create(
            contract_number='VEHICLE-ASSIGN-B',
            customer_type='organization',
            organization=self.company_b,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=30),
            status='active',
        )
        vehicle = Vehicle.objects.create(
            plate='18الف818',
            organization=self.company_a,
            branch=self.branch_a,
        )
        attached = Device.objects.create(
            imei='860000000009101',
            organization=self.company_a,
            current_holder_organization=self.company_a,
            branch=self.branch_a,
            vehicle=vehicle,
            management_status='installed',
        )
        available = Device.objects.create(
            imei='860000000009102',
            organization=self.company_a,
            current_holder_organization=self.company_a,
            branch=self.branch_a,
            management_status='installed',
        )
        branchless = Device.objects.create(
            imei='860000000009105',
            organization=self.company_a,
            current_holder_organization=self.company_a,
            management_status='installed',
        )
        foreign = Device.objects.create(
            imei='860000000009103',
            organization=self.company_b,
            current_holder_organization=self.company_b,
            management_status='installed',
        )
        for device, contract in (
            (attached, contract_a),
            (available, contract_a),
            (branchless, contract_a),
            (foreign, contract_b),
        ):
            SubscriptionDevice.objects.create(
                subscription=contract,
                device=device,
                start_date=contract.start_date,
                end_date=contract.end_date,
            )
            DeviceCustomerAccessPeriod.objects.create(
                device=device,
                organization=contract.organization,
                subscription=contract,
                branch=device.branch,
                started_at=timezone.now() - timedelta(minutes=2),
            )

        response = self.get_vehicle_device_assignment(self.company_manager, vehicle)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['current_device']['id'], attached.pk)
        self.assertEqual(
            [item['id'] for item in response.data['available_devices']],
            [available.pk],
        )
        self.assertNotIn(
            branchless.pk,
            [item['id'] for item in response.data['available_devices']],
        )

        assignment_response = self.post_vehicle_device_assignment(
            self.company_manager,
            vehicle,
            {'device_id': available.pk, 'replace_device_id': attached.pk},
        )

        self.assertEqual(assignment_response.status_code, 200, assignment_response.data)
        attached.refresh_from_db()
        available.refresh_from_db()
        self.assertIsNone(attached.vehicle_id)
        self.assertEqual(attached.branch_id, self.branch_a.pk)
        self.assertEqual(attached.management_status, 'installed')
        self.assertEqual(available.vehicle_id, vehicle.pk)
        self.assertEqual(available.branch_id, self.branch_a.pk)

    def test_branch_vehicle_rejects_branchless_device_assignment_api(self):
        today = timezone.localdate()
        contract = Subscription.objects.create(
            contract_number='VEHICLE-ASSIGN-API-BRANCH',
            customer_type='organization',
            organization=self.company_a,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=30),
            status='active',
        )
        vehicle = Vehicle.objects.create(
            plate='21الف021',
            organization=self.company_a,
            branch=self.branch_a,
        )
        branchless = Device.objects.create(
            imei='860000000009108',
            organization=self.company_a,
            current_holder_organization=self.company_a,
            management_status='installed',
        )
        SubscriptionDevice.objects.create(
            subscription=contract,
            device=branchless,
            start_date=contract.start_date,
            end_date=contract.end_date,
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=branchless,
            organization=contract.organization,
            subscription=contract,
            started_at=timezone.now() - timedelta(minutes=2),
        )

        response = self.post_vehicle_device_assignment(
            self.company_manager,
            vehicle,
            {'device_id': branchless.pk},
        )

        self.assertEqual(response.status_code, 400, response.data)
        branchless.refresh_from_db()
        self.assertIsNone(branchless.vehicle_id)
        self.assertIsNone(branchless.branch_id)

    def test_branchless_company_vehicle_lists_only_branchless_devices(self):
        today = timezone.localdate()
        contract = Subscription.objects.create(
            contract_number='VEHICLE-ASSIGN-BRANCHLESS',
            customer_type='organization',
            organization=self.company_a,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=30),
            status='active',
        )
        vehicle = Vehicle.objects.create(
            plate='20الف020',
            organization=self.company_a,
        )
        branchless = Device.objects.create(
            imei='860000000009106',
            organization=self.company_a,
            current_holder_organization=self.company_a,
            management_status='installed',
        )
        branch_specific = Device.objects.create(
            imei='860000000009107',
            organization=self.company_a,
            current_holder_organization=self.company_a,
            branch=self.branch_a,
            management_status='installed',
        )
        for device in (branchless, branch_specific):
            SubscriptionDevice.objects.create(
                subscription=contract,
                device=device,
                start_date=contract.start_date,
                end_date=contract.end_date,
            )
            DeviceCustomerAccessPeriod.objects.create(
                device=device,
                organization=contract.organization,
                subscription=contract,
                branch=device.branch,
                started_at=timezone.now() - timedelta(minutes=2),
            )

        response = self.get_vehicle_device_assignment(self.company_manager, vehicle)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            [item['id'] for item in response.data['available_devices']],
            [branchless.pk],
        )

    def test_personal_vehicle_lists_devices_from_active_personal_contract_links(self):
        today = timezone.localdate()
        personal_customer = User.objects.create_user(
            username='vehicle_assignment_personal',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )
        contract = Subscription.objects.create(
            contract_number='VEHICLE-ASSIGN-PERSONAL',
            customer_type='personal',
            user=personal_customer,
            start_date=today - timedelta(days=1),
            end_date=today + timedelta(days=30),
            status='active',
        )
        vehicle = Vehicle.objects.create(
            plate='19الف919',
            owner_user=personal_customer,
        )
        available = Device.objects.create(
            imei='860000000009104',
            owner_user=personal_customer,
            current_holder_user=personal_customer,
            management_status='installed',
        )
        SubscriptionDevice.objects.create(
            subscription=contract,
            device=available,
            start_date=contract.start_date,
            end_date=contract.end_date,
        )

        response = self.get_vehicle_device_assignment(personal_customer, vehicle)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertIsNone(response.data['current_device'])
        self.assertEqual(
            [item['id'] for item in response.data['available_devices']],
            [available.pk],
        )

    def test_company_manager_can_assign_vehicle_to_own_company_branch(self):
        response = self.post_vehicle(
            self.company_manager,
            {'plate': '11الف111', 'branch': self.branch_a.pk},
        )

        self.assertEqual(response.status_code, 201)
        vehicle = Vehicle.objects.get(pk=response.data['id'])
        self.assertEqual(vehicle.organization_id, self.company_a.pk)
        self.assertEqual(vehicle.branch_id, self.branch_a.pk)

    def test_company_manager_cannot_assign_vehicle_to_foreign_branch(self):
        response = self.post_vehicle(
            self.company_manager,
            {'plate': '22ب222', 'branch': self.branch_b.pk},
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Vehicle.objects.filter(plate='22ب222').exists())

    def test_site_admin_can_assign_vehicle_to_any_company_branch(self):
        response = self.post_vehicle(
            self.site_admin,
            {'plate': '33ج333', 'branch': self.branch_b.pk},
        )

        self.assertEqual(response.status_code, 201)
        vehicle = Vehicle.objects.get(pk=response.data['id'])
        self.assertEqual(vehicle.organization_id, self.company_b.pk)
        self.assertEqual(vehicle.branch_id, self.branch_b.pk)

    def test_site_admin_can_move_vehicle_between_branches_of_same_company(self):
        vehicle = Vehicle.objects.create(
            plate='44د444',
            organization=self.company_a,
            branch=self.branch_a,
        )

        response = self.patch_vehicle(
            self.site_admin, vehicle, {'branch': self.branch_a2.pk}
        )

        self.assertEqual(response.status_code, 200)
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.organization_id, self.company_a.pk)
        self.assertEqual(vehicle.branch_id, self.branch_a2.pk)

    def test_site_admin_cannot_move_vehicle_to_another_company_branch(self):
        vehicle = Vehicle.objects.create(
            plate='55ه555',
            organization=self.company_a,
            branch=self.branch_a,
        )

        response = self.patch_vehicle(
            self.site_admin, vehicle, {'branch': self.branch_b.pk}
        )

        self.assertEqual(response.status_code, 400)
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.organization_id, self.company_a.pk)
        self.assertEqual(vehicle.branch_id, self.branch_a.pk)

    def test_site_admin_cannot_change_vehicle_owning_company(self):
        vehicle = Vehicle.objects.create(
            plate='66و666',
            organization=self.company_a,
        )

        response = self.patch_vehicle(
            self.site_admin,
            vehicle,
            {'organization': self.company_b.pk},
        )

        self.assertEqual(response.status_code, 400)
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.organization_id, self.company_a.pk)

    def test_site_admin_can_assign_branch_without_changing_vehicle_owner(self):
        vehicle = Vehicle.objects.create(
            plate='77ز777',
            organization=self.company_b,
        )

        response = self.patch_vehicle(
            self.site_admin, vehicle, {'branch': self.branch_b.pk}
        )

        self.assertEqual(response.status_code, 200)
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.organization_id, self.company_b.pk)
        self.assertIsNone(vehicle.owner_user_id)
        self.assertEqual(vehicle.branch_id, self.branch_b.pk)

    def test_vehicle_edit_persists_updated_fields_after_database_refresh(self):
        vehicle = Vehicle.objects.create(
            plate='91الف191',
            organization=self.company_a,
            branch=self.branch_a,
        )

        response = self.put_vehicle(
            self.site_admin,
            vehicle,
            {
                'plate': '92الف292',
                'branch': self.branch_a2.pk,
                'organization': self.company_a.pk,
                'owner_user': None,
            },
        )

        self.assertEqual(response.status_code, 200, response.data)
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.plate, '92الف292')
        self.assertEqual(vehicle.branch_id, self.branch_a2.pk)
        self.assertTrue(
            Vehicle.objects.filter(
                pk=vehicle.pk,
                plate='92الف292',
                branch=self.branch_a2,
            ).exists()
        )

    def test_company_manager_can_move_vehicle_between_own_company_branches(self):
        vehicle = Vehicle.objects.create(
            plate='88خ888',
            organization=self.company_a,
            branch=self.branch_a,
        )

        response = self.patch_vehicle(
            self.company_manager, vehicle, {'branch': self.branch_a2.pk}
        )

        self.assertEqual(response.status_code, 200)
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.organization_id, self.company_a.pk)
        self.assertEqual(vehicle.branch_id, self.branch_a2.pk)

    def test_company_manager_cannot_move_vehicle_to_foreign_company_branch(self):
        vehicle = Vehicle.objects.create(
            plate='88ح888',
            organization=self.company_a,
            branch=self.branch_a,
        )

        response = self.patch_vehicle(
            self.company_manager, vehicle, {'branch': self.branch_b.pk}
        )

        self.assertEqual(response.status_code, 400)
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.branch_id, self.branch_a.pk)

    def test_site_admin_cannot_clear_existing_vehicle_company(self):
        vehicle = Vehicle.objects.create(
            plate='99ط999',
            organization=self.company_a,
            branch=self.branch_a,
        )

        response = self.patch_vehicle(
            self.site_admin, vehicle, {'organization': None}
        )

        self.assertEqual(response.status_code, 400)
        vehicle.refresh_from_db()
        self.assertEqual(vehicle.organization_id, self.company_a.pk)



class GpsAlertPaginationTests(SimpleTestCase):
    def test_requested_page_returns_only_its_bounded_slice_and_metadata(self):
        request = Request(APIRequestFactory().get(
            '/api/devices/alerts/?page=3&page_size=2'
        ))
        items = [{'id': value} for value in range(5)]

        response = paginate_alert_results(request, items, {'all_total': 5})

        self.assertEqual(response.status_code, 200)
        self.assertEqual([item['id'] for item in response.data['results']], [4])
        self.assertEqual(response.data['pagination'], {
            'count': 5,
            'page': 3,
            'page_size': 2,
            'total_pages': 3,
            'next': None,
            'previous': 2,
        })

    def test_legacy_request_keeps_unpaginated_response_shape(self):
        request = Request(APIRequestFactory().get('/api/devices/alerts/'))
        items = [{'id': value} for value in range(3)]

        response = paginate_alert_results(request, items, {'all_total': 3})

        self.assertEqual(response.data['results'], items)
        self.assertNotIn('pagination', response.data)

    def test_page_size_is_capped_and_invalid_values_are_rejected(self):
        request = Request(APIRequestFactory().get(
            '/api/devices/alerts/?page=1&page_size=1000'
        ))
        response = paginate_alert_results(request, [{'id': 1}], {})

        self.assertEqual(response.data['pagination']['page_size'], 100)

        invalid_request = Request(APIRequestFactory().get(
            '/api/devices/alerts/?page=-1&page_size=10'
        ))
        invalid_response = paginate_alert_results(invalid_request, [], {})
        self.assertEqual(invalid_response.status_code, 400)
