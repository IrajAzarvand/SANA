from django.conf import settings
from django.core.exceptions import ValidationError
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import RangeOperators
from django.contrib.postgres.fields.ranges import RangeBoundary
from django.db import models, transaction
from django.utils import timezone


class ArchiveOnlyQuerySet(models.QuerySet):
    def delete(self):
        raise ValidationError(
            'حذف فیزیکی مجاز نیست؛ از عملیات بایگانی استفاده کنید.'
        )


class ImmutableFinancialQuerySet(ArchiveOnlyQuerySet):
    def update(self, **kwargs):
        raise ValidationError('سوابق مالی غیرقابل بازنویسی هستند.')

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError('سوابق مالی غیرقابل بازنویسی هستند.')

    def bulk_create(self, objs, *args, **kwargs):
        raise ValidationError(
            'ثبت گروهی سوابق مالی مجاز نیست؛ از مسیرهای اعتبارسنجی‌شده ثبت استفاده کنید.'
        )


class ArchiveOnlyModel(models.Model):
    objects = ArchiveOnlyQuerySet.as_manager()

    class Meta:
        abstract = True

    def delete(self, *args, **kwargs):
        raise ValidationError(
            'حذف فیزیکی سوابق مجاز نیست؛ سوابق باید حفظ شوند.'
        )


class Organization(ArchiveOnlyModel):
    """شرکت / سازمان مشتری"""

    STATUS_CHOICES = [
        ('active', 'فعال'),
        ('suspended', 'تعلیق‌شده'),
        ('archived', 'بایگانی‌شده'),
    ]

    name = models.CharField(max_length=200, verbose_name='نام سازمان')
    code = models.CharField(max_length=50, unique=True, verbose_name='کد سازمان')
    registration_number = models.CharField(max_length=50, blank=True, verbose_name='شماره ثبت')
    economy_code = models.CharField(max_length=50, blank=True, verbose_name='کد اقتصادی')

    phone = models.CharField(max_length=20, blank=True, verbose_name='تلفن')
    email = models.EmailField(blank=True, verbose_name='ایمیل')
    address = models.TextField(blank=True, verbose_name='آدرس')
    website = models.URLField(blank=True, verbose_name='وبسایت')
    logo = models.ImageField(upload_to='organizations/logos/', null=True, blank=True, verbose_name='لوگو')

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='active', verbose_name='وضعیت')
    map_matching_enabled = models.BooleanField(
        default=False,
        verbose_name='دسترسی به تطبیق نقشه',
        help_text='این مجوز برای تمام کاربران شرکت و شعب آن مشترک است.',
    )
    archived_at = models.DateTimeField(null=True, blank=True, verbose_name='زمان بایگانی')
    archived_from_status = models.CharField(max_length=20, blank=True, verbose_name='وضعیت پیش از بایگانی')
    archived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        null=True, blank=True, related_name='archived_organizations',
        verbose_name='بایگانی‌کننده',
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'سازمان'
        verbose_name_plural = 'سازمان‌ها'
        ordering = ['name']

    def save(self, *args, **kwargs):
        # Normalize legacy database values on the next ordinary model write;
        # no migration or bulk data rewrite is required.
        if self.status == 'inactive':
            self.status = 'suspended'
            update_fields = kwargs.get('update_fields')
            if update_fields is not None:
                kwargs['update_fields'] = set(update_fields) | {'status'}
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(
            'حذف فیزیکی شرکت مجاز نیست؛ ابتدا آن را بایگانی کنید.'
        )

    def __str__(self):
        return self.name


