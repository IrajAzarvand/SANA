from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('dashboard', '0001_initial'),
    ]

    operations = [
        migrations.AlterField(
            model_name='sitesettings',
            name='map_provider',
            field=models.CharField(
                choices=[
                    ('leaflet-osm', 'OpenStreetMap'),
                    ('neshan-leaflet', 'نشان'),
                    ('openfreemap-leaflet', 'OpenFreeMap'),
                ],
                default='leaflet-osm',
                max_length=32,
                verbose_name='ارائه‌دهنده پیش‌فرض نقشه',
            ),
        ),
    ]
