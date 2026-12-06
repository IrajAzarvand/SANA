from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('organizations', '0004_subscription_device_assignment_exclusion'),
    ]

    operations = [
        migrations.AddConstraint(
            model_name='subscriptionpayment',
            constraint=models.CheckConstraint(
                condition=models.Q(amount__gt=0),
                name='org_payment_amount_positive',
            ),
        ),
        migrations.AddConstraint(
            model_name='subscriptioninstallmentplan',
            constraint=models.CheckConstraint(
                condition=models.Q(scheduled_amount__gt=0),
                name='org_installment_plan_amount_positive',
            ),
        ),
        migrations.AddConstraint(
            model_name='subscriptioninstallmentplan',
            constraint=models.CheckConstraint(
                condition=models.Q(version__gt=0),
                name='org_installment_plan_version_positive',
            ),
        ),
        migrations.AddConstraint(
            model_name='subscriptioninstallmentplan',
            constraint=models.CheckConstraint(
                condition=models.Q(installment_count__gte=1, installment_count__lte=120),
                name='org_installment_count_range',
            ),
        ),
        migrations.AddConstraint(
            model_name='subscriptioninstallmentplan',
            constraint=models.CheckConstraint(
                condition=models.Q(interval_months__gte=1, interval_months__lte=120),
                name='org_installment_interval_range',
            ),
        ),
    ]
