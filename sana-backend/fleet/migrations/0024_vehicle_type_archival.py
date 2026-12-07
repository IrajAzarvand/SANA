from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ('fleet', '0023_device_period_exclusion_constraints'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='vehicletype',
            name='is_archived',
            field=models.BooleanField(db_index=True, default=False, verbose_name='بایگانی شده'),
        ),
        migrations.AddField(
            model_name='vehicletype',
            name='archived_at',
            field=models.DateTimeField(blank=True, null=True, verbose_name='زمان بایگانی'),
        ),
        migrations.AddField(
            model_name='vehicletype',
            name='archived_by',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name='archived_vehicle_types', to=settings.AUTH_USER_MODEL,
                verbose_name='بایگانی‌کننده',
            ),
        ),
        migrations.AddField(
            model_name='vehicletype',
            name='restored_at',
            field=models.DateTimeField(blank=True, null=True, verbose_name='زمان بازیابی'),
        ),
        migrations.AddField(
            model_name='vehicletype',
            name='restored_by',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name='restored_vehicle_types', to=settings.AUTH_USER_MODEL,
                verbose_name='بازیابی‌کننده',
            ),
        ),
        migrations.AlterField(
            model_name='vehicletype',
            name='organization',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name='vehicle_types', to='organizations.organization',
                verbose_name='سازمان',
            ),
        ),
        migrations.AlterField(
            model_name='vehicle',
            name='vehicle_type',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                to='fleet.vehicletype', verbose_name='نوع خودرو',
            ),
        ),
    ]
