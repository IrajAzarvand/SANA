# GPS data ownership: Traccar is authoritative

## Runtime flow

1. GPS devices send their supported protocol directly to Traccar.
2. SANA registers/authorizes devices in its own fleet domain and periodically reconciles registered IMEIs with Traccar devices.
3. SANA's live-map and history APIs read positions from Traccar REST API and apply SANA's own authorization rules.
4. When an authenticated map session has a valid heartbeat in `gps.map_matching_watchers`, the GPS worker polls recent Traccar positions and runs Valhalla as the operational matcher when `SANA_GPS_VALHALLA_OPERATIONAL_ENABLED=true`. The optional comparison mode is separate and is not enabled during operational use.
5. Operational snapped coordinates remain in `gps.map_matched_position`. Shadow results are stored separately in `gps.map_matching_shadow_result`, keyed by Traccar position and internal matcher identifier; shadow results never replace operational coordinates.
6. Valhalla connects only to a loopback HTTP endpoint (`SANA_GPS_VALHALLA_API_URL`, default `http://127.0.0.1:8003`). Operational mode does not require the former external matcher credentials. Shadow mode remains disabled and is mutually exclusive with operational mode.
7. Watcher and customer permissions are rechecked before each external matching request and again before persistence. Without an active authorized watcher, the worker skips matching. Matcher identity is internal diagnostic data and is not returned by device APIs or shown in the panel.
8. Traccar position Webhook delivery to SANA is not part of the active architecture; no SANA position-webhook receiver is deployed in the current code.

## Live-map delayed playout

The live panel requests `/api/devices/map-positions/?playout=1`. Its marker timeline uses a 12-second delay based on Traccar's GPS fix timestamp (not HTTP receipt time or the device's wall clock). For devices whose newest fix is newer than the playout cutoff, Django makes one bounded bulk Traccar history request for the authorized Traccar device IDs and selects the newest fix at or before that cutoff. The batch uses Traccar 6.16.0's multi-device JSON `/reports/route` endpoint; `/positions` is not treated as accepting a device-ID array.

For the selected delayed fix, the panel uses the stored successful road-matched coordinate when one exists in `gps.map_matched_position`; otherwise it uses that exact fix's raw Traccar coordinates. It never substitutes a newer raw point to bypass the delay. If no safe historical point is available yet, the API marks the playout as pending and the client retains its last displayed marker position.

When the newest received fix has entered the playout window and no newer fix exists, the marker remains at that last real position. Invalid GPS fixes do not displace the last valid displayed point. No extrapolation or synthetic movement is generated. Connection status and last server receipt time continue to come from Traccar's newest snapshot, while marker coordinates, device fix time, and matching status describe the delayed point being displayed.

The independent road overlay is limited to matched points at or before the exact timestamp of the currently displayed fix (the client passes that timestamp to the route endpoint). If the current fix is unmatched, the road line ends at the last matched point while the marker continues on raw GPS. The map-matching worker remains watcher-gated and continues to poll recent Traccar positions on its five-second scan interval, giving the display buffer multiple opportunities to obtain a match. This is not treated as a guarantee: if a match is not ready when the fix reaches the playout cutoff, the marker uses that fix's raw GPS coordinates. This behavior adds no raw telemetry table, no migration, and no new GPS source of truth.

## Deliberately removed from the fresh SANA schema

- `gps.raw_packet`
- `gps.location_history`
- `gps.current_state`
- `gps.traccar_unknown_device`
- `public.fleet_gpstelemetry`
- `public.fleet_unknowngpsdata`
- Legacy event/trip/geofence GPS tables that depended on duplicate telemetry

The legacy SQL files remain in the repository for historical context. `scripts/reset_sana_db.sh` rebuilds the database and then applies the current Traccar-authoritative GPS schema SQL. For databases upgraded in place, `fleet.0027_remove_legacy_gps_storage` removes the obsolete GPS tables/functions and the old `public.fleet_gpstelemetry` / `public.fleet_unknowngpsdata` tables. It deliberately preserves `gps.map_matched_position` and `gps.map_matching_watchers`. The later `fleet.0031_valhalla_shadow_results` migration adds a separate comparison table without changing existing match rows. Historical matches are retained; newly matched positions are written by Valhalla.

## Backend environment

The Django backend needs read-only Traccar API credentials for live-map and report-history requests. Configure these in the environment file used by the `sana-backend` systemd service:

- `TRACCAR_API_URL=http://127.0.0.1:8082/api`
- `TRACCAR_API_USERNAME=...`
- `TRACCAR_API_PASSWORD=...`

The GPS worker uses `SANA_GPS_TRACCAR_API_URL`, `SANA_GPS_TRACCAR_API_USERNAME`, and `SANA_GPS_TRACCAR_API_PASSWORD` from its own service environment. Do not commit credentials.

## Operational note

Legacy protocol handlers remain only as decoder/test code; the production GPS runtime does not instantiate them, and the former telemetry repository now refuses raw writes. The unknown-device queue likewise refuses to store payloads. The SANA GPS service no longer binds the legacy SANA TCP/UDP ports and no longer accepts position webhooks. Remove any Traccar-side webhook/forwarder that POSTs positions to SANA, otherwise it will send requests to a retired endpoint. Device protocol ports and forwarding must point to Traccar. Do not remove or change Traccar's listener configuration as part of a SANA database reset.
