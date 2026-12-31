from __future__ import annotations

import os

import psycopg
import pytest


DSN = os.getenv("SANA_GPS_TEST_DSN")
pytestmark = pytest.mark.skipif(
    not DSN,
    reason="integration test requires an explicit SANA_GPS_TEST_DSN",
)


def test_postgres_schema_keeps_only_matched_positions_and_map_watchers():
    assert DSN
    required = {
        "gps.map_matched_position",
        "gps.map_matching_watchers",
        "gps.map_matching_shadow_result",
        "public.fleet_device",
        "public.fleet_devicemodel",
    }
    forbidden = {
        "gps.raw_packet",
        "gps.location_history",
        "gps.current_state",
        "gps.event",
        "gps.trip",
        "gps.geofence",
        "gps.geofence_version",
        "gps.geofence_assignment",
        "gps.vehicle_geofence_state",
        "gps.traccar_unknown_device",
        "public.fleet_gpstelemetry",
        "public.fleet_unknowngpsdata",
    }
    with psycopg.connect(DSN) as connection:
        all_tables = required | forbidden
        result = connection.execute(
            """
            SELECT table_name, to_regclass(table_name)
            FROM unnest(%s::text[]) AS t(table_name)
            """,
            (sorted(all_tables),),
        ).fetchall()
    actual = {name: resolved for name, resolved in result}
    for table in required:
        assert actual[table] is not None, f"required table missing: {table}"
    for table in forbidden:
        assert actual[table] is None, f"obsolete raw GPS table still exists: {table}"

def test_legacy_gps_migration_cleanup_drops_old_objects_and_preserves_active_tables():
    """Exercise the exact SQL embedded in fleet.0027 against PostgreSQL."""
    assert DSN
    import ast
    from pathlib import Path

    migration_path = (
        Path(__file__).resolve().parents[2]
        / "sana-backend"
        / "fleet"
        / "migrations"
        / "0027_remove_legacy_gps_storage.py"
    )
    migration_ast = ast.parse(migration_path.read_text(encoding="utf-8"))
    cleanup_assignment = next(
        node for node in migration_ast.body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name)
            and target.id == "LEGACY_GPS_SCHEMA_CLEANUP_SQL"
            for target in node.targets
        )
    )
    cleanup_sql = ast.literal_eval(cleanup_assignment.value)

    legacy_tables = [
        "vehicle_geofence_state",
        "geofence_assignment",
        "geofence_version",
        "geofence",
        "trip",
        "event",
        "current_state",
        "location_history",
        "raw_packet",
        "traccar_unknown_device",
    ]
    with psycopg.connect(DSN) as connection:
        connection.execute("CREATE SCHEMA IF NOT EXISTS gps")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS gps.map_matched_position "
            "(id BIGINT PRIMARY KEY)"
        )
        connection.execute(
            "CREATE TABLE IF NOT EXISTS gps.map_matching_watchers "
            "(session_id TEXT PRIMARY KEY, device_ids BIGINT[] NOT NULL DEFAULT '{}')"
        )
        connection.execute(
            "CREATE TABLE IF NOT EXISTS gps.map_matching_shadow_result "
            "(traccar_position_id BIGINT NOT NULL, match_provider TEXT NOT NULL, "
            "PRIMARY KEY (traccar_position_id, match_provider))"
        )
        for table in legacy_tables:
            connection.execute(f'CREATE TABLE IF NOT EXISTS gps."{table}" (id BIGINT PRIMARY KEY)')
        connection.execute(
            "CREATE OR REPLACE FUNCTION gps.purge_device_data(BIGINT) "
            "RETURNS void LANGUAGE plpgsql AS $$ BEGIN RETURN; END $$"
        )
        connection.execute(
            "CREATE OR REPLACE FUNCTION gps.register_detected_device_protocol(BIGINT, TEXT) "
            "RETURNS void LANGUAGE plpgsql AS $$ BEGIN RETURN; END $$"
        )
        connection.execute(
            "CREATE OR REPLACE FUNCTION gps.prevent_trip_number_change() "
            "RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END $$"
        )
        connection.execute("CREATE SEQUENCE IF NOT EXISTS gps.trip_number_seq")
        connection.execute("CREATE TABLE IF NOT EXISTS public.fleet_gpstelemetry (id BIGINT PRIMARY KEY)")
        connection.execute("CREATE TABLE IF NOT EXISTS public.fleet_unknowngpsdata (id BIGINT PRIMARY KEY)")

        connection.execute(cleanup_sql)
        connection.execute("DROP TABLE IF EXISTS public.fleet_gpstelemetry")
        connection.execute("DROP TABLE IF EXISTS public.fleet_unknowngpsdata")

        expected_to_remain = (
            "gps.map_matched_position",
            "gps.map_matching_watchers",
            "gps.map_matching_shadow_result",
        )
        for table in expected_to_remain:
            assert connection.execute("SELECT to_regclass(%s)", (table,)).fetchone()[0]

        watcher_scope_column = connection.execute(
            """
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'gps'
              AND table_name = 'map_matching_watchers'
              AND column_name = 'device_ids'
            """
        ).fetchone()
        assert watcher_scope_column is not None

        for table in [*(f"gps.{name}" for name in legacy_tables),
                      "public.fleet_gpstelemetry", "public.fleet_unknowngpsdata"]:
            assert connection.execute("SELECT to_regclass(%s)", (table,)).fetchone()[0] is None, table

        for signature in (
            "gps.purge_device_data(bigint)",
            "gps.register_detected_device_protocol(bigint,text)",
            "gps.prevent_trip_number_change()",
            "gps.trip_number_seq",
        ):
            assert connection.execute("SELECT to_regprocedure(%s)", (signature,)).fetchone()[0] is None, signature