class Branch(ArchiveOnlyModel):
    """شعبه سازمان"""

    STATUS_CHOICES = [
        ('active', 'فعال'),
        ('inactive', 'غیرفعال'),
        ('archived', 'بایگانی‌شده'),
    ]

    organization = models.ForeignKey(
        Organization,
        on_delete=models.PROTECT,
        related_name='branches',
        verbose_name='سازمان'
    )
    name = models.CharField(max_length=200, verbose_name='نام شعبه')
    code = models.CharField(max_length=50, verbose_name='کد شعبه')

    phone = models.CharField(max_length=20, blank=True, verbose_name='تلفن')
    address = models.TextField(blank=True, verbose_name='آدرس')

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='active', verbose_name='وضعیت')
    archived_at = models.DateTimeField(null=True, blank=True, verbose_name='زمان بایگانی')
    archived_from_status = models.CharField(max_length=20, blank=True, verbose_name='وضعیت پیش از بایگانی')
    archived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        null=True, blank=True, related_name='archived_branches',
        verbose_name='بایگانی‌کننده',
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'شعبه'
        verbose_name_plural = 'شعبه‌ها'
        ordering = ['organization', 'name']
        unique_together = [['organization', 'code']]

    def delete(self, *args, **kwargs):
        raise ValidationError(
            'حذف فیزیکی شعبه مجاز نیست؛ ابتدا آن را بایگانی کنید.'
        )

    def __str__(self):
        return f'{self.organization.name} — {self.name}'


class ImmutableAuditQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValidationError('تاریخچه وقایع غیرقابل بازنویسی است.')

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValidationError('تاریخچه وقایع غیرقابل بازنویسی است.')

    def bulk_create(self, objs, *args, **kwargs):
        raise ValidationError('ثبت گروهی وقایع تاریخچه مجاز نیست.')

    def delete(self):
        raise ValidationError('تاریخچه وقایع غیرقابل حذف است.')


