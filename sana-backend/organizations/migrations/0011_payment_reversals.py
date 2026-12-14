import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('organizations', '0010_audit_user_assignment_event'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterField(
            model_name='subscriptionoperation',
            name='operation_type',
            field=models.CharField(
                choices=[
                    ('create', 'ایجاد قرارداد'),
                    ('renew', 'تمدید'),
                    ('modify', 'ویرایش'),
                    ('payment', 'پرداخت'),
                    ('payment_reversal', 'برگشت پرداخت'),
                    ('add_device', 'افزودن دستگاه'),
                    ('remove_device', 'حذف دستگاه'),
                    ('suspend', 'تعلیق'),
                    ('activate', 'فعال‌سازی'),
                    ('cancel', 'لغو'),
                ],
                max_length=30,
                verbose_name='نوع عملیات',
            ),
        ),
        migrations.CreateModel(
            name='SubscriptionPaymentReversal',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('amount', models.DecimalField(decimal_places=0, max_digits=15, verbose_name='مبلغ برگشت (ریال)')),
                ('reason', models.TextField(verbose_name='دلیل برگشت')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('operation', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='payment_reversals', to='organizations.subscriptionoperation', verbose_name='عملیات مالی')),
                ('payment', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='reversals', to='organizations.subscriptionpayment', verbose_name='پرداخت اصلی')),
                ('performed_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='payment_reversals', to=settings.AUTH_USER_MODEL, verbose_name='انجام‌دهنده')),
            ],
            options={
                'verbose_name': 'برگشت پرداخت',
                'verbose_name_plural': 'برگشت‌های پرداخت',
                'ordering': ['-created_at', '-pk'],
                'constraints': [
                    models.CheckConstraint(condition=models.Q(amount__gt=0), name='org_payment_reversal_amount_positive'),
                ],
            },
        ),
        migrations.CreateModel(
            name='SubscriptionPaymentReversalAllocation',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('amount', models.DecimalField(decimal_places=0, max_digits=15, verbose_name='مبلغ برگشت تخصیص (ریال)')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('allocation', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='reversal_rows', to='organizations.subscriptionpaymentallocation', verbose_name='تخصیص اصلی')),
                ('reversal', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='allocation_reversals', to='organizations.subscriptionpaymentreversal', verbose_name='برگشت پرداخت')),
            ],
            options={
                'verbose_name': 'برگشت تخصیص پرداخت',
                'verbose_name_plural': 'برگشت تخصیص‌های پرداخت',
                'ordering': ['created_at', 'pk'],
                'constraints': [
                    models.CheckConstraint(condition=models.Q(amount__gt=0), name='org_payment_reversal_allocation_positive'),
                ],
            },
        ),
    ]
