from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import RangeOperators
from django.contrib.postgres.fields.ranges import RangeBoundary
from django.contrib.postgres.operations import BtreeGistExtension
from django.db import migrations, models


def validate_subscription_device_intervals(apps, schema_editor):
    SubscriptionDevice = apps.get_model('organizations', 'SubscriptionDevice')
    table = schema_editor.quote_name(SubscriptionDevice._meta.db_table)
    assigned_at = schema_editor.quote_name('assigned_at')
    unassigned_at = schema_editor.quote_name('unassigned_at')
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(
            f'''
            SELECT COUNT(*)
            FROM {table} AS earlier
            JOIN {table} AS later
              ON earlier.device_id = later.device_id
             AND earlier.id < later.id
             AND tstzrange(earlier.{assigned_at}, earlier.{unassigned_at}, '[)')
                 && tstzrange(later.{assigned_at}, later.{unassigned_at}, '[)')
            '''
        )
        overlap_count = cursor.fetchone()[0]
    if overlap_count:
        raise RuntimeError(
            f'Device assignment interval migration blocked: {overlap_count} overlapping '
            'historical SubscriptionDevice interval pairs were found. Resolve the records '
            'before applying the exclusion constraint; no historical rows were changed.'
        )


class Migration(migrations.Migration):
    dependencies = [
        ('organizations', '0003_contract_integrity_constraints'),
        ('fleet', '0022_device_replacement_return_tracking'),
    ]

    operations = [
        BtreeGistExtension(),
        migrations.RunPython(
            validate_subscription_device_intervals,
            migrations.RunPython.noop,
        ),
        migrations.AddConstraint(
            model_name='subscriptiondevice',
            constraint=ExclusionConstraint(
                name='sub_device_assignment_no_overlap',
                expressions=[
                    ('device', RangeOperators.EQUAL),
                    (
                        models.Func(
                            models.F('assigned_at'),
                            models.F('unassigned_at'),
                            RangeBoundary(),
                            function='TSTZRANGE',
                        ),
                        RangeOperators.OVERLAPS,
                    ),
                ],
            ),
        ),
    ]
