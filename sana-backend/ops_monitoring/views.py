from __future__ import annotations

import json
import logging
import os
import queue
import re
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Mapping
from typing import Iterator

from django.http import StreamingHttpResponse, JsonResponse
from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework.exceptions import PermissionDenied

from accounts.permissions import IsSiteAdmin
from fleet.models import DeviceModel, SUPPORTED_TRACCAR_VERSION
from fleet.traccar_api import (
    TraccarAPIError,
    traccar_current_positions,
    traccar_devices,
)

logger = logging.getLogger(__name__)

# Legacy raw-capture helper still used by the separate port-diagnostics workflow.
CAPTURE_TEST_PORT = 1256
CAPTURE_STREAM_KEEPALIVE_SECONDS = 15

# Each fixed source has its own reader process. The browser receives all sources
# through one multiplexed SSE connection and filters them locally.
STREAM_COMMANDS = {
    "gps": [
        "journalctl", "--no-pager", "--follow", "--lines=50",
        "--unit=sana-gps.service", "--output=short-iso",
    ],
    "traccar": [
        "journalctl", "--no-pager", "--follow", "--lines=50",
        "--unit=traccar.service", "--output=short-iso",
    ],
    "backend": [
        "journalctl", "--no-pager", "--follow", "--lines=50",
        "--unit=sana-backend-production.service", "--output=short-iso",
    ],
    "postgres": [
        "journalctl", "--no-pager", "--follow", "--lines=50",
        "--unit=postgresql.service", "--unit=postgresql@*.service", "--output=short-iso",
    ],
    "system": [
        "journalctl", "--no-pager", "--follow", "--lines=50",
        "--priority=warning", "--output=short-iso",
    ],
}

LIVE_CAPTURE_HELPER = "/usr/local/sbin/sana-traccar-live-capture"


def _require_admin(request) -> None:
    if not request.user or not request.user.is_authenticated:
        raise PermissionDenied("احراز هویت لازم است.")
    if not getattr(request.user, "is_site_admin", False):
        raise PermissionDenied("این بخش فقط برای ادمین کل سایت مجاز است.")


SECRET_ASSIGNMENT_RE = re.compile(r"""(?i)(?<![A-Za-z0-9])([A-Za-z0-9_.-]*(?:password|passwd|pwd|token|api[_-]?key|secret[_-]?key|signing[_-]?key|encryption[_-]?key|secret|private[_-]?key|authorization|cookie|jwt|credential)s?)(["']?)(\s*[:=]\s*)(?:"[^"]*"|'[^']*'|(?:Bearer\s+)?[^\s,;}]+)""")
AUTH_HEADER_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])([A-Za-z0-9_.-]*(?:authorization|cookie|set-cookie))\s*:\s*[^\r\n]*"
)
URL_CREDENTIAL_RE = re.compile(r"(?i)(https?://)[^/@\s]+:[^/@\s]+@")
IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
PACKET_PAYLOAD_RE = re.compile(r"""(?i)(?<![A-Za-z0-9])([A-Za-z0-9_.-]*(?:payload|packet[_-]?data|raw[_-]?data|hex))(["']?)(\s*[:=]\s*)(?:"[^"]*"|'[^']*'|[^\s,;}]+)""")
HEX_DUMP_LINE_RE = re.compile(r"^\s*(?:0x)?[0-9a-f]{4,8}:\s+(?:[0-9a-f]{4}\s+){2,}", re.IGNORECASE)
MAC_ADDRESS_RE = re.compile(r"(?i)\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b")


def _redact_log_line(line: str) -> str:
    value = str(line).rstrip("\r\n")
    if HEX_DUMP_LINE_RE.match(value):
        return "[PACKET-HEX-REDACTED]"
    value = URL_CREDENTIAL_RE.sub(r"\1[REDACTED]@", value)
    value = AUTH_HEADER_RE.sub(lambda match: f"{match.group(1)}: [REDACTED]", value)
    value = SECRET_ASSIGNMENT_RE.sub(r"\1\2\3[REDACTED]", value)
    value = PACKET_PAYLOAD_RE.sub(r"\1\2\3[REDACTED]", value)
    value = MAC_ADDRESS_RE.sub("[MAC-REDACTED]", value)
    return IPV4_RE.sub("[IP-REDACTED]", value)


