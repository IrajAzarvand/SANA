from __future__ import annotations

import base64
import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings


class TraccarAPIError(RuntimeError):
    """Raised when the configured Traccar REST API cannot serve a request."""


def traccar_request(path: str, *, params: dict | None = None):
    base_url = str(getattr(settings, "TRACCAR_API_URL", "") or "").rstrip("/")
    username = str(getattr(settings, "TRACCAR_API_USERNAME", "") or "")
    password = str(getattr(settings, "TRACCAR_API_PASSWORD", "") or "")
    if not base_url or not username or not password:
        raise TraccarAPIError("Traccar API connection is not configured")
    query = f"?{urlencode(params, doseq=True)}" if params else ""
    token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
    request = Request(
        f"{base_url}/{path.lstrip('/')}{query}",
        headers={"Authorization": f"Basic {token}", "Accept": "application/json"},
        method="GET",
    )
    try:
        with urlopen(request, timeout=20.0) as response:
            payload = response.read()
            return json.loads(payload.decode("utf-8")) if payload else None
    except HTTPError as exc:
        raise TraccarAPIError(f"Traccar API returned HTTP {exc.code}") from exc
    except (URLError, TimeoutError, OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TraccarAPIError(f"Traccar API request failed: {exc.__class__.__name__}") from exc


def traccar_devices() -> list[dict]:
    result = traccar_request("devices")
    if not isinstance(result, list):
        raise TraccarAPIError("Traccar /devices returned an unexpected response")
    return [item for item in result if isinstance(item, dict)]


def traccar_device_by_unique_id(unique_id: str) -> dict | None:
    result = traccar_request("devices", params={"uniqueId": str(unique_id).strip()})
    if not isinstance(result, list):
        raise TraccarAPIError("Traccar /devices returned an unexpected response")
    return next(
        (
            item for item in result
            if isinstance(item, dict)
            and str(item.get("uniqueId") or "").strip() == str(unique_id).strip()
        ),
        None,
    )


def traccar_current_positions() -> list[dict]:
    result = traccar_request("positions")
    if not isinstance(result, list):
        raise TraccarAPIError("Traccar /positions returned an unexpected response")
    return [item for item in result if isinstance(item, dict)]


def traccar_device_positions(device_id: int, start: str, end: str) -> list[dict]:
    # Traccar 6.16.0 accepts only deviceId/from/to for this endpoint.
    # Its server-side report.maxPositions setting controls the response cap.
    params = {"deviceId": int(device_id), "from": start, "to": end}
    result = traccar_request(
        "positions",
        params=params,
    )
    if not isinstance(result, list):
        raise TraccarAPIError("Traccar position history returned an unexpected response")
    return [item for item in result if isinstance(item, dict)]


def traccar_positions_for_devices(device_ids: list[int], start: str, end: str) -> list[dict]:
    """Return bounded position history for multiple Traccar devices in one request."""
    normalized_ids = sorted({int(item) for item in device_ids if int(item) > 0})
    if not normalized_ids:
        return []
    # Traccar 6.16.0 /positions accepts only one scalar deviceId.
    # The JSON route report supports a list of deviceId query parameters.
    result = traccar_request(
        "reports/route",
        params={"deviceId": normalized_ids, "from": start, "to": end},
    )
    if not isinstance(result, list):
        raise TraccarAPIError("Traccar position history returned an unexpected response")
    return [item for item in result if isinstance(item, dict)]


def traccar_device_events(device_id: int | list[int], start: str, end: str) -> list[dict]:
    """Return Traccar events for one or more devices in a bounded time range."""
    device_ids = device_id if isinstance(device_id, (list, tuple, set)) else [device_id]
    normalized_ids = [int(item) for item in device_ids]
    if not normalized_ids:
        return []
    result = traccar_request(
        "reports/events",
        params={"deviceId": normalized_ids, "from": start, "to": end},
    )
    if not isinstance(result, list):
        raise TraccarAPIError("Traccar event report returned an unexpected response")
    return [item for item in result if isinstance(item, dict)]
