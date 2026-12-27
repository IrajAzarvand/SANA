from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0013_user_default_landing_page'),
    ]

    operations = [
        migrations.AddField(
            model_name='user',
            name='theme',
            field=models.CharField(
                choices=[('dark', 'تیره'), ('light', 'روشن')],
                default='dark',
                max_length=5,
                verbose_name='قالب ظاهری',
            ),
        ),
    ]
