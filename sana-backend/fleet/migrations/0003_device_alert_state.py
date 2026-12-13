# Initial per-user unified notification state, including Traccar alerts and site announcements.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('fleet', '0003_current_state'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='DeviceAlertState',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('traccar_event_id', models.CharField(max_length=64, verbose_name='شناسه رویداد Traccar')),
                ('event_type', models.CharField(max_length=64, verbose_name='نوع رویداد')),
                ('event_time', models.DateTimeField(verbose_name='زمان رویداد')),
                ('status', models.CharField(choices=[('new', 'جدید'), ('acknowledged', 'بررسی‌شده'), ('resolved', 'رفع‌شده')], default='new', max_length=20)),
                ('acknowledged_at', models.DateTimeField(blank=True, null=True)),
                ('resolved_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('announcement_id', models.UUIDField(blank=True, db_index=True, null=True, verbose_name='شناسه مشترک اطلاعیه')),
                ('announcement_title', models.CharField(blank=True, max_length=200, null=True, verbose_name='عنوان اطلاعیه')),
                ('announcement_body', models.TextField(blank=True, null=True, verbose_name='متن اطلاعیه')),
                ('announcement_published_at', models.DateTimeField(blank=True, null=True, verbose_name='زمان انتشار اطلاعیه')),
                ('announcement_audience', models.CharField(blank=True, choices=[('all', 'همه کاربران'), ('site_admin', 'مدیران سایت'), ('personal', 'کاربران شخصی'), ('organization', 'کاربران سازمان'), ('branch', 'کاربران شعبه'), ('users', 'کاربران انتخابی')], max_length=24, null=True, verbose_name='گروه مخاطبان اطلاعیه')),
                ('announcement_audience_organization_id', models.BigIntegerField(blank=True, null=True, verbose_name='شناسه سازمان مخاطب در زمان انتشار')),
                ('announcement_audience_branch_id', models.BigIntegerField(blank=True, null=True, verbose_name='شناسه شعبه مخاطب در زمان انتشار')),
                ('announcement_revision_of', models.UUIDField(blank=True, db_index=True, null=True, verbose_name='شناسه اطلاعیه اصلاح‌شده')),
                ('announcement_revision_note', models.TextField(blank=True, default='', verbose_name='توضیح اصلاحیه')),
                ('announcement_publisher', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='published_site_announcements', to=settings.AUTH_USER_MODEL, verbose_name='منتشرکننده اطلاعیه')),
                ('device', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='alert_states', to='fleet.device', verbose_name='دستگاه')),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='device_alert_states', to=settings.AUTH_USER_MODEL, verbose_name='کاربر')),
            ],
            options={
                'verbose_name': 'وضعیت پیگیری هشدار',
                'verbose_name_plural': 'وضعیت‌های پیگیری هشدار',
                'ordering': ['-event_time', '-id'],
            },
        ),
        migrations.AddConstraint(
            model_name='devicealertstate',
            constraint=models.UniqueConstraint(fields=('user', 'device', 'traccar_event_id'), name='fleet_alert_user_device_event_uniq'),
        ),
        migrations.AddIndex(
            model_name='devicealertstate',
            index=models.Index(fields=['user', 'status', 'event_time'], name='fleet_alert_user_status_idx'),
        ),
        migrations.AddIndex(
            model_name='devicealertstate',
            index=models.Index(fields=['device', 'event_type', 'event_time'], name='fleet_alert_device_type_idx'),
        ),
    ]
