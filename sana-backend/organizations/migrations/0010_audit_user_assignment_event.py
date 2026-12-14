from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('organizations', '0009_organization_audit_events'),
    ]

    operations = [
        migrations.AlterField(
            model_name='organizationauditevent',
            name='event_type',
            field=models.CharField(
                choices=[
                    ('created', 'ایجاد'),
                    ('updated', 'ویرایش'),
                    ('suspended', 'تعلیق'),
                    ('activated', 'فعال‌سازی'),
                    ('status_changed', 'تغییر وضعیت'),
                    ('archived', 'بایگانی'),
                    ('restored', 'بازیابی'),
                    ('assignment_changed', 'تغییر انتساب کاربر'),
                ],
                max_length=30,
            ),
        ),
    ]
