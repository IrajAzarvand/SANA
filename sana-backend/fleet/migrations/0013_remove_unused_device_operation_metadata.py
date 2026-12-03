from django.db import migrations


def preserve_legacy_operation_metadata(apps, schema_editor):
    DeviceOperation = apps.get_model('fleet', 'DeviceOperation')
    database = schema_editor.connection.alias
    operation_model = DeviceOperation
    replacement_method_labels = dict(operation_model._meta.get_field('replacement_method').choices)
    outcome_action_labels = dict(operation_model._meta.get_field('outcome_action').choices)
    for operation in DeviceOperation.objects.using(database).all().iterator():
        details = []
        if operation.replacement_method:
            details.append(f"روش جایگزینی قبلی: {replacement_method_labels.get(operation.replacement_method, operation.replacement_method)}")
        if operation.outcome_action:
            details.append(f"تعیین تکلیف قبلی: {outcome_action_labels.get(operation.outcome_action, operation.outcome_action)}")
        if details:
            prefix = "\n".join(details)
            operation.description = (
                f"{operation.description}\n{prefix}".strip()
                if operation.description else prefix
            )
            operation.save(update_fields=['description'], using=database)


class Migration(migrations.Migration):
    dependencies = [
        ('fleet', '0012_device_archive'),
    ]

    operations = [
        migrations.RunPython(
            preserve_legacy_operation_metadata,
            migrations.RunPython.noop,
        ),
        migrations.RemoveField(
            model_name='deviceoperation',
            name='replacement_method',
        ),
        migrations.RemoveField(
            model_name='deviceoperation',
            name='outcome_action',
        ),
    ]
