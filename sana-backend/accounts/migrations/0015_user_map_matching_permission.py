from django.db import migrations, models


def enable_existing_personal_customers(apps, schema_editor):
    User = apps.get_model('accounts', 'User')
    User.objects.using(schema_editor.connection.alias).filter(role='personal_user').update(map_matching_enabled=True)


def disable_existing_personal_customers(apps, schema_editor):
    User = apps.get_model('accounts', 'User')
    User.objects.using(schema_editor.connection.alias).filter(role='personal_user').update(map_matching_enabled=False)


class Migration(migrations.Migration):
    dependencies = [
        ('accounts', '0014_user_theme_preference'),
    ]

    operations = [
        migrations.AddField(
            model_name='user',
            name='map_matching_enabled',
            field=models.BooleanField(
                default=False,
                help_text='این مجوز فقط توسط مدیر کل سایت قابل تغییر است.',
                verbose_name='دسترسی به تطبیق نقشه',
            ),
        ),
        migrations.RunPython(
            enable_existing_personal_customers,
            disable_existing_personal_customers,
        ),
    ]
