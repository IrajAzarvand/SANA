from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('organizations', '0011_payment_reversals'),
    ]

    operations = [
        migrations.AlterField(
            model_name='organizationauditevent',
            name='entity_type',
            field=models.CharField(
                choices=[
                    ('organization', 'شرکت'),
                    ('branch', 'شعبه'),
                    ('contract', 'قرارداد'),
                    ('payment', 'پرداخت'),
                    ('device', 'دستگاه'),
                    ('user', 'کاربر'),
                ],
                max_length=20,
            ),
        ),
        migrations.AlterField(
            model_name='organizationauditevent',
            name='event_type',
            field=models.CharField(
                choices=[
                    ('created', 'ایجاد'),
                    ('updated', 'ویرایش'),
                    ('suspended', 'تعلیق'),
                    ('activated', 'فعال‌سازی'),
                    ('status_changed', 'تغییر وضعیت'),
                    ('archived', 'بایگانی'),
                    ('restored', 'بازیابی'),
                    ('assignment_changed', 'تغییر انتساب کاربر'),
                    ('contract_created', 'ایجاد قرارداد'),
                    ('contract_renewed', 'تمدید قرارداد'),
                    ('contract_modified', 'ویرایش قرارداد'),
                    ('contract_suspended', 'تعلیق قرارداد'),
                    ('contract_activated', 'فعال‌سازی قرارداد'),
                    ('contract_cancelled', 'لغو قرارداد'),
                    ('device_added', 'افزودن دستگاه'),
                    ('device_removed', 'خروج دستگاه'),
                    ('payment_received', 'ثبت پرداخت'),
                    ('payment_allocated', 'تخصیص پرداخت'),
                    ('payment_reversal', 'برگشت پرداخت'),
                ],
                max_length=30,
            ),
        ),
    ]
