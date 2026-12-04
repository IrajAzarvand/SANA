from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('fleet', '0012_device_archive'),
    ]

    operations = [
        migrations.AlterField(
            model_name='deviceoperation',
            name='operation_type',
            field=models.CharField(
                choices=[
                    ('return_for_repair', 'بازگشت برای تعمیر'),
                    ('return_to_warehouse', 'بازگشت به انبار سانا'),
                    ('temporary_replacement', 'جایگزینی موقت'),
                    ('permanent_replacement', 'تعویض دائمی'),
                    ('lost', 'گم‌شدن'),
                    ('transfer_customer', 'انتقال به مشتری دیگر'),
                    ('transfer_branch', 'انتقال بین شعب'),
                    ('transfer_vehicle', 'انتقال بین خودروها'),
                    ('dispose', 'امحاء'),
                ],
                max_length=40,
                verbose_name='نوع عملیات',
            ),
        ),
    ]
