import re
from collections import defaultdict

from django.db import migrations, models


def _normalize_plate(value):
    translation = {
        **{chr(0x06F0 + digit): str(digit) for digit in range(10)},
        **{chr(0x0660 + digit): str(digit) for digit in range(10)},
        '\u064a': '\u06cc',
        '\u0643': '\u06a9',
    }
    return re.sub(r'[\s\-\u2010-\u2015]+', '', str(value or '').translate(str.maketrans(translation)))


def populate_plate_keys(apps, schema_editor):
    Vehicle = apps.get_model('fleet', 'Vehicle')
    alias = schema_editor.connection.alias
    seen = defaultdict(list)
    rows = list(Vehicle.objects.using(alias).order_by('pk').values('pk', 'plate'))
    for row in rows:
        key = _normalize_plate(row['plate'])
        if not key:
            raise RuntimeError(
                f"Vehicle id={row['pk']} has an empty plate after normalization. "
                "Correct this record before retrying the migration."
            )
        seen[key].append(row)

    duplicates = {key: items for key, items in seen.items() if len(items) > 1}
    if duplicates:
        details = []
        for key, items in list(duplicates.items())[:25]:
            records = ', '.join(f"id={item['pk']} plate={item['plate']!r}" for item in items)
            details.append(f"normalized={key!r}: {records}")
        raise RuntimeError(
            "Vehicle plate normalization found duplicate plates. No records were changed. "
            "Resolve these collisions manually, then rerun the migration:\n" + '\n'.join(details)
        )

    for row in rows:
        Vehicle.objects.using(alias).filter(pk=row['pk']).update(
            plate_normalized=_normalize_plate(row['plate'])
        )


class Migration(migrations.Migration):
    dependencies = [('fleet', '0029_scope_map_matching_watchers')]

    operations = [
        migrations.AddField(
            model_name='vehicle',
            name='plate_normalized',
            field=models.CharField(max_length=20, null=True, editable=False, verbose_name='کلید استاندارد پلاک'),
        ),
        migrations.RunPython(populate_plate_keys, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='vehicle',
            name='plate_normalized',
            field=models.CharField(max_length=20, editable=False, verbose_name='کلید استاندارد پلاک'),
        ),
        migrations.AddConstraint(
            model_name='vehicle',
            constraint=models.UniqueConstraint(fields=('plate_normalized',), name='vehicle_plate_normalized_unique'),
        ),
        migrations.AddConstraint(
            model_name='vehicle',
            constraint=models.CheckConstraint(
                condition=~models.Q(plate_normalized=''),
                name='vehicle_plate_normalized_nonempty',
            ),
        ),
    ]