class OrganizationAuditEvent(models.Model):
    """Append-only audit trail for organization and branch lifecycle changes."""

    ENTITY_CHOICES = [
        ('organization', 'شرکت'),
        ('branch', 'شعبه'),
        ('contract', 'قرارداد'),
        ('payment', 'پرداخت'),
        ('device', 'دستگاه'),
        ('user', 'کاربر'),
    ]
    EVENT_CHOICES = [
        ('created', 'ایجاد'),
        ('updated', 'ویرایش'),
        ('suspended', 'تعلیق'),
        ('activated', 'فعال‌سازی'),
        ('status_changed', 'تغییر وضعیت'),
        ('archived', 'بایگانی'),
        ('restored', 'بازیابی'),
        ('assignment_changed', 'تغییر انتساب کاربر'),
        ('contract_created', 'ایجاد قرارداد'),
        ('contract_renewed', 'تمدید قرارداد'),
        ('contract_modified', 'ویرایش قرارداد'),
        ('contract_suspended', 'تعلیق قرارداد'),
        ('contract_activated', 'فعال‌سازی قرارداد'),
        ('contract_cancelled', 'لغو قرارداد'),
        ('device_added', 'افزودن دستگاه'),
        ('device_removed', 'خروج دستگاه'),
        ('payment_received', 'ثبت پرداخت'),
        ('payment_allocated', 'تخصیص پرداخت'),
        ('payment_reversal', 'برگشت پرداخت'),
    ]

    objects = ImmutableAuditQuerySet.as_manager()

    organization = models.ForeignKey(
        Organization,
        on_delete=models.PROTECT,
        related_name='audit_events',
        verbose_name='شرکت',
    )
    branch = models.ForeignKey(
        Branch,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='audit_events',
        verbose_name='شعبه',
    )
    entity_type = models.CharField(max_length=20, choices=ENTITY_CHOICES)
    entity_id = models.PositiveBigIntegerField()
    entity_label = models.CharField(max_length=255, blank=True)
    event_type = models.CharField(max_length=30, choices=EVENT_CHOICES)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='organization_audit_events',
        verbose_name='انجام‌دهنده',
    )
    reason = models.TextField(blank=True, verbose_name='دلیل')
    changes = models.JSONField(default=dict, blank=True, verbose_name='تغییرات')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='زمان ثبت')

    class Meta:
        verbose_name = 'رویداد تاریخچه شرکت و شعبه'
        verbose_name_plural = 'تاریخچه شرکت‌ها و شعب'
        ordering = ['-created_at', '-pk']
        indexes = [
            models.Index(
                fields=['organization', '-created_at'],
                name='org_audit_org_created_idx',
            ),
            models.Index(
                fields=['branch', '-created_at'],
                name='org_audit_branch_created_idx',
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError('رویداد تاریخچه غیرقابل بازنویسی است.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('رویداد تاریخچه غیرقابل حذف است.')

    def __str__(self):
        return f'{self.entity_label or self.entity_id} — {self.get_event_type_display()}'


class Subscription(ArchiveOnlyModel):
    """قرارداد / اشتراک سرویس"""

    CUSTOMER_TYPE_CHOICES = [
        ('organization', 'سازمانی'),
        ('personal', 'شخصی'),
    ]

    STATUS_CHOICES = [
        ('active', 'فعال'),
        ('suspended', 'تعلیق‌شده'),
        ('expired', 'منقضی'),
        ('cancelled', 'لغو‌شده'),
    ]

    contract_number = models.CharField(
        max_length=50, unique=True, verbose_name='شماره قرارداد'
    )
    customer_type = models.CharField(
        max_length=20, choices=CUSTOMER_TYPE_CHOICES,
        default='organization', verbose_name='نوع مشتری'
    )

    # مشتری — یکی از این دو پر می‌شود
    organization = models.ForeignKey(
        Organization,
        on_delete=models.PROTECT,
        null=True, blank=True,
        related_name='subscriptions',
        verbose_name='سازمان'
    )
    user = models.ForeignKey(
        'accounts.User',
        on_delete=models.PROTECT,
        null=True, blank=True,
        related_name='personal_subscriptions',
        verbose_name='کاربر شخصی'
    )

    # تاریخ‌ها
    start_date = models.DateField(verbose_name='تاریخ شروع قرارداد')
    end_date = models.DateField(verbose_name='تاریخ پایان قرارداد')

    # مالی
    price = models.DecimalField(
        max_digits=15, decimal_places=0,
        default=0, verbose_name='مبلغ کل (ریال)'
    )

    # وضعیت
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES,
        default='active', verbose_name='وضعیت'
    )

    notes = models.TextField(blank=True, verbose_name='یادداشت')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)


    
    class Meta:
        verbose_name = 'قرارداد'
        verbose_name_plural = 'قراردادها'
        ordering = ['-created_at']
        constraints = [
            models.CheckConstraint(
                condition=(
                    models.Q(customer_type='organization', organization__isnull=False, user__isnull=True)
                    | models.Q(customer_type='personal', organization__isnull=True, user__isnull=False)
                ),
                name='subscription_customer_shape',
            ),
            models.CheckConstraint(
                condition=models.Q(end_date__gte=models.F('start_date')),
                name='subscription_valid_dates',
            ),
        ]

    def __str__(self):
        return f'{self.contract_number} — {self.get_customer_name()}'

    def get_customer_name(self):
        if self.organization:
            return self.organization.name
        if self.user:
            return self.user.full_name or self.user.username
        return '—'

    @property
    def computed_status(self):
        """
        وضعیت واقعی قرارداد بر اساس تاریخ
        
        - اگه دستی لغو، تعلیق یا منقضی شده، همون رو برگردون
        - اگه منقضی شده، expired
        - اگه هنوز شروع نشده، pending
        - در غیر این صورت، active
        """
        today = timezone.localdate()
        
        # وضعیت‌های دستی که تاریخ مهم نیست
        if self.status in ['cancelled', 'suspended', 'expired']:
            return self.status
        
        # اگه منقضی شده (فردا به بعد)
        if self.end_date < today:
            return 'expired'
        
        # اگه هنوز شروع نشده
        if self.start_date > today:
            return 'pending'
        
        # در غیر این صورت، فعال
        return 'active'

    @property
    def is_active(self):
        """آیا وضعیت ثبت‌شده و تاریخ‌های قرارداد هر دو فعال هستند؟"""
        return self.status == 'active' and self.computed_status == 'active'

    @property
    def days_until_expiry(self):
        """چند روز تا پایان قرارداد مونده؟"""
        today = timezone.localdate()
        return (self.end_date - today).days

    @property
    def is_expiring_soon(self):
        """آیا بین ۱ تا ۳۰ روز تا پایان مونده؟"""
        return 1 <= self.days_until_expiry <= 30
    @property
    def active_device_count(self):
        """تعداد دستگاه‌هایی که قرارداد و بازه اتصالشان اکنون فعال است."""
        if not self.is_active:
            return 0
        now = timezone.now()
        today = timezone.localdate(now)
        return self.subscription_devices.filter(
            unassigned_at__isnull=True,
            assigned_at__lte=now,
            start_date__lte=today,
            end_date__gte=today,
        ).count()

    def recalculate_end_date(self):
        """محاسبه‌ی مجدد end_date از آخرین دستگاه فعال"""
        latest = self.subscription_devices.filter(
            unassigned_at__isnull=True
        ).order_by('-end_date').first()

        if latest:
            self.end_date = latest.end_date
            self.save(update_fields=['end_date'])

    @classmethod
    def generate_contract_number(cls, customer_type='organization'):
        """
        تولید شماره قرارداد یکتا با فرمت: ORG-1405-0001
        - ORG: سازمانی، PRS: شخصی
        - 1405: سال شمسی
        - 0001: شماره ترتیبی (4 رقمی، صفر پر شده)
        """
        import jdatetime
        
        prefix = 'ORG' if customer_type == 'organization' else 'PRS'
        
        # سال شمسی
        today = jdatetime.date.fromgregorian(date=timezone.localdate())
        jalali_year = today.year
        
        # پیدا کردن بیشترین شماره موجود برای این پیشوند و سال
        pattern = f'{prefix}-{jalali_year}-'
        last = cls.objects.filter(
            contract_number__startswith=pattern
        ).order_by('-contract_number').first()
        
        if last:
            # استخراج شماره ترتیبی از آخرین قرارداد
            try:
                last_num = int(last.contract_number.split('-')[-1])
                next_num = last_num + 1
            except (ValueError, IndexError):
                next_num = 1
        else:
            next_num = 1
        
        # فرمت 4 رقمی
        return f'{prefix}-{jalali_year}-{next_num:04d}'

class SubscriptionOperation(ArchiveOnlyModel):
    """یک رویداد تجاری/عملیاتی روی قرارداد؛ تمدید یکی از انواع آن است."""

    OPERATION_TYPE_CHOICES = [
        ('create', 'ایجاد قرارداد'), ('renew', 'تمدید'), ('modify', 'ویرایش'),
        ('payment', 'پرداخت'), ('payment_reversal', 'برگشت پرداخت'), ('add_device', 'افزودن دستگاه'),
        ('remove_device', 'حذف دستگاه'), ('suspend', 'تعلیق'),
        ('activate', 'فعال‌سازی'), ('cancel', 'لغو'),
    ]

    subscription = models.ForeignKey(Subscription, on_delete=models.PROTECT,
        related_name='operations', verbose_name='قرارداد')
    operation_type = models.CharField(max_length=30, choices=OPERATION_TYPE_CHOICES,
        verbose_name='نوع عملیات')
    performed_at = models.DateTimeField(auto_now_add=True, verbose_name='زمان عملیات')
    performed_by = models.ForeignKey('accounts.User', on_delete=models.PROTECT,
        null=True, blank=True, related_name='subscription_operations',
        verbose_name='انجام‌دهنده')
    old_start_date = models.DateField(null=True, blank=True, verbose_name='شروع قبلی')
    new_start_date = models.DateField(null=True, blank=True, verbose_name='شروع جدید')
    old_end_date = models.DateField(null=True, blank=True, verbose_name='پایان قبلی')
    new_end_date = models.DateField(null=True, blank=True, verbose_name='پایان جدید')
    old_status = models.CharField(max_length=20, blank=True, verbose_name='وضعیت قبلی')
    new_status = models.CharField(max_length=20, blank=True, verbose_name='وضعیت جدید')
    notes = models.TextField(blank=True, verbose_name='یادداشت')

    class Meta:
        verbose_name = 'عملیات قرارداد'
        verbose_name_plural = 'عملیات قرارداد'
        ordering = ['-performed_at']

    def __str__(self):
        return f'{self.subscription.contract_number} — {self.get_operation_type_display()}'


class SubscriptionOperationChange(ArchiveOnlyModel):
    """ثبت تغییرات فیلدی مشتری/قرارداد در یک عملیات."""

    operation = models.ForeignKey(SubscriptionOperation, on_delete=models.PROTECT,
        related_name='changes', verbose_name='عملیات')
    entity_type = models.CharField(max_length=50, verbose_name='نوع موجودیت')
    field_name = models.CharField(max_length=100, verbose_name='فیلد')
    old_value = models.TextField(blank=True, verbose_name='مقدار قبلی')
    new_value = models.TextField(blank=True, verbose_name='مقدار جدید')

    class Meta:
        verbose_name = 'تغییر عملیات'
        verbose_name_plural = 'تغییرات عملیات'
        ordering = ['id']

    def __str__(self):
        return f'{self.entity_type}.{self.field_name}'


class SubscriptionDevice(ArchiveOnlyModel):
    """اتصال تاریخی دستگاه به قرارداد"""

    subscription = models.ForeignKey(
        Subscription,
        on_delete=models.PROTECT,
        related_name='subscription_devices',
        verbose_name='قرارداد'
    )
    device = models.ForeignKey(
        'fleet.Device',
        on_delete=models.PROTECT,
        related_name='subscription_links',
        verbose_name='دستگاه'
    )

    # تاریخ‌های خود دستگاه
    start_date = models.DateField(verbose_name='تاریخ شروع دستگاه')
    end_date = models.DateField(verbose_name='تاریخ پایان دستگاه')

    # تاریخ‌های فنی
    assigned_at = models.DateTimeField(auto_now_add=True, verbose_name='تاریخ اتصال')
    unassigned_at = models.DateTimeField(null=True, blank=True, verbose_name='تاریخ جدا شدن')

    added_by_operation = models.ForeignKey(SubscriptionOperation, on_delete=models.PROTECT,
        null=True, blank=True, related_name='added_devices', verbose_name='عملیات افزودن')
    removed_by_operation = models.ForeignKey(SubscriptionOperation, on_delete=models.PROTECT,
        null=True, blank=True, related_name='removed_devices', verbose_name='عملیات حذف')

    class Meta:
        verbose_name = 'دستگاه قرارداد'
        verbose_name_plural = 'دستگاه‌های قرارداد'
        ordering = ['-assigned_at']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(end_date__gte=models.F('start_date')),
                name='sub_device_valid_dates',
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(unassigned_at__isnull=True)
                    | models.Q(unassigned_at__gte=models.F('assigned_at'))
                ),
                name='sub_device_valid_assignment_times',
            ),
            models.UniqueConstraint(
                fields=['device'],
                condition=models.Q(unassigned_at__isnull=True),
                name='sub_device_one_open_link',
            ),
            ExclusionConstraint(
                name='sub_device_assignment_no_overlap',
                expressions=[
                    ('device', RangeOperators.EQUAL),
                    (
                        models.Func(
                            models.F('assigned_at'),
                            models.F('unassigned_at'),
                            RangeBoundary(),
                            function='TSTZRANGE',
                        ),
                        RangeOperators.OVERLAPS,
                    ),
                ],
            ),
        ]

    def __str__(self):
        return f'{self.device.imei} → {self.subscription.contract_number}'

    @property
    def is_active(self):
        """آیا این دستگاه در حال حاضر فعاله؟"""
        today = timezone.localdate()
        return (
            self.unassigned_at is None
            and self.assigned_at <= timezone.now()
            and self.start_date <= today <= self.end_date
        )

    @property
    def is_expired(self):
        """آیا منقضی شده؟"""
        return self.end_date < timezone.localdate()

    @property
    def days_until_expiry(self):
        """چند روز تا پایان این دستگاه مونده؟"""
        today = timezone.localdate()
        return (self.end_date - today).days

    def save(self, *args, **kwargs):
        # The technical assignment interval (assigned_at/unassigned_at), not
        # the contract's legal start_date/end_date, determines whether two
        # customers held the same device at the same time.
        interval_start = self.assigned_at or timezone.now()
        if self.unassigned_at is not None and self.unassigned_at < interval_start:
            raise ValidationError('زمان پایان تخصیص نمی‌تواند قبل از زمان شروع آن باشد.')

        with transaction.atomic():
            device_model = self._meta.get_field('device').remote_field.model
            # Lock every write, including historical edits, so validation is
            # serialized with concurrent assignments for this device.
            device_model.objects.select_for_update().get(pk=self.device_id)

            overlaps = SubscriptionDevice.objects.filter(
                device_id=self.device_id,
            ).exclude(pk=self.pk)
            overlaps = overlaps.filter(
                models.Q(unassigned_at__isnull=True)
                | models.Q(unassigned_at__gt=models.F('assigned_at'))
            ).filter(
                models.Q(unassigned_at__isnull=True)
                | models.Q(unassigned_at__gt=interval_start)
            )
            if self.unassigned_at is not None and self.unassigned_at > interval_start:
                overlaps = overlaps.filter(assigned_at__lt=self.unassigned_at)
            elif self.unassigned_at is not None:
                overlaps = overlaps.none()

            if overlaps.exists():
                raise ValidationError(
                    'بازه زمانی تخصیص این دستگاه با یکی از تخصیص‌های قبلی یا بعدی هم‌پوشانی دارد.'
                )

            super().save(*args, **kwargs)
            # Contract dates are legal dates; device assignment windows must
            # never recalculate or shorten the parent subscription period.


