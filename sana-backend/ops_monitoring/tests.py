import io
import subprocess
import time
from unittest.mock import MagicMock, patch
from django.contrib.auth import get_user_model

from django.test import TestCase
from rest_framework.test import APIClient

from ops_monitoring.views import LIVE_CAPTURE_HELPER, STREAM_COMMANDS, _validated_capture


def stream_response_text(response):
    """Decode Django StreamingHttpResponse chunks for readable assertions."""
    chunks = []
    for chunk in response.streaming_content:
        chunks.append(chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk)
    return "".join(chunks)


class GPSMonitoringPermissionsTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        User = get_user_model()
        self.regular_user = User.objects.create_user(
            username="monitoring-test-user",
            password="test-password-strong",
            role="personal_user",
            account_type="personal",
        )
        self.site_admin = User.objects.create_user(
            username="monitoring-test-admin",
            password="test-password-strong",
            role="site_admin",
            account_type="admin",
            is_staff=True,
            is_superuser=True,
        )

    def test_anonymous_user_cannot_access_multiplexed_live_logs(self):
        response = self.client.get("/api/gps-monitor/logs/")
        self.assertIn(response.status_code, (401, 403))

    def test_non_admin_cannot_access_multiplexed_live_logs(self):
        self.client.force_authenticate(user=self.regular_user)
        self.assertEqual(self.client.get("/api/gps-monitor/logs/").status_code, 403)

    def test_fixed_live_sources_are_all_configured(self):
        self.assertEqual(
            set(STREAM_COMMANDS),
            {"gps", "traccar", "backend", "postgres", "system"},
        )
        self.assertIn("--unit=traccar.service", STREAM_COMMANDS["traccar"])
        self.assertIn("--unit=sana-backend-production.service", STREAM_COMMANDS["backend"])
        self.assertIn("--unit=postgresql@*.service", STREAM_COMMANDS["postgres"])

    def test_source_filter_does_not_stop_background_readers(self):
        self.client.force_authenticate(user=self.site_admin)

        class FakeProcess:
            def __init__(self):
                self.stdout = io.StringIO("synthetic source log line\\n")
            def wait(self, timeout=None):
                return 0
            def poll(self):
                return 0
            def terminate(self):
                pass
            def kill(self):
                pass

        class ImmediateThread:
            def __init__(self, target, args=(), name=None, daemon=None):
                self.target = target
                self.args = args
            def start(self):
                self.target(*self.args)
            def join(self, timeout=None):
                pass

        with patch("ops_monitoring.views.shutil.which", return_value="/usr/bin/journalctl"), patch(
            "ops_monitoring.views.subprocess.Popen", side_effect=lambda *args, **kwargs: FakeProcess()
        ) as popen, patch("ops_monitoring.views.threading.Thread", ImmediateThread):
            response = self.client.get(
                "/api/gps-monitor/logs/?source=backend",
                HTTP_ACCEPT="text/event-stream",
            )
            stream = iter(response.streaming_content)
            chunks = [next(stream) for _ in range(15)]
            response._iterator.close()

        self.assertEqual(popen.call_count, 5)
        combined = "".join(
            chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
            for chunk in chunks
        )
        for source in ("gps", "traccar", "backend", "postgres", "system"):
            with self.subTest(source=source):
                self.assertIn('"source": "' + source + '"', combined)
        commands = [call.args[0] for call in popen.call_args_list]
        self.assertTrue(any("--unit=sana-gps.service" in command for command in commands))
        self.assertTrue(any("--unit=traccar.service" in command for command in commands))
        self.assertTrue(any("--unit=sana-backend-production.service" in command for command in commands))
        self.assertTrue(any("--unit=postgresql@*.service" in command for command in commands))
        self.assertTrue(any("--priority=warning" in command for command in commands))

    def test_reader_io_failure_stops_child_process_group(self):
        self.client.force_authenticate(user=self.site_admin)

        class BrokenStdout:
            def __iter__(self):
                raise OSError("synthetic pipe read failure")

            def close(self):
                pass

        class FakeProcess:
            next_pid = 2000

            def __init__(self):
                self.pid = FakeProcess.next_pid
                FakeProcess.next_pid += 1
                self.stdout = BrokenStdout()
                self.return_code = None

            def wait(self, timeout=None):
                return self.return_code

            def poll(self):
                return self.return_code

            def terminate(self):
                self.return_code = -15

            def kill(self):
                self.return_code = -9

        class ImmediateThread:
            def __init__(self, target, args=(), name=None, daemon=None):
                self.target = target
                self.args = args

            def start(self):
                self.target(*self.args)

            def join(self, timeout=None):
                pass

        processes = []

        def fake_popen(*args, **kwargs):
            process = FakeProcess()
            processes.append(process)
            return process

        def stop_process_group(pid, signum):
            if signum == 0:
                raise ProcessLookupError
            process = next(item for item in processes if item.pid == pid)
            process.return_code = -15

        with patch("ops_monitoring.views.shutil.which", return_value="/usr/bin/journalctl"), patch(
            "ops_monitoring.views.subprocess.Popen", side_effect=fake_popen
        ), patch("ops_monitoring.views.os.killpg", side_effect=stop_process_group) as killpg, patch(
            "ops_monitoring.views.threading.Thread", ImmediateThread
        ):
            response = self.client.get(
                "/api/gps-monitor/logs/",
                HTTP_ACCEPT="text/event-stream",
            )
            stream = iter(response.streaming_content)
            # Each source emits a live status followed by its reader error.
            # Consume both events for all five synchronous test readers.
            chunks = [next(stream) for _ in range(10)]
            response._iterator.close()

        self.assertEqual(len(processes), 5)
        self.assertEqual(killpg.call_count, 20)
        self.assertTrue(all(process.return_code is not None for process in processes))
        payloads = [
            chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
            for chunk in chunks
        ]
        error_events = [
            item for item in payloads
            if '"kind": "status"' in item and '"status": "error"' in item
        ]
        self.assertEqual(len(error_events), 5)

    def test_live_source_exit_reports_error_for_that_source_only(self):
        import json

        self.client.force_authenticate(user=self.site_admin)

        class FakeProcess:
            def __init__(self, return_code):
                self.stdout = io.StringIO("synthetic source log line\\n")
                self.return_code = return_code
            def wait(self, timeout=None):
                return self.return_code
            def poll(self):
                return self.return_code
            def terminate(self):
                pass
            def kill(self):
                pass

        class ImmediateThread:
            def __init__(self, target, args=(), name=None, daemon=None):
                self.target = target
                self.args = args
            def start(self):
                self.target(*self.args)
            def join(self, timeout=None):
                pass

        def fake_popen(command, **kwargs):
            failed = "--unit=sana-backend-production.service" in command
            return FakeProcess(1 if failed else 0)

        with patch("ops_monitoring.views.shutil.which", return_value="/usr/bin/journalctl"), patch(
            "ops_monitoring.views.subprocess.Popen", side_effect=fake_popen
        ), patch("ops_monitoring.views.threading.Thread", ImmediateThread):
            response = self.client.get(
                "/api/gps-monitor/logs/",
                HTTP_ACCEPT="text/event-stream",
            )
            stream = iter(response.streaming_content)
            chunks = [next(stream) for _ in range(15)]
            response._iterator.close()

        payloads = [
            json.loads(
                (chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk)
                .split("data: ", 1)[1]
            )
            for chunk in chunks
            if (chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk).startswith("data: ")
        ]
        backend_errors = [
            item for item in payloads
            if item.get("kind") == "status"
            and item.get("source") == "backend"
            and item.get("status") == "error"
        ]
        gps_disconnected = [
            item for item in payloads
            if item.get("kind") == "status"
            and item.get("source") == "gps"
            and item.get("status") == "disconnected"
        ]
        self.assertEqual(len(backend_errors), 1)
        self.assertEqual(len(gps_disconnected), 1)

    def test_live_log_stream_preserves_trailing_n_in_log_line(self):
        self.client.force_authenticate(user=self.site_admin)

        class FakeProcess:
            def __init__(self):
                self.stdout = io.StringIO("connection\n")
            def wait(self, timeout=None):
                return 0
            def poll(self):
                return 0
            def terminate(self):
                pass
            def kill(self):
                pass

        class ImmediateThread:
            def __init__(self, target, args=(), name=None, daemon=None):
                self.target = target
                self.args = args
            def start(self):
                self.target(*self.args)
            def join(self, timeout=None):
                pass

        with patch("ops_monitoring.views.shutil.which", return_value="/usr/bin/journalctl"), patch(
            "ops_monitoring.views.subprocess.Popen", side_effect=lambda *args, **kwargs: FakeProcess()
        ), patch("ops_monitoring.views.threading.Thread", ImmediateThread):
            response = self.client.get(
                "/api/gps-monitor/logs/",
                HTTP_ACCEPT="text/event-stream",
            )
            stream = iter(response.streaming_content)
            # This endpoint is intentionally an open-ended SSE stream. Consume
            # the finite events emitted by the synchronous fake reader, then
            # close the client side instead of waiting for a keep-alive forever.
            chunks = [next(stream) for _ in range(3)]
            response._iterator.close()
            content = "".join(
                chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
                for chunk in chunks
            )

        self.assertIn('"line": "connection"', content)

    def test_network_capture_uses_a_dedicated_validating_helper(self):
        self.assertEqual(
            LIVE_CAPTURE_HELPER,
            "/usr/local/sbin/sana-traccar-live-capture",
        )

    def test_capture_port_and_protocol_are_validated(self):
        self.assertEqual(_validated_capture("5027", "tcp"), (5027, "tcp"))
        self.assertEqual(_validated_capture("5027", "both"), (5027, "both"))
        for port, protocol in (("0", "tcp"), ("80", "tcp"), ("65536", "udp"), ("bad", "tcp"), ("5027", "icmp")):
            with self.subTest(port=port, protocol=protocol):
                with self.assertRaises(ValueError):
                    _validated_capture(port, protocol)

    def test_invalid_capture_query_is_rejected(self):
        self.client.force_authenticate(user=self.site_admin)
        response = self.client.get(
            "/api/gps-monitor/logs/?capture_port=5027&capture_protocol=icmp",
            HTTP_ACCEPT="text/event-stream",
        )
        self.assertEqual(response.status_code, 400)

    def test_live_logs_accept_server_sent_events_without_406(self):
        self.client.force_authenticate(user=self.site_admin)
        response = self.client.get(
            "/api/gps-monitor/logs/",
            HTTP_ACCEPT="text/event-stream",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/event-stream")

    def test_live_logs_accept_on_demand_network_capture_parameters(self):
        self.client.force_authenticate(user=self.site_admin)
        response = self.client.get(
            "/api/gps-monitor/logs/?capture_port=5027&capture_protocol=tcp",
            HTTP_ACCEPT="text/event-stream",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/event-stream")


    def test_log_redaction_masks_credentials_ips_and_packet_payloads(self):
        from ops_monitoring.views import _redact_log_line

        line = 'password=secret token: abc123 authorization=Bearer xyz987 remote=192.0.2.10 hex=010203 json={"password": "json-secret", "client_secret": "space secret phrase"}'
        redacted = _redact_log_line(line)
        self.assertNotIn("password=secret", redacted)
        self.assertNotIn("abc123", redacted)
        self.assertNotIn("xyz987", redacted)
        self.assertNotIn("json-secret", redacted)
        self.assertNotIn("space secret phrase", redacted)
        self.assertNotIn("192.0.2.10", redacted)
        self.assertNotIn("010203", redacted)
        self.assertIn("[REDACTED]", redacted)
        self.assertIn("[IP-REDACTED]", redacted)

    def test_log_redaction_masks_prefixed_token_and_credential_assignments(self):
        from ops_monitoring.views import _redact_log_line

        line = "session_token=session-secret id_token=id-secret db_password=db-secret service_credentials=service-secret"
        redacted = _redact_log_line(line)
        for secret in ("session-secret", "id-secret", "db-secret", "service-secret"):
            with self.subTest(secret=secret):
                self.assertNotIn(secret, redacted)
        self.assertEqual(redacted.count("[REDACTED]"), 4)


    def test_log_redaction_masks_text_and_named_packet_payload_fields(self):
        from ops_monitoring.views import _redact_log_line

        line = (
            'payload="private packet contents" '
            'packet_data=encoded-packet-bytes raw_data=raw-private-data'
        )
        redacted = _redact_log_line(line)

        for secret in (
            "private packet contents",
            "encoded-packet-bytes",
            "raw-private-data",
        ):
            self.assertNotIn(secret, redacted)
        self.assertEqual(redacted.count("[REDACTED]"), 3)

    def test_log_redaction_masks_underscored_api_keys_and_complete_auth_headers(self):
        from ops_monitoring.views import _redact_log_line

        raw_assignment = _redact_log_line("x_api_key=underscored-api-secret")
        basic_header = _redact_log_line(
            "Authorization: Basic dXNlcjpwYXNzd29yZA=="
        )
        cookie_header = _redact_log_line(
            "Cookie: sessionid=session-secret; csrftoken=csrf-secret"
        )

        self.assertNotIn("underscored-api-secret", raw_assignment)
        self.assertNotIn("dXNlcjpwYXNzd29yZA==", basic_header)
        self.assertNotIn("session-secret", cookie_header)
        self.assertNotIn("csrf-secret", cookie_header)
        self.assertIn("[REDACTED]", raw_assignment)
        self.assertIn("[REDACTED]", basic_header)
        self.assertIn("[REDACTED]", cookie_header)

        for key in ("secret_key", "signing_key", "encryption_key"):
            with self.subTest(key=key):
                redacted = _redact_log_line(f"{key}=sensitive-{key}")
                self.assertNotIn(f"sensitive-{key}", redacted)
                self.assertIn("[REDACTED]", redacted)

    def test_live_event_recursively_redacts_sensitive_values_and_packet_dump(self):
        import json
        from ops_monitoring.views import _live_event

        payload = {
            "kind": "line",
            "source": "network",
            "line": [
                "authorization=Bearer top-secret",
                "0x0000:  4500 003c 1c46 4000 4006 0000 0000 0000",
                "ether 00:11:22:33:44:55 > 66:77:88:99:aa:bb",
                "remote=198.51.100.7",
            ],
        }
        encoded = _live_event(payload).split("data: ", 1)[1].strip()
        result = json.loads(encoded)
        rendered = " ".join(result["line"])
        for sensitive in ("top-secret", "4500", "00:11:22:33:44:55", "198.51.100.7"):
            self.assertNotIn(sensitive, rendered)
        self.assertIn("[PACKET-HEX-REDACTED]", rendered)
        self.assertIn("[MAC-REDACTED]", rendered)
        self.assertIn("[IP-REDACTED]", rendered)

    def test_live_event_redacts_sensitive_json_field_values_recursively(self):
        import json
        from ops_monitoring.views import _live_event

        payload = {
            "kind": "line",
            "details": {
                "password": "field-password-secret",
                "client_secret": "field-client-secret",
                "x-api-key": "field-api-key-secret",
                "session_token": "field-session-token-secret",
                "nested": [{"refresh_token": "field-refresh-secret"}],
                "safe_message": "ordinary diagnostic text",
            },
        }
        encoded = _live_event(payload).split("data: ", 1)[1].strip()
        result = json.loads(encoded)
        rendered = json.dumps(result)
        for sensitive in (
            "field-password-secret",
            "field-client-secret",
            "field-api-key-secret",
            "field-session-token-secret",
            "field-refresh-secret",
        ):
            self.assertNotIn(sensitive, rendered)
        self.assertEqual(result["details"]["password"], "[REDACTED]")
        self.assertEqual(result["details"]["client_secret"], "[REDACTED]")
        self.assertEqual(result["details"]["x-api-key"], "[REDACTED]")
        self.assertEqual(result["details"]["session_token"], "[REDACTED]")
        self.assertEqual(
            result["details"]["nested"][0]["refresh_token"], "[REDACTED]"
        )
        self.assertEqual(result["details"]["safe_message"], "ordinary diagnostic text")

    def test_process_group_cleanup_signals_group_after_leader_exits(self):
        from ops_monitoring.views import _stop_process_group

        process = MagicMock()
        process.pid = 4321
        process.poll.return_value = 0
        process.wait.return_value = 0
        signal = __import__("signal")

        def stop_group(pid, signum):
            if signum == 0:
                raise ProcessLookupError

        with patch("ops_monitoring.views.os.killpg", side_effect=stop_group) as killpg:
            _stop_process_group(process)
        self.assertEqual(
            [call.args for call in killpg.call_args_list],
            [(4321, signal.SIGTERM), (4321, 0)],
        )

    def test_process_group_cleanup_escalates_to_sigkill_for_surviving_children(self):
        from ops_monitoring.views import _stop_process_group

        process = MagicMock()
        process.pid = 4321
        process.poll.return_value = 0
        process.wait.return_value = 0
        signal = __import__("signal")

        with patch("ops_monitoring.views.os.killpg") as killpg, patch(
            "ops_monitoring.views.time.monotonic", side_effect=[0, 3]
        ), patch("ops_monitoring.views.time.sleep"):
            _stop_process_group(process, timeout=2)

        self.assertEqual(
            [call.args for call in killpg.call_args_list],
            [
                (4321, signal.SIGTERM),
                (4321, 0),
                (4321, signal.SIGKILL),
            ],
        )

    def test_port_operation_rejects_non_object_json_body(self):
        self.client.force_authenticate(user=self.site_admin)
        response = self.client.post(
            "/api/gps-monitor/ports/",
            ["not", "an", "object"],
            format="json",
        )
        self.assertEqual(response.status_code, 400)

    def test_port_operation_rejects_oversized_port_and_model_ids(self):
        self.client.force_authenticate(user=self.site_admin)
        oversized_port = self.client.post(
            "/api/gps-monitor/ports/",
            {"action": "status", "port": "9" * 100},
            format="json",
        )
        oversized_model = self.client.post(
            "/api/gps-monitor/ports/",
            {"action": "apply", "port": 9026, "device_model_id": "9" * 100},
            format="json",
        )
        self.assertEqual(oversized_port.status_code, 400)
        self.assertEqual(oversized_model.status_code, 400)


    def test_capture_validation_rejects_oversized_and_non_ascii_ports(self):
        from ops_monitoring.views import _validated_capture

        for value in ("9" * 100, "１２５６"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    _validated_capture(value, "tcp")


class TraccarPortManagementPermissionsTests(GPSMonitoringPermissionsTests):

    def test_traccar_api_test_reports_device_and_position_counts(self):
        self.client.force_authenticate(user=self.site_admin)
        with patch("ops_monitoring.views.traccar_devices", return_value=[{"id": 1}, {"id": 2}]), patch(
            "ops_monitoring.views.traccar_current_positions", return_value=[{"deviceId": 1}]
        ), patch("ops_monitoring.views.subprocess.Popen") as popen:
            response = self.client.post(
                "/api/gps-monitor/ports/",
                {"action": "api-test"},
                format="json",
                HTTP_ACCEPT="text/event-stream",
            )
            self.assertEqual(response.status_code, 200)
            output = stream_response_text(response)
        self.assertIn("اتصال API ترکار و احراز هویت موفق است.", output)
        self.assertIn("دستگاه‌های ثبت‌شده در Traccar: 2", output)
        self.assertIn("موقعیت‌های فعلی برگشتی از API: 1", output)
        popen.assert_not_called()

    def test_traccar_api_test_reports_connection_failure(self):
        from fleet.traccar_api import TraccarAPIError

        self.client.force_authenticate(user=self.site_admin)
        with patch(
            "ops_monitoring.views.traccar_devices",
            side_effect=TraccarAPIError("Traccar API request failed: URLError"),
        ):
            response = self.client.post(
                "/api/gps-monitor/ports/",
                {"action": "api-test"},
                format="json",
                HTTP_ACCEPT="text/event-stream",
            )
            output = stream_response_text(response)
        self.assertIn("آزمون API ناموفق بود", output)

    def test_non_admin_cannot_manage_traccar_ports(self):
        self.client.force_authenticate(user=self.regular_user)
        response = self.client.post(
            "/api/gps-monitor/ports/",
            {"action": "status", "port": 9026},
            format="json",
        )
        self.assertEqual(response.status_code, 403)
        api_response = self.client.post(
            "/api/gps-monitor/ports/",
            {"action": "api-test"},
            format="json",
        )
        self.assertEqual(api_response.status_code, 403)

    def test_invalid_port_is_rejected_before_privileged_helper(self):
        self.client.force_authenticate(user=self.site_admin)
        with patch("ops_monitoring.views.subprocess.Popen") as popen:
            response = self.client.post(
                "/api/gps-monitor/ports/",
                {"action": "status", "port": 80},
                format="json",
            )
        self.assertEqual(response.status_code, 400)
        popen.assert_not_called()

    def test_apply_requires_verified_device_model_selection_not_protocol_input(self):
        self.client.force_authenticate(user=self.site_admin)
        response = self.client.post(
            "/api/gps-monitor/ports/",
            {"action": "apply", "port": 9026},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("مدل دستگاه", response.json()["detail"])

    def test_unknown_operation_is_rejected(self):
        self.client.force_authenticate(user=self.site_admin)
        response = self.client.post(
            "/api/gps-monitor/ports/",
            {"action": "run-shell", "port": 9026},
            format="json",
        )
        self.assertEqual(response.status_code, 400)

    def test_port_operation_streams_a_clear_message_when_helper_is_not_installed(self):
        self.client.force_authenticate(user=self.site_admin)
        with patch("ops_monitoring.views.shutil.which", return_value=None):
            response = self.client.post(
                "/api/gps-monitor/ports/",
                {"action": "status", "port": 9026},
                format="json",
                HTTP_ACCEPT="text/event-stream",
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response["Content-Type"], "text/event-stream")
            output = stream_response_text(response)
        self.assertIn("sudo", output)


class TraccarRawCapturePermissionsTests(GPSMonitoringPermissionsTests):

    def test_capture_toggle_is_admin_only_and_invokes_the_fixed_helper(self):
        self.client.force_authenticate(user=self.site_admin)

        class FakeProcess:
            stdout = io.StringIO("شنود آزمایشی TCP و UDP شروع شد.\n")
            def wait(self, timeout=None):
                return 0
            def poll(self):
                return 0
            def terminate(self):
                pass
            def kill(self):
                pass

        with patch("ops_monitoring.views.shutil.which", return_value="/usr/bin/sudo"), patch(
            "ops_monitoring.views.subprocess.Popen", return_value=FakeProcess()
        ) as popen:
            response = self.client.post(
                "/api/gps-monitor/ports/",
                {"action": "capture-toggle", "port": 5015},
                format="json",
                HTTP_ACCEPT="text/event-stream",
            )
            output = stream_response_text(response)
        self.assertEqual(response.status_code, 200)
        self.assertIn("شنود آزمایشی TCP و UDP شروع شد", output)
        command = popen.call_args.args[0]
        self.assertEqual(command[-2:], ["capture-toggle", "1256"])
        self.assertIn("/usr/local/sbin/sana-traccar-port-manager", command)

    def test_capture_log_stream_is_admin_only(self):
        self.client.force_authenticate(user=self.regular_user)
        response = self.client.get(
            "/api/gps-monitor/ports/capture/9027/",
            HTTP_ACCEPT="text/event-stream",
        )
        self.assertEqual(response.status_code, 403)

    def test_capture_log_stream_preserves_packet_details_but_redacts_credentials(self):
        self.client.force_authenticate(user=self.site_admin)

        class FakeProcess:
            stdout = io.StringIO(
                "RAW transport=TCP remote=198.51.100.27:24692 "
                "length=4 hex=01020304 password=must-not-leak\\n"
            )
            def poll(self):
                return 0
            def terminate(self):
                pass
            def wait(self, timeout=None):
                return 0
            def kill(self):
                pass

        with patch("ops_monitoring.views.shutil.which", return_value="/usr/bin/sudo"), patch(
            "ops_monitoring.views.subprocess.Popen", return_value=FakeProcess()
        ) as popen:
            response = self.client.get(
                "/api/gps-monitor/ports/capture/1256/",
                HTTP_ACCEPT="text/event-stream",
            )
            output = stream_response_text(response)
        self.assertEqual(response.status_code, 200)
        self.assertIn("RAW transport=TCP", output)
        self.assertIn("remote=198.51.100.27:24692", output)
        self.assertIn("hex=01020304", output)
        self.assertNotIn("must-not-leak", output)
        self.assertIn("password=[REDACTED]", output)
        self.assertIn("capture-tail", popen.call_args.args[0])

    def test_capture_log_stream_sends_keepalive_while_waiting_for_packets(self):
        class DelayedEmptyStdout:
            def __iter__(self):
                time.sleep(0.03)
                return iter(())

            def close(self):
                pass

        class FakeProcess:
            def __init__(self):
                self.stdout = DelayedEmptyStdout()

            def poll(self):
                return 0

            def wait(self, timeout=None):
                return 0

            def terminate(self):
                pass

            def kill(self):
                pass

        self.client.force_authenticate(user=self.site_admin)
        active_status = subprocess.CompletedProcess(
            args=["capture-status"],
            returncode=0,
            stdout="شنود آزمایشی پورت 1256 فعال است (PID=123).\n",
        )
        with patch("ops_monitoring.views.shutil.which", return_value="/usr/bin/sudo"), patch(
            "ops_monitoring.views.subprocess.Popen", return_value=FakeProcess()
        ), patch(
            "ops_monitoring.views.subprocess.run", return_value=active_status
        ), patch("ops_monitoring.views.CAPTURE_STREAM_KEEPALIVE_SECONDS", 0.005):
            response = self.client.get(
                "/api/gps-monitor/ports/capture/1256/",
                HTTP_ACCEPT="text/event-stream",
            )
            output = stream_response_text(response)

        self.assertEqual(response.status_code, 200)
        self.assertIn(": keep-alive\n\n", output)

    def test_capture_log_stream_closes_when_capture_has_stopped(self):
        class DelayedEmptyStdout:
            def __iter__(self):
                time.sleep(0.03)
                return iter(())

            def close(self):
                pass

        class FakeProcess:
            def __init__(self):
                self.stdout = DelayedEmptyStdout()
                self.terminated = False

            def poll(self):
                return None

            def wait(self, timeout=None):
                return 0

            def terminate(self):
                self.terminated = True

            def kill(self):
                self.terminated = True

        process = FakeProcess()
        inactive_status = subprocess.CompletedProcess(
            args=["capture-status"],
            returncode=1,
            stdout="شنود آزمایشی پورت 1256 فعال نیست.\n",
        )
        self.client.force_authenticate(user=self.site_admin)
        with patch("ops_monitoring.views.shutil.which", return_value="/usr/bin/sudo"), patch(
            "ops_monitoring.views.subprocess.Popen", return_value=process
        ), patch(
            "ops_monitoring.views.subprocess.run", return_value=inactive_status
        ), patch("ops_monitoring.views.CAPTURE_STREAM_KEEPALIVE_SECONDS", 0.005):
            response = self.client.get(
                "/api/gps-monitor/ports/capture/1256/",
                HTTP_ACCEPT="text/event-stream",
            )
            output = stream_response_text(response)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(process.terminated)
        self.assertNotIn(": keep-alive\n\n", output)

    def test_capture_log_stream_rejects_non_dedicated_port(self):
        self.client.force_authenticate(user=self.site_admin)
        response = self.client.get(
            "/api/gps-monitor/ports/capture/5015/",
            HTTP_ACCEPT="text/event-stream",
        )
        self.assertEqual(response.status_code, 400)

    def test_capture_rejects_invalid_port(self):
        self.client.force_authenticate(user=self.site_admin)
        response = self.client.get(
            "/api/gps-monitor/ports/capture/80/",
            HTTP_ACCEPT="text/event-stream",
        )
        self.assertEqual(response.status_code, 400)

    @patch("ops_monitoring.views.subprocess.Popen")
    @patch("ops_monitoring.views.shutil.which", return_value="/usr/bin/sudo")
    def test_capture_log_uses_fixed_tail_command(
        self,
        mock_which,
        mock_popen,
    ):
        from unittest.mock import MagicMock

        fake_process = MagicMock()
        fake_process.stdout = [
            "TCP CONNECT remote=127.0.0.1:12345\n",
            "RAW transport=TCP length=30\n",
        ]
        fake_process.poll.return_value = 0

        mock_popen.return_value = fake_process

        self.client.force_authenticate(user=self.site_admin)
        response = self.client.get(
            "/api/gps-monitor/ports/capture/1256/",
            HTTP_ACCEPT="text/event-stream",
        )

        self.assertEqual(response.status_code, 200)

        content = b"".join(response.streaming_content).decode("utf-8")

        self.assertIn("TCP CONNECT", content)
        self.assertIn("RAW transport=TCP", content)

        command = mock_popen.call_args.args[0]

        self.assertEqual(
            command,
            [
                "/usr/bin/sudo",
                "-n",
                "/usr/local/sbin/sana-traccar-port-manager",
                "capture-tail",
                "1256",
            ],
        )