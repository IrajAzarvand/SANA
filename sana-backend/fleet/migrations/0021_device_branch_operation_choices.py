from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('fleet', '0020_assignment_vehicle_protect'),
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
        migrations.AlterField(
            model_name='devicelifecycleevent',
            name='event_type',
            field=models.CharField(
                choices=[
                    ('received', 'دریافت در سانا'),
                    ('sold', 'فروش'),
                    ('assigned_to_contract', 'اتصال به قرارداد'),
                    ('removed_from_contract', 'خروج از قرارداد'),
                    ('returned', 'بازگشت به سانا'),
                    ('sent_to_repair', 'ارسال برای تعمیر'),
                    ('repaired', 'اتمام تعمیر'),
                    ('replaced', 'تعویض'),
                    ('assigned_to_branch', 'تخصیص به شعبه'),
                    ('transferred', 'انتقال'),
                    ('released_from_branch', 'خروج از شعبه'),
                    ('lost', 'گم‌شدن'),
                    ('found', 'پیدا شدن'),
                    ('disposition', 'تعیین تکلیف'),
                    ('stolen', 'سرقت'),
                    ('retired', 'خروج از چرخه استفاده'),
                    ('disposed', 'امحاء'),
                ],
                max_length=30,
                verbose_name='نوع رویداد',
            ),
        ),
    ]