class SubscriptionPayment(ArchiveOnlyModel):
    """تاریخچه پرداخت‌های قرارداد"""

    # A receipt is an immutable financial fact. Corrections must be represented
    # by a separate reversal record, never by rewriting the original receipt.
    objects = ImmutableFinancialQuerySet.as_manager()

    subscription = models.ForeignKey(
        Subscription,
        on_delete=models.PROTECT,
        related_name='payments',
        verbose_name='قرارداد'
    )

    amount = models.DecimalField(
        max_digits=15, decimal_places=0,
        verbose_name='مبلغ (ریال)'
    )
    received_at = models.DateField(verbose_name='تاریخ واقعی دریافت وجه')

    description = models.TextField(blank=True, verbose_name='توضیحات')

    operation = models.ForeignKey(SubscriptionOperation, on_delete=models.PROTECT,
        null=True, blank=True, related_name='payments', verbose_name='عملیات')

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'پرداخت'
        verbose_name_plural = 'پرداخت‌ها'
        ordering = ['-received_at']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0),
                name='org_payment_amount_positive',
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError('پرداخت ثبت‌شده غیرقابل بازنویسی است؛ برای اصلاح از برگشت پرداخت استفاده کنید.')
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.subscription.contract_number} — {self.amount}'


class SubscriptionInstallmentPlan(ArchiveOnlyModel):
    """A versioned payment schedule for one contract."""

    CALCULATION_CHOICES = [
        ('equal', 'اقساط مساوی'),
        ('custom', 'مبالغ دلخواه'),
    ]
    SURPLUS_CHOICES = [
        ('credit', 'ثبت به‌عنوان اعتبار مشتری'),
        ('future', 'تخصیص به اقساط آینده'),
    ]
    STATUS_CHOICES = [
        ('active', 'فعال'),
        ('superseded', 'جایگزین‌شده'),
    ]

    subscription = models.ForeignKey(
        Subscription, on_delete=models.PROTECT,
        related_name='installment_plans', verbose_name='قرارداد',
    )
    version = models.PositiveIntegerField(verbose_name='نسخه برنامه')
    scheduled_amount = models.DecimalField(
        max_digits=15, decimal_places=0, verbose_name='مبلغ اقساط (ریال)',
    )
    installment_count = models.PositiveSmallIntegerField(verbose_name='تعداد اقساط')
    interval_months = models.PositiveSmallIntegerField(verbose_name='فاصله اقساط (ماه)')
    calculation_mode = models.CharField(
        max_length=10, choices=CALCULATION_CHOICES, verbose_name='روش محاسبه',
    )
    surplus_policy = models.CharField(
        max_length=10, choices=SURPLUS_CHOICES, default='credit',
        verbose_name='نحوه مازاد دریافتی',
    )
    status = models.CharField(
        max_length=12, choices=STATUS_CHOICES, default='active', verbose_name='وضعیت',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        'accounts.User', on_delete=models.PROTECT, null=True, blank=True,
        related_name='created_installment_plans', verbose_name='ایجادکننده',
    )

    class Meta:
        verbose_name = 'برنامه اقساط'
        verbose_name_plural = 'برنامه‌های اقساط'
        ordering = ['-version']
        constraints = [
            models.UniqueConstraint(
                fields=['subscription', 'version'], name='org_installment_plan_version_uniq',
            ),
            models.UniqueConstraint(
                fields=['subscription'], condition=models.Q(status='active'),
                name='org_one_active_installment_plan',
            ),
            models.CheckConstraint(
                condition=models.Q(scheduled_amount__gt=0),
                name='org_installment_plan_amount_positive',
            ),
            models.CheckConstraint(
                condition=models.Q(version__gt=0),
                name='org_installment_plan_version_positive',
            ),
            models.CheckConstraint(
                condition=models.Q(installment_count__gte=1, installment_count__lte=120),
                name='org_installment_count_range',
            ),
            models.CheckConstraint(
                condition=models.Q(interval_months__gte=1, interval_months__lte=120),
                name='org_installment_interval_range',
            ),
        ]

    def __str__(self):
        return f'{self.subscription.contract_number} — v{self.version}'


