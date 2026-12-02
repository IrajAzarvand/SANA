from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ('fleet', '0011_restore_device_transfer_operation_choices'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='device',
            name='is_archived',
            field=models.BooleanField(db_index=True, default=False, verbose_name='بایگانی شده'),
        ),
        migrations.AddField(
            model_name='device',
            name='archived_at',
            field=models.DateTimeField(blank=True, null=True, verbose_name='آخرین زمان بایگانی'),
        ),
        migrations.AddField(
            model_name='device',
            name='archived_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='archived_devices', to=settings.AUTH_USER_MODEL, verbose_name='آخرین بایگانی‌کننده'),
        ),
        migrations.AddField(
            model_name='device',
            name='restored_at',
            field=models.DateTimeField(blank=True, null=True, verbose_name='آخرین زمان بازگردانی'),
        ),
        migrations.AddField(
            model_name='device',
            name='restored_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='restored_devices', to=settings.AUTH_USER_MODEL, verbose_name='آخرین بازگرداننده'),
        ),
    ]
