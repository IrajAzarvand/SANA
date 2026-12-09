from django.db import migrations


# Traccar is the sole source of raw GPS telemetry. SANA retains only the
# Neshan-matched positions and active map-viewer heartbeats.
#
# This migration is intentionally irreversible: legacy telemetry/history is
# obsolete and must not be recreated by reversing the schema cleanup.
LEGACY_GPS_CLEANUP_SQL = r"""
DO $$
DECLARE
    legacy_table TEXT;
BEGIN
    IF EXISTS (
        SELECT 1
        FROM pg_namespace
        WHERE nspname = 'gps'
    ) THEN
        FOREACH legacy_table IN ARRAY ARRAY[
            'vehicle_geofence_state',
            'geofence_assignment',
            'geofence_version',
            'geofence',
            'trip',
            'event',
            'current_state',
            'location_history',
            'raw_packet',
            'traccar_unknown_device'
        ]
        LOOP
            EXECUTE format(
                'DROP TABLE IF EXISTS %I.%I CASCADE',
                'gps',
                legacy_table
            );
        END LOOP;

        DROP FUNCTION IF EXISTS gps.purge_device_data(BIGINT) CASCADE;
        DROP FUNCTION IF EXISTS gps.register_detected_device_protocol(BIGINT, TEXT) CASCADE;
        DROP FUNCTION IF EXISTS gps.prevent_trip_number_change() CASCADE;
        DROP SEQUENCE IF EXISTS gps.trip_number_seq CASCADE;
    END IF;
END;
$$;

-- These Django telemetry models are not part of the current model state.
-- Drop their physical tables on databases upgraded from the older schema.
DROP TABLE IF EXISTS public.fleet_gpstelemetry;
DROP TABLE IF EXISTS public.fleet_unknowngpsdata;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("fleet", "0026_vehicle_exactly_one_legal_owner"),
        ("organizations", "0007_contract_history_protect"),
    ]

    operations = [
        migrations.RunSQL(LEGACY_GPS_CLEANUP_SQL),
    ]
