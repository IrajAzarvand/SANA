from django.db import migrations, models


def migrate_inactive_organizations_to_suspended(apps, schema_editor):
    Organization = apps.get_model('organizations', 'Organization')
    Organization.objects.filter(status='inactive').update(status='suspended')
    Organization.objects.filter(archived_from_status='inactive').update(
        archived_from_status='suspended'
    )


class Migration(migrations.Migration):
    dependencies = [
        ('organizations', '0007_contract_history_protect'),
    ]

    operations = [
        migrations.RunPython(
            migrate_inactive_organizations_to_suspended,
            migrations.RunPython.noop,
        ),
        migrations.AlterField(
            model_name='organization',
            name='status',
            field=models.CharField(
                choices=[
                    ('active', 'فعال'),
                    ('suspended', 'تعلیق‌شده'),
                    ('archived', 'بایگانی‌شده'),
                ],
                default='active',
                max_length=20,
                verbose_name='وضعیت',
            ),
        ),
    ]
