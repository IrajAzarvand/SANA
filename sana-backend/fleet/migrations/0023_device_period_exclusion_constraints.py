from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import RangeOperators
from django.contrib.postgres.fields.ranges import RangeBoundary
from django.db import migrations, models


def validate_device_history_intervals(apps, schema_editor):
    models_to_check = (
        ('DeviceCustomerAccessPeriod', 'started_at', 'ended_at'),
        ('DeviceOwnershipHistory', 'started_at', 'ended_at'),
    )
    conflicts = []
    with schema_editor.connection.cursor() as cursor:
        for model_name, start_field, end_field in models_to_check:
            Model = apps.get_model('fleet', model_name)
            table = schema_editor.quote_name(Model._meta.db_table)
            start = schema_editor.quote_name(start_field)
            end = schema_editor.quote_name(end_field)
            cursor.execute(
                f'''
                SELECT COUNT(*)
                FROM {table} AS earlier
                JOIN {table} AS later
                  ON earlier.device_id = later.device_id
                 AND earlier.id < later.id
                 AND tstzrange(earlier.{start}, earlier.{end}, '[)')
                     && tstzrange(later.{start}, later.{end}, '[)')
                '''
            )
            count = cursor.fetchone()[0]
            if count:
                conflicts.append(f'{model_name}: {count}')
    if conflicts:
        raise RuntimeError(
            'Device history interval migration blocked by overlapping historical rows ('
            + ', '.join(conflicts)
            + '). Resolve the records before applying the exclusion constraints; '
              'no historical rows were changed.'
        )


class Migration(migrations.Migration):
    dependencies = [
        ('fleet', '0022_device_replacement_return_tracking'),
        ('organizations', '0004_subscription_device_assignment_exclusion'),
    ]

    operations = [
        migrations.RunPython(
            validate_device_history_intervals,
            migrations.RunPython.noop,
        ),
        migrations.AddConstraint(
            model_name='devicecustomeraccessperiod',
            constraint=ExclusionConstraint(
                name='device_access_period_no_overlap',
                expressions=[
                    ('device', RangeOperators.EQUAL),
                    (
                        models.Func(
                            models.F('started_at'),
                            models.F('ended_at'),
                            RangeBoundary(),
                            function='TSTZRANGE',
                        ),
                        RangeOperators.OVERLAPS,
                    ),
                ],
            ),
        ),
        migrations.AddConstraint(
            model_name='deviceownershiphistory',
            constraint=ExclusionConstraint(
                name='device_ownership_period_no_overlap',
                expressions=[
                    ('device', RangeOperators.EQUAL),
                    (
                        models.Func(
                            models.F('started_at'),
                            models.F('ended_at'),
                            RangeBoundary(),
                            function='TSTZRANGE',
                        ),
                        RangeOperators.OVERLAPS,
                    ),
                ],
            ),
        ),
    ]
