from django.db import migrations


# Existing databases already have the canonical GPS schema, while fresh test
# databases provision it after Django migrations. Keep this additive migration
# safe in both orders; the canonical GPS SQL also creates the same column.
ADD_MAP_WATCHER_DEVICE_SCOPE_SQL = r"""
DO $$
BEGIN
    IF to_regclass('gps.map_matching_watchers') IS NOT NULL THEN
        ALTER TABLE gps.map_matching_watchers
            ADD COLUMN IF NOT EXISTS device_ids BIGINT[] NOT NULL DEFAULT '{}';
    END IF;
END;
$$;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("fleet", "0028_driver_vehicle_assignment_branch_snapshot"),
    ]

    operations = [
        migrations.RunSQL(
            ADD_MAP_WATCHER_DEVICE_SCOPE_SQL,
            reverse_sql=migrations.RunSQL.noop,
        ),
    ]
