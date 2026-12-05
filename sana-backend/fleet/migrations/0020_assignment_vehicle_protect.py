from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('fleet', '0019_driver_license_type_choices'),
    ]

    operations = [
        migrations.AlterField(
            model_name='drivervehicleassignment',
            name='vehicle',
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name='driver_assignments',
                to='fleet.vehicle',
                verbose_name='خودرو',
            ),
        ),
    ]
