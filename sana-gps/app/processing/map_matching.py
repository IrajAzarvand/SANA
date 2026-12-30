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
                WHERE expires_at <= CURRENT_TIMESTAMP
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
                WHERE assignment.assigned_at <= CURRENT_TIMESTAMP
                ORDER BY assignment.device_id, assignment.assigned_at DESC, assignment.id DESC
            ),
            latest_access_period AS (
                SELECT DISTINCT ON (period.device_id)
                    period.device_id,
                    period.organization_id,
                    period.user_id,
                    period.subscription_id,
                    period.branch_id,
                    period.ended_at
                FROM public.fleet_devicecustomeraccessperiod AS period
                WHERE period.started_at <= CURRENT_TIMESTAMP
                ORDER BY period.device_id, period.started_at DESC, period.id DESC
            ),
            current_context AS (
                SELECT (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Tehran')::date AS today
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
            LEFT JOIN latest_access_period AS access_period
                ON access_period.device_id = device.id
            LEFT JOIN public.organizations_organization AS organization
                ON organization.id = subscription.organization_id
            LEFT JOIN public.accounts_user AS personal_user
                ON personal_user.id = subscription.user_id
            WHERE watcher.expires_at > CURRENT_TIMESTAMP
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
                            OR access_period.ended_at >= CURRENT_TIMESTAMP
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
                            OR access_period.ended_at >= CURRENT_TIMESTAMP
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
          AND assignment.assigned_at <= CURRENT_TIMESTAMP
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
            WHERE assignment.assigned_at <= CURRENT_TIMESTAMP
            ORDER BY assignment.device_id, assignment.assigned_at DESC, assignment.id DESC
        ),
        latest_access_period AS (
            SELECT DISTINCT ON (period.device_id)
                period.device_id,
                period.organization_id,
                period.user_id,
                period.subscription_id,
                period.branch_id,
                period.ended_at
            FROM public.fleet_devicecustomeraccessperiod AS period
            WHERE period.started_at <= CURRENT_TIMESTAMP
            ORDER BY period.device_id, period.started_at DESC, period.id DESC
        ),
        current_context AS (
            SELECT (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Tehran')::date AS today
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
        LEFT JOIN latest_access_period AS access_period
            ON access_period.device_id = device.id
        LEFT JOIN public.organizations_organization AS organization
            ON organization.id = subscription.organization_id
        LEFT JOIN public.accounts_user AS personal_user
            ON personal_user.id = subscription.user_id
        WHERE authorized.device_id = %s
          AND watcher.expires_at > CURRENT_TIMESTAMP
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
                        OR access_period.ended_at >= CURRENT_TIMESTAMP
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
                        OR access_period.ended_at >= CURRENT_TIMESTAMP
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
    api_key: str,
    traccar_client: TraccarClient,
    device_ids: set[int] | list[int] | tuple[int, ...] | None = None,
) -> int:
    """Fetch only currently authorized devices and persist Neshan's snapped coordinates."""
    allowed_ids = sorted({int(value) for value in (device_ids or []) if int(value) > 0})
    if not allowed_ids:
        return 0
    # Re-check at processing time; a watcher or customer permission may have
    # been revoked after the worker's polling query selected these IDs.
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

    for sana_device_id, imei in devices:
        traccar_device_id = by_unique_id.get(str(imei).strip())
        if traccar_device_id is None:
            continue
        try:
            # Traccar 6.16.0 /positions accepts one deviceId per request.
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
        if len(valid) < 2:
            continue

        position_ids = [point[0] for point in valid]
        with pool.connection() as connection:
            rows = connection.execute(
                "SELECT traccar_position_id FROM gps.map_matched_position WHERE traccar_position_id = ANY(%s)",
                (position_ids,),
            ).fetchall()
        matched_ids = {int(row[0]) for row in rows}
        unmatched_indices = [
            index for index, point in enumerate(valid)
            if point[0] not in matched_ids
        ]
        if not unmatched_indices:
            continue

        # Avoid resending the full rolling three-minute window on every poll.
        # Keep the latest matched point before the first new point as an anchor,
        # plus every point through the newest unmatched point so the route remains
        # continuous when already-matched points occur between new positions.
        first_new = unmatched_indices[0]
        last_new = unmatched_indices[-1]
        request_start = first_new
        request_end = last_new
        if first_new == last_new:
            if first_new > 0 and valid[first_new - 1][0] in matched_ids:
                request_start = first_new - 1
            elif last_new + 1 < len(valid) and valid[last_new + 1][0] in matched_ids:
                request_end = last_new + 1
            else:
                continue
        request_indices = list(range(request_start, request_end + 1))

        request_metadata = [valid[index] for index in request_indices]
        # Neshan accepts at most 100 points per path. Process the entire pending
        # route in overlapping chunks so high-frequency devices do not silently
        # lose older unmatched points from the rolling time window.
        chunk_start = 0
        while chunk_start < len(request_metadata):
            slice_start = 0 if chunk_start == 0 else chunk_start - 1
            slice_end = min(slice_start + _MAX_POINTS_PER_REQUEST, len(request_metadata))
            chunk_metadata = request_metadata[slice_start:slice_end]
            if len(chunk_metadata) < 2:
                break
            chunk_points = [
                (point[0], point[2], point[3]) for point in chunk_metadata
            ]
            if sana_device_id not in active_map_matching_device_ids(
                pool, device_ids={sana_device_id}
            ):
                break
            try:
                matches = _request_matched_points(api_key, chunk_points)
            except Exception:
                _LOGGER.exception("Neshan map matching failed for SANA device_id=%s", sana_device_id)
                break

            if matches:
                with pool.connection() as connection:
                    with connection.transaction():
                        # Lock and re-check the device's current customer and a
                        # matching live watcher after the external request. The
                        # customer row lock serializes this with permission
                        # revocation; the device lock serializes reassignment.
                        if not _lock_and_validate_map_matching_device(
                            connection, sana_device_id
                        ):
                            break
                        for index, (latitude, longitude) in matches.items():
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
                                        'neshan', CURRENT_TIMESTAMP)
                                ON CONFLICT (traccar_position_id) DO NOTHING
                                """,
                                (position_id, traccar_device_id, sana_device_id, device_time,
                                 latitude, longitude, longitude, latitude),
                            )
                            matched_ids.add(position_id)
                            saved += 1

            chunk_start = slice_end

    if saved:
        _LOGGER.info("Saved %d Traccar-linked Neshan map match(es)", saved)
    return saved


async def run_map_matching_worker(
    shutdown_event: asyncio.Event,
    pool: DatabaseConnectionPool,
    api_key: str | None,
    traccar_client: TraccarClient | None,
    poll_seconds: float = _DEFAULT_POLL_SECONDS,
) -> None:
    """Poll Traccar only while a map is open; never persist Traccar's raw telemetry."""
    if not api_key:
        _LOGGER.info("Neshan map matching disabled: NESHAN_MAP_MATCHING_API_KEY is not set")
        return
    if traccar_client is None:
        _LOGGER.warning("Neshan map matching disabled: Traccar API credentials are not configured")
        return

    while not shutdown_event.is_set():
        started = time.monotonic()
        work_task = None
        try:
            authorized_device_ids = await asyncio.to_thread(active_map_matching_device_ids, pool)
            if not authorized_device_ids:
                _LOGGER.debug("Skipping Traccar/Neshan polling: no active authorized map devices")
            else:
                work_task = asyncio.create_task(
                    asyncio.to_thread(
                        process_pending_map_matches,
                        pool,
                        api_key,
                        traccar_client,
                        authorized_device_ids,
                    ),
                    name="sana-neshan-map-matching-scan",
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
