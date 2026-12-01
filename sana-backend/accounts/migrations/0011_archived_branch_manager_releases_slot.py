from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0010_one_branch_manager_per_branch'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='user',
            name='accounts_one_branch_manager_per_branch',
        ),
        migrations.AddConstraint(
            model_name='user',
            constraint=models.UniqueConstraint(
                fields=('branch',),
                condition=Q(
                    role='branch_manager',
                    branch__isnull=False,
                    archived_at__isnull=True,
                ),
                name='accounts_one_branch_manager_per_branch',
            ),
        ),
    ]
