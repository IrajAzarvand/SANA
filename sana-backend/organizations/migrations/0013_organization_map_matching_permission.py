from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('organizations', '0012_extend_organization_audit_events'),
    ]

    operations = [
        migrations.AddField(
            model_name='organization',
            name='map_matching_enabled',
            field=models.BooleanField(
                default=False,
                help_text='این مجوز برای تمام کاربران شرکت و شعب آن مشترک است.',
                verbose_name='دسترسی به تطبیق نقشه',
            ),
        ),
    ]