class SubscriptionInstallment(ArchiveOnlyModel):
    """An installment in a specific immutable schedule version."""

    STATUS_CHOICES = [
        ('active', 'فعال'),
        ('superseded', 'جایگزین‌شده'),
    ]

    plan = models.ForeignKey(
        SubscriptionInstallmentPlan, on_delete=models.PROTECT,
        related_name='installments', verbose_name='برنامه اقساط',
    )
    number = models.PositiveSmallIntegerField(verbose_name='شماره قسط')
    amount = models.DecimalField(max_digits=15, decimal_places=0, verbose_name='مبلغ قسط (ریال)')
    due_date = models.DateField(verbose_name='سررسید')
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='active')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'قسط'
        verbose_name_plural = 'اقساط'
        ordering = ['due_date', 'number']
        constraints = [
            models.UniqueConstraint(fields=['plan', 'number'], name='org_installment_plan_number_uniq'),
            models.CheckConstraint(condition=models.Q(amount__gt=0), name='org_installment_amount_positive'),
        ]

    def __str__(self):
        return f'{self.plan.subscription.contract_number} — قسط {self.number}'


class SubscriptionPaymentAllocation(ArchiveOnlyModel):
    """Immutable application of a real receipt to a contract advance or installment."""

    objects = ImmutableFinancialQuerySet.as_manager()

    ALLOCATION_CHOICES = [
        ('installment', 'قسط'),
        ('contract_advance', 'پیش‌پرداخت قرارداد'),
    ]

    payment = models.ForeignKey(
        SubscriptionPayment, on_delete=models.PROTECT,
        related_name='allocations', verbose_name='دریافتی',
    )
    installment = models.ForeignKey(
        SubscriptionInstallment, on_delete=models.PROTECT,
        null=True, blank=True, related_name='allocations', verbose_name='قسط',
    )
    allocation_type = models.CharField(
        max_length=20, choices=ALLOCATION_CHOICES, verbose_name='نوع تخصیص',
    )
    amount = models.DecimalField(max_digits=15, decimal_places=0, verbose_name='مبلغ تخصیص (ریال)')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'تخصیص دریافتی'
        verbose_name_plural = 'تخصیص‌های دریافتی'
        ordering = ['created_at', 'id']
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name='org_payment_allocation_positive'),
            models.CheckConstraint(
                condition=(
                    models.Q(allocation_type='installment', installment__isnull=False)
                    | models.Q(allocation_type='contract_advance', installment__isnull=True)
                ),
                name='org_allocation_type_installment_consistent',
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError('تخصیص ثبت‌شده غیرقابل بازنویسی است.')
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.payment_id} — {self.amount}'

