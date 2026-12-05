from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('fleet', '0018_driver_archive'),
    ]

    operations = [
        migrations.AlterField(
            model_name='driver',
            name='license_type',
            field=models.CharField(
                blank=True,
                choices=[
                    ('base1', 'پایه یکم'),
                    ('base2', 'پایه دوم'),
                    ('base3', 'پایه سوم'),
                    ('special', 'ویژه'),
                    ('motorcycle', 'موتور سیکلت'),
                ],
                max_length=50,
                verbose_name='نوع گواهینامه',
            ),
        ),
    ]
