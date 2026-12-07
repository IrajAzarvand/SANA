from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ('organizations', '0006_branch_archival'),
        ('fleet', '0023_device_period_exclusion_constraints'),
    ]

    operations = [
        migrations.AlterField(
            model_name='organization',
            name='archived_by',
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='archived_organizations',
                to='accounts.user',
                verbose_name='بایگانی‌کننده',
            ),
        ),
        migrations.AlterField(
            model_name='branch',
            name='archived_by',
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='archived_branches',
                to='accounts.user',
                verbose_name='بایگانی‌کننده',
            ),
        ),
        migrations.AlterField(
            model_name='subscriptionoperation',
            name='performed_by',
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='subscription_operations',
                to='accounts.user',
                verbose_name='انجام‌دهنده',
            ),
        ),
        migrations.AlterField(
            model_name='subscriptiondevice',
            name='added_by_operation',
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='added_devices',
                to='organizations.subscriptionoperation',
                verbose_name='عملیات افزودن',
            ),
        ),
        migrations.AlterField(
            model_name='subscriptiondevice',
            name='removed_by_operation',
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='removed_devices',
                to='organizations.subscriptionoperation',
                verbose_name='عملیات حذف',
            ),
        ),
        migrations.AlterField(
            model_name='subscriptionpayment',
            name='operation',
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='payments',
                to='organizations.subscriptionoperation',
                verbose_name='عملیات',
            ),
        ),
        migrations.AlterField(
            model_name='subscriptioninstallmentplan',
            name='created_by',
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='created_installment_plans',
                to='accounts.user',
                verbose_name='ایجادکننده',
            ),
        ),
        migrations.AlterField(
            model_name='subscription',
            name='organization',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name='subscriptions', to='organizations.organization',
                verbose_name='سازمان',
            ),
        ),
        migrations.AlterField(
            model_name='subscription',
            name='user',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name='personal_subscriptions', to='accounts.user',
                verbose_name='کاربر شخصی',
            ),
        ),
        migrations.AlterField(
            model_name='subscriptionoperation',
            name='subscription',
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name='operations', to='organizations.subscription',
                verbose_name='قرارداد',
            ),
        ),
        migrations.AlterField(
            model_name='subscriptionoperationchange',
            name='operation',
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name='changes', to='organizations.subscriptionoperation',
                verbose_name='عملیات',
            ),
        ),
        migrations.AlterField(
            model_name='subscriptiondevice',
            name='subscription',
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name='subscription_devices', to='organizations.subscription',
                verbose_name='قرارداد',
            ),
        ),
        migrations.AlterField(
            model_name='subscriptiondevice',
            name='device',
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name='subscription_links', to='fleet.device',
                verbose_name='دستگاه',
            ),
        ),
        migrations.AlterField(
            model_name='subscriptionpayment',
            name='subscription',
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name='payments', to='organizations.subscription',
                verbose_name='قرارداد',
            ),
        ),
        migrations.AlterField(
            model_name='subscriptioninstallmentplan',
            name='subscription',
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name='installment_plans', to='organizations.subscription',
                verbose_name='قرارداد',
            ),
        ),
    ]
