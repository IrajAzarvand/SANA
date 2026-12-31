import json
import unittest
from unittest.mock import MagicMock, patch

from app.processing.map_matching import (
    _request_matched_points,
    _request_valhalla_matched_points,
    _valid_coordinate,
    active_map_matching_device_ids,
    _lock_and_validate_map_matching_device,
    process_pending_map_matches,
    _parse_position_time,
)


class MapMatchingTests(unittest.TestCase):
    def test_map_matching_prefers_gps_fix_time_for_device_time(self):
        from datetime import datetime, timezone

        parsed = _parse_position_time({
            "serverTime": "2026-10-21T07:05:00.000Z",
            "fixTime": "2026-10-21T06:00:00.000Z",
            "deviceTime": "2026-10-21T05:00:00.000Z",
        })
        self.assertEqual(parsed, datetime(2026, 10, 21, 6, 0, tzinfo=timezone.utc))

    def test_map_matching_falls_back_to_device_time_when_fix_time_is_missing(self):
        from datetime import datetime, timezone

        parsed = _parse_position_time({
            "serverTime": "2026-10-21T07:05:00.000Z",
            "deviceTime": "2026-10-21T05:00:00.000Z",
        })
        self.assertEqual(parsed, datetime(2026, 10, 21, 5, 0, tzinfo=timezone.utc))

    def test_rejects_invalid_coordinates(self):
        self.assertIsNone(_valid_coordinate(None, 51.4))
        self.assertIsNone(_valid_coordinate(91, 51.4))
        self.assertIsNone(_valid_coordinate(35.7, 181))
        self.assertEqual(_valid_coordinate("35.7", "51.4"), (35.7, 51.4))

    @patch("app.processing.map_matching.urlopen")
    def test_sends_ordered_latitude_longitude_path_and_maps_original_indices(self, urlopen):
        response = MagicMock()
        response.read.return_value = json.dumps({
            "snappedPoints": [
                {"originalIndex": 1, "location": [35.701, 51.402]},
                {"originalIndex": 0, "location": [35.700, 51.400]},
                {"originalIndex": 2, "location": [999, 51.400]},
            ]
        }).encode()
        response.__enter__.return_value = response
        response.__exit__.return_value = False
        urlopen.return_value = response

        points = [
            (10, 35.7, 51.4),
            (11, 35.701, 51.401),
        ]
        result = _request_matched_points("test-key", points)

        request = urlopen.call_args.args[0]
        body = json.loads(request.data.decode())
        self.assertEqual(body["path"], "35.7000000,51.4000000|35.7010000,51.4010000")
        self.assertEqual(request.get_header("Api-key"), "test-key")
        self.assertEqual(result, {0: (35.7, 51.4), 1: (35.701, 51.402)})

    def test_active_map_viewers_expose_only_their_non_archived_authorized_devices(self):
        pool = MagicMock()
        connection = pool.connection.return_value.__enter__.return_value
        connection.execute.return_value.fetchall.return_value = [(9,), (12,), (9,)]

        result = active_map_matching_device_ids(pool)

        self.assertEqual(result, {9, 12})
        sql = connection.execute.call_args.args[0]
        self.assertIn("unnest(watcher.device_ids)", sql)
        self.assertIn("device.is_archived = FALSE", sql)
        self.assertIn("latest_assignment AS", sql)
        self.assertIn("DISTINCT ON (assignment.device_id)", sql)
        self.assertIn("ORDER BY assignment.device_id, assignment.assigned_at DESC, assignment.id DESC", sql)
        self.assertIn("assignment.unassigned_at IS NULL", sql)
        self.assertIn("map_matching_enabled = TRUE", sql)
        self.assertIn("subscription.customer_type = 'organization'", sql)
        self.assertIn("subscription.customer_type = 'personal'", sql)
        self.assertIn("assignment.unassigned_at IS NULL", sql)
        self.assertIn("AT TIME ZONE 'Asia/Tehran'", sql)
        self.assertIn("INNER JOIN public.accounts_user AS watcher_user", sql)
        self.assertIn("LEFT JOIN public.organizations_branch AS watcher_branch", sql)
        self.assertIn("watcher_user.role = 'site_admin'", sql)
        self.assertIn("watcher_user.role = 'personal_user'", sql)
        self.assertIn("subscription.user_id = watcher_user.id", sql)
        self.assertIn("watcher_user.role = 'main_user'", sql)
        self.assertIn("watcher_user.role = 'branch_manager'", sql)
        self.assertIn("watcher_branch.organization_id = subscription.organization_id", sql)
        self.assertIn("watcher_branch.status = 'active'", sql)
        self.assertIn("LEFT JOIN LATERAL", sql)
        self.assertIn("public.fleet_devicecustomeraccessperiod", sql)
        self.assertIn("ORDER BY period.started_at DESC, period.id DESC", sql)
        self.assertIn("access_period.subscription_id = subscription.id", sql)
        self.assertIn("access_period.branch_id = watcher_user.branch_id", sql)
        self.assertIn("access_period.ended_at IS NULL", sql)

    def test_current_customer_and_watcher_owner_must_match_before_processing(self):
        pool = MagicMock()
        connection = pool.connection.return_value.__enter__.return_value
        connection.execute.return_value.fetchall.return_value = [(9,)]

        active_map_matching_device_ids(pool)

        sql = connection.execute.call_args.args[0]
        # A stale session from a previous tenant must not authorize a reassigned
        # device merely because its new customer has enabled Map Matching.
        self.assertIn("watcher_user.role = 'main_user'", sql)
        self.assertIn("watcher_user.organization_id = subscription.organization_id", sql)
        self.assertIn("watcher_user.role = 'branch_manager'", sql)
        self.assertIn("subscription.user_id = watcher_user.id", sql)
        self.assertIn("watcher_user.is_active = TRUE", sql)
        self.assertIn("watcher_user.archived_at IS NULL", sql)
        self.assertIn("access_period.branch_id = watcher_user.branch_id", sql)
        self.assertIn("access_period.organization_id = subscription.organization_id", sql)

    def test_atomic_persistence_locks_device_customer_and_live_watcher(self):
        connection = MagicMock()

        def execute(sql, params=()):
            cursor = MagicMock()
            if "SELECT subscription.customer_type" in sql:
                cursor.fetchone.return_value = ("organization", 44, None)
            elif "FROM public.organizations_organization" in sql and "FOR UPDATE" in sql:
                cursor.fetchone.return_value = (44,)
            elif "FROM public.fleet_device" in sql and "FOR UPDATE" in sql:
                cursor.fetchone.return_value = (9,)
            elif "FOR UPDATE OF watcher" in sql:
                cursor.fetchone.return_value = ("session-44",)
            return cursor

        connection.execute.side_effect = execute

        self.assertTrue(_lock_and_validate_map_matching_device(connection, 9))

        statements = [call.args[0] for call in connection.execute.call_args_list]
        self.assertIn("SELECT subscription.customer_type", statements[0])
        self.assertIn("FOR UPDATE", statements[1])
        self.assertIn("FROM public.fleet_device", statements[2])
        self.assertIn("FOR UPDATE", statements[2])
        self.assertIn("SELECT subscription.customer_type", statements[3])
        self.assertIn("FOR UPDATE OF watcher", statements[4])
        self.assertIn("watcher_user.role = 'main_user'", statements[4])
        self.assertIn("watcher_user.role = 'branch_manager'", statements[4])
        self.assertIn("subscription.user_id = watcher_user.id", statements[4])
        self.assertIn("organization.map_matching_enabled = TRUE", statements[4])
        self.assertIn("access_period.branch_id = watcher_user.branch_id", statements[4])
        self.assertIn("access_period.subscription_id = subscription.id", statements[4])
        self.assertLess(
            statements.index(next(sql for sql in statements if "organizations_organization" in sql)),
            statements.index(next(sql for sql in statements if "FROM public.fleet_device" in sql and "FOR UPDATE" in sql)),
        )

    def test_atomic_persistence_fails_closed_when_revocation_wins_race(self):
        connection = MagicMock()

        def execute(sql, params=()):
            cursor = MagicMock()
            if "FOR UPDATE OF watcher" in sql:
                # The organization permission was disabled or the watcher was
                # removed before this transaction acquired the required locks.
                cursor.fetchone.return_value = None
            elif "SELECT subscription.customer_type" in sql:
                cursor.fetchone.return_value = ("organization", 44, None)
            elif "FROM public.organizations_organization" in sql and "FOR UPDATE" in sql:
                cursor.fetchone.return_value = (44,)
            elif "FROM public.fleet_device" in sql and "FOR UPDATE" in sql:
                cursor.fetchone.return_value = (9,)
            return cursor

        connection.execute.side_effect = execute
        self.assertFalse(_lock_and_validate_map_matching_device(connection, 9))

    def test_atomic_persistence_fails_closed_when_device_owner_changes_before_device_lock(self):
        connection = MagicMock()
        owner_rows = iter([
            ("organization", 44, None),
            ("organization", 45, None),
        ])

        def execute(sql, params=()):
            cursor = MagicMock()
            if "SELECT subscription.customer_type" in sql:
                cursor.fetchone.return_value = next(owner_rows)
            elif "FROM public.organizations_organization" in sql and "FOR UPDATE" in sql:
                cursor.fetchone.return_value = (44,)
            elif "FROM public.fleet_device" in sql and "FOR UPDATE" in sql:
                cursor.fetchone.return_value = (9,)
            return cursor

        connection.execute.side_effect = execute
        self.assertFalse(_lock_and_validate_map_matching_device(connection, 9))
        self.assertFalse(any(
            "FOR UPDATE OF watcher" in call.args[0]
            for call in connection.execute.call_args_list
        ))

    def test_active_map_viewer_query_can_recheck_one_device(self):
        pool = MagicMock()
        connection = pool.connection.return_value.__enter__.return_value
        connection.execute.return_value.fetchall.return_value = [(9,)]

        result = active_map_matching_device_ids(pool, device_ids={9})

        self.assertEqual(result, {9})
        sql, params = connection.execute.call_args.args
        self.assertIn("device.id = ANY(%s)", sql)
        self.assertEqual(params, ([9],))

    def test_active_map_viewer_query_returns_empty_without_query_for_empty_device_filter(self):
        pool = MagicMock()
        self.assertEqual(active_map_matching_device_ids(pool, device_ids=set()), set())
        pool.connection.assert_not_called()

    def test_map_matching_fails_closed_without_authorized_device_ids(self):
        pool = MagicMock()
        client = MagicMock()

        saved = process_pending_map_matches(pool, "test-key", client)

        self.assertEqual(saved, 0)
        pool.connection.assert_not_called()
        client.list_devices.assert_not_called()

    @patch("app.processing.map_matching.urlopen")
    def test_parses_real_neshan_location_object(self, urlopen):
        response = MagicMock()
        response.read.return_value = json.dumps({
            "snappedPoints": [
                {"originalIndex": 0, "location": {"latitude": 34.359806, "longitude": 47.091189}},
                {"originalIndex": 1, "location": {"latitude": 34.360100, "longitude": 47.091500}},
            ]
        }).encode()
        response.__enter__.return_value = response
        response.__exit__.return_value = False
        urlopen.return_value = response

        result = _request_matched_points("test-key", [
            (10, 34.3598, 47.0912),
            (11, 34.3601, 47.0915),
        ])

        self.assertEqual(result, {
            0: (34.359806, 47.091189),
            1: (34.360100, 47.091500),
        })

    def test_does_not_call_api_for_fewer_than_two_points(self):
        with patch("app.processing.map_matching.urlopen") as urlopen:
            self.assertEqual(_request_matched_points("test-key", [(1, 35.7, 51.4)]), {})
        urlopen.assert_not_called()


    @patch("app.processing.map_matching._request_matched_points")
    def test_persists_only_neshan_matches_linked_to_traccar_positions(self, request_matches):
        from datetime import datetime, timezone

        imei = "352016703005868"
        pool = MagicMock()
        connection = pool.connection.return_value.__enter__.return_value

        def execute(sql, params=()):
            cursor = MagicMock()
            if "FOR UPDATE OF watcher" in sql:
                cursor.fetchone.return_value = ("session-9",)
            elif "FROM public.fleet_device" in sql and "FOR UPDATE" in sql:
                cursor.fetchone.return_value = (9,)
            elif "SELECT subscription.customer_type" in sql:
                cursor.fetchone.return_value = ("organization", 2, None)
            elif "FROM public.organizations_organization" in sql and "FOR UPDATE" in sql:
                cursor.fetchone.return_value = (2,)
            elif "SELECT id, imei FROM public.fleet_device" in sql:
                cursor.fetchall.return_value = [(9, imei)]
            elif "SELECT traccar_position_id FROM gps.map_matched_position" in sql:
                cursor.fetchall.return_value = []
            elif "FROM gps.map_matching_watchers AS watcher" in sql:
                cursor.fetchall.return_value = [(9,)]
            else:
                cursor.fetchall.return_value = []
            return cursor

        connection.execute.side_effect = execute
        connection.transaction.return_value.__enter__.return_value = None

        client = MagicMock()
        client.list_devices.return_value = [{"id": 42, "uniqueId": imei}]
        client.list_positions.return_value = [
            {
                "id": 100,
                "fixTime": "2026-10-21T07:00:00.000Z",
                "latitude": 35.7000,
                "longitude": 51.4000,
                "valid": True,
            },
            {
                "id": 101,
                "fixTime": "2026-10-21T07:00:10.000Z",
                "latitude": 35.7010,
                "longitude": 51.4010,
                "valid": True,
            },
        ]
        request_matches.return_value = {
            0: (35.7001, 51.4001),
            1: (35.7011, 51.4011),
        }

        saved = process_pending_map_matches(pool, "test-neshan-key", client, device_ids={9})

        assert saved == 2
        insert_calls = [
            call for call in connection.execute.call_args_list
            if "INSERT INTO gps.map_matched_position" in call.args[0]
        ]
        assert len(insert_calls) == 2
        assert insert_calls[0].args[1][0:4] == (
            100, 42, 9, datetime(2026, 10, 21, 7, 0, tzinfo=timezone.utc)
        )
        assert insert_calls[0].args[1][4:6] == (35.7001, 51.4001)
        statements = [call.args[0] for call in connection.execute.call_args_list]
        assert not any("gps.raw_packet" in sql for sql in statements)
        assert not any("gps.location_history" in sql for sql in statements)
        assert not any("gps.current_state" in sql for sql in statements)

    @patch("app.processing.map_matching.active_map_matching_device_ids")
    @patch("app.processing.map_matching._request_matched_points")
    def test_permission_revocation_during_external_request_prevents_persistence(
        self, request_matches, active_devices
    ):
        imei = "352016703005870"
        pool = MagicMock()
        connection = pool.connection.return_value.__enter__.return_value

        def execute(sql, params=()):
            cursor = MagicMock()
            if "FOR UPDATE OF watcher" in sql:
                cursor.fetchone.return_value = None
            elif "FROM public.fleet_device" in sql and "FOR UPDATE" in sql:
                cursor.fetchone.return_value = (9,)
            elif "SELECT subscription.customer_type" in sql:
                cursor.fetchone.return_value = ("organization", 44, None)
            elif "FROM public.organizations_organization" in sql and "FOR UPDATE" in sql:
                cursor.fetchone.return_value = (44,)
            elif "SELECT id, imei FROM public.fleet_device" in sql:
                cursor.fetchall.return_value = [(9, imei)]
            elif "SELECT traccar_position_id FROM gps.map_matched_position" in sql:
                cursor.fetchall.return_value = []
            elif "FROM gps.map_matching_watchers AS watcher" in sql:
                cursor.fetchall.return_value = [(9,)]
            else:
                cursor.fetchall.return_value = []
            return cursor

        connection.execute.side_effect = execute
        connection.transaction.return_value.__enter__.return_value = None

        client = MagicMock()
        client.list_devices.return_value = [{"id": 42, "uniqueId": imei}]
        client.list_positions.return_value = [
            {
                "id": 200,
                "fixTime": "2026-10-21T07:00:00.000Z",
                "latitude": 35.7000,
                "longitude": 51.4000,
                "valid": True,
            },
            {
                "id": 201,
                "fixTime": "2026-10-21T07:00:10.000Z",
                "latitude": 35.7010,
                "longitude": 51.4010,
                "valid": True,
            },
        ]
        request_matches.return_value = {
            0: (35.7001, 51.4001),
            1: (35.7011, 51.4011),
        }
        active_devices.side_effect = [{9}, {9}, {9}]

        saved = process_pending_map_matches(
            pool, "test-neshan-key", client, device_ids={9}
        )

        self.assertEqual(saved, 0)
        self.assertEqual(active_devices.call_count, 2)
        self.assertFalse(any(
            "INSERT INTO gps.map_matched_position" in call.args[0]
            for call in connection.execute.call_args_list
        ))

    @patch("app.processing.map_matching._request_matched_points")
    def test_processes_more_than_one_hundred_recent_points_in_overlapping_chunks(self, request_matches):
        from datetime import datetime, timedelta, timezone

        imei = "352016703005869"
        pool = MagicMock()
        connection = pool.connection.return_value.__enter__.return_value

        def execute(sql, params=()):
            cursor = MagicMock()
            if "FOR UPDATE OF watcher" in sql:
                cursor.fetchone.return_value = ("session-9",)
            elif "FROM public.fleet_device" in sql and "FOR UPDATE" in sql:
                cursor.fetchone.return_value = (9,)
            elif "SELECT subscription.customer_type" in sql:
                cursor.fetchone.return_value = ("organization", 2, None)
            elif "FROM public.organizations_organization" in sql and "FOR UPDATE" in sql:
                cursor.fetchone.return_value = (2,)
            elif "SELECT id, imei FROM public.fleet_device" in sql:
                cursor.fetchall.return_value = [(9, imei)]
            elif "SELECT traccar_position_id FROM gps.map_matched_position" in sql:
                cursor.fetchall.return_value = []
            elif "FROM gps.map_matching_watchers AS watcher" in sql:
                cursor.fetchall.return_value = [(9,)]
            else:
                cursor.fetchall.return_value = []
            return cursor

        connection.execute.side_effect = execute
        connection.transaction.return_value.__enter__.return_value = None

        start = datetime(2026, 10, 21, 7, 0, tzinfo=timezone.utc)
        positions = [
            {
                "id": 1000 + index,
                "fixTime": (start + timedelta(seconds=index)).isoformat().replace("+00:00", "Z"),
                "latitude": 35.7 + index / 100000,
                "longitude": 51.4 + index / 100000,
                "valid": True,
            }
            for index in range(101)
        ]
        client = MagicMock()
        client.list_devices.return_value = [{"id": 42, "uniqueId": imei}]
        client.list_positions.return_value = positions
        request_batches = []

        def match_batch(_api_key, points):
            request_batches.append(points)
            return {
                index: (latitude, longitude)
                for index, (_position_id, latitude, longitude) in enumerate(points)
            }

        request_matches.side_effect = match_batch

        saved = process_pending_map_matches(
            pool, "test-neshan-key", client, device_ids={9}
        )

        self.assertEqual(saved, 101)
        self.assertEqual([len(batch) for batch in request_batches], [100, 2])
        self.assertEqual(request_batches[1][0], request_batches[0][-1])
        insert_calls = [
            call for call in connection.execute.call_args_list
            if "INSERT INTO gps.map_matched_position" in call.args[0]
        ]
        self.assertEqual(len(insert_calls), 101)



    @patch("app.processing.map_matching.urlopen")
    def test_parses_valhalla_trace_attributes_without_unmatched_points(self, urlopen):
        response = MagicMock()
        response.read.return_value = json.dumps({
            "matched_points": [
                {"lat": 35.7001, "lon": 51.4001, "type": "matched"},
                {"lat": 35.7011, "lon": 51.4011, "type": "interpolated"},
                {"lat": 0, "lon": 0, "type": "unmatched"},
            ]
        }).encode()
        response.__enter__.return_value = response
        response.__exit__.return_value = False
        urlopen.return_value = response

        result = _request_valhalla_matched_points(
            "http://127.0.0.1:8003",
            [(10, 35.7, 51.4), (11, 35.701, 51.401), (12, 35.702, 51.402)],
        )

        request = urlopen.call_args.args[0]
        body = json.loads(request.data.decode())
        self.assertEqual(request.full_url, "http://127.0.0.1:8003/trace_attributes")
        self.assertEqual(body["shape"][0], {"lat": 35.7, "lon": 51.4})
        self.assertEqual(body["shape_match"], "map_snap")
        self.assertEqual(body["filters"]["attributes"], ["matched.point", "matched.type"])
        self.assertEqual(result, {
            0: (35.7001, 51.4001, "matched"),
            1: (35.7011, 51.4011, "interpolated"),
            2: (None, None, "unmatched"),
        })

    @patch("app.processing.map_matching._lock_and_validate_map_matching_device", return_value=True)
    @patch("app.processing.map_matching._request_matched_points", return_value={})
    @patch("app.processing.map_matching._request_valhalla_matched_points")
    @patch("app.processing.map_matching.active_map_matching_device_ids")
    def test_valhalla_shadow_results_are_saved_separately_from_live_matches(
        self, active_devices, request_matches, request_neshan, _lock_device
    ):
        imei = "359632107431923"
        pool = MagicMock()
        connection = pool.connection.return_value.__enter__.return_value

        def execute(sql, params=()):
            cursor = MagicMock()
            if "SELECT id, imei FROM public.fleet_device" in sql:
                cursor.fetchall.return_value = [(9, imei)]
            elif "FROM gps.map_matching_shadow_result" in sql:
                cursor.fetchall.return_value = []
            else:
                cursor.fetchall.return_value = []
            return cursor

        connection.execute.side_effect = execute
        connection.transaction.return_value.__enter__.return_value = None

        client = MagicMock()
        client.list_devices.return_value = [{"id": 42, "uniqueId": imei}]
        client.list_positions.return_value = [
            {
                "id": 501,
                "fixTime": "2026-10-21T07:00:00.000Z",
                "latitude": 35.7000,
                "longitude": 51.4000,
                "valid": True,
            },
            {
                "id": 502,
                "fixTime": "2026-10-21T07:00:10.000Z",
                "latitude": 35.7010,
                "longitude": 51.4010,
                "valid": True,
            },
            {
                "id": 503,
                "fixTime": "2026-10-21T07:00:20.000Z",
                "latitude": 35.7020,
                "longitude": 51.4020,
                "valid": True,
            },
        ]
        active_devices.side_effect = [{9}, {9}, {9}]
        request_matches.return_value = {
            0: (35.7001, 51.4001, "matched"),
            1: (35.7011, 51.4011, "interpolated"),
            2: (None, None, "unmatched"),
        }

        saved = process_pending_map_matches(
            pool,
            "existing-neshan-key",
            client,
            device_ids={9},
            valhalla_shadow_enabled=True,
            valhalla_api_url="http://127.0.0.1:8003",
        )

        shadow_inserts = [
            call for call in connection.execute.call_args_list
            if "INSERT INTO gps.map_matching_shadow_result" in call.args[0]
        ]
        live_inserts = [
            call for call in connection.execute.call_args_list
            if "INSERT INTO gps.map_matched_position" in call.args[0]
        ]
        self.assertEqual(saved, 0)
        request_neshan.assert_called_once()
        self.assertEqual(len(shadow_inserts), 3)
        self.assertEqual(live_inserts, [])
        self.assertIn("'valhalla'", shadow_inserts[0].args[0])
        self.assertEqual(shadow_inserts[0].args[1][-1], "matched")
        self.assertEqual(shadow_inserts[1].args[1][-1], "interpolated")
        self.assertEqual(shadow_inserts[2].args[1][4:6], (None, None))
        self.assertEqual(shadow_inserts[2].args[1][-1], "unmatched")


    @patch("app.processing.map_matching._lock_and_validate_map_matching_device", return_value=True)
    @patch("app.processing.map_matching._request_matched_points")
    @patch("app.processing.map_matching._request_valhalla_matched_points")
    @patch("app.processing.map_matching.active_map_matching_device_ids")
    def test_valhalla_operational_results_replace_neshan_without_api_key(
        self, active_devices, request_valhalla, request_neshan, _lock_device
    ):
        imei = "359632107431923"
        pool = MagicMock()
        connection = pool.connection.return_value.__enter__.return_value

        def execute(sql, params=()):
            cursor = MagicMock()
            if "SELECT id, imei FROM public.fleet_device" in sql:
                cursor.fetchall.return_value = [(9, imei)]
            elif "SELECT traccar_position_id FROM gps.map_matched_position" in sql:
                cursor.fetchall.return_value = []
            else:
                cursor.fetchall.return_value = []
            return cursor

        connection.execute.side_effect = execute
        connection.transaction.return_value.__enter__.return_value = None

        client = MagicMock()
        client.list_devices.return_value = [{"id": 42, "uniqueId": imei}]
        client.list_positions.return_value = [
            {"id": 601, "fixTime": "2026-10-21T07:00:00.000Z",
             "latitude": 35.7000, "longitude": 51.4000, "valid": True},
            {"id": 602, "fixTime": "2026-10-21T07:00:10.000Z",
             "latitude": 35.7010, "longitude": 51.4010, "valid": True},
            {"id": 603, "fixTime": "2026-10-21T07:00:20.000Z",
             "latitude": 35.7020, "longitude": 51.4020, "valid": True},
        ]
        active_devices.side_effect = [{9}, {9}]
        request_valhalla.return_value = {
            0: (35.7001, 51.4001, "matched"),
            1: (35.7011, 51.4011, "interpolated"),
            2: (None, None, "unmatched"),
        }

        saved = process_pending_map_matches(
            pool, None, client, device_ids={9}, valhalla_operational_enabled=True,
            valhalla_api_url="http://127.0.0.1:8003",
        )

        live_inserts = [
            call for call in connection.execute.call_args_list
            if "INSERT INTO gps.map_matched_position" in call.args[0]
        ]
        shadow_inserts = [
            call for call in connection.execute.call_args_list
            if "INSERT INTO gps.map_matching_shadow_result" in call.args[0]
        ]
        self.assertEqual(saved, 2)
        self.assertEqual(len(live_inserts), 2)
        self.assertIn("'valhalla'", live_inserts[0].args[0])
        self.assertEqual(live_inserts[0].args[1][0], 601)
        self.assertEqual(live_inserts[1].args[1][0], 602)
        self.assertEqual(shadow_inserts, [])
        request_valhalla.assert_called_once()
        request_neshan.assert_not_called()

    @patch("app.processing.map_matching._lock_and_validate_map_matching_device", return_value=True)
    @patch("app.processing.map_matching._request_matched_points")
    @patch("app.processing.map_matching._request_valhalla_matched_points")
    @patch("app.processing.map_matching.active_map_matching_device_ids")
    def test_shadow_persistence_failure_does_not_rollback_neshan_results(
        self, active_devices, request_valhalla, request_neshan, _lock_device
    ):
        imei = "359632107431923"
        pool = MagicMock()
        connection = pool.connection.return_value.__enter__.return_value

        operational_transaction = MagicMock()
        shadow_transaction = MagicMock()
        operational_transaction.__enter__.return_value = None
        operational_transaction.__exit__.return_value = False
        shadow_transaction.__enter__.return_value = None
        shadow_transaction.__exit__.return_value = False
        connection.transaction.side_effect = [operational_transaction, shadow_transaction]

        def execute(sql, params=()):
            cursor = MagicMock()
            if "SELECT id, imei FROM public.fleet_device" in sql:
                cursor.fetchall.return_value = [(9, imei)]
            elif "SELECT traccar_position_id FROM gps.map_matched_position" in sql:
                cursor.fetchall.return_value = []
            elif "FROM gps.map_matching_shadow_result" in sql and "SELECT" in sql:
                cursor.fetchall.return_value = []
            elif "INSERT INTO gps.map_matched_position" in sql:
                cursor.rowcount = 1
            elif "INSERT INTO gps.map_matching_shadow_result" in sql:
                raise RuntimeError("simulated shadow database failure")
            else:
                cursor.fetchall.return_value = []
            return cursor

        connection.execute.side_effect = execute

        client = MagicMock()
        client.list_devices.return_value = [{"id": 42, "uniqueId": imei}]
        client.list_positions.return_value = [
            {
                "id": 601,
                "fixTime": "2026-10-21T07:00:00.000Z",
                "latitude": 35.7000,
                "longitude": 51.4000,
                "valid": True,
            },
            {
                "id": 602,
                "fixTime": "2026-10-21T07:00:10.000Z",
                "latitude": 35.7010,
                "longitude": 51.4010,
                "valid": True,
            },
        ]
        active_devices.side_effect = [{9}, {9}, {9}]
        request_neshan.return_value = {
            0: (35.7001, 51.4001),
            1: (35.7011, 51.4011),
        }
        request_valhalla.return_value = {
            0: (35.7002, 51.4002, "matched"),
            1: (35.7012, 51.4012, "interpolated"),
        }

        with self.assertLogs("app.processing.map_matching", level="ERROR") as logs:
            saved = process_pending_map_matches(
                pool,
                "existing-neshan-key",
                client,
                device_ids={9},
                valhalla_shadow_enabled=True,
                valhalla_api_url="http://127.0.0.1:8003",
            )

        live_inserts = [
            call for call in connection.execute.call_args_list
            if "INSERT INTO gps.map_matched_position" in call.args[0]
        ]
        self.assertEqual(saved, 2)
        self.assertEqual(len(live_inserts), 2)
        self.assertEqual(connection.transaction.call_count, 2)
        self.assertEqual(operational_transaction.__exit__.call_args.args, (None, None, None))
        self.assertIs(shadow_transaction.__exit__.call_args.args[0], RuntimeError)
        self.assertTrue(any("Shadow map matching persistence failed" in message for message in logs.output))


    @patch("app.processing.map_matching._lock_and_validate_map_matching_device", return_value=True)
    @patch("app.processing.map_matching._request_valhalla_matched_points")
    @patch("app.processing.map_matching.active_map_matching_device_ids", return_value={9})
    def test_operational_unmatched_positions_are_not_retried_during_worker_lifetime(
        self, _active_devices, request_valhalla, _lock_device
    ):
        imei = "359632107431923"
        pool = MagicMock()
        connection = pool.connection.return_value.__enter__.return_value

        def execute(sql, params=()):
            cursor = MagicMock()
            if "SELECT id, imei FROM public.fleet_device" in sql:
                cursor.fetchall.return_value = [(9, imei)]
            elif "SELECT traccar_position_id FROM gps.map_matched_position" in sql:
                cursor.fetchall.return_value = []
            else:
                cursor.fetchall.return_value = []
            return cursor

        connection.execute.side_effect = execute
        connection.transaction.return_value.__enter__.return_value = None

        client = MagicMock()
        client.list_devices.return_value = [{"id": 42, "uniqueId": imei}]
        client.list_positions.return_value = [
            {"id": 701, "fixTime": "2026-10-21T07:00:00.000Z",
             "latitude": 35.7000, "longitude": 51.4000, "valid": True},
            {"id": 702, "fixTime": "2026-10-21T07:00:10.000Z",
             "latitude": 35.7010, "longitude": 51.4010, "valid": True},
        ]
        request_valhalla.return_value = {
            0: (None, None, "unmatched"),
            1: (None, None, "unmatched"),
        }
        worker_cache = set()

        first_saved = process_pending_map_matches(
            pool, None, client, device_ids={9},
            valhalla_operational_enabled=True,
            valhalla_api_url="http://127.0.0.1:8003",
            unmatched_position_cache=worker_cache,
        )
        second_saved = process_pending_map_matches(
            pool, None, client, device_ids={9},
            valhalla_operational_enabled=True,
            valhalla_api_url="http://127.0.0.1:8003",
            unmatched_position_cache=worker_cache,
        )

        self.assertEqual(first_saved, 0)
        self.assertEqual(second_saved, 0)
        self.assertEqual(worker_cache, {(9, 701), (9, 702)})
        request_valhalla.assert_called_once()
        self.assertFalse(any(
            "INSERT INTO gps.map_matched_position" in call.args[0]
            for call in connection.execute.call_args_list
        ))

    @patch("app.processing.map_matching._lock_and_validate_map_matching_device", return_value=True)
    @patch("app.processing.map_matching._request_valhalla_matched_points")
    @patch("app.processing.map_matching.active_map_matching_device_ids", return_value={10})
    def test_unmatched_cache_does_not_block_another_device(
        self, _active_devices, request_valhalla, _lock_device
    ):
        imei = "359632107431924"
        pool = MagicMock()
        connection = pool.connection.return_value.__enter__.return_value

        def execute(sql, params=()):
            cursor = MagicMock()
            if "SELECT id, imei FROM public.fleet_device" in sql:
                cursor.fetchall.return_value = [(10, imei)]
            elif "SELECT traccar_position_id FROM gps.map_matched_position" in sql:
                cursor.fetchall.return_value = []
            else:
                cursor.fetchall.return_value = []
            return cursor

        connection.execute.side_effect = execute
        connection.transaction.return_value.__enter__.return_value = None

        client = MagicMock()
        client.list_devices.return_value = [{"id": 43, "uniqueId": imei}]
        client.list_positions.return_value = [
            {"id": 701, "fixTime": "2026-10-21T07:00:00.000Z",
             "latitude": 35.7000, "longitude": 51.4000, "valid": True},
            {"id": 702, "fixTime": "2026-10-21T07:00:10.000Z",
             "latitude": 35.7010, "longitude": 51.4010, "valid": True},
        ]
        request_valhalla.return_value = {
            0: (35.7001, 51.4001, "matched"),
            1: (35.7011, 51.4011, "interpolated"),
        }
        worker_cache = {(9, 701), (9, 702)}

        saved = process_pending_map_matches(
            pool, None, client, device_ids={10},
            valhalla_operational_enabled=True,
            valhalla_api_url="http://127.0.0.1:8003",
            unmatched_position_cache=worker_cache,
        )

        self.assertEqual(saved, 2)
        request_valhalla.assert_called_once()
        insert_calls = [
            call for call in connection.execute.call_args_list
            if "INSERT INTO gps.map_matched_position" in call.args[0]
        ]
        self.assertEqual(len(insert_calls), 2)


if __name__ == "__main__":
    unittest.main()
