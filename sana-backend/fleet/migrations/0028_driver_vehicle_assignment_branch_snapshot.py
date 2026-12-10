from django.db import migrations, models
from django.db.models import Count, F, Q


def validate_assignment_integrity(apps, schema_editor):
    Assignment = apps.get_model('fleet', 'DriverVehicleAssignment')
    db = schema_editor.connection.alias

    duplicate_drivers = (
        Assignment.objects.using(db)
        .filter(ended_at__isnull=True)
        .values('driver_id')
        .annotate(total=Count('id'))
        .filter(total__gt=1)
        .count()
    )
    duplicate_vehicles = (
        Assignment.objects.using(db)
        .filter(ended_at__isnull=True)
        .values('vehicle_id')
        .annotate(total=Count('id'))
        .filter(total__gt=1)
        .count()
    )
    branch_mismatches = (
        Assignment.objects.using(db)
        .filter(ended_at__isnull=True)
        .filter(
            Q(driver__branch__isnull=True, vehicle__branch__isnull=False)
            | Q(driver__branch__isnull=False, vehicle__branch__isnull=True)
            | (
                Q(driver__branch__isnull=False, vehicle__branch__isnull=False)
                & ~Q(driver__branch_id=F('vehicle__branch_id'))
            )
        )
        .count()
    )
    invalid_dates = (
        Assignment.objects.using(db)
        .filter(ended_at__isnull=False, ended_at__lte=F('started_at'))
        .count()
    )

    if duplicate_drivers or duplicate_vehicles or branch_mismatches or invalid_dates:
        raise RuntimeError(
            'Cannot add fleet assignment integrity constraints: '
            f'{duplicate_drivers} drivers and {duplicate_vehicles} vehicles have '
            f'multiple open assignments; {branch_mismatches} open assignments '
            f'have inconsistent branches; {invalid_dates} assignments have invalid dates. '
            'No assignment history was modified. Resolve the listed records explicitly, '
            'then retry the migration.'
        )


def backfill_assignment_branch_snapshots(apps, schema_editor):
    Assignment = apps.get_model('fleet', 'DriverVehicleAssignment')
    db = schema_editor.connection.alias

    rows = (
        Assignment.objects.using(db)
        .filter(ended_at__isnull=True)
        .select_related('driver', 'vehicle')
        .iterator()
    )
    for assignment in rows:
        if assignment.driver.branch_id == assignment.vehicle.branch_id:
            Assignment.objects.using(db).filter(pk=assignment.pk).update(
                branch_id=assignment.driver.branch_id
            )


class Migration(migrations.Migration):
    dependencies = [
        ('fleet', '0027_remove_legacy_gps_storage'),
        ('organizations', '0007_contract_history_protect'),
    ]

    operations = [
        migrations.RunPython(
            validate_assignment_integrity,
            reverse_code=migrations.RunPython.noop,
        ),
        migrations.AddField(
            model_name='drivervehicleassignment',
            name='branch',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=models.PROTECT,
                related_name='driver_vehicle_assignments',
                to='organizations.branch',
                verbose_name='شعبه در زمان تخصیص',
            ),
        ),
        migrations.RunPython(
            backfill_assignment_branch_snapshots,
            reverse_code=migrations.RunPython.noop,
        ),
        migrations.AddConstraint(
            model_name='drivervehicleassignment',
            constraint=models.CheckConstraint(
                condition=Q(ended_at__isnull=True) | Q(ended_at__gt=F('started_at')),
                name='driver_assignment_valid_dates',
            ),
        ),
        migrations.AddConstraint(
            model_name='drivervehicleassignment',
            constraint=models.UniqueConstraint(
                condition=Q(ended_at__isnull=True),
                fields=('driver',),
                name='driver_one_open_assignment',
            ),
        ),
        migrations.AddConstraint(
            model_name='drivervehicleassignment',
            constraint=models.UniqueConstraint(
                condition=Q(ended_at__isnull=True),
                fields=('vehicle',),
                name='vehicle_one_open_assignment',
            ),
        ),
    ]
