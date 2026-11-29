# Add the selected session persistence policy to each server-side session.
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0008_sync_user_role_admin_flags'),
    ]

    operations = [
        migrations.AddField(
            model_name='usersession',
            name='remember_me',
            field=models.BooleanField(default=False, verbose_name='نشست ماندگار'),
        ),
    ]
