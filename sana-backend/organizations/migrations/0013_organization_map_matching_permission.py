from django.db import migrations, models


def enable_existing_organizations(apps, schema_editor):
    Organization = apps.get_model('organizations', 'Organization')
    Organization.objects.using(schema_editor.connection.alias).all().update(map_matching_enabled=True)


def disable_existing_organizations(apps, schema_editor):
    Organization = apps.get_model('organizations', 'Organization')
    Organization.objects.using(schema_editor.connection.alias).all().update(map_matching_enabled=False)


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
        migrations.RunPython(
            enable_existing_organizations,
            disable_existing_organizations,
        ),
    ]
