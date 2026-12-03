from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('fleet', '0013_remove_unused_device_operation_metadata'),
    ]

    operations = [
        migrations.AlterField(
            model_name='deviceoperation',
            name='reason',
            field=models.CharField(
                blank=True,
                choices=[
                    ('repair', 'تعمیر'),
                    ('replacement', 'تعویض'),
                    ('defective', 'خرابی'),
                    ('other', 'سایر'),
                ],
                max_length=30,
                verbose_name='دلیل',
            ),
        ),
    ]
