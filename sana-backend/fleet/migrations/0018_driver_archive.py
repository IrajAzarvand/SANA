from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('fleet', '0017_vehicle_archive'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='driver',
            name='is_archived',
            field=models.BooleanField(db_index=True, default=False, verbose_name='بایگانی شده'),
        ),
        migrations.AddField(
            model_name='driver',
            name='archived_at',
            field=models.DateTimeField(blank=True, null=True, verbose_name='آخرین زمان بایگانی'),
        ),
        migrations.AddField(
            model_name='driver',
            name='archived_by',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name='archived_drivers', to=settings.AUTH_USER_MODEL,
                verbose_name='آخرین بایگانی‌کننده',
            ),
        ),
        migrations.AddField(
            model_name='driver',
            name='restored_at',
            field=models.DateTimeField(blank=True, null=True, verbose_name='آخرین زمان بازگردانی'),
        ),
        migrations.AddField(
            model_name='driver',
            name='restored_by',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name='restored_drivers', to=settings.AUTH_USER_MODEL,
                verbose_name='آخرین بازگرداننده',
            ),
        ),
        migrations.AlterField(
            model_name='driverv ehicleassignment'.replace(' ', ''),
            name='driver',
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name='vehicle_assignments', to='fleet.driver',
                verbose_name='راننده',
            ),
        ),
    ]
