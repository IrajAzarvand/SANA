from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0009_user_session_remember_me'),
    ]

    operations = [
        migrations.AddConstraint(
            model_name='user',
            constraint=models.UniqueConstraint(
                fields=('branch',),
                condition=Q(role='branch_manager', branch__isnull=False),
                name='accounts_one_branch_manager_per_branch',
            ),
        ),
    ]
