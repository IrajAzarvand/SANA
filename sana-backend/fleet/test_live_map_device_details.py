import json
from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from fleet.models import Device, DeviceCustomerAccessPeriod, Vehicle
from fleet.views import _live_map_matched_route_shape
from organizations.models import Branch, Organization, Subscription, SubscriptionDevice


class LiveMapDeviceDetailsApiTests(TestCase):
    def setUp(self):
        today = timezone.localdate()
        self.organization = Organization.objects.create(
            name='Live Map Details Organization',
            code='LIVE-MAP-DETAILS-ORG',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Live Map Details Branch',
            code='LIVE-MAP-DETAILS-BR',
        )
        self.site_admin = User.objects.create_user(
            username='live_map_details_admin',
            password='test-password',
            role='site_admin',
            account_type='admin',
            is_staff=True,
            is_superuser=True,
        )
        self.main_user = User.objects.create_user(
            username='live_map_details_main',
            password='test-password',
            role='main_user',
            account_type='organization',
            organization=self.organization,
        )
        self.branch_manager = User.objects.create_user(
            username='live_map_details_branch',
            password='test-password',
            role='branch_manager',
            account_type='organization',
            organization=self.organization,
            branch=self.branch,
        )
        self.personal_user = User.objects.create_user(
            username='live_map_details_personal',
            password='test-password',
            role='personal_user',
            account_type='personal',
        )

        organization_vehicle = Vehicle.objects.create(
            plate='11الف111',
            organization=self.organization,
            branch=self.branch,
        )
        self.organization_device = Device.objects.create(
            imei='860000000010101',
            sim_number='091200010101',
            organization=self.organization,
            branch=self.branch,
            vehicle=organization_vehicle,
            management_status='installed',
        )
        organization_contract = Subscription.objects.create(
            contract_number='LIVE-MAP-DETAILS-ORG-001',
            customer_type='organization',
            organization=self.organization,
            start_date=today - timedelta(days=5),
            end_date=today + timedelta(days=20),
            status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=organization_contract,
            device=self.organization_device,
            start_date=organization_contract.start_date,
            end_date=organization_contract.end_date,
        )
        DeviceCustomerAccessPeriod.objects.create(
            device=self.organization_device,
            organization=self.organization,
            branch=self.branch,
            subscription=organization_contract,
            started_at=timezone.now() - timedelta(minutes=2),
        )

        personal_vehicle = Vehicle.objects.create(
            plate='22ب222',
            owner_user=self.personal_user,
        )
        self.personal_device = Device.objects.create(
            imei='860000000010102',
            sim_number='091200010102',
            owner_user=self.personal_user,
            vehicle=personal_vehicle,
            management_status='installed',
        )
        personal_contract = Subscription.objects.create(
            contract_number='LIVE-MAP-DETAILS-PER-001',
            customer_type='personal',
            user=self.personal_user,
            start_date=today - timedelta(days=5),
            end_date=today + timedelta(days=20),
            status='active',
        )
        SubscriptionDevice.objects.create(
            subscription=personal_contract,
            device=self.personal_device,
            start_date=personal_contract.start_date,
            end_date=personal_contract.end_date,
        )

        # Deliberately use a different Traccar phone value. The number shown
        # as the SIM registration must come from Device.sim_number in SANA.
        self.traccar_devices = [
            {
                'id': 10101,
                'uniqueId': self.organization_device.imei,
                'status': 'online',
                'phone': 'TRACCAR-ORG-PHONE',
            },
            {
                'id': 10102,
                'uniqueId': self.personal_device.imei,
                'status': 'online',
                'phone': 'TRACCAR-PERSONAL-PHONE',
            },
        ]

    def fetch_map(
        self,
        user,
        positions=None,
        *,
        playout=False,
        history_positions=None,
        matches=None,
    ):
        client = APIClient()
        client.force_authenticate(user=user)
        url = '/api/devices/map-positions/?playout=1' if playout else '/api/devices/map-positions/'
        with (
            patch(
                'fleet.views.traccar_live_snapshot',
                return_value=(self.traccar_devices, positions or []),
            ),
            patch(
                'fleet.views._map_matched_positions_by_traccar_ids',
                return_value=matches or {},
            ),
        ):
            if history_positions is None:
                response = client.get(url)
            else:
                with patch(
                    'fleet.views.traccar_positions_for_devices',
                    return_value=history_positions,
                ):
                    response = client.get(url)
        self.assertEqual(response.status_code, 200, response.data)
        return response.data

    def test_sim_number_comes_from_sana_for_every_role_and_device_scope_is_preserved(self):
        cases = (
            (self.site_admin, {
                self.organization_device.pk,
                self.personal_device.pk,
            }),
            (self.main_user, {self.organization_device.pk}),
            (self.branch_manager, {self.organization_device.pk}),
            (self.personal_user, {self.personal_device.pk}),
        )

        for user, expected_ids in cases:
            with self.subTest(role=user.role):
                rows = self.fetch_map(user)
                by_id = {row['device_id']: row for row in rows}
                self.assertEqual(set(by_id), expected_ids)

                if self.organization_device.pk in expected_ids:
                    self.assertEqual(
                        by_id[self.organization_device.pk]['sim_number'],
                        self.organization_device.sim_number,
                    )
                    self.assertEqual(
                        by_id[self.organization_device.pk]['vehicle_plate'],
                        '11الف111',
                    )
                    self.assertEqual(
                        by_id[self.organization_device.pk]['phone'],
                        'TRACCAR-ORG-PHONE',
                    )

                if self.personal_device.pk in expected_ids:
                    self.assertEqual(
                        by_id[self.personal_device.pk]['sim_number'],
                        self.personal_device.sim_number,
                    )
                    self.assertEqual(
                        by_id[self.personal_device.pk]['vehicle_plate'],
                        '22ب222',
                    )
                    self.assertEqual(
                        by_id[self.personal_device.pk]['phone'],
                        'TRACCAR-PERSONAL-PHONE',
                    )

    def test_live_position_fields_keep_their_source_and_missing_speed_stays_null(self):
        received_at = timezone.now().replace(microsecond=0) - timedelta(seconds=5)
        fix_at = received_at - timedelta(seconds=4)
        position = {
            'deviceId': 10101,
            'latitude': 35.7001,
            'longitude': 51.4001,
            'valid': True,
            'course': 90,
            'serverTime': received_at.isoformat(),
            'fixTime': fix_at.isoformat(),
            'attributes': {
                'ignition': True,
                'motion': True,
                'sat': 9,
                'customSensor': 'verified',
            },
        }

        rows = self.fetch_map(self.main_user, [position])
        row = next(
            item for item in rows
            if item['device_id'] == self.organization_device.pk
        )

        self.assertEqual(row['sim_number'], self.organization_device.sim_number)
        self.assertEqual(row['traccar_status'], 'online')
        self.assertTrue(row['has_position'])
        self.assertIsNone(row['speed'])
        self.assertEqual(row['status'], 'moving')
        self.assertEqual(row['latitude'], 35.7001)
        self.assertEqual(row['longitude'], 51.4001)
        self.assertEqual(row['heading'], 90)
        self.assertEqual(row['last_seen'], received_at.isoformat())
        self.assertEqual(row['device_time'], fix_at.isoformat())
        self.assertTrue(row['has_position'])
        self.assertTrue(row['position_is_current'])
        self.assertFalse(row['position_is_matched'])
        self.assertEqual(row['attributes'], position['attributes'])

    def test_live_map_uses_new_raw_gps_fix_while_map_matching_is_pending(self):
        received_at = timezone.now().replace(microsecond=0)
        position = {
            'deviceId': 10101,
            'id': 9001,
            'latitude': 35.7001,
            'longitude': 51.4001,
            'valid': True,
            'serverTime': received_at.isoformat(),
            'fixTime': received_at.isoformat(),
            'attributes': {'motion': True},
        }
        with patch(
            'fleet.views._latest_map_matched_positions_by_device',
            side_effect=AssertionError('live markers must not wait for an older matched coordinate'),
        ) as latest_match:
            rows = self.fetch_map(self.main_user, [position])

        row = next(item for item in rows if item['device_id'] == self.organization_device.pk)
        self.assertEqual(row['latitude'], position['latitude'])
        self.assertEqual(row['longitude'], position['longitude'])
        self.assertFalse(row['position_is_matched'])
        self.assertIsNone(row['matched_at'])
        self.assertEqual(row['device_time'], received_at.isoformat())
        latest_match.assert_not_called()

    def test_delayed_playout_uses_matched_coordinates_for_the_fix_behind_the_buffer(self):
        now = timezone.now().replace(microsecond=0)
        displayed_fix = now - timedelta(seconds=15)
        latest_fix = now - timedelta(seconds=5)
        latest_position = {
            'deviceId': 10101,
            'id': 9002,
            'latitude': 35.702,
            'longitude': 51.402,
            'valid': True,
            'serverTime': (latest_fix + timedelta(seconds=1)).isoformat(),
            'fixTime': latest_fix.isoformat(),
            'attributes': {'motion': True},
        }
        delayed_position = {
            'deviceId': 10101,
            'id': 9001,
            'latitude': 35.700,
            'longitude': 51.400,
            'valid': True,
            'serverTime': displayed_fix.isoformat(),
            'fixTime': displayed_fix.isoformat(),
            'attributes': {'motion': True},
        }

        rows = self.fetch_map(
            self.main_user,
            [latest_position],
            playout=True,
            history_positions=[delayed_position],
            matches={
                9001: {
                    'matched_latitude': 35.7009,
                    'matched_longitude': 51.4009,
                    'matched_at': now.isoformat(),
                },
            },
        )
        row = next(item for item in rows if item['device_id'] == self.organization_device.pk)

        self.assertEqual((row['latitude'], row['longitude']), (35.7009, 51.4009))
        self.assertTrue(row['position_is_matched'])
        self.assertEqual(row['device_time'], displayed_fix.isoformat())
        self.assertEqual(row['last_seen'], latest_position['serverTime'])
        self.assertEqual(row['gps_update_status'], 'receiving')
        self.assertEqual(row['display_delay_seconds'], 12)
        self.assertFalse(row['playout_pending'])

    def test_delayed_playout_falls_back_to_raw_gps_when_matching_is_not_available(self):
        now = timezone.now().replace(microsecond=0)
        displayed_fix = now - timedelta(seconds=15)
        latest_fix = now - timedelta(seconds=5)
        latest_position = {
            'deviceId': 10101,
            'id': 9002,
            'latitude': 35.702,
            'longitude': 51.402,
            'valid': True,
            'serverTime': (latest_fix + timedelta(seconds=1)).isoformat(),
            'fixTime': latest_fix.isoformat(),
            'attributes': {'motion': True},
        }
        delayed_position = {
            'deviceId': 10101,
            'id': 9001,
            'latitude': 35.700,
            'longitude': 51.400,
            'valid': True,
            'serverTime': displayed_fix.isoformat(),
            'fixTime': displayed_fix.isoformat(),
            'attributes': {'motion': True},
        }

        rows = self.fetch_map(
            self.main_user,
            [latest_position],
            playout=True,
            history_positions=[delayed_position],
        )
        row = next(item for item in rows if item['device_id'] == self.organization_device.pk)

        self.assertEqual((row['latitude'], row['longitude']), (35.700, 51.400))
        self.assertFalse(row['position_is_matched'])
        self.assertEqual(row['device_time'], displayed_fix.isoformat())
        self.assertEqual(row['gps_update_status'], 'receiving')

    def test_delayed_playout_stops_at_the_last_received_fix_after_buffer_drains(self):
        now = timezone.now().replace(microsecond=0)
        last_fix = now - timedelta(seconds=30)
        last_position = {
            'deviceId': 10101,
            'id': 9003,
            'latitude': 35.703,
            'longitude': 51.403,
            'valid': True,
            'serverTime': (last_fix + timedelta(seconds=1)).isoformat(),
            'fixTime': last_fix.isoformat(),
            'attributes': {'motion': False},
        }

        with patch('fleet.views.traccar_positions_for_devices') as history:
            rows = self.fetch_map(self.main_user, [last_position], playout=True)

        row = next(item for item in rows if item['device_id'] == self.organization_device.pk)
        history.assert_not_called()
        self.assertEqual((row['latitude'], row['longitude']), (35.703, 51.403))
        self.assertEqual(row['device_time'], last_fix.isoformat())
        self.assertEqual(row['gps_update_status'], 'waiting')
        self.assertTrue(row['has_position'])

    def test_invalid_latest_fix_keeps_the_last_valid_raw_position(self):
        now = timezone.now().replace(microsecond=0)
        invalid_fix = now - timedelta(seconds=30)
        last_valid_fix = now - timedelta(seconds=45)
        latest_invalid_position = {
            'deviceId': 10101,
            'id': 9006,
            'latitude': None,
            'longitude': None,
            'valid': False,
            'serverTime': (invalid_fix + timedelta(seconds=1)).isoformat(),
            'fixTime': invalid_fix.isoformat(),
            'attributes': {},
        }
        last_valid_position = {
            'deviceId': 10101,
            'id': 9005,
            'latitude': 35.705,
            'longitude': 51.405,
            'valid': True,
            'serverTime': last_valid_fix.isoformat(),
            'fixTime': last_valid_fix.isoformat(),
            'attributes': {'motion': False},
        }

        rows = self.fetch_map(
            self.main_user,
            [latest_invalid_position],
            playout=True,
            history_positions=[last_valid_position],
        )
        row = next(item for item in rows if item['device_id'] == self.organization_device.pk)

        self.assertEqual((row['latitude'], row['longitude']), (35.705, 51.405))
        self.assertTrue(row['has_position'])
        self.assertFalse(row['position_is_matched'])
        self.assertEqual(row['gps_fix_status'], 'invalid')
        self.assertEqual(row['gps_update_status'], 'invalid')

    def test_delayed_playout_holds_the_previous_marker_while_no_safe_buffer_point_exists(self):
        now = timezone.now().replace(microsecond=0)
        latest_fix = now - timedelta(seconds=5)
        latest_position = {
            'deviceId': 10101,
            'id': 9004,
            'latitude': 35.704,
            'longitude': 51.404,
            'valid': True,
            'serverTime': (latest_fix + timedelta(seconds=1)).isoformat(),
            'fixTime': latest_fix.isoformat(),
            'attributes': {'motion': True},
        }

        rows = self.fetch_map(
            self.main_user,
            [latest_position],
            playout=True,
            history_positions=[],
        )
        row = next(item for item in rows if item['device_id'] == self.organization_device.pk)

        self.assertFalse(row['has_position'])
        self.assertTrue(row['playout_pending'])
        self.assertEqual(row['gps_update_status'], 'receiving')
        self.assertIsNone(row['latitude'])
        self.assertIsNone(row['longitude'])

    def test_live_positions_never_wait_for_optional_road_geometry(self):
        now = timezone.now().replace(microsecond=0)
        position = {
            'deviceId': 10101,
            'id': 9002,
            'latitude': 35.7001,
            'longitude': 51.4001,
            'valid': True,
            'serverTime': now.isoformat(),
            'fixTime': now.isoformat(),
            'attributes': {},
        }
        with (
            patch('fleet.views._live_map_matched_route_shape', side_effect=AssertionError('route generation must not run in the GPS response')) as route_shape,
        ):
            rows = self.fetch_map(
                self.main_user,
                positions=[position],
            )

        row = next(item for item in rows if item['device_id'] == self.organization_device.pk)
        self.assertEqual(row['latitude'], position['latitude'])
        self.assertFalse(row['position_is_matched'])
        self.assertNotIn('matched_route_shape', row)
        route_shape.assert_not_called()

    def test_live_route_shape_is_returned_only_for_an_authorized_device(self):
        shape = 'encoded-test-shape'
        client = APIClient()
        client.force_authenticate(user=self.main_user)
        with patch('fleet.views._live_map_matched_route_shape', return_value=shape) as route_shape:
            response = client.get(
                f'/api/devices/{self.organization_device.pk}/live-map-route/'
            )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data, {
            'device_id': self.organization_device.pk,
            'matched_route_shape': shape,
        })
        route_shape.assert_called_once()
        self.assertEqual(route_shape.call_args.args, (self.organization_device.pk,))
        self.assertLessEqual(
            route_shape.call_args.kwargs['before'],
            timezone.now() - timedelta(seconds=12),
        )

        client.force_authenticate(user=self.personal_user)
        with patch('fleet.views._live_map_matched_route_shape') as unauthorized_route_shape:
            response = client.get(
                f'/api/devices/{self.organization_device.pk}/live-map-route/'
            )

        self.assertEqual(response.status_code, 404)
        unauthorized_route_shape.assert_not_called()

    def test_live_route_shape_uses_recent_matched_points_and_rejects_discontinuities(self):
        now = timezone.now().replace(microsecond=0)
        displayed_fix = now - timedelta(seconds=20)
        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        cursor.fetchall.return_value = [
            (now - timedelta(seconds=25), 35.701, 51.401),
            (now - timedelta(seconds=30), 35.700, 51.400),
        ]
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = json.dumps({
            'shape': 'encoded-road-shape',
            'matched_points': [{'type': 'matched'}, {'type': 'matched'}],
        }).encode('utf-8')
        discontinuous_response = MagicMock()
        discontinuous_response.__enter__.return_value = discontinuous_response
        discontinuous_response.read.return_value = json.dumps({
            'shape': 'unsafe-discontinuous-shape',
            'matched_points': [
                {'type': 'matched'},
                {'type': 'matched', 'begin_route_discontinuity': True},
            ],
        }).encode('utf-8')
        with (
            patch('fleet.views.connection.cursor', return_value=cursor),
            patch('fleet.views.cache.get', return_value=None),
            patch('fleet.views.cache.set'),
            patch('fleet.views.urlopen', side_effect=[response, discontinuous_response]) as urlopen,
        ):
            shape = _live_map_matched_route_shape(42, before=displayed_fix)
            unsafe_shape = _live_map_matched_route_shape(42, before=displayed_fix)

        self.assertEqual(shape, 'encoded-road-shape')
        self.assertIsNone(unsafe_shape)
        route_sql, route_params = cursor.execute.call_args.args
        self.assertIn("device_time <= %s", route_sql)
        self.assertEqual(route_params, [42, 180, displayed_fix, 20])
        request = urlopen.call_args_list[0].args[0]
        payload = json.loads(request.data.decode('utf-8'))
        self.assertEqual(payload['shape'][0]['lat'], 35.700)
        self.assertLess(payload['shape'][0]['time'], payload['shape'][1]['time'])
        self.assertEqual(payload['trace_options'], {'gps_accuracy': 10, 'search_radius': 30})
        self.assertIn('shape', payload['filters']['attributes'])
        self.assertIn('matched.begin_route_discontinuity', payload['filters']['attributes'])
    def test_speed_is_converted_from_traccar_knots_to_kilometres_per_hour(self):
        now = timezone.now().replace(microsecond=0)
        position = {
            'deviceId': 10101,
            'latitude': 35.7001,
            'longitude': 51.4001,
            'valid': True,
            'speed': 10,
            'serverTime': (now - timedelta(seconds=5)).isoformat(),
            'fixTime': now.isoformat(),
            'attributes': {'motion': True},
        }

        rows = self.fetch_map(self.main_user, [position])
        row = next(
            item for item in rows
            if item['device_id'] == self.organization_device.pk
        )
        self.assertEqual(row['speed'], 18.5)
        self.assertEqual(row['traccar_status'], 'online')
        self.assertTrue(row['has_position'])
        self.assertEqual(row['status'], 'moving')

    def test_missing_speed_and_motion_attribute_does_not_claim_stopped(self):
        now = timezone.now().replace(microsecond=0)
        position = {
            'deviceId': 10101,
            'latitude': 35.7001,
            'longitude': 51.4001,
            'valid': True,
            'serverTime': now.isoformat(),
            'fixTime': now.isoformat(),
            'attributes': {},
        }

        rows = self.fetch_map(self.main_user, [position])
        row = next(
            item for item in rows
            if item['device_id'] == self.organization_device.pk
        )
        self.assertIsNone(row['speed'])
        self.assertEqual(row['status'], 'unknown')
