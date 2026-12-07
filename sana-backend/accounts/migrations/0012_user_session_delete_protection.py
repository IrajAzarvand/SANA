from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ('accounts', '0011_archived_branch_manager_releases_slot'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterField(
            model_name='user',
            name='organization',
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='users',
                to='organizations.organization',
                verbose_name='سازمان',
            ),
        ),
        migrations.AlterField(
            model_name='user',
            name='branch',
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='users',
                to='organizations.branch',
                verbose_name='شعبه',
            ),
        ),
        migrations.AlterField(
            model_name='user',
            name='archived_by',
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='archived_users',
                to=settings.AUTH_USER_MODEL,
                verbose_name='بایگانی‌کننده',
            ),
        ),
        migrations.AlterField(
            model_name='usersession',
            name='user',
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name='auth_sessions',
                to=settings.AUTH_USER_MODEL,
                verbose_name='کاربر',
            ),
        ),
    ]
