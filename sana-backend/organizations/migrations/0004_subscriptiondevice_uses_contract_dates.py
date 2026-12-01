from django.db import migrations, models
from django.db.models import F


def mark_existing_contract_date_links(apps, schema_editor):
    SubscriptionDevice = apps.get_model('organizations', 'SubscriptionDevice')
    db_alias = schema_editor.connection.alias
    matching_ids = SubscriptionDevice.objects.using(db_alias).filter(
        start_date=F('subscription__start_date'),
        end_date=F('subscription__end_date'),
    ).values_list('pk', flat=True)
    SubscriptionDevice.objects.using(db_alias).filter(
        pk__in=matching_ids,
    ).update(uses_contract_dates=True)


class Migration(migrations.Migration):
    dependencies = [
        ('organizations', '0003_contract_integrity_constraints'),
    ]

    operations = [
        migrations.AddField(
            model_name='subscriptiondevice',
            name='uses_contract_dates',
            field=models.BooleanField(
                default=False,
                verbose_name='پیروی از تاریخ‌های قرارداد',
                help_text='در صورت فعال بودن، بازه دستگاه با تغییر بازه قرارداد همگام می‌شود.',
            ),
        ),
        migrations.RunPython(
            mark_existing_contract_date_links,
            migrations.RunPython.noop,
        ),
    ]
