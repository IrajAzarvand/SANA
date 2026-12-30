from django.db import migrations, models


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
    ]
