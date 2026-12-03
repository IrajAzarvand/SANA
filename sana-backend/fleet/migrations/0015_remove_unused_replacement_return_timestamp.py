from django.db import migrations, models


def preserve_legacy_return_timestamp(apps, schema_editor):
    DeviceReplacementRelation = apps.get_model('fleet', 'DeviceReplacementRelation')
    database = schema_editor.connection.alias
    for relation in DeviceReplacementRelation.objects.using(database).all().iterator():
        if relation.returned_at is None:
            continue
        note = f"زمان بازگشت ثبت‌شده در سابقه قدیمی: {relation.returned_at}"
        relation.description = (
            f"{relation.description}\n{note}".strip()
            if relation.description else note
        )
        relation.save(update_fields=['description'], using=database)


class Migration(migrations.Migration):
    dependencies = [
        ('fleet', '0014_align_device_operation_reason_choices'),
    ]

    operations = [
        migrations.RunPython(
            preserve_legacy_return_timestamp,
            migrations.RunPython.noop,
        ),
        migrations.RemoveField(
            model_name='devicereplacementrelation',
            name='returned_at',
        ),
    ]