class SubscriptionPaymentReversal(ArchiveOnlyModel):
    """Immutable partial or full reversal of a received payment."""

    objects = ImmutableFinancialQuerySet.as_manager()

    payment = models.ForeignKey(
        SubscriptionPayment,
        on_delete=models.PROTECT,
        related_name='reversals',
        verbose_name='پرداخت اصلی',
    )
    operation = models.ForeignKey(
        SubscriptionOperation,
        on_delete=models.PROTECT,
        related_name='payment_reversals',
        verbose_name='عملیات مالی',
    )
    amount = models.DecimalField(
        max_digits=15, decimal_places=0,
        verbose_name='مبلغ برگشت (ریال)',
    )
    reason = models.TextField(verbose_name='دلیل برگشت')
    performed_by = models.ForeignKey(
        'accounts.User',
        on_delete=models.PROTECT,
        related_name='payment_reversals',
        verbose_name='انجام‌دهنده',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'برگشت پرداخت'
        verbose_name_plural = 'برگشت‌های پرداخت'
        ordering = ['-created_at', '-pk']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0),
                name='org_payment_reversal_amount_positive',
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError('سابقه برگشت پرداخت غیرقابل بازنویسی است.')
        with transaction.atomic():
            payment = SubscriptionPayment.objects.select_for_update().get(pk=self.payment_id)
            if self.operation.subscription_id != payment.subscription_id:
                raise ValidationError('عملیات برگشت باید متعلق به قرارداد پرداخت اصلی باشد.')
            already_reversed = SubscriptionPaymentReversal.objects.filter(
                payment_id=payment.pk,
            ).aggregate(total=models.Sum('amount'))['total'] or 0
            if self.amount <= 0 or self.amount > payment.amount - already_reversed:
                raise ValidationError('مبلغ برگشت از مانده برگشت‌نخورده پرداخت بیشتر است.')
            super().save(*args, **kwargs)


