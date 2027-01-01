from django.db import migrations, models


def reset_removed_provider(apps, schema_editor):
    SiteSettings = apps.get_model('dashboard', 'SiteSettings')
    SiteSettings.objects.filter(map_provider='openfreemap-leaflet').update(
        map_provider='leaflet-osm',
    )


class Migration(migrations.Migration):
    dependencies = [
        ('dashboard', '0002_sitesettings_openfreemap_provider'),
    ]

    operations = [
        migrations.RunPython(reset_removed_provider, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='sitesettings',
            name='map_provider',
            field=models.CharField(
                choices=[
                    ('leaflet-osm', 'OpenStreetMap'),
                    ('neshan-leaflet', 'نشان'),
                ],
                default='leaflet-osm',
                max_length=32,
                verbose_name='ارائه‌دهنده پیش‌فرض نقشه',
            ),
        ),
    ]
