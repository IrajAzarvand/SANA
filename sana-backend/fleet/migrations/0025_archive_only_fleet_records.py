from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ('fleet', '0024_vehicle_type_archival'),
        ('organizations', '0005_financial_amount_constraints'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterField(
            model_name='vehicletype',
            name='archived_by',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='archived_vehicle_types',
                to=settings.AUTH_USER_MODEL,
                verbose_name='بایگانی‌کننده',
            ),
        ),
        migrations.AlterField(
            model_name='vehicletype',
            name='restored_by',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='restored_vehicle_types',
                to=settings.AUTH_USER_MODEL,
                verbose_name='بازیابی‌کننده',
            ),
        ),
        migrations.AlterField(
            model_name='vehicle',
            name='organization',
            field=models.ForeignKey(
        'organizations.organization',
        on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True,
        related_name='vehicles',
        verbose_name='سازمان'
    ),
        ),
        migrations.AlterField(
            model_name='vehicle',
            name='owner_user',
            field=models.ForeignKey(
        'accounts.user',
        on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True,
        related_name='personal_vehicles',
        verbose_name='مالک شخصی'
    ),
        ),
        migrations.AlterField(
            model_name='vehicle',
            name='branch',
            field=models.ForeignKey(
        'organizations.branch',
        on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True,
        related_name='vehicles',
        verbose_name='شعبه'
    ),
        ),
        migrations.AlterField(
            model_name='vehicle',
            name='archived_by',
            field=models.ForeignKey('accounts.user', on_delete=django.db.models.deletion.PROTECT, null=True, blank=True, related_name='archived_vehicles', verbose_name='آخرین بایگانی‌کننده'),
        ),
        migrations.AlterField(
            model_name='vehicle',
            name='restored_by',
            field=models.ForeignKey('accounts.user', on_delete=django.db.models.deletion.PROTECT, null=True, blank=True, related_name='restored_vehicles', verbose_name='آخرین بازگرداننده'),
        ),
        migrations.AlterField(
            model_name='device',
            name='device_model',
            field=models.ForeignKey(
        'fleet.devicemodel',
        on_delete=django.db.models.deletion.PROTECT,
        null=True,
        blank=True,
        related_name='devices',
        verbose_name='مدل دستگاه'
    ),
        ),
        migrations.AlterField(
            model_name='device',
            name='organization',
            field=models.ForeignKey(
        'organizations.organization',
        on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True,
        related_name='devices',
        verbose_name='سازمان'
    ),
        ),
        migrations.AlterField(
            model_name='device',
            name='owner_user',
            field=models.ForeignKey(
        'accounts.user',
        on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True,
        related_name='personal_devices',
        verbose_name='مالک شخصی'
    ),
        ),
        migrations.AlterField(
            model_name='device',
            name='branch',
            field=models.ForeignKey(
        'organizations.branch',
        on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True,
        related_name='devices',
        verbose_name='شعبه'
    ),
        ),
        migrations.AlterField(
            model_name='device',
            name='current_holder_organization',
            field=models.ForeignKey(
        'organizations.organization',
        on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True,
        related_name='held_devices',
        verbose_name='تحویل‌گیرنده فعلی'
    ),
        ),
        migrations.AlterField(
            model_name='device',
            name='current_holder_user',
            field=models.ForeignKey(
        'accounts.user',
        on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True,
        related_name='held_devices_personal',
        verbose_name='تحویل‌گیرنده شخصی'
    ),
        ),
        migrations.AlterField(
            model_name='device',
            name='vehicle',
            field=models.ForeignKey(
        'fleet.vehicle',
        on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True,
        related_name='devices',
        verbose_name='خودرو'
    ),
        ),
        migrations.AlterField(
            model_name='device',
            name='archived_by',
            field=models.ForeignKey('accounts.user', on_delete=django.db.models.deletion.PROTECT, null=True, blank=True, related_name='archived_devices', verbose_name='آخرین بایگانی‌کننده'),
        ),
        migrations.AlterField(
            model_name='device',
            name='restored_by',
            field=models.ForeignKey('accounts.user', on_delete=django.db.models.deletion.PROTECT, null=True, blank=True, related_name='restored_devices', verbose_name='آخرین بازگرداننده'),
        ),
        migrations.AlterField(
            model_name='deviceownershiphistory',
            name='device',
            field=models.ForeignKey(
        'fleet.device', on_delete=django.db.models.deletion.PROTECT, related_name='ownership_history',
        verbose_name='دستگاه',
    ),
        ),
        migrations.AlterField(
            model_name='deviceownershiphistory',
            name='organization',
            field=models.ForeignKey(
        'organizations.organization', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='device_ownership_history',
        verbose_name='سازمان مالک',
    ),
        ),
        migrations.AlterField(
            model_name='deviceownershiphistory',
            name='owner_user',
            field=models.ForeignKey(
        'accounts.user', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='device_ownership_history',
        verbose_name='مالک شخصی',
    ),
        ),
        migrations.AlterField(
            model_name='devicecustomeraccessperiod',
            name='device',
            field=models.ForeignKey(
        'fleet.device', on_delete=django.db.models.deletion.PROTECT, related_name='customer_access_periods',
        verbose_name='دستگاه',
    ),
        ),
        migrations.AlterField(
            model_name='devicecustomeraccessperiod',
            name='organization',
            field=models.ForeignKey(
        'organizations.organization', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='device_access_periods',
        verbose_name='سازمان',
    ),
        ),
        migrations.AlterField(
            model_name='devicecustomeraccessperiod',
            name='user',
            field=models.ForeignKey(
        'accounts.user', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='device_access_periods',
        verbose_name='کاربر شخصی',
    ),
        ),
        migrations.AlterField(
            model_name='devicecustomeraccessperiod',
            name='subscription',
            field=models.ForeignKey(
        'organizations.subscription', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='device_access_periods',
        verbose_name='قرارداد مرتبط',
    ),
        ),
        migrations.AlterField(
            model_name='devicecustomeraccessperiod',
            name='branch',
            field=models.ForeignKey(
        'organizations.branch', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='device_access_periods',
        verbose_name='شعبه مرتبط',
    ),
        ),
        migrations.AlterField(
            model_name='deviceoperation',
            name='subscription',
            field=models.ForeignKey(
        'organizations.subscription', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='device_operations', verbose_name='قرارداد'
    ),
        ),
        migrations.AlterField(
            model_name='deviceoperation',
            name='target_subscription',
            field=models.ForeignKey(
        'organizations.subscription', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='target_device_operations', verbose_name='قرارداد مقصد'
    ),
        ),
        migrations.AlterField(
            model_name='deviceoperation',
            name='target_organization',
            field=models.ForeignKey(
        'organizations.organization', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='target_device_operations', verbose_name='سازمان مقصد'
    ),
        ),
        migrations.AlterField(
            model_name='deviceoperation',
            name='target_user',
            field=models.ForeignKey(
        'accounts.user', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='target_device_operations', verbose_name='کاربر مقصد'
    ),
        ),
        migrations.AlterField(
            model_name='deviceoperation',
            name='target_branch',
            field=models.ForeignKey(
        'organizations.branch', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='target_device_operations', verbose_name='شعبه مقصد'
    ),
        ),
        migrations.AlterField(
            model_name='deviceoperation',
            name='target_vehicle',
            field=models.ForeignKey(
        'fleet.vehicle', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='target_device_operations', verbose_name='خودرو مقصد'
    ),
        ),
        migrations.AlterField(
            model_name='deviceoperation',
            name='performed_by',
            field=models.ForeignKey(
        'accounts.user', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='device_operations', verbose_name='انجام‌دهنده'
    ),
        ),
        migrations.AlterField(
            model_name='devicereplacementrelation',
            name='source_device',
            field=models.ForeignKey(
        'fleet.device',
        on_delete=django.db.models.deletion.PROTECT,
        related_name='replacement_relations_as_source',
        verbose_name='دستگاه قبلی',
    ),
        ),
        migrations.AlterField(
            model_name='devicereplacementrelation',
            name='replacement_device',
            field=models.ForeignKey(
        'fleet.device',
        on_delete=django.db.models.deletion.PROTECT,
        related_name='replacement_relations_as_replacement',
        verbose_name='دستگاه جایگزین',
    ),
        ),
        migrations.AlterField(
            model_name='devicereplacementrelation',
            name='returned_by',
            field=models.ForeignKey(
        'accounts.user', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='returned_device_replacements', verbose_name='ثبت‌کننده بازگشت جایگزین'
    ),
        ),
        migrations.AlterField(
            model_name='devicereplacementrelation',
            name='return_operation',
            field=models.ForeignKey(
        'fleet.deviceoperation', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='returned_replacement_relations', verbose_name='عملیات بازگشت جایگزین'
    ),
        ),
        migrations.AlterField(
            model_name='driver',
            name='organization',
            field=models.ForeignKey(
        'organizations.organization',
        on_delete=django.db.models.deletion.PROTECT,
        related_name='drivers',
        verbose_name='سازمان'
    ),
        ),
        migrations.AlterField(
            model_name='driver',
            name='branch',
            field=models.ForeignKey(
        'organizations.branch',
        on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True,
        related_name='drivers',
        verbose_name='شعبه'
    ),
        ),
        migrations.AlterField(
            model_name='driver',
            name='archived_by',
            field=models.ForeignKey(
        'accounts.user', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='archived_drivers', verbose_name='آخرین بایگانی‌کننده'
    ),
        ),
        migrations.AlterField(
            model_name='driver',
            name='restored_by',
            field=models.ForeignKey(
        'accounts.user', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='restored_drivers', verbose_name='آخرین بازگرداننده'
    ),
        ),
        migrations.AlterField(
            model_name='devicelifecycleevent',
            name='device',
            field=models.ForeignKey(
        'fleet.device', on_delete=django.db.models.deletion.PROTECT, related_name='lifecycle_events', verbose_name='دستگاه'
    ),
        ),
        migrations.AlterField(
            model_name='devicelifecycleevent',
            name='device_operation',
            field=models.ForeignKey(
        'fleet.deviceoperation', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='lifecycle_events', verbose_name='عملیات دستگاه'
    ),
        ),
        migrations.AlterField(
            model_name='devicelifecycleevent',
            name='subscription',
            field=models.ForeignKey(
        'organizations.subscription', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='device_lifecycle_events', verbose_name='قرارداد'
    ),
        ),
        migrations.AlterField(
            model_name='devicelifecycleevent',
            name='organization',
            field=models.ForeignKey(
        'organizations.organization', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='device_lifecycle_events', verbose_name='سازمان'
    ),
        ),
        migrations.AlterField(
            model_name='devicelifecycleevent',
            name='user',
            field=models.ForeignKey(
        'accounts.user', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='device_lifecycle_events', verbose_name='کاربر'
    ),
        ),
        migrations.AlterField(
            model_name='devicelifecycleevent',
            name='vehicle',
            field=models.ForeignKey(
        'fleet.vehicle', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='device_lifecycle_events', verbose_name='خودرو'
    ),
        ),
        migrations.AlterField(
            model_name='devicelifecycleevent',
            name='branch',
            field=models.ForeignKey(
        'organizations.branch', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='device_lifecycle_events', verbose_name='شعبه'
    ),
        ),
        migrations.AlterField(
            model_name='devicelifecycleevent',
            name='performed_by',
            field=models.ForeignKey(
        'accounts.user', on_delete=django.db.models.deletion.PROTECT,
        null=True, blank=True, related_name='performed_device_lifecycle_events', verbose_name='انجام‌دهنده'
    ),
        ),
        migrations.AlterField(
            model_name='devicealertstate',
            name='user',
            field=models.ForeignKey(
        'accounts.user',
        on_delete=django.db.models.deletion.PROTECT,
        related_name='device_alert_states',
        verbose_name='کاربر',
    ),
        ),
        migrations.AlterField(
            model_name='devicealertstate',
            name='device',
            field=models.ForeignKey(
        'fleet.device',
        on_delete=django.db.models.deletion.PROTECT,
        null=True,
        blank=True,
        related_name='alert_states',
        verbose_name='دستگاه',
    ),
        ),
        migrations.AlterField(
            model_name='personalalertpreference',
            name='user',
            field=models.OneToOneField(
        'accounts.user',
        on_delete=django.db.models.deletion.PROTECT,
        related_name='personal_alert_preference',
        verbose_name='کاربر',
    ),
        ),
    ]
