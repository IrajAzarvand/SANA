import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('organizations', '0008_organization_inactive_to_suspended'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='OrganizationAuditEvent',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('entity_type', models.CharField(choices=[('organization', 'شرکت'), ('branch', 'شعبه')], max_length=20)),
                ('entity_id', models.PositiveBigIntegerField()),
                ('entity_label', models.CharField(blank=True, max_length=255)),
                ('event_type', models.CharField(choices=[
                    ('created', 'ایجاد'),
                    ('updated', 'ویرایش'),
                    ('suspended', 'تعلیق'),
                    ('activated', 'فعال‌سازی'),
                    ('status_changed', 'تغییر وضعیت'),
                    ('archived', 'بایگانی'),
                    ('restored', 'بازیابی'),
                ], max_length=30)),
                ('reason', models.TextField(blank=True, verbose_name='دلیل')),
                ('changes', models.JSONField(blank=True, default=dict, verbose_name='تغییرات')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='زمان ثبت')),
                ('actor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='organization_audit_events', to=settings.AUTH_USER_MODEL, verbose_name='انجام‌دهنده')),
                ('branch', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='audit_events', to='organizations.branch', verbose_name='شعبه')),
                ('organization', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='audit_events', to='organizations.organization', verbose_name='شرکت')),
            ],
            options={
                'verbose_name': 'رویداد تاریخچه شرکت و شعبه',
                'verbose_name_plural': 'تاریخچه شرکت‌ها و شعب',
                'ordering': ['-created_at', '-pk'],
                'indexes': [
                    models.Index(fields=['organization', '-created_at'], name='org_audit_org_created_idx'),
                    models.Index(fields=['branch', '-created_at'], name='org_audit_branch_created_idx'),
                ],
            },
        ),
    ]
