from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from app.database.pool import DatabaseConnectionPool
from app.traccar.client import TraccarClient

_LOGGER = logging.getLogger(__name__)
_ENDPOINT = "https://api.neshan.org/v3/map-matching"
_MAX_POINTS_PER_REQUEST = 100
_RECENT_WINDOW_MINUTES = 3
_DEFAULT_POLL_SECONDS = 10.0
_HTTP_TIMEOUT_SECONDS = 12.0
_DEFAULT_VALHALLA_API_URL = "http://127.0.0.1:8003"


def _valid_coordinate(latitude: object, longitude: object) -> tuple[float, float] | None:
    try:
        lat, lon = float(latitude), float(longitude)
    except (TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return lat, lon


def _request_matched_points(
    api_key: str,
    points: list[tuple[int, float, float]],
) -> dict[int, tuple[float, float]]:
    """Return Neshan snapped coordinates keyed by index in the supplied route."""
    if len(points) < 2:
        return {}
    payload = {"path": "|".join(f"{lat:.7f},{lon:.7f}" for _, lat, lon in points)}
    request = Request(
        _ENDPOINT,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Api-Key": api_key, "Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=_HTTP_TIMEOUT_SECONDS) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read(500).decode("utf-8", errors="replace")
        raise RuntimeError(f"Neshan map matching returned HTTP {exc.code}: {detail}") from exc
    except (URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Neshan map matching request failed: {exc.__class__.__name__}") from exc

    matched: dict[int, tuple[float, float]] = {}
    for item in result.get("snappedPoints", []):
        try:
            index, location = int(item["originalIndex"]), item["location"]
        except (KeyError, TypeError, ValueError):
            continue
        if not 0 <= index < len(points):
            continue
        if isinstance(location, dict):
            coordinate = _valid_coordinate(location.get("latitude"), location.get("longitude"))
        elif isinstance(location, (list, tuple)) and len(location) >= 2:
            coordinate = _valid_coordinate(location[0], location[1])
        else:
            coordinate = None
        if coordinate is not None:
            matched[index] = coordinate
    return matched




def _request_valhalla_matched_points(
    api_url: str,
    points: list[tuple[int, float, float]],
) -> dict[int, tuple[float | None, float | None, str]]:
    """Return snapped coordinates and point classifications by input index."""
    if len(points) < 2:
        return {}
    payload = {
        "shape": [{"lat": lat, "lon": lon} for _, lat, lon in points],
        "costing": "auto",
        "shape_match": "map_snap",
        "gps_accuracy": 20,
        "search_radius": 50,
        "filters": {
            "attributes": ["matched.point", "matched.type"],
            "action": "include",
        },
    }
    request = Request(
        f"{api_url.rstrip('/')}/trace_attributes",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=_HTTP_TIMEOUT_SECONDS) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read(500).decode("utf-8", errors="replace")
        raise RuntimeError(f"Local map matching returned HTTP {exc.code}: {detail}") from exc
    except (URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Local map matching request failed: {exc.__class__.__name__}") from exc

    matched: dict[int, tuple[float | None, float | None, str]] = {}
    for fallback_index, item in enumerate(result.get("matched_points", [])):
        if not isinstance(item, dict):
            continue
        try:
            index = int(item.get("original_index", fallback_index))
        except (TypeError, ValueError):
            continue
        if not 0 <= index < len(points):
            continue
        point = item.get("point") if isinstance(item.get("point"), dict) else item
        point_type = str(item.get("type") or "matched").strip().lower()
        if point_type == "unmatched":
            matched[index] = (None, None, point_type)
            continue
        coordinate = _valid_coordinate(point.get("lat"), point.get("lon"))
        if coordinate is not None:
            matched[index] = (coordinate[0], coordinate[1], point_type)
    return matched

def active_map_matching_device_ids(
    pool: DatabaseConnectionPool,
    device_ids: set[int] | list[int] | tuple[int, ...] | None = None,
) -> set[int]:
    """Return devices authorized by live sessions and their current customer opt-in."""
    requested_ids = None
    if device_ids is not None:
        requested_ids = sorted({int(value) for value in device_ids if int(value) > 0})
        if not requested_ids:
            return set()
    device_filter = "AND device.id = ANY(%s)" if requested_ids is not None else ""
    with pool.connection() as connection:
        query = f"""
            WITH expired AS (
                DELETE FROM gps.map_matching_watchers
                WHERE expires_at <= statement_timestamp()
                RETURNING session_id
            ),
            latest_assignment AS (
                SELECT DISTINCT ON (assignment.device_id)
                    assignment.device_id,
                    assignment.subscription_id,
                    assignment.start_date,
                    assignment.end_date,
                    assignment.unassigned_at
                FROM public.organizations_subscriptiondevice AS assignment
                WHERE assignment.assigned_at <= statement_timestamp()
                ORDER BY assignment.device_id, assignment.assigned_at DESC, assignment.id DESC
            ),
            current_context AS (
                SELECT (statement_timestamp() AT TIME ZONE 'Asia/Tehran')::date AS today
            )
            SELECT DISTINCT authorized.device_id
            FROM gps.map_matching_watchers AS watcher
            INNER JOIN public.accounts_user AS watcher_user
                ON watcher_user.id = watcher.user_id
            LEFT JOIN public.organizations_branch AS watcher_branch
                ON watcher_branch.id = watcher_user.branch_id
            CROSS JOIN current_context
            CROSS JOIN LATERAL unnest(watcher.device_ids) AS authorized(device_id)
            INNER JOIN public.fleet_device AS device
                ON device.id = authorized.device_id
            INNER JOIN latest_assignment AS assignment
                ON assignment.device_id = device.id
            INNER JOIN public.organizations_subscription AS subscription
                ON subscription.id = assignment.subscription_id
            LEFT JOIN LATERAL (
                SELECT period.organization_id,
                       period.user_id,
                       period.subscription_id,
                       period.branch_id,
                       period.ended_at
                FROM public.fleet_devicecustomeraccessperiod AS period
                WHERE period.device_id = device.id
                  AND period.started_at <= statement_timestamp()
                ORDER BY period.started_at DESC, period.id DESC
                LIMIT 1
            ) AS access_period ON TRUE
            LEFT JOIN public.organizations_organization AS organization
                ON organization.id = subscription.organization_id
            LEFT JOIN public.accounts_user AS personal_user
                ON personal_user.id = subscription.user_id
            WHERE watcher.expires_at > statement_timestamp()
              AND watcher_user.is_active = TRUE
              AND watcher_user.archived_at IS NULL
              AND (
                    watcher_user.role = 'site_admin'
                    OR (
                        subscription.customer_type = 'personal'
                        AND watcher_user.role = 'personal_user'
                        AND subscription.user_id = watcher_user.id
                    )
                    OR (
                        subscription.customer_type = 'organization'
                        AND watcher_user.role = 'main_user'
                        AND watcher_user.organization_id = subscription.organization_id
                        AND access_period.organization_id = subscription.organization_id
                        AND access_period.subscription_id = subscription.id
                        AND (
                            access_period.ended_at IS NULL
                            OR access_period.ended_at >= statement_timestamp()
                        )
                    )
                    OR (
                        subscription.customer_type = 'organization'
                        AND watcher_user.role = 'branch_manager'
                        AND watcher_branch.organization_id = subscription.organization_id
                        AND watcher_branch.status = 'active'
                        AND (
                            watcher_user.organization_id IS NULL
                            OR watcher_user.organization_id = subscription.organization_id
                        )
                        AND access_period.organization_id = subscription.organization_id
                        AND access_period.subscription_id = subscription.id
                        AND access_period.branch_id = watcher_user.branch_id
                        AND (
                            access_period.ended_at IS NULL
                            OR access_period.ended_at >= statement_timestamp()
                        )
                    )
              )
              AND device.is_archived = FALSE
              {device_filter}
              AND assignment.unassigned_at IS NULL
              AND assignment.start_date <= current_context.today
              AND assignment.end_date >= current_context.today
              AND subscription.status = 'active'
              AND subscription.start_date <= current_context.today
              AND subscription.end_date >= current_context.today
              AND (
                    (
                        subscription.customer_type = 'organization'
                        AND organization.status = 'active'
                        AND organization.map_matching_enabled = TRUE
                    )
                    OR
                    (
                        subscription.customer_type = 'personal'
                        AND personal_user.map_matching_enabled = TRUE
                        AND personal_user.is_active = TRUE
                        AND personal_user.archived_at IS NULL
                    )
              )
        """
        rows = (
            connection.execute(query, (requested_ids,)).fetchall()
            if requested_ids is not None
            else connection.execute(query).fetchall()
        )
    return {int(row[0]) for row in rows if row and row[0] is not None}


def _lock_and_validate_map_matching_device(connection, device_id: int) -> bool:
    """Serialize persistence with customer permission revocation and reassignment.

    Lock order follows the backend's contract mutation path: current customer
    first, then device. Re-read the owner after acquiring the device lock so a
    concurrent transfer to another customer fails closed rather than persisting
    under a stale tenant lock. The final watcher check and inserts share this
    transaction with both locks.
    """
    owner_query = """
        SELECT subscription.customer_type,
               subscription.organization_id,
               subscription.user_id
        FROM public.organizations_subscriptiondevice AS assignment
        INNER JOIN public.organizations_subscription AS subscription
            ON subscription.id = assignment.subscription_id
        WHERE assignment.device_id = %s
          AND assignment.assigned_at <= statement_timestamp()
        ORDER BY assignment.assigned_at DESC, assignment.id DESC
        LIMIT 1
    """
    current_owner = connection.execute(owner_query, (device_id,)).fetchone()
    if not current_owner:
        return False

    customer_type, organization_id, personal_user_id = current_owner
    if customer_type == "organization" and organization_id is not None:
        customer = connection.execute(
            """
            SELECT id
            FROM public.organizations_organization
            WHERE id = %s
            FOR UPDATE
            """,
            (organization_id,),
        ).fetchone()
    elif customer_type == "personal" and personal_user_id is not None:
        customer = connection.execute(
            """
            SELECT id
            FROM public.accounts_user
            WHERE id = %s
            FOR UPDATE
            """,
            (personal_user_id,),
        ).fetchone()
    else:
        return False
    if not customer:
        return False

    device = connection.execute(
        """
        SELECT id
        FROM public.fleet_device
        WHERE id = %s AND is_archived = FALSE
        FOR UPDATE
        """,
        (device_id,),
    ).fetchone()
    if not device:
        return False

    # SubscriptionDevice writes lock the device row. Re-read after acquiring
    # that lock and refuse this batch if the current tenant changed meanwhile.
    locked_owner = connection.execute(owner_query, (device_id,)).fetchone()
    if locked_owner != current_owner:
        return False

    authorized_watcher = connection.execute(
        """
        WITH latest_assignment AS (
            SELECT DISTINCT ON (assignment.device_id)
                assignment.device_id,
                assignment.subscription_id,
                assignment.start_date,
                assignment.end_date,
                assignment.unassigned_at
            FROM public.organizations_subscriptiondevice AS assignment
            WHERE assignment.assigned_at <= statement_timestamp()
            ORDER BY assignment.device_id, assignment.assigned_at DESC, assignment.id DESC
        ),
        current_context AS (
            SELECT (statement_timestamp() AT TIME ZONE 'Asia/Tehran')::date AS today
        )
        SELECT watcher.session_id
        FROM gps.map_matching_watchers AS watcher
        INNER JOIN public.accounts_user AS watcher_user
            ON watcher_user.id = watcher.user_id
        LEFT JOIN public.organizations_branch AS watcher_branch
            ON watcher_branch.id = watcher_user.branch_id
        CROSS JOIN current_context
        CROSS JOIN LATERAL unnest(watcher.device_ids) AS authorized(device_id)
        INNER JOIN public.fleet_device AS device
            ON device.id = authorized.device_id
        INNER JOIN latest_assignment AS assignment
            ON assignment.device_id = device.id
        INNER JOIN public.organizations_subscription AS subscription
            ON subscription.id = assignment.subscription_id
        LEFT JOIN LATERAL (
            SELECT period.organization_id,
                   period.user_id,
                   period.subscription_id,
                   period.branch_id,
                   period.ended_at
            FROM public.fleet_devicecustomeraccessperiod AS period
            WHERE period.device_id = device.id
              AND period.started_at <= statement_timestamp()
            ORDER BY period.started_at DESC, period.id DESC
            LIMIT 1
        ) AS access_period ON TRUE
        LEFT JOIN public.organizations_organization AS organization
            ON organization.id = subscription.organization_id
        LEFT JOIN public.accounts_user AS personal_user
            ON personal_user.id = subscription.user_id
        WHERE authorized.device_id = %s
          AND watcher.expires_at > statement_timestamp()
          AND watcher_user.is_active = TRUE
          AND watcher_user.archived_at IS NULL
          AND (
                watcher_user.role = 'site_admin'
                OR (
                    subscription.customer_type = 'personal'
                    AND watcher_user.role = 'personal_user'
                    AND subscription.user_id = watcher_user.id
                )
                OR (
                    subscription.customer_type = 'organization'
                    AND watcher_user.role = 'main_user'
                    AND watcher_user.organization_id = subscription.organization_id
                    AND access_period.organization_id = subscription.organization_id
                    AND access_period.subscription_id = subscription.id
                    AND (
                        access_period.ended_at IS NULL
                        OR access_period.ended_at >= statement_timestamp()
                    )
                )
                OR (
                    subscription.customer_type = 'organization'
                    AND watcher_user.role = 'branch_manager'
                    AND watcher_branch.organization_id = subscription.organization_id
                    AND watcher_branch.status = 'active'
                    AND (
                        watcher_user.organization_id IS NULL
                        OR watcher_user.organization_id = subscription.organization_id
                    )
                    AND access_period.organization_id = subscription.organization_id
                    AND access_period.subscription_id = subscription.id
                    AND access_period.branch_id = watcher_user.branch_id
                    AND (
                        access_period.ended_at IS NULL
                        OR access_period.ended_at >= statement_timestamp()
                    )
                )
          )
          AND device.is_archived = FALSE
          AND assignment.unassigned_at IS NULL
          AND assignment.start_date <= current_context.today
          AND assignment.end_date >= current_context.today
          AND subscription.status = 'active'
          AND subscription.start_date <= current_context.today
          AND subscription.end_date >= current_context.today
          AND (
                (
                    subscription.customer_type = 'organization'
                    AND organization.status = 'active'
                    AND organization.map_matching_enabled = TRUE
                )
                OR
                (
                    subscription.customer_type = 'personal'
                    AND personal_user.map_matching_enabled = TRUE
                    AND personal_user.is_active = TRUE
                    AND personal_user.archived_at IS NULL
                )
          )
        ORDER BY watcher.updated_at DESC, watcher.session_id
        LIMIT 1
        FOR UPDATE OF watcher
        """,
        (device_id,),
    ).fetchone()
    return bool(authorized_watcher)


def _parse_position_time(position: dict) -> datetime | None:
    # The persisted field is device_time: prefer the GPS fix clock, not the
    # server receipt clock. Receipt time remains available separately in Traccar.
    for key in ("fixTime", "deviceTime", "serverTime"):
        value = position.get(key)
        if not isinstance(value, str) or not value:
            continue
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
        except ValueError:
            continue
    return None


def process_pending_map_matches(
    pool: DatabaseConnectionPool,
    api_key: str | None,
    traccar_client: TraccarClient,
    device_ids: set[int] | list[int] | tuple[int, ...] | None = None,
    *,
    valhalla_shadow_enabled: bool = False,
    valhalla_operational_enabled: bool = False,
    valhalla_api_url: str = _DEFAULT_VALHALLA_API_URL,
    unmatched_position_cache: set[tuple[int, int]] | None = None,
) -> int:
    """Match authorized positions, caching explicit unmatched outcomes in memory.

    The cache is scoped to the worker lifetime, keyed by SANA device and Traccar
    position. It is never persisted; another device is evaluated independently.
    """
    if unmatched_position_cache is None:
        unmatched_position_cache = set()
    if not api_key and not valhalla_shadow_enabled and not valhalla_operational_enabled:
        return 0
    allowed_ids = sorted({int(value) for value in (device_ids or []) if int(value) > 0})
    if not allowed_ids:
        return 0
    allowed_ids = sorted(active_map_matching_device_ids(pool, device_ids=allowed_ids))
    if not allowed_ids:
        return 0
    with pool.connection() as connection:
        devices = connection.execute(
            """
            SELECT id, imei FROM public.fleet_device
            WHERE id = ANY(%s)
              AND is_archived = FALSE
              AND imei IS NOT NULL
              AND btrim(imei) <> ''
            """,
            (allowed_ids,),
        ).fetchall()
    if not devices:
        return 0

    traccar_devices = traccar_client.list_devices()
    by_unique_id = {
        str(item.get("uniqueId") or "").strip(): int(item["id"])
        for item in traccar_devices
        if item.get("id") is not None and str(item.get("uniqueId") or "").strip()
    }
    now = datetime.now(timezone.utc)
    start = now - timedelta(minutes=_RECENT_WINDOW_MINUTES)
    saved = 0
    shadow_saved = 0

    for sana_device_id, imei in devices:
        traccar_device_id = by_unique_id.get(str(imei).strip())
        if traccar_device_id is None:
            continue
        try:
            positions = traccar_client.list_positions(
                traccar_device_id,
                start.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
                now.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            )
        except Exception:
            _LOGGER.exception("Could not fetch recent Traccar positions for device_id=%s", sana_device_id)
            continue

        valid = []
        for position in positions:
            try:
                position_id = int(position["id"])
            except (KeyError, TypeError, ValueError):
                continue
            if position.get("valid") is False:
                continue
            coordinate = _valid_coordinate(position.get("latitude"), position.get("longitude"))
            device_time = _parse_position_time(position)
            if coordinate is None or device_time is None:
                continue
            valid.append((position_id, device_time, coordinate[0], coordinate[1]))
        valid.sort(key=lambda point: (point[1], point[0]))
        current_position_ids = {point[0] for point in valid}
        unmatched_position_cache.difference_update(
            (cached_device_id, cached_position_id)
            for cached_device_id, cached_position_id in tuple(unmatched_position_cache)
            if cached_device_id == int(sana_device_id)
            and cached_position_id not in current_position_ids
        )
        if len(valid) < 2:
            continue

        position_ids = [point[0] for point in valid]
        matched_ids: set[int] = set()
        shadow_ids: set[int] = set()
        with pool.connection() as connection:
            if api_key or valhalla_operational_enabled:
                rows = connection.execute(
                    "SELECT traccar_position_id FROM gps.map_matched_position WHERE traccar_position_id = ANY(%s)",
                    (position_ids,),
                ).fetchall()
                matched_ids = {int(row[0]) for row in rows}
            if valhalla_shadow_enabled:
                rows = connection.execute(
                    """
                    SELECT traccar_position_id
                    FROM gps.map_matching_shadow_result
                    WHERE traccar_position_id = ANY(%s)
                      AND match_provider = 'valhalla'
                    """,
                    (position_ids,),
                ).fetchall()
                shadow_ids = {int(row[0]) for row in rows}

        unmatched_ids = {
            position_id
            for cached_device_id, position_id in unmatched_position_cache
            if cached_device_id == int(sana_device_id)
        }
        pending_indices = [
            index for index, point in enumerate(valid)
            if point[0] not in unmatched_ids and (
                (
                    ((bool(api_key) and not valhalla_operational_enabled) or valhalla_operational_enabled)
                    and point[0] not in matched_ids
                ) or (
                    valhalla_shadow_enabled and point[0] not in shadow_ids
                )
            )
        ]
        if not pending_indices:
            continue

        first_new, last_new = pending_indices[0], pending_indices[-1]
        request_start, request_end = first_new, last_new
        neshan_anchor_available = True
        if first_new == last_new:
            matched_anchor_ids = matched_ids | shadow_ids
            anchor_index = None
            if first_new > 0 and valid[first_new - 1][0] in matched_anchor_ids:
                anchor_index = first_new - 1
                request_start = anchor_index
            elif last_new + 1 < len(valid) and valid[last_new + 1][0] in matched_anchor_ids:
                anchor_index = last_new + 1
                request_end = anchor_index
            elif valhalla_shadow_enabled or valhalla_operational_enabled:
                # Use a raw neighbor as an anchor only if it was not classified unmatched.
                if first_new > 0 and valid[first_new - 1][0] not in unmatched_ids:
                    anchor_index = first_new - 1
                    request_start = anchor_index
                elif last_new + 1 < len(valid) and valid[last_new + 1][0] not in unmatched_ids:
                    anchor_index = last_new + 1
                    request_end = anchor_index
            if anchor_index is None:
                continue
            neshan_anchor_available = valid[anchor_index][0] in matched_ids

        # Do not bridge a cached unmatched point by joining positions on
        # either side into one Valhalla trace. Process only the contiguous run
        # before the next cached unmatched position; later runs are picked up
        # on the next worker poll.
        next_unmatched_index = next(
            (
                index for index in range(first_new + 1, request_end + 1)
                if valid[index][0] in unmatched_ids
            ),
            None,
        )
        if next_unmatched_index is not None:
            request_end = next_unmatched_index - 1
        request_metadata = valid[request_start:request_end + 1]
        chunk_start = 0
        while chunk_start < len(request_metadata):
            slice_start = 0 if chunk_start == 0 else chunk_start - 1
            slice_end = min(slice_start + _MAX_POINTS_PER_REQUEST, len(request_metadata))
            chunk_metadata = request_metadata[slice_start:slice_end]
            if len(chunk_metadata) < 2:
                break
            chunk_points = [(point[0], point[2], point[3]) for point in chunk_metadata]

            needs_neshan = bool(api_key) and not valhalla_operational_enabled and any(point[0] not in matched_ids for point in chunk_metadata)
            if first_new == last_new and not neshan_anchor_available:
                needs_neshan = False
            valhalla_pending_ids = matched_ids if valhalla_operational_enabled else shadow_ids
            needs_valhalla = (valhalla_shadow_enabled or valhalla_operational_enabled) and any(
                point[0] not in valhalla_pending_ids
                and (int(sana_device_id), point[0]) not in unmatched_position_cache
                for point in chunk_metadata
            )
            if not needs_neshan and not needs_valhalla:
                chunk_start = slice_end
                continue

            neshan_matches: dict[int, tuple[float, float]] = {}
            valhalla_matches: dict[int, tuple[float | None, float | None, str]] = {}
            if needs_neshan and api_key:
                if sana_device_id not in active_map_matching_device_ids(
                    pool, device_ids={sana_device_id}
                ):
                    break
                try:
                    neshan_matches = _request_matched_points(api_key, chunk_points)
                except Exception:
                    _LOGGER.exception("Neshan map matching failed for SANA device_id=%s", sana_device_id)
            if needs_valhalla:
                if sana_device_id not in active_map_matching_device_ids(
                    pool, device_ids={sana_device_id}
                ):
                    break
                try:
                    valhalla_matches = _request_valhalla_matched_points(valhalla_api_url, chunk_points)
                except Exception:
                    _LOGGER.exception("Local map matching failed for SANA device_id=%s", sana_device_id)

            if neshan_matches:
                neshan_authorized = True
                try:
                    # Keep operational persistence in its own transaction. A
                    # shadow-storage failure must never roll back live Neshan rows.
                    with pool.connection() as connection:
                        with connection.transaction():
                            if not _lock_and_validate_map_matching_device(connection, sana_device_id):
                                neshan_authorized = False
                            else:
                                for index, (latitude, longitude) in neshan_matches.items():
                                    position_id, device_time, _, _ = chunk_metadata[index]
                                    if position_id in matched_ids:
                                        continue
                                    connection.execute(
                                        """
                                        INSERT INTO gps.map_matched_position
                                            (traccar_position_id, traccar_device_id, device_id, device_time,
                                             matched_latitude, matched_longitude, matched_geom, match_provider, matched_at)
                                        VALUES (%s, %s, %s, %s, %s, %s,
                                                ST_SetSRID(ST_MakePoint(%s::double precision, %s::double precision), 4326),
                                                'neshan', statement_timestamp())
                                        ON CONFLICT (traccar_position_id) DO NOTHING
                                        """,
                                        (position_id, traccar_device_id, sana_device_id, device_time,
                                         latitude, longitude, longitude, latitude),
                                    )
                                    matched_ids.add(position_id)
                                    saved += 1
                except Exception:
                    _LOGGER.exception(
                        "Neshan map matching persistence failed for SANA device_id=%s",
                        sana_device_id,
                    )
                if not neshan_authorized:
                    break

            if valhalla_matches and valhalla_operational_enabled:
                # Cache only explicit unmatched outcomes. Transport errors and
                # omitted/malformed result entries remain eligible for retry.
                unmatched_position_cache.update(
                    (int(sana_device_id), chunk_metadata[index][0])
                    for index, (_latitude, _longitude, match_type) in valhalla_matches.items()
                    if match_type == "unmatched" and 0 <= index < len(chunk_metadata)
                )
                operational_authorized = True
                try:
                    with pool.connection() as connection:
                        with connection.transaction():
                            if not _lock_and_validate_map_matching_device(connection, sana_device_id):
                                operational_authorized = False
                            else:
                                for index, (latitude, longitude, match_type) in valhalla_matches.items():
                                    position_id, device_time, _, _ = chunk_metadata[index]
                                    if position_id in matched_ids or latitude is None or longitude is None:
                                        continue
                                    if match_type not in {"matched", "interpolated"}:
                                        continue
                                    connection.execute(
                                        """
                                        INSERT INTO gps.map_matched_position
                                            (traccar_position_id, traccar_device_id, device_id, device_time,
                                             matched_latitude, matched_longitude, matched_geom, match_provider, matched_at)
                                        VALUES (%s, %s, %s, %s, %s, %s,
                                                ST_SetSRID(ST_MakePoint(%s::double precision, %s::double precision), 4326),
                                                'valhalla', statement_timestamp())
                                        ON CONFLICT (traccar_position_id) DO NOTHING
                                        """,
                                        (position_id, traccar_device_id, sana_device_id, device_time,
                                         latitude, longitude, longitude, latitude),
                                    )
                                    matched_ids.add(position_id)
                                    saved += 1
                except Exception:
                    _LOGGER.exception(
                        "Operational map matching persistence failed for SANA device_id=%s",
                        sana_device_id,
                    )
                if not operational_authorized:
                    break

            if valhalla_matches and valhalla_shadow_enabled:
                shadow_authorized = True
                try:
                    # Shadow writes use a separate connection/transaction and
                    # repeat the authorization check immediately before storage.
                    with pool.connection() as connection:
                        with connection.transaction():
                            if not _lock_and_validate_map_matching_device(connection, sana_device_id):
                                shadow_authorized = False
                            else:
                                for index, (latitude, longitude, match_type) in valhalla_matches.items():
                                    position_id, device_time, _, _ = chunk_metadata[index]
                                    if position_id in shadow_ids:
                                        continue
                                    connection.execute(
                                        """
                                        INSERT INTO gps.map_matching_shadow_result
                                            (traccar_position_id, traccar_device_id, device_id, device_time,
                                             matched_latitude, matched_longitude, matched_geom,
                                             match_provider, match_type, matched_at)
                                        VALUES (%s, %s, %s, %s, %s, %s,
                                                CASE
                                                    WHEN %s::double precision IS NULL OR %s::double precision IS NULL
                                                    THEN NULL
                                                    ELSE ST_SetSRID(ST_MakePoint(%s::double precision, %s::double precision), 4326)
                                                END,
                                                'valhalla', %s, statement_timestamp())
                                        ON CONFLICT (traccar_position_id, match_provider) DO NOTHING
                                        """,
                                        (position_id, traccar_device_id, sana_device_id, device_time,
                                         latitude, longitude, latitude, longitude, longitude, latitude, match_type),
                                    )
                                    shadow_ids.add(position_id)
                                    shadow_saved += 1
                except Exception:
                    _LOGGER.exception(
                        "Shadow map matching persistence failed for SANA device_id=%s",
                        sana_device_id,
                    )
                if not shadow_authorized:
                    break

            chunk_start = slice_end

    if saved:
        _LOGGER.info("Saved %d operational map match(es)", saved)
    if shadow_saved:
        _LOGGER.info("Saved %d shadow map match(es)", shadow_saved)
    return saved


async def run_map_matching_worker(
    shutdown_event: asyncio.Event,
    pool: DatabaseConnectionPool,
    api_key: str | None,
    traccar_client: TraccarClient | None,
    poll_seconds: float = _DEFAULT_POLL_SECONDS,
    *,
    valhalla_shadow_enabled: bool = False,
    valhalla_operational_enabled: bool = False,
    valhalla_api_url: str = _DEFAULT_VALHALLA_API_URL,
) -> None:
    """Poll active authorized map watchers and run the operational matcher."""
    if not api_key and not valhalla_shadow_enabled and not valhalla_operational_enabled:
        _LOGGER.info("Map matching disabled: no operational matcher is configured")
        return
    if traccar_client is None:
        _LOGGER.warning("Map matching disabled: Traccar API credentials are not configured")
        return

    # In-memory only: explicit unmatched outcomes are forgotten on worker restart.
    unmatched_position_cache: set[tuple[int, int]] = set()
    while not shutdown_event.is_set():
        started = time.monotonic()
        work_task = None
        try:
            authorized_device_ids = await asyncio.to_thread(active_map_matching_device_ids, pool)
            if not authorized_device_ids:
                _LOGGER.debug("Skipping Traccar map-matching polling: no active authorized map devices")
            else:
                work_task = asyncio.create_task(
                    asyncio.to_thread(
                        process_pending_map_matches,
                        pool,
                        api_key,
                        traccar_client,
                        authorized_device_ids,
                        valhalla_shadow_enabled=valhalla_shadow_enabled,
                        valhalla_operational_enabled=valhalla_operational_enabled,
                        valhalla_api_url=valhalla_api_url,
                        unmatched_position_cache=unmatched_position_cache,
                    ),
                    name="sana-map-matching-scan",
                )
                await asyncio.shield(work_task)
        except asyncio.CancelledError:
            try:
                if work_task is not None:
                    await work_task
            finally:
                raise
        except Exception:
            _LOGGER.exception("Traccar map-matching scan failed")
        delay = max(0.0, poll_seconds - (time.monotonic() - started))
        try:
            await asyncio.wait_for(shutdown_event.wait(), timeout=delay)
        except asyncio.TimeoutError:
            pass