class SubscriptionPaymentReversalAllocation(ArchiveOnlyModel):
    """Immutable link between a reversal and the original receipt allocation it undoes."""

    objects = ImmutableFinancialQuerySet.as_manager()

    reversal = models.ForeignKey(
        SubscriptionPaymentReversal,
        on_delete=models.PROTECT,
        related_name='allocation_reversals',
        verbose_name='برگشت پرداخت',
    )
    allocation = models.ForeignKey(
        SubscriptionPaymentAllocation,
        on_delete=models.PROTECT,
        related_name='reversal_rows',
        verbose_name='تخصیص اصلی',
    )
    amount = models.DecimalField(
        max_digits=15, decimal_places=0,
        verbose_name='مبلغ برگشت تخصیص (ریال)',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'برگشت تخصیص پرداخت'
        verbose_name_plural = 'برگشت تخصیص‌های پرداخت'
        ordering = ['created_at', 'pk']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(amount__gt=0),
                name='org_payment_reversal_allocation_positive',
            ),
        ]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError('سابقه برگشت تخصیص غیرقابل بازنویسی است.')
        with transaction.atomic():
            payment_id = SubscriptionPaymentReversal.objects.filter(
                pk=self.reversal_id
            ).values_list('payment_id', flat=True).get()
            payment = SubscriptionPayment.objects.select_for_update().get(pk=payment_id)
            reversal = SubscriptionPaymentReversal.objects.select_for_update().get(
                pk=self.reversal_id
            )
            allocation = SubscriptionPaymentAllocation.objects.select_for_update().get(
                pk=self.allocation_id
            )
            if allocation.payment_id != payment.pk:
                raise ValidationError('تخصیص برگشتی باید متعلق به همان پرداخت باشد.')
            already_on_reversal = SubscriptionPaymentReversalAllocation.objects.filter(
                reversal_id=reversal.pk,
            ).aggregate(total=models.Sum('amount'))['total'] or 0
            already_on_allocation = SubscriptionPaymentReversalAllocation.objects.filter(
                allocation_id=allocation.pk,
            ).aggregate(total=models.Sum('amount'))['total'] or 0
            if (
                self.amount <= 0
                or self.amount > reversal.amount - already_on_reversal
                or self.amount > allocation.amount - already_on_allocation
            ):
                raise ValidationError('مبلغ برگشت تخصیص از مانده مجاز بیشتر است.')
            super().save(*args, **kwargs)

