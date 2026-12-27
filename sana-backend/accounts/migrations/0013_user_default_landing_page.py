from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0012_user_session_delete_protection'),
    ]

    operations = [
        migrations.AddField(
            model_name='user',
            name='default_landing_page',
            field=models.CharField(
                choices=[
                    ('dashboard', 'داشبورد'),
                    ('map', 'نقشه زنده'),
                    ('devices', 'دستگاه‌ها'),
                    ('reports', 'گزارش‌ها'),
                    ('tripReports', 'گزارش سفرها'),
                    ('liveLogs', 'گزارش زنده خام'),
                    ('alerts', 'هشدارها'),
                    ('announcements', 'اعلان‌ها'),
                    ('settings', 'تنظیمات'),
                    ('vehicles', 'خودروها'),
                    ('drivers', 'رانندگان'),
                    ('subscriptions', 'قراردادها'),
                    ('companies', 'شرکت‌ها'),
                    ('users', 'کاربران'),
                    ('branches', 'شعبه‌ها'),
                ],
                default='dashboard',
                max_length=32,
                verbose_name='صفحه پیش‌فرض پس از ورود',
            ),
        ),
    ]