def _redact_capture_log_line(line: str) -> str:
    """Preserve raw packet diagnostics while continuing to mask credentials."""
    value = str(line).rstrip("\r\n")
    value = URL_CREDENTIAL_RE.sub(r"\1[REDACTED]@", value)
    value = AUTH_HEADER_RE.sub(lambda match: f"{match.group(1)}: [REDACTED]", value)
    return SECRET_ASSIGNMENT_RE.sub(r"\1\2\3[REDACTED]", value)


def _capture_event(line: str) -> str:
    return "data: " + json.dumps(
        {"line": _redact_capture_log_line(line)}, ensure_ascii=False
    ) + "\\n\\n"

def _is_sensitive_stream_key(key) -> bool:
    normalized = re.sub(r"[^a-z0-9]", "", str(key).lower())
    # Cover common prefixed/suffixed variants such as x-api-key,
    # session_token, id_token, db_password, and service_credentials.
    sensitive_suffixes = (
        "password", "passwd", "pwd", "token", "apikey", "secret",
        "secretkey", "signingkey", "encryptionkey", "privatekey", "authorization", "cookie", "jwt",
        "credential", "credentials",
    )
    return normalized in {"password", "passwd", "pwd", "token", "accesstoken",
                          "refreshtoken", "apikey", "clientsecret", "privatekey",
                          "secret", "authorization", "cookie", "setcookie", "jwt"} \
        or normalized.endswith(sensitive_suffixes)


