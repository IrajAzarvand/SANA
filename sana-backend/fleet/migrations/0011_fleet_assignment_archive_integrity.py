from django.conf import settings
from django.db import migrations, models
from django.db.models import Count, Q, F


def validate_assignment_integrity(apps, schema_editor):
    Assignment = apps.get_model('fleet', 'DriverVehicleAssignment')
    db = schema_editor.connection.alias
    duplicate_drivers = Assignment.objects.using(db).filter(ended_at__isnull=True).values('driver_id').annotate(total=Count('id')).filter(total__gt=1).count()
    duplicate_vehicles = Assignment.objects.using(db).filter(ended_at__isnull=True).values('vehicle_id').annotate(total=Count('id')).filter(total__gt=1).count()
    branch_mismatches = Assignment.objects.using(db).filter(ended_at__isnull=True).filter(
        Q(driver__branch__isnull=True, vehicle__branch__isnull=False)
        | Q(driver__branch__isnull=False, vehicle__branch__isnull=True)
        | (Q(driver__branch__isnull=False, vehicle__branch__isnull=False) & ~Q(driver__branch_id=F('vehicle__branch_id')))
    ).count()
    if duplicate_drivers or duplicate_vehicles or branch_mismatches:
        raise RuntimeError(
            'Fleet assignment integrity migration blocked: '
            f'{duplicate_drivers} drivers and {duplicate_vehicles} vehicles have multiple open assignments; '
            f'{branch_mismatches} assignments have different driver/vehicle branches. '
            'Resolve these records and retry; no history is changed automatically.'
        )


def backfill_assignment_branches(apps, schema_editor):
    Assignment = apps.get_model('fleet', 'DriverVehicleAssignment')
    db = schema_editor.connection.alias
    rows = Assignment.objects.using(db).filter(ended_at__isnull=True).select_related('driver', 'vehicle').iterator()
    for row in rows:
        if row.driver.branch_id == row.vehicle.branch_id:
            Assignment.objects.using(db).filter(pk=row.pk).update(branch_id=row.driver.branch_id)


class Migration(migrations.Migration):
    dependencies = [
        ('fleet', '0010_device_replacement_returned_at'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(model_name='vehicle', name='is_archived', field=models.BooleanField(db_index=True, default=False, verbose_name='بایگانی شده')),
        migrations.AddField(model_name='vehicle', name='archived_at', field=models.DateTimeField(blank=True, null=True, verbose_name='تاریخ بایگانی')),
        migrations.AddField(model_name='vehicle', name='archived_by', field=models.ForeignKey(blank=True, null=True, on_delete=models.SET_NULL, related_name='archived_vehicles', to=settings.AUTH_USER_MODEL, verbose_name='بایگانی‌کننده')),
        migrations.AddField(model_name='driver', name='is_archived', field=models.BooleanField(db_index=True, default=False, verbose_name='بایگانی شده')),
        migrations.AddField(model_name='driver', name='archived_at', field=models.DateTimeField(blank=True, null=True, verbose_name='تاریخ بایگانی')),
        migrations.AddField(model_name='driver', name='archived_by', field=models.ForeignKey(blank=True, null=True, on_delete=models.SET_NULL, related_name='archived_drivers', to=settings.AUTH_USER_MODEL, verbose_name='بایگانی‌کننده')),
        migrations.AddField(model_name='device', name='is_archived', field=models.BooleanField(db_index=True, default=False, verbose_name='بایگانی شده')),
        migrations.AddField(model_name='device', name='archived_at', field=models.DateTimeField(blank=True, null=True, verbose_name='تاریخ بایگانی')),
        migrations.AddField(model_name='device', name='archived_by', field=models.ForeignKey(blank=True, null=True, on_delete=models.SET_NULL, related_name='archived_devices', to=settings.AUTH_USER_MODEL, verbose_name='بایگانی‌کننده')),
        migrations.RunPython(validate_assignment_integrity, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='drivervehicleassignment', name='driver',
            field=models.ForeignKey(on_delete=models.PROTECT, related_name='vehicle_assignments', to='fleet.driver', verbose_name='راننده'),
        ),
        migrations.AlterField(
            model_name='drivervehicleassignment', name='vehicle',
            field=models.ForeignKey(on_delete=models.PROTECT, related_name='driver_assignments', to='fleet.vehicle', verbose_name='خودرو'),
        ),
        migrations.AddField(
            model_name='drivervehicleassignment', name='branch',
            field=models.ForeignKey(blank=True, null=True, on_delete=models.PROTECT, related_name='driver_vehicle_assignments', to='organizations.branch', verbose_name='شعبه در زمان تخصیص'),
        ),
        migrations.RunPython(backfill_assignment_branches, migrations.RunPython.noop),
        migrations.AddConstraint(model_name='drivervehicleassignment', constraint=models.CheckConstraint(condition=models.Q(ended_at__isnull=True) | models.Q(ended_at__gt=F('started_at')), name='driver_assignment_valid_dates')),
        migrations.AddConstraint(model_name='drivervehicleassignment', constraint=models.UniqueConstraint(condition=models.Q(ended_at__isnull=True), fields=('driver',), name='driver_one_open_assignment')),
        migrations.AddConstraint(model_name='drivervehicleassignment', constraint=models.UniqueConstraint(condition=models.Q(ended_at__isnull=True), fields=('vehicle',), name='vehicle_one_open_assignment')),
        migrations.AlterField(
            model_name='deviceoperation', name='operation_type',
            field=models.CharField(choices=[('return_for_repair', 'بازگشت برای تعمیر'), ('temporary_replacement', 'جایگزینی موقت'), ('permanent_replacement', 'تعویض دائمی'), ('lost', 'گم‌شدن'), ('transfer_customer', 'انتقال به مشتری دیگر'), ('retire', 'خروج از چرخه استفاده'), ('dispose', 'امحاء')], max_length=40, verbose_name='نوع عملیات'),
        ),
    ]
