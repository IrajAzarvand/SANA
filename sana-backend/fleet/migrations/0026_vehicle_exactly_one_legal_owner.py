from django.db import migrations, models
from django.db.models import Q


def validate_existing_vehicle_ownership(apps, schema_editor):
    Vehicle = apps.get_model('fleet', 'Vehicle')
    invalid_ids = list(
        Vehicle.objects.filter(
            Q(organization__isnull=True, owner_user__isnull=True)
            | Q(organization__isnull=False, owner_user__isnull=False)
        ).order_by('pk').values_list('pk', flat=True)[:20]
    )
    if invalid_ids:
        raise RuntimeError(
            'Cannot enforce vehicle legal ownership: existing vehicles must have '
            'exactly one owner (organization or personal user). '
            f'First invalid vehicle IDs: {invalid_ids}. '
            'No records were modified; resolve ownership explicitly before retrying.'
        )


class Migration(migrations.Migration):
    dependencies = [
        ('fleet', '0025_archive_only_fleet_records'),
    ]

    operations = [
        migrations.RunPython(
            validate_existing_vehicle_ownership,
            reverse_code=migrations.RunPython.noop,
        ),
        migrations.AddConstraint(
            model_name='vehicle',
            constraint=models.CheckConstraint(
                condition=(
                    (Q(organization__isnull=False) & Q(owner_user__isnull=True))
                    | (Q(organization__isnull=True) & Q(owner_user__isnull=False))
                ),
                name='vehicle_exactly_one_legal_owner',
            ),
        ),
    ]
