from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def backfill_previously_returned_temporary_replacements(apps, schema_editor):
    ReplacementRelation = apps.get_model('fleet', 'DeviceReplacementRelation')
    DeviceOperation = apps.get_model('fleet', 'DeviceOperation')
    DeviceLifecycleEvent = apps.get_model('fleet', 'DeviceLifecycleEvent')

    pending_relations = ReplacementRelation.objects.filter(
        replacement_type='temporary_repair',
        returned_at__isnull=True,
    ).iterator()

    for relation in pending_relations:
        previous_return = DeviceOperation.objects.filter(
            device_id=relation.replacement_device_id,
            operation_type='return_to_warehouse',
            performed_at__gte=relation.replacement_date,
        ).order_by('performed_at', 'pk').first()
        if previous_return is None:
            continue
        has_return_event = DeviceLifecycleEvent.objects.filter(
            device_id=relation.replacement_device_id,
            device_operation_id=previous_return.pk,
            event_type='returned',
        ).exists()
        if not has_return_event:
            continue

        relation.returned_at = previous_return.performed_at
        relation.returned_by_id = previous_return.performed_by_id
        relation.return_operation_id = previous_return.pk
        relation.save(update_fields=['returned_at', 'returned_by', 'return_operation'])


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
        migrations.RunPython(
            backfill_previously_returned_temporary_replacements,
            migrations.RunPython.noop,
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