def _redact_stream_value(value):
    if isinstance(value, str):
        return _redact_log_line(value)
    if isinstance(value, dict):
        return {
            key: "[REDACTED]" if _is_sensitive_stream_key(key)
            else _redact_stream_value(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_redact_stream_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_stream_value(item) for item in value)
    return value


def _event(line: str) -> str:
    return "data: " + json.dumps({"line": _redact_log_line(line)}, ensure_ascii=False) + "\n\n"


def _live_event(payload: dict) -> str:
    return "data: " + json.dumps(_redact_stream_value(payload), ensure_ascii=False) + "\n\n"


def _close_process_stdout(process) -> None:
    """Close subprocess stdout when the object exposes a close method."""
    stdout = getattr(process, "stdout", None)
    close = getattr(stdout, "close", None)
    if callable(close):
        try:
            close()
        except OSError:
            logger.debug("Could not close subprocess stdout", exc_info=True)

def _stop_process_group(process: subprocess.Popen, timeout: float = 2) -> None:
    """Stop a command and wait for every process in its dedicated group to exit."""
    pid = getattr(process, "pid", None)
    if not isinstance(pid, int) or pid <= 0:
        if process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                process.kill()
                process.wait(timeout=timeout)
            except (OSError, subprocess.SubprocessError):
                logger.warning("Could not stop process without a valid process-group id")
        return

    try:
        os.killpg(pid, signal.SIGTERM)
    except ProcessLookupError:
        try:
            process.wait(timeout=timeout)
        except (OSError, subprocess.SubprocessError):
            pass
        return
    except OSError:
        if process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass

    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        pass
    except (OSError, subprocess.SubprocessError):
        logger.warning("Could not wait for process-group leader %s", pid)

    # wait() only reaps the group leader. Keep checking the process group so a
    # surviving sudo/helper child cannot outlive a disconnected SSE client.
    deadline = time.monotonic() + timeout
    while True:
        try:
            os.killpg(pid, 0)
        except ProcessLookupError:
            break
        except OSError:
            break
        if time.monotonic() >= deadline:
            try:
                os.killpg(pid, signal.SIGKILL)
            except (ProcessLookupError, OSError):
                pass
            break
        time.sleep(0.05)

    try:
        process.wait(timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        logger.warning("Could not fully reap process-group leader %s", pid)

def _validated_capture(port_value: str, protocol_value: str) -> tuple[int, str]:
    if not port_value.isascii() or len(port_value) > 5 or not port_value.isdigit():
        raise ValueError("شماره پورت باید عددی باشد.")
    port = int(port_value)
    if not 1024 <= port <= 65535:
        raise ValueError("پورت باید بین 1024 و 65535 باشد.")
    protocol = protocol_value.strip().lower()
    if protocol not in {"tcp", "udp", "both"}:
        raise ValueError("پروتکل باید TCP، UDP یا هر دو باشد.")
    return port, protocol


class LiveLogStreamView(APIView):
    """One admin-only SSE connection multiplexing all live diagnostic sources."""

    permission_classes = [IsAuthenticated, IsSiteAdmin]

    def perform_content_negotiation(self, request, force=False):
        from rest_framework.renderers import JSONRenderer

        if "text/event-stream" in request.META.get("HTTP_ACCEPT", ""):
            return JSONRenderer(), "application/json"
        return super().perform_content_negotiation(request, force)

    @extend_schema(
        parameters=[
            OpenApiParameter('capture_port', OpenApiTypes.INT, required=False, description='پورت مورد پایش شبکه'),
            OpenApiParameter('capture_protocol', OpenApiTypes.STR, required=False, description='tcp، udp یا both'),
        ],
        responses={(200, 'text/event-stream'): OpenApiTypes.STR, 400: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        _require_admin(request)

        capture_port = request.query_params.get("capture_port", "").strip()
        capture_protocol = request.query_params.get("capture_protocol", "").strip()
        if bool(capture_port) != bool(capture_protocol):
            return JsonResponse(
                {"detail": "برای پایش شبکه، پورت و پروتکل هر دو لازم هستند."},
                status=400,
            )

        commands = dict(STREAM_COMMANDS)
        if capture_port:
            try:
                port, protocol = _validated_capture(capture_port, capture_protocol)
            except ValueError as exc:
                return JsonResponse({"detail": str(exc)}, status=400)
            commands["network"] = [
                "sudo", "-n", LIVE_CAPTURE_HELPER, str(port), protocol,
            ]

        def generate() -> Iterator[str]:
            events: queue.Queue = queue.Queue(maxsize=3000)
            stop_event = threading.Event()
            process_lock = threading.Lock()
            processes: list[subprocess.Popen] = []
            threads: list[threading.Thread] = []

            def publish(payload: dict) -> None:
                try:
                    events.put_nowait(payload)
                except queue.Full:
                    try:
                        events.get_nowait()
                    except queue.Empty:
                        pass
                    try:
                        events.put_nowait(payload)
                    except queue.Full:
                        pass

            def read_source(source: str, command: list[str]) -> None:
                process = None
                try:
                    executable = shutil.which(command[0])
                    if not executable:
                        publish({
                            "kind": "status", "source": source, "status": "error",
                            "message": f"ابزار {command[0]} روی سرور پیدا نشد.",
                        })
                        return

                    safe_command = [executable, *command[1:]]
                    process = subprocess.Popen(
                        safe_command,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.STDOUT,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        bufsize=1,
                        close_fds=True,
                        start_new_session=True,
                    )
                    with process_lock:
                        processes.append(process)
                        disconnected_before_registration = stop_event.is_set()
                    if disconnected_before_registration:
                        _stop_process_group(process, timeout=2)
                        return
                    publish({"kind": "status", "source": source, "status": "live"})
                    assert process.stdout is not None
                    for line in process.stdout:
                        if stop_event.is_set():
                            break
                        publish({
                            "kind": "line",
                            "source": source,
                            "line": _redact_log_line(line.rstrip("\r\n")),
                        })
                    return_code = process.wait()
                    if not stop_event.is_set():
                        if return_code:
                            publish({
                                "kind": "status", "source": source, "status": "error",
                                "message": f"فرایند منبع با کد {return_code} متوقف شد.",
                            })
                        else:
                            publish({
                                "kind": "status", "source": source, "status": "disconnected",
                                "message": "جریان این منبع پایان یافت.",
                            })
                except (OSError, ValueError, subprocess.SubprocessError) as exc:
                    logger.warning("Could not read live log source %s: %s", source, exc)
                    # A reader-side pipe/I/O failure must not leave journalctl,
                    # sudo, or tcpdump running after its consumer has exited.
                    # Normal browser disconnect cleanup is handled by the stream
                    # generator; this path covers a reader failing while SSE lives.
                    if process is not None and not stop_event.is_set():
                        _stop_process_group(process, timeout=2)
                    publish({
                        "kind": "status", "source": source, "status": "error",
                        "message": "اجرای منبع لاگ ممکن نشد؛ مجوزها و نصب ابزار را بررسی کنید.",
                    })
                finally:
                    _close_process_stdout(process)

            for source, command in commands.items():
                thread = threading.Thread(
                    target=read_source,
                    args=(source, command),
                    name=f"sana-live-log-{source}",
                    daemon=True,
                )
                threads.append(thread)
                thread.start()

            try:
                while not stop_event.is_set():
                    try:
                        payload = events.get(timeout=15)
                        yield _live_event(payload)
                    except queue.Empty:
                        yield ": keep-alive\n\n"
            finally:
                stop_event.set()
                with process_lock:
                    active_processes = list(processes)
                for process in active_processes:
                    _stop_process_group(process, timeout=2)
                for thread in threads:
                    thread.join(timeout=0.25)

        response = StreamingHttpResponse(generate(), content_type="text/event-stream")
        response["Cache-Control"] = "no-cache, no-transform"
        response["X-Accel-Buffering"] = "no"
        return response


class TraccarPortOperationView(APIView):
    """Admin-only streamed operations for a validated Traccar listening port."""

    permission_classes = [IsAuthenticated, IsSiteAdmin]
    helper = "/usr/local/sbin/sana-traccar-port-manager"

    def perform_content_negotiation(self, request, force=False):
        from rest_framework.renderers import JSONRenderer
        if "text/event-stream" in request.META.get("HTTP_ACCEPT", ""):
            return JSONRenderer(), "application/json"
        return super().perform_content_negotiation(request, force)

    @extend_schema(
        request=inline_serializer(
            name='TraccarPortOperationRequest',
            fields={
                'action': serializers.ChoiceField(
                    choices=(
                        'api-test', 'apply', 'test', 'status', 'diagnostics',
                        'restore', 'repair-permissions', 'capture-toggle',
                        'capture-start', 'capture-stop', 'capture-status',
                    ),
                    help_text='مقادیر مجاز: api-test، apply، test، status، diagnostics، restore، repair-permissions، capture-toggle، capture-start، capture-stop و capture-status. device_model_id فقط برای apply و port برای عملیات غیر از api-test و capture الزامی است.',
                ),
                'port': serializers.CharField(required=False, help_text='پورت موردنظر؛ برای api-test نادیده گرفته می‌شود و عملیات capture از پورت ثابت استفاده می‌کنند.'),
                'device_model_id': serializers.CharField(required=False, help_text='شناسه مدل تأییدشده Traccar؛ فقط برای action=apply الزامی است.'),
            },
        ),
        responses={(200, 'text/event-stream'): OpenApiTypes.STR, 400: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        _require_admin(request)
        if not isinstance(request.data, Mapping):
            return JsonResponse({"detail": "بدنهٔ درخواست باید یک شیء JSON باشد."}, status=400)
        action = str(request.data.get("action", "")).strip().lower()

        # API connectivity is independent of a listening-port selection. This is
        # read-only and deliberately does not invoke the privileged port helper.
        if action == "api-test":
            def generate_api_test():
                yield _event("شروع آزمون اتصال REST API ترکار…")
                try:
                    devices = traccar_devices()
                    positions = traccar_current_positions()
                    yield _event("اتصال API ترکار و احراز هویت موفق است.")
                    yield _event(f"دستگاه‌های ثبت‌شده در Traccar: {len(devices)}")
                    yield _event(f"موقعیت‌های فعلی برگشتی از API: {len(positions)}")
                    yield _event("آزمون API با موفقیت پایان یافت.")
                except TraccarAPIError as exc:
                    logger.info("Traccar API connectivity test failed: %s", type(exc).__name__)
                    yield _event("آزمون API ناموفق بود؛ جزئیات حساس در خروجی نمایش داده نمی‌شود.")
                except Exception:
                    logger.exception("Unexpected error during Traccar API connectivity test")
                    yield _event("آزمون API به دلیل خطای داخلی بک‌اند متوقف شد؛ جزئیات در لاگ سرویس ثبت شده است.")

            response = StreamingHttpResponse(
                generate_api_test(), content_type="text/event-stream"
            )
            response["Cache-Control"] = "no-cache, no-transform"
            response["X-Accel-Buffering"] = "no"
            return response

        capture_actions = {"capture-toggle", "capture-start", "capture-stop", "capture-status"}
        if action in capture_actions:
            # Never trust the client-supplied port for raw capture.
            port = CAPTURE_TEST_PORT
        else:
            raw_port = str(request.data.get("port", "")).strip()
            if len(raw_port) > 5 or not raw_port.isascii() or not raw_port.isdigit():
                return JsonResponse({"detail": "شماره پورت باید عددی باشد."}, status=400)
            port = int(raw_port)
            if not 1024 <= port <= 65535:
                return JsonResponse({"detail": "پورت باید بین 1024 و 65535 باشد."}, status=400)

        command = ["sudo", "-n", self.helper]
        if action == "apply":
            raw_model_id = str(request.data.get("device_model_id", "")).strip()
            if not raw_model_id.isascii() or not raw_model_id.isdigit() or len(raw_model_id) > 19 or int(raw_model_id) > 2**63 - 1:
                return JsonResponse({"detail": "برای تعیین خودکار تنظیم Traccar، مدل دستگاه را انتخاب کنید."}, status=400)
            model = DeviceModel.objects.filter(
                pk=int(raw_model_id),
                is_verified=True,
                traccar_version=SUPPORTED_TRACCAR_VERSION,
            ).first()
            if model is None:
                return JsonResponse({"detail": "مدل دستگاه معتبر و تأییدشده پیدا نشد."}, status=400)
            protocol = str(model.protocol or "").strip()
            if not protocol or not protocol.replace("_", "").replace("-", "").isalnum() or not protocol[0].isalpha():
                return JsonResponse({"detail": "مدل انتخاب‌شده نگاشت داخلی معتبر برای Traccar ندارد."}, status=400)
            command += ["apply", str(port), protocol]
        elif action in {"test", "status", "diagnostics", "restore", "repair-permissions", "capture-toggle", "capture-start", "capture-stop", "capture-status"}:
            command += [action, str(port)]
        else:
            return JsonResponse({"detail": "عملیات نامعتبر است."}, status=400)

        def generate():
            process = None
            positions_before = None
            try:
                if action == "test":
                    try:
                        positions_before = traccar_current_positions()
                        yield _event(f"پیش از آزمون، {len(positions_before)} موقعیت فعلی از API ترکر خوانده شد.")
                    except TraccarAPIError:
                        yield _event("هشدار: اتصال API ترکر برای مقایسه موقعیت قبل/بعد در دسترس نیست؛ آزمون بسته شبکه همچنان اجرا می‌شود.")
                executable = shutil.which(command[0])
                if not executable:
                    yield _event("خطا: sudo روی سرور نصب یا در PATH سرویس در دسترس نیست.")
                    return
                safe_command = [executable, *command[1:]]
                yield _event(f"شروع عملیات «{action}» برای پورت {port}")
                process = subprocess.Popen(
                    safe_command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, bufsize=1, close_fds=True, start_new_session=True,
                )
                assert process.stdout is not None
                for line in process.stdout:
                    yield _event(line)
                return_code = process.wait()
                yield _event("عملیات با موفقیت پایان یافت." if return_code == 0 else f"عملیات ناموفق بود (کد {return_code}).")
                if action == "test" and positions_before is not None:
                    try:
                        positions_after = traccar_current_positions()
                        before_by_device = {
                            str(item.get("deviceId")): (
                                item.get("id"), item.get("serverTime"), item.get("fixTime"),
                                item.get("latitude"), item.get("longitude")
                            )
                            for item in positions_before
                        }
                        changed = [
                            item for item in positions_after
                            if before_by_device.get(str(item.get("deviceId"))) != (
                                item.get("id"), item.get("serverTime"), item.get("fixTime"),
                                item.get("latitude"), item.get("longitude")
                            )
                        ]
                        if changed:
                            yield _event(f"تأیید API ترکر: در بازه آزمون، {len(changed)} موقعیت فعلی تغییر کرده/ثبت شده است.")
                        else:
                            yield _event("تأیید ثبت جدید از API ترکر ممکن نشد: موقعیت فعلی دستگاه‌ها در بازه آزمون تغییر نکرد. اگر بسته شبکه دیده شد، بررسی لاگ Traccar و IMEI لازم است.")
                    except TraccarAPIError:
                        yield _event("ترافیک شبکه آزمون شد، اما بررسی ثبت موقعیت از API ترکر به دلیل خطای اتصال ممکن نشد.")
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                logger.warning("Traccar port operation failed: %s", exc)
                yield _event("اجرای عملیات ممکن نشد؛ نصب واسط مدیریتی و مجوز sudo را بررسی کنید.")
            finally:
                if process is not None:
                    _stop_process_group(process, timeout=2)
                    _close_process_stdout(process)

        response = StreamingHttpResponse(generate(), content_type="text/event-stream")
        response["Cache-Control"] = "no-cache, no-transform"
        response["X-Accel-Buffering"] = "no"
        return response

class TraccarCaptureLogView(APIView):
    """Admin-only live tail of the bounded raw-packet capture log."""

    permission_classes = [IsAuthenticated, IsSiteAdmin]
    helper = "/usr/local/sbin/sana-traccar-port-manager"

    def perform_content_negotiation(self, request, force=False):
        from rest_framework.renderers import JSONRenderer
        if "text/event-stream" in request.META.get("HTTP_ACCEPT", ""):
            return JSONRenderer(), "application/json"
        return super().perform_content_negotiation(request, force)

    @extend_schema(
        responses={(200, 'text/event-stream'): OpenApiTypes.STR, 400: OpenApiTypes.OBJECT},
    )
    def get(self, request, port: int):
        _require_admin(request)
        if int(port) != CAPTURE_TEST_PORT:
            return JsonResponse({"detail": "شنود خام فقط روی پورت ثابت ۱۲۵۶ مجاز است."}, status=400)
        port = CAPTURE_TEST_PORT
        sudo = shutil.which("sudo")
        if not sudo:
            return StreamingHttpResponse(
                iter([_event("خطا: sudo روی سرور در دسترس نیست.")]),
                content_type="text/event-stream",
            )

        def generate():
            process = None
            reader_thread = None
            output_queue = queue.Queue()
            stream_finished = object()
            reader_errors = []
            capture_finished = False
            try:
                process = subprocess.Popen(
                    [sudo, "-n", self.helper, "capture-tail", str(port)],
                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, bufsize=1, close_fds=True, start_new_session=True,
                )
                assert process.stdout is not None

                def read_output():
                    try:
                        for line in process.stdout:
                            output_queue.put(line)
                    except (OSError, ValueError) as exc:
                        reader_errors.append(exc)
                        logger.debug(
                            "Raw GPS capture log reader stopped for port %s: %s",
                            port,
                            type(exc).__name__,
                        )
                    finally:
                        output_queue.put(stream_finished)

                reader_thread = threading.Thread(
                    target=read_output,
                    name=f"sana-raw-capture-log-{port}",
                    daemon=True,
                )
                reader_thread.start()

                while True:
                    try:
                        line = output_queue.get(timeout=CAPTURE_STREAM_KEEPALIVE_SECONDS)
                    except queue.Empty:
                        if not capture_finished:
                            try:
                                capture_status = subprocess.run(
                                    [sudo, "-n", self.helper, "capture-status", str(port)],
                                    stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT,
                                    text=True,
                                    check=False,
                                    timeout=5,
                                )
                                status_output = capture_status.stdout or ""
                                inactive_markers = (
                                    f"شنود آزمایشی پورت {port} فعال نیست",
                                    "فایل وضعیت قدیمی است",
                                )
                                if capture_status.returncode != 0 and any(
                                    marker in status_output for marker in inactive_markers
                                ):
                                    # The capture worker removes its PID file on
                                    # manual stop and six-hour expiry. Stop tail -F
                                    # so this SSE response can finish as well.
                                    capture_finished = True
                                    _stop_process_group(process, timeout=3)
                                    continue
                            except (OSError, subprocess.SubprocessError):
                                logger.debug(
                                    "Could not check raw GPS capture status for port %s",
                                    port,
                                    exc_info=True,
                                )
                            # Keep idle SSE connections alive while waiting for the
                            # next packet; the browser ignores SSE comment frames.
                            yield ": keep-alive\n\n"
                        continue
                    if line is stream_finished:
                        if reader_errors:
                            raise reader_errors[0]
                        break
                    yield _capture_event(line)

                process.wait()
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                logger.warning("Could not stream raw GPS capture for port %s: %s", port, exc)
                yield _event("خواندن لاگ زنده ممکن نشد؛ نصب helper و مجوز sudo را بررسی کنید.")
            finally:
                if process is not None:
                    _stop_process_group(process, timeout=3)
                    _close_process_stdout(process)
                if reader_thread is not None:
                    reader_thread.join(timeout=0.25)
        response = StreamingHttpResponse(generate(), content_type="text/event-stream")
        response["Cache-Control"] = "no-cache, no-transform"
        response["X-Accel-Buffering"] = "no"
        response["Content-Disposition"] = f'inline; filename="sana-gps-capture-{port}.log"'
        return response
