from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('fleet', '0021_device_branch_operation_choices'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='devicereplacementrelation',
            name='returned_at',
            field=models.DateTimeField(blank=True, null=True, verbose_name='تاریخ بازگشت جایگزین'),
        ),
        migrations.AddField(
            model_name='devicereplacementrelation',
            name='returned_by',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='returned_device_replacements',
                to=settings.AUTH_USER_MODEL,
                verbose_name='ثبت‌کننده بازگشت جایگزین',
            ),
        ),
        migrations.AddField(
            model_name='devicereplacementrelation',
            name='return_operation',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='returned_replacement_relations',
                to='fleet.deviceoperation',
                verbose_name='عملیات بازگشت جایگزین',
            ),
        ),
        migrations.AlterField(
            model_name='deviceoperation',
            name='operation_type',
            field=models.CharField(
                choices=[
                    ('return_for_repair', 'بازگشت برای تعمیر'),
                    ('return_to_warehouse', 'بازگشت به انبار سانا'),
                    ('return_replacement', 'بازگشت دستگاه جایگزین پس از تعمیر'),
                    ('temporary_replacement', 'جایگزینی موقت'),
                    ('permanent_replacement', 'تعویض دائمی'),
                    ('lost', 'گم‌شدن'),
                    ('transfer_customer', 'انتقال به مشتری دیگر'),
                    ('assign_branch', 'تخصیص به شعبه'),
                    ('transfer_branch', 'انتقال بین شعب'),
                    ('release_branch', 'خروج از شعبه'),
                    ('transfer_vehicle', 'انتقال بین خودروها'),
                    ('dispose', 'امحاء'),
                ],
                max_length=40,
                verbose_name='نوع عملیات',
            ),
        ),
    ]
