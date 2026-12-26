from rest_framework import serializers
from drf_spectacular.utils import extend_schema_field
from django.db.models import Q
from django.utils import timezone
from .customer_access import active_customer_access_periods, active_personal_contract_links, authorized_devices_for_user, branch_manager_organization_id
from organizations.models import SubscriptionDevice, Organization
from .plate_normalization import normalize_vehicle_plate
from .models import VehicleType, Vehicle, DeviceModel, Device, Driver, DriverVehicleAssignment, DeviceLifecycleEvent, DeviceReplacementRelation, DeviceOperation, DeviceCustomerAccessPeriod, DeviceOwnershipHistory, SUPPORTED_TRACCAR_VERSION




def _device_vehicle_visible_to_user(device, user):
    """Whether the vehicle's identifying details belong to the caller's tenant."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if getattr(user, 'is_site_admin', False):
        return True
    vehicle = device.vehicle if device.vehicle_id else None
    if vehicle is None:
        return False
    if getattr(user, 'is_personal_user', False):
        return vehicle.owner_user_id == user.pk
    if getattr(user, 'is_branch_manager', False) and user.branch_id:
        organization_id = branch_manager_organization_id(user)
        return bool(
            organization_id
            and vehicle.organization_id == organization_id
            and vehicle.branch_id == user.branch_id
        )
    if getattr(user, 'is_main_user', False) and user.organization_id:
        return vehicle.organization_id == user.organization_id
    return False


def _redact_unrelated_device_party_fields(data, device, user):
    """Hide legal-owner, holder, branch, and vehicle details outside the caller's tenant."""
    party_fields = (
        'organization', 'organization_name', 'owner_user', 'owner_name',
        'current_holder_organization', 'current_holder_organization_name',
        'current_holder_user', 'current_holder_user_name',
        'branch', 'branch_name', 'vehicle', 'vehicle_plate',
    )
    if not user or not getattr(user, 'is_authenticated', False):
        for field in party_fields:
            if field in data:
                data[field] = None
        return data
    if getattr(user, 'is_site_admin', False):
        return data

    if getattr(user, 'is_branch_manager', False) and user.branch_id:
        organization_id = branch_manager_organization_id(user)
        branch_id = user.branch_id
    elif getattr(user, 'is_main_user', False):
        organization_id = user.organization_id
        branch_id = None
    else:
        organization_id = None
        branch_id = None

    if device.organization_id != organization_id:
        for field in ('organization', 'organization_name'):
            if field in data:
                data[field] = None

    owner_user = device.owner_user if device.owner_user_id else None
    owner_visible = bool(
        owner_user and (
            owner_user.pk == user.pk
            or (
                organization_id
                and owner_user.organization_id == organization_id
                and (branch_id is None or owner_user.branch_id == branch_id)
            )
        )
    )
    if not owner_visible:
        for field in ('owner_user', 'owner_name'):
            if field in data:
                data[field] = None

    holder_org_visible = bool(
        organization_id and device.current_holder_organization_id == organization_id
    )
    if not holder_org_visible:
        for field in ('current_holder_organization', 'current_holder_organization_name'):
            if field in data:
                data[field] = None

    holder_user = device.current_holder_user
    holder_user_visible = bool(
        holder_user and (
            holder_user.pk == user.pk
            or (
                organization_id
                and holder_user.organization_id == organization_id
                and (branch_id is None or holder_user.branch_id == branch_id)
            )
        )
    )
    if not holder_user_visible:
        for field in ('current_holder_user', 'current_holder_user_name'):
            if field in data:
                data[field] = None

    branch_visible = bool(
        organization_id
        and device.branch_id
        and device.branch.organization_id == organization_id
        and (branch_id is None or device.branch_id == branch_id)
    )
    if not branch_visible:
        for field in ('branch', 'branch_name'):
            if field in data:
                data[field] = None

    vehicle_visible = _device_vehicle_visible_to_user(device, user)
    if not vehicle_visible:
        for field in ('vehicle', 'vehicle_plate'):
            if field in data:
                data[field] = None

    return data


def _device_data_active_for_request(device, request):
    """Evaluate service status against the exact contract granting this user access."""
    if not request:
        return False
    user = getattr(request, 'user', None)
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if device.is_archived:
        return False
    if getattr(user, 'is_site_admin', False):
        return device.is_data_active

    now = timezone.now()
    today = timezone.localdate(now)

    if getattr(user, 'is_personal_user', False):
        link = active_personal_contract_links(
            user_id=user.pk, now=now
        ).filter(device=device).first()
    elif getattr(user, 'is_main_user', False) and user.organization_id:
        access_periods = getattr(device, '_active_customer_access_periods', None)
        if access_periods is None:
            access_periods = active_customer_access_periods(
                organization_id=user.organization_id,
                now=now,
            ).filter(device=device).order_by('-started_at', '-id')
        access = access_periods[0] if access_periods else None
        prefetched_links = getattr(device, '_prefetched_subscription_links', None)
        if access and prefetched_links is not None:
            link = next((
                item for item in prefetched_links
                if item.subscription_id == access.subscription_id
                and item.unassigned_at is None
                and item.is_active
                and item.subscription
                and item.subscription.is_active
            ), None)
        else:
            link = (
                SubscriptionDevice.objects.filter(
                    device=device,
                    subscription_id=access.subscription_id,
                    assigned_at__lte=now,
                    unassigned_at__isnull=True,
                    start_date__lte=today,
                    end_date__gte=today,
                ).select_related('subscription').first()
                if access else None
            )
    elif getattr(user, 'is_branch_manager', False) and user.branch_id:
        access_periods = getattr(device, '_active_customer_access_periods', None)
        if access_periods is None:
            organization_id = branch_manager_organization_id(user)
            access_periods = active_customer_access_periods(
                organization_id=organization_id,
                branch_id=user.branch_id,
                now=now,
            ).filter(device=device).order_by('-started_at', '-id') if organization_id else DeviceCustomerAccessPeriod.objects.none()
        access = access_periods[0] if access_periods else None
        prefetched_links = getattr(device, '_prefetched_subscription_links', None)
        if access and prefetched_links is not None:
            link = next((
                item for item in prefetched_links
                if item.subscription_id == access.subscription_id
                and item.unassigned_at is None
                and item.is_active
                and item.subscription
                and item.subscription.is_active
            ), None)
        else:
            link = (
                SubscriptionDevice.objects.filter(
                    device=device,
                    subscription_id=access.subscription_id,
                    assigned_at__lte=now,
                    unassigned_at__isnull=True,
                    start_date__lte=today,
                    end_date__gte=today,
                ).select_related('subscription').first()
                if access else None
            )
    else:
        return False

    if not link or not link.is_active or not link.subscription or not link.subscription.is_active:
        return False
    return device.management_status not in {
        'faulty', 'in_repair', 'ready', 'lost', 'stolen',
        'disconnected', 'unusable', 'disposed',
    }


class VehicleTypeSerializer(serializers.ModelSerializer):
    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request')
        if request and getattr(request.user, 'is_branch_manager', False):
            data['organization'] = None
        return data

    def validate(self, attrs):
        if self.instance is not None and self.instance.is_archived:
            raise serializers.ValidationError('نوع خودروی بایگانی‌شده فقط از مسیر بازیابی قابل تغییر است.')
        request = self.context.get('request')
        user = request.user if request else None
        if user and user.is_main_user:
            organization = attrs.get('organization', getattr(self.instance, 'organization', None))
            if organization and organization.pk != user.organization_id:
                raise serializers.ValidationError({'organization': 'نوع خودرو باید متعلق به سازمان خودتان باشد.'})
            attrs['organization'] = user.organization
        return attrs

    class Meta:
        model = VehicleType
        fields = [
            'id', 'name', 'organization', 'is_archived', 'archived_at',
            'archived_by', 'restored_at', 'restored_by', 'created_at',
        ]
        read_only_fields = [
            'id', 'is_archived', 'archived_at', 'archived_by',
            'restored_at', 'restored_by', 'created_at',
        ]


class VehicleSerializer(serializers.ModelSerializer):
    vehicle_type_name = serializers.CharField(source='vehicle_type.name', read_only=True)
    organization_name = serializers.CharField(source='organization.name', read_only=True)
    branch_name = serializers.CharField(source='branch.name', read_only=True)
    owner_name = serializers.CharField(source='owner_user.full_name', read_only=True)
    device_imei = serializers.SerializerMethodField()
    release_active_assignment = serializers.BooleanField(write_only=True, required=False)

    class Meta:
        model = Vehicle
        fields = [
            'id', 'plate',
            'vehicle_type', 'vehicle_type_name',
            'organization', 'organization_name',
            'owner_user', 'owner_name',
            'branch', 'branch_name',
            'device_imei', 'release_active_assignment',
            'is_archived', 'archived_at', 'archived_by', 'restored_at', 'restored_by',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'is_archived', 'archived_at', 'archived_by', 'restored_at', 'restored_by', 'created_at', 'updated_at']
        extra_kwargs = {
            'organization': {'required': False, 'allow_null': True},
            'owner_user': {'required': False, 'allow_null': True},
        }

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_device_imei(self, obj):
        request = self.context.get('request')
        if not request or not getattr(request.user, 'is_site_admin', False):
            if not request:
                return None
            authorized_ids = authorized_devices_for_user(
                request.user
            ).values_list('pk', flat=True)
            devices = obj.devices.filter(pk__in=authorized_ids)
        else:
            devices = obj.devices.all()

        device = devices.filter(
            is_archived=False,
            management_status__in=('active', 'installed'),
        ).order_by('-updated_at', '-id').first()
        return device.imei if device else None

    def validate_plate(self, value):
        normalized = normalize_vehicle_plate(value)
        if not normalized:
            raise serializers.ValidationError('پلاک خودرو نمی‌تواند خالی باشد.')
        duplicates = Vehicle.objects.filter(plate_normalized=normalized)
        if self.instance is not None:
            duplicates = duplicates.exclude(pk=self.instance.pk)
        if duplicates.exists():
            raise serializers.ValidationError('این پلاک قبلاً برای خودروی دیگری ثبت شده است.')
        return value

    def validate(self, attrs):
        request = self.context.get('request')
        user = request.user if request else None
        current_organization = getattr(self.instance, 'organization', None)
        organization = attrs.get('organization', current_organization)
        branch = attrs.get('branch', getattr(self.instance, 'branch', None))

        if user and user.is_personal_user:
            owner = attrs.get('owner_user', getattr(self.instance, 'owner_user', None))
            if self.instance is not None and self.instance.owner_user_id != user.pk:
                raise serializers.ValidationError('فقط مالک خودرو می‌تواند آن را ویرایش کند.')
            if owner is not None and owner.pk != user.pk:
                raise serializers.ValidationError({'owner_user': 'مالک خودرو باید خودتان باشید.'})
            if attrs.get('organization', current_organization) is not None:
                raise serializers.ValidationError({'organization': 'خودروی شخصی نمی‌تواند به سازمانی متصل شود.'})
            if branch is not None:
                raise serializers.ValidationError({'branch': 'خودروی شخصی نمی‌تواند به شعبه سازمانی متصل شود.'})
            vehicle_type = attrs.get('vehicle_type', getattr(self.instance, 'vehicle_type', None))
            if vehicle_type and vehicle_type.is_archived and (
                self.instance is None or vehicle_type.pk != self.instance.vehicle_type_id
            ):
                raise serializers.ValidationError({'vehicle_type': 'نوع خودروی بایگانی‌شده قابل انتخاب نیست.'})
            if vehicle_type and vehicle_type.organization_id is not None:
                raise serializers.ValidationError({'vehicle_type': 'برای خودروی شخصی فقط نوع‌های عمومی قابل انتخاب هستند.'})
            attrs['organization'] = None
            attrs['owner_user'] = user
            attrs['branch'] = None

        elif user and user.is_main_user:
            owner = attrs.get('owner_user', getattr(self.instance, 'owner_user', None))
            vehicle_type = attrs.get('vehicle_type', getattr(self.instance, 'vehicle_type', None))
            if vehicle_type and vehicle_type.is_archived and (
                self.instance is None or vehicle_type.pk != self.instance.vehicle_type_id
            ):
                raise serializers.ValidationError({'vehicle_type': 'نوع خودروی بایگانی‌شده قابل انتخاب نیست.'})
            if organization and organization.pk != user.organization_id:
                raise serializers.ValidationError({'organization': 'خودرو باید متعلق به سازمان خودتان باشد.'})
            organization = user.organization
            attrs['organization'] = organization
            if branch and branch.organization_id != user.organization_id:
                raise serializers.ValidationError({'branch': 'شعبه انتخاب‌شده متعلق به سازمان شما نیست.'})
            if (
                branch
                and (self.instance is None or branch.pk != self.instance.branch_id)
                and branch.status != 'active'
            ):
                raise serializers.ValidationError({'branch': 'شعبه غیرفعال قابل انتخاب نیست.'})
            if owner and owner.organization_id != user.organization_id:
                raise serializers.ValidationError({'owner_user': 'مالک انتخاب‌شده متعلق به سازمان شما نیست.'})
            if vehicle_type and vehicle_type.organization_id not in (None, user.organization_id):
                raise serializers.ValidationError({'vehicle_type': 'نوع خودرو متعلق به سازمان دیگری است.'})

        elif user and user.is_site_admin:
            vehicle_type = attrs.get('vehicle_type', getattr(self.instance, 'vehicle_type', None))
            if vehicle_type and vehicle_type.is_archived and (
                self.instance is None or vehicle_type.pk != self.instance.vehicle_type_id
            ):
                raise serializers.ValidationError({'vehicle_type': 'نوع خودروی بایگانی‌شده قابل انتخاب نیست.'})
            # Site admins may manage every company, but a vehicle's legal
            # organization cannot be changed after it has been assigned.
            if (
                self.instance is not None
                and self.instance.organization_id is not None
                and (
                    organization is None
                    or organization.pk != self.instance.organization_id
                )
            ):
                raise serializers.ValidationError({
                    'organization': 'شرکت مالک خودرو پس از ثبت قابل تغییر نیست.'
                })

            # Only validate active status when a relationship is newly
            # submitted. Existing vehicles must remain editable by site admins
            # even if their company or branch is later deactivated.
            organization_changed = (
                self.instance is None
                or (organization is not None and organization.pk != self.instance.organization_id)
            )
            if organization is not None and organization_changed and organization.status != 'active':
                raise serializers.ValidationError({
                    'organization': 'خودرو فقط می‌تواند به شرکت فعال متصل شود.'
                })

            branch_changed = self.instance is None or branch != self.instance.branch
            if branch is not None and branch_changed:
                if branch.status != 'active':
                    raise serializers.ValidationError({
                        'branch': 'شعبه غیرفعال قابل انتخاب نیست.'
                    })
                if branch.organization.status != 'active':
                    raise serializers.ValidationError({
                        'branch': 'شعبهٔ شرکت بایگانی‌شده قابل انتخاب نیست.'
                    })

            if branch is not None:
                if organization is not None and branch.organization_id != organization.pk:
                    raise serializers.ValidationError({
                        'branch': 'شعبه انتخاب‌شده باید متعلق به شرکت مالک خودرو باشد.'
                    })
                # A branch selected for an unowned vehicle establishes its
                # organization; later requests cannot move it to another one.
                organization = branch.organization
                attrs['organization'] = organization
            elif organization is not None:
                attrs['organization'] = organization

        branch_changed = self.instance is not None and branch != self.instance.branch
        if branch_changed:
            active_assignment = self.instance.driver_assignments.filter(
                ended_at__isnull=True
            ).select_related('driver').first()
            if active_assignment and not attrs.get('release_active_assignment', False):
                raise serializers.ValidationError({
                    'branch': (
                        f"این خودرو هنوز به راننده «{active_assignment.driver}» تخصیص دارد. "
                        'برای انتقال، ابتدا تخصیص را پایان دهید یا گزینه آزادسازی و انتقال را تأیید کنید.'
                    )
                })
            if branch is not None and self.instance.devices.exclude(branch_id=branch.pk).exists():
                raise serializers.ValidationError({
                    'branch': 'ابتدا دستگاه‌های متصل را از مسیر رسمی چرخه عمر به شعبه مقصد منتقل یا از خودرو جدا کنید.'
                })
        effective_organization = attrs.get(
            'organization', getattr(self.instance, 'organization', None)
        )
        effective_owner = attrs.get(
            'owner_user', getattr(self.instance, 'owner_user', None)
        )
        if bool(effective_organization) == bool(effective_owner):
            raise serializers.ValidationError({
                'owner_user': 'خودرو باید دقیقاً یک مالک داشته باشد: شخص یا شرکت.'
            })
        if effective_owner is not None and not effective_owner.is_personal_user:
            raise serializers.ValidationError({
                'owner_user': 'مالک شخصی خودرو باید حساب مشتری حقیقی باشد.'
            })
        if effective_owner is not None and branch is not None:
            raise serializers.ValidationError({
                'branch': 'خودروی شخصی نمی‌تواند به شعبه شرکت متصل باشد.'
            })

        return attrs

    def create(self, validated_data):
        validated_data.pop('release_active_assignment', None)
        request = self.context.get('request')
        if request:
            user = request.user
            # اگه سازمانی بود و organization انتخاب نشده
            if user.account_type == 'organization' and user.organization_id:
                validated_data.setdefault('organization_id', user.organization_id)
            # مالکیت خودروی شخصی همیشه از کاربر احراز هویت‌شده تعیین می‌شود.
            elif user.is_personal_user:
                validated_data['organization'] = None
                validated_data['owner_user'] = user
                validated_data['branch'] = None

        return super().create(validated_data)

class VehicleListSerializer(serializers.ModelSerializer):
    owner_user = serializers.IntegerField(source='owner_user_id', read_only=True, allow_null=True)
    owner_name = serializers.CharField(source='owner_user.full_name', read_only=True, allow_null=True)
    vehicle_type_name = serializers.CharField(source='vehicle_type.name', read_only=True)
    organization_name = serializers.CharField(source='organization.name', read_only=True)
    branch_name = serializers.CharField(source='branch.name', read_only=True)
    device_status = serializers.SerializerMethodField()
    device_imei = serializers.SerializerMethodField()
    has_device_reserving_vehicle = serializers.BooleanField(read_only=True)

    class Meta:
        model = Vehicle
        fields = [
            'id', 'plate',
            'vehicle_type', 'vehicle_type_name',
            'organization', 'organization_name',
            'owner_user', 'owner_name',
            'branch', 'branch_name',
            'device_status', 'device_imei', 'has_device_reserving_vehicle', 'is_archived',
            'created_at',
        ]

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_device_imei(self, obj):
        request = self.context.get('request')
        if not request:
            return None
        devices = obj.devices.filter(
            pk__in=authorized_devices_for_user(request.user).values_list('pk', flat=True),
            is_archived=False,
            management_status__in=('active', 'installed'),
        ).order_by('-updated_at', '-id')
        device = devices.first()
        return device.imei if device else None

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_device_status(self, obj):
        request = self.context.get('request')
        if not request:
            return 'none'
        devices = list(obj.devices.filter(
            pk__in=authorized_devices_for_user(request.user).values_list('pk', flat=True)
        ))
        if not devices:
            return 'none'
        # A vehicle can retain non-serviceable device rows (for example, a
        # faulty unit alongside its replacement). A newer inactive row must
        # not hide another currently authorized device's live service.
        # Devices without a valid customer-access grant stay completely hidden.
        if any(_device_data_active_for_request(device, request) for device in devices):
            return 'active'
        return 'offline'


class DeviceModelSerializer(serializers.ModelSerializer):
    # The view annotates this value with one tenant-scoped aggregate query.
    devices_count = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = DeviceModel
        fields = ['id', 'manufacturer', 'name', 'code', 'protocol', 'port', 'traccar_version', 'source_url', 'is_verified', 'devices_count', 'created_at']
        read_only_fields = ['id', 'created_at']
class DeviceSerializer(serializers.ModelSerializer):
    def validate_device_model(self, value):
        if value and (
            not value.is_verified
            or value.traccar_version != SUPPORTED_TRACCAR_VERSION
        ):
            raise serializers.ValidationError(
                f'مدل انتخاب‌شده برای نسخه نصب‌شده Traccar ({SUPPORTED_TRACCAR_VERSION}) تأیید نشده است.'
            )
        return value


    current_holder_organization_name = serializers.CharField(source='current_holder_organization.name', read_only=True)
    current_holder_user_name = serializers.CharField(source='current_holder_user.full_name', read_only=True)
    device_model_name = serializers.CharField(source='device_model.name', read_only=True, allow_null=True)
    device_model_manufacturer = serializers.CharField(source='device_model.manufacturer', read_only=True, allow_null=True)
    device_model_port = serializers.IntegerField(source='device_model.port', read_only=True, allow_null=True)
    device_model_catalog_protocol = serializers.CharField(source='device_model.protocol', read_only=True, allow_null=True)
    protocol = serializers.CharField(read_only=True)
    organization_name = serializers.CharField(source='organization.name', read_only=True)
    branch_name = serializers.CharField(source='branch.name', read_only=True)
    owner_name = serializers.CharField(source='owner_user.full_name', read_only=True)
    vehicle_plate = serializers.CharField(source='vehicle.plate', read_only=True)
    management_status = serializers.SerializerMethodField()
    data_active = serializers.SerializerMethodField()

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_management_status(self, obj):
        request = self.context.get('request')
        if request and not getattr(request.user, 'is_site_admin', False):
            return None
        if obj.is_in_warehouse:
            return 'warehouse'
        return obj.management_status

    @extend_schema_field(serializers.BooleanField(read_only=True))
    def get_data_active(self, obj):
        return _device_data_active_for_request(obj, self.context.get('request'))

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request')
        return _redact_unrelated_device_party_fields(
            data, instance, request.user if request else None
        )

    class Meta:
        model = Device
        fields = [
            'id', 'imei',
            'device_model', 'device_model_name', 'device_model_manufacturer', 'device_model_port', 'device_model_catalog_protocol', 'protocol',
            'organization', 'organization_name',
            'owner_user', 'owner_name',
            'branch', 'branch_name',
            'current_holder_organization', 'current_holder_organization_name',
            'current_holder_user', 'current_holder_user_name',
            'vehicle', 'vehicle_plate',
            'sim_number',
            'management_status',
            'data_active',
            'installed_at',
            'is_archived', 'archived_at', 'archived_by', 'restored_at', 'restored_by',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'protocol', 'is_archived', 'archived_at', 'archived_by', 'restored_at', 'restored_by']
        extra_kwargs = {
            'organization': {'required': False, 'allow_null': True},
            'owner_user': {'required': False, 'allow_null': True},
            'vehicle': {'required': False, 'allow_null': True},
        }

    def validate(self, attrs):
        if self.instance is not None and self.instance.is_archived:
            raise serializers.ValidationError('دستگاه بایگانی‌شده قابل ویرایش یا تخصیص نیست؛ ابتدا آن را بازگردانی کنید.')
        selected_vehicle = attrs.get('vehicle')
        if selected_vehicle is not None and selected_vehicle.is_archived:
            raise serializers.ValidationError({'vehicle': 'خودروی بایگانی‌شده قابل تخصیص دستگاه نیست.'})
        if (
            self.instance is not None
            and 'imei' in attrs
            and attrs['imei'] != self.instance.imei
        ):
            raise serializers.ValidationError({
                'imei': 'شناسه IMEI پس از ثبت دستگاه قابل تغییر نیست؛ این شناسه برای اتصال پایدار به Traccar استفاده می‌شود.'
            })

        # Operational status changes must be recorded through DeviceOperation
        # so the operation and lifecycle histories cannot be bypassed.
        if 'management_status' in self.initial_data:
            requested_status = self.initial_data.get('management_status')
            current_status = self.instance.management_status if self.instance else 'warehouse'
            if requested_status != current_status:
                raise serializers.ValidationError({
                    'management_status': 'تغییر وضعیت مدیریتی فقط از عملیات رسمی چرخه عمر دستگاه مجاز است.'
                })

        # A device may be SANA warehouse stock, company-owned, or personally
        # owned; it cannot have both legal-owner types at the same time.
        if (
            self.instance is None
            and attrs.get('organization') is not None
            and attrs.get('owner_user') is not None
        ):
            raise serializers.ValidationError({
                'owner_user': 'دستگاه نمی‌تواند هم‌زمان مالک سازمانی و مالک شخصی داشته باشد.'
            })

        protected_relationships = (
            'organization',
            'owner_user',
            'current_holder_organization',
            'current_holder_user',
            'branch',
            'vehicle',
        )
        if self.instance is not None:
            for field_name in protected_relationships:
                if field_name not in attrs:
                    continue
                current_id = getattr(self.instance, f'{field_name}_id')
                new_id = getattr(attrs[field_name], 'pk', None)
                if current_id != new_id:
                    raise serializers.ValidationError({
                        field_name: 'تغییر مالکیت، تحویل‌گیرنده، شعبه یا خودرو فقط از عملیات رسمی چرخه عمر دستگاه مجاز است.'
                    })
        else:
            for field_name in (
                'current_holder_organization',
                'current_holder_user',
                'branch',
                'vehicle',
            ):
                if attrs.get(field_name) is not None:
                    raise serializers.ValidationError({
                        field_name: 'تخصیص مشتری، شعبه و خودرو فقط پس از اتصال رسمی دستگاه به قرارداد مجاز است.'
                    })

        for field_name in ('owner_user', 'current_holder_user'):
            if field_name in attrs and attrs[field_name] is not None:
                if not attrs[field_name].is_personal_user:
                    raise serializers.ValidationError({
                        field_name: 'هویت شخصی دستگاه باید حساب دارای نقش مشتری شخصی باشد.'
                    })
                if field_name == 'owner_user' and not attrs[field_name].is_active:
                    raise serializers.ValidationError({
                        field_name: 'مالک شخصی دستگاه باید حساب فعال داشته باشد.'
                    })

        request = self.context.get('request')
        user = request.user if request else None
        if user and user.is_main_user:
            organization = attrs.get('organization', getattr(self.instance, 'organization', None))
            branch = attrs.get('branch', getattr(self.instance, 'branch', None))
            vehicle = attrs.get('vehicle', getattr(self.instance, 'vehicle', None))
            if organization and organization.pk != user.organization_id:
                raise serializers.ValidationError({'organization': 'دستگاه باید متعلق به سازمان خودتان باشد.'})
            attrs['organization'] = user.organization
            if branch and branch.organization_id != user.organization_id:
                raise serializers.ValidationError({'branch': 'شعبه انتخاب‌شده متعلق به سازمان شما نیست.'})
            if vehicle and vehicle.organization_id != user.organization_id:
                raise serializers.ValidationError({'vehicle': 'خودرو انتخاب‌شده متعلق به سازمان شما نیست.'})
            owner = attrs.get('owner_user', getattr(self.instance, 'owner_user', None))
            if owner and owner.organization_id != user.organization_id:
                raise serializers.ValidationError({'owner_user': 'مالک دستگاه متعلق به سازمان شما نیست.'})
            holder_org = attrs.get('current_holder_organization', getattr(self.instance, 'current_holder_organization', None))
            if holder_org and holder_org.pk != user.organization_id:
                raise serializers.ValidationError({'current_holder_organization': 'دارنده دستگاه باید سازمان خودتان باشد.'})
            holder_user = attrs.get('current_holder_user', getattr(self.instance, 'current_holder_user', None))
            if holder_user and holder_user.organization_id != user.organization_id:
                raise serializers.ValidationError({'current_holder_user': 'دارنده دستگاه متعلق به سازمان شما نیست.'})
            if vehicle and branch and vehicle.branch_id and vehicle.branch_id != branch.pk:
                raise serializers.ValidationError({'vehicle': 'خودرو و دستگاه باید در یک شعبه باشند.'})
        if self.instance is not None and 'organization' in attrs:
            if getattr(attrs['organization'], 'pk', None) != self.instance.organization_id:
                raise serializers.ValidationError({
                    'organization': 'تغییر مالک قانونی فقط از عملیات رسمی انتقال مالکیت مجاز است.'
                })
        return attrs

    def create(self, validated_data):
        from django.db import transaction
        from .device_operations import _open_ownership
        from .lifecycle import record_device_lifecycle_event

        with transaction.atomic():
            request = self.context.get('request')
            if request:
                user = request.user
                if user.account_type == 'organization' and user.organization_id:
                    validated_data.setdefault('organization_id', user.organization_id)
                elif user.account_type == 'personal':
                    validated_data['owner_user'] = user

            instance = super().create(validated_data)
            if instance.organization_id or instance.owner_user_id:
                _open_ownership(
                    instance,
                    organization=instance.organization,
                    user=instance.owner_user,
                    reason='device_received',
                )
            record_device_lifecycle_event(
                device=instance,
                event_type='received',
                performed_by=request.user if request else None,
                description='دستگاه به موجودی سانا اضافه شد.',
            )
            return instance

class BranchManagerDeviceSerializer(serializers.ModelSerializer):
    device_model_name = serializers.CharField(source='device_model.name', read_only=True, allow_null=True)
    device_model_manufacturer = serializers.CharField(source='device_model.manufacturer', read_only=True, allow_null=True)
    branch_name = serializers.CharField(source='branch.name', read_only=True)
    vehicle_plate = serializers.CharField(source='vehicle.plate', read_only=True)
    data_active = serializers.SerializerMethodField()
    traccar_protocol = serializers.CharField(read_only=True, allow_null=True)
    last_data_received_at = serializers.DateTimeField(read_only=True, allow_null=True)

    @extend_schema_field(serializers.BooleanField(read_only=True))
    def get_data_active(self, obj):
        return _device_data_active_for_request(obj, self.context.get('request'))

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request')
        return _redact_unrelated_device_party_fields(
            data, instance, request.user if request else None
        )

    class Meta:
        model = Device
        fields = [
            'id', 'imei', 'device_model_name', 'device_model_manufacturer',
            'protocol', 'traccar_protocol', 'sim_number', 'branch_name', 'vehicle_plate',
            'data_active', 'last_data_received_at', 'installed_at', 'created_at',
        ]


class DeviceListSerializer(serializers.ModelSerializer):
    management_status = serializers.SerializerMethodField()
    data_active = serializers.SerializerMethodField()
    data_inactive_reason = serializers.SerializerMethodField()
    is_in_warehouse = serializers.SerializerMethodField()

    def _active_subscription_link(self, obj):
        """Return the exact currently valid contract link for this request."""
        if hasattr(obj, '_list_active_subscription_link'):
            return obj._list_active_subscription_link

        request = self.context.get('request')
        user = request.user if request else None
        now = timezone.now()
        today = timezone.localdate(now)
        links = getattr(obj, '_prefetched_subscription_links', None)

        def is_current(link):
            subscription = getattr(link, 'subscription', None)
            return bool(
                link.unassigned_at is None
                and link.assigned_at <= now
                and link.start_date <= today <= link.end_date
                and subscription
                and subscription.status == 'active'
                and subscription.start_date <= today <= subscription.end_date
                and subscription.computed_status == 'active'
            )

        if user and getattr(user, 'is_site_admin', False):
            if links is None:
                latest_started = obj.subscription_links.filter(
                    assigned_at__lte=now
                ).select_related('subscription').order_by('-assigned_at', '-id').first()
            else:
                started_links = [
                    item for item in links if item.assigned_at <= now
                ]
                latest_started = max(
                    started_links,
                    key=lambda item: (item.assigned_at, item.pk),
                    default=None,
                )
            link = (
                latest_started
                if latest_started and latest_started.unassigned_at is None
                else None
            )
        elif user and getattr(user, 'is_personal_user', False):
            def belongs_to_user(link):
                subscription = getattr(link, 'subscription', None)
                return bool(
                    subscription
                    and subscription.user_id == user.pk
                    and subscription.customer_type == 'personal'
                    and is_current(link)
                )

            if links is None:
                link = active_personal_contract_links(
                    user_id=user.pk, now=now
                ).filter(device=obj).first()
            else:
                link = next((item for item in links if belongs_to_user(item)), None)
        elif user and (
            getattr(user, 'is_main_user', False)
            or getattr(user, 'is_branch_manager', False)
        ):
            access_periods = getattr(obj, '_active_customer_access_periods', None)
            if access_periods is None:
                if getattr(user, 'is_main_user', False) and user.organization_id:
                    periods = active_customer_access_periods(
                        organization_id=user.organization_id, now=now
                    )
                elif getattr(user, 'is_branch_manager', False) and user.branch_id:
                    organization_id = branch_manager_organization_id(user)
                    periods = active_customer_access_periods(
                        organization_id=organization_id,
                        branch_id=user.branch_id,
                        now=now,
                    ) if organization_id else DeviceCustomerAccessPeriod.objects.none()
                else:
                    periods = DeviceCustomerAccessPeriod.objects.none()
                access_periods = periods.filter(device=obj).order_by('-started_at', '-id')

            access_period = access_periods[0] if access_periods else None
            if access_period is None:
                link = None
            elif links is None:
                link = SubscriptionDevice.objects.filter(
                    device=obj,
                    subscription_id=access_period.subscription_id,
                    subscription__status='active',
                    subscription__start_date__lte=today,
                    subscription__end_date__gte=today,
                    assigned_at__lte=now,
                    unassigned_at__isnull=True,
                    start_date__lte=today,
                    end_date__gte=today,
                ).select_related('subscription').order_by('-assigned_at', '-id').first()
            else:
                link = next((
                    item for item in links
                    if item.subscription_id == access_period.subscription_id
                    and is_current(item)
                ), None)
        else:
            if links is None:
                latest_started = obj.subscription_links.filter(
                    assigned_at__lte=now
                ).select_related('subscription').order_by('-assigned_at', '-id').first()
            else:
                started_links = [
                    item for item in links if item.assigned_at <= now
                ]
                latest_started = max(
                    started_links,
                    key=lambda item: (item.assigned_at, item.pk),
                    default=None,
                )
            link = (
                latest_started
                if latest_started and latest_started.unassigned_at is None
                else None
            )

        obj._list_active_subscription_link = link
        return link

    def _is_in_warehouse(self, obj):
        return (
            obj.management_status == 'warehouse'
            and self._active_subscription_link(obj) is None
        )

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request')
        return _redact_unrelated_device_party_fields(
            data, instance, request.user if request else None
        )

    @extend_schema_field(serializers.BooleanField(allow_null=True, read_only=True))
    def get_is_in_warehouse(self, obj):
        request = self.context.get('request')
        if request and not getattr(request.user, 'is_site_admin', False):
            return None
        return self._is_in_warehouse(obj)

    @extend_schema_field(serializers.BooleanField(read_only=True))
    def get_data_active(self, obj):
        link = self._active_subscription_link(obj)
        if not link or not link.is_active:
            return False

        # A device link can remain unassigned_at=None after a contract is
        # suspended, cancelled, not-yet-started, or expired. Contract dates
        # and its computed status must both authorize data service.
        subscription = getattr(link, 'subscription', None)
        if (
            not subscription
            or subscription.status != 'active'
            or subscription.computed_status != 'active'
        ):
            return False

        if obj.management_status in {
            'faulty', 'in_repair', 'ready', 'lost', 'stolen',
            'disconnected', 'unusable', 'disposed',
        }:
            return False
        return True

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_data_inactive_reason(self, obj):
        """Return internal diagnostics to admins and a simple service message to customers."""
        request = self.context.get('request')
        is_admin = not request or getattr(request.user, 'is_site_admin', False)
        if not is_admin and not self.get_data_active(obj):
            return 'سرویس دستگاه در حال حاضر فعال نیست'
        link = self._active_subscription_link(obj)
        if not link:
            return 'دستگاه به هیچ قراردادی متصل نیست'

        today = timezone.localdate()
        if not link.is_active:
            if link.start_date > today:
                return 'تاریخ شروع تخصیص دستگاه هنوز نرسیده'
            if link.end_date < today:
                return 'مهلت تخصیص دستگاه به پایان رسیده'
            return 'اتصال دستگاه به قرارداد فعال نیست'

        subscription = getattr(link, 'subscription', None)
        if not subscription:
            return 'قرارداد مرتبط پیدا نشد'

        contract_status_reasons = {
            'suspended': 'قرارداد تعلیق شده است',
            'cancelled': 'قرارداد لغو شده است',
            'expired': 'قرارداد منقضی شده است',
            'pending': 'تاریخ شروع قرارداد هنوز نرسیده',
        }
        contract_status = (
            subscription.status
            if subscription.status in {'suspended', 'cancelled', 'expired'}
            else subscription.computed_status
        )
        if contract_status != 'active':
            return contract_status_reasons.get(
                contract_status,
                'وضعیت قرارداد اجازه ارائه سرویس نمی‌دهد',
            )

        management_status_reasons = {
            'faulty': 'دستگاه خراب است',
            'in_repair': 'دستگاه در حال تعمیر است',
            'ready': 'دستگاه آماده تعیین تکلیف است',
            'lost': 'دستگاه گمشده ثبت شده است',
            'stolen': 'دستگاه سرقت‌شده ثبت شده است',
            'disconnected': 'سرویس دستگاه قطع شده است',
            'unusable': 'دستگاه غیرقابل استفاده است',
            'disposed': 'دستگاه امحاء شده است',
        }
        return management_status_reasons.get(obj.management_status)

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_management_status(self, obj):
        """Management lifecycle is an admin-only field."""
        request = self.context.get('request')
        if request and not getattr(request.user, 'is_site_admin', False):
            return None
        if self._is_in_warehouse(obj):
            return 'warehouse'
        return obj.management_status

    device_model_name = serializers.CharField(source='device_model.name', read_only=True, allow_null=True)
    device_model_manufacturer = serializers.CharField(source='device_model.manufacturer', read_only=True, allow_null=True)
    traccar_protocol = serializers.SerializerMethodField()
    protocol = serializers.CharField(read_only=True)

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_traccar_protocol(self, obj):
        """Return the live decoder protocol from Traccar's current position."""
        return getattr(obj, 'traccar_protocol', None)
    organization_name = serializers.CharField(source='organization.name', read_only=True)
    owner_name = serializers.CharField(source='owner_user.full_name', read_only=True)
    vehicle_plate = serializers.CharField(source='vehicle.plate', read_only=True)
    branch_name = serializers.CharField(source='branch.name', read_only=True)
    current_holder_organization_name = serializers.CharField(source='current_holder_organization.name', read_only=True)
    current_holder_user_name = serializers.CharField(source='current_holder_user.full_name', read_only=True)
    customer_name = serializers.SerializerMethodField()

    # اطلاعات قرارداد مرتبط با دستگاه (فعال یا تاریخی)
    subscription_organization_id = serializers.SerializerMethodField()
    subscription_id = serializers.SerializerMethodField()
    subscription_number = serializers.SerializerMethodField()
    subscription_start_date = serializers.SerializerMethodField()
    subscription_end_date = serializers.SerializerMethodField()
    subscription_device_type = serializers.SerializerMethodField()
    subscription_device_type_display = serializers.SerializerMethodField()
    replacement_device_id = serializers.SerializerMethodField()
    replacement_device_imei = serializers.SerializerMethodField()
    replacement_relation_direction = serializers.SerializerMethodField()

    # وضعیت دریافت داده از GPS
    last_data_received_at = serializers.DateTimeField(read_only=True, allow_null=True)

    class Meta:
        model = Device
        fields = [
            'id', 'imei',
            'device_model_name', 'device_model_manufacturer', 'protocol', 'traccar_protocol',
            'sim_number',
            'organization', 'organization_name',
            'owner_user', 'owner_name',
            'branch', 'branch_name',
            'current_holder_organization_name', 'current_holder_user_name',
            'customer_name',
            'vehicle_plate',
            'subscription_organization_id',
            'subscription_id', 'subscription_number', 'subscription_start_date', 'subscription_end_date',
            'subscription_device_type', 'subscription_device_type_display',
            'replacement_device_id', 'replacement_device_imei', 'replacement_relation_direction',
            'management_status',
            'data_active',
            'data_inactive_reason',
            'last_data_received_at',
            'is_in_warehouse',
            'is_archived', 'archived_at', 'archived_by', 'restored_at', 'restored_by',
            'created_at',
        ]

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_customer_name(self, obj):
        # The current contract is the strongest source for the customer shown
        # in this table. Ownership/holder fields remain fallbacks for devices
        # that are not currently linked to a contract.
        link = self._display_subscription_link(obj)
        if link and link.subscription:
            contract_customer = link.subscription.get_customer_name()
            if contract_customer and contract_customer != '—':
                return contract_customer

        if obj.current_holder_organization:
            return obj.current_holder_organization.name
        if obj.current_holder_user:
            return obj.current_holder_user.full_name or obj.current_holder_user.username
        if obj.organization:
            return obj.organization.name
        if obj.owner_user:
            return obj.owner_user.full_name or obj.owner_user.username
        return None

    def _display_subscription_link(self, obj):
        """Return only a currently valid contract assignment for the device list.

        Historical links and legacy replacement operations belong in history
        views; they must never be presented as the device's current contract.
        """
        if hasattr(obj, '_display_subscription_link_cache'):
            return obj._display_subscription_link_cache

        link = self._active_subscription_link(obj)
        subscription = getattr(link, 'subscription', None) if link else None

        # The assignment period and the contract itself must both be current.
        # A non-null unassigned_at is already excluded by
        # _active_subscription_link(); is_active also checks the device dates.
        if (
            link
            and getattr(link, 'is_active', False)
            and subscription
            and subscription.status == 'active'
            and subscription.computed_status == 'active'
        ):
            result = link
        else:
            result = None

        obj._display_subscription_link_cache = result
        return result

    @extend_schema_field(serializers.IntegerField(allow_null=True, read_only=True))
    def get_subscription_organization_id(self, obj):
        link = self._display_subscription_link(obj)
        if not link or not link.subscription_id:
            return None
        return link.subscription.organization_id

    @extend_schema_field(serializers.IntegerField(allow_null=True, read_only=True))
    def get_subscription_id(self, obj):
        link = self._display_subscription_link(obj)
        return link.subscription.id if link else None

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_subscription_number(self, obj):
        link = self._display_subscription_link(obj)
        return link.subscription.contract_number if link else None

    @extend_schema_field(serializers.DateField(allow_null=True, read_only=True))
    def get_subscription_start_date(self, obj):
        link = self._display_subscription_link(obj)
        if not link:
            return None
        return getattr(link, 'start_date', None) or getattr(link.subscription, 'start_date', None)

    @extend_schema_field(serializers.DateField(allow_null=True, read_only=True))
    def get_subscription_end_date(self, obj):
        link = self._display_subscription_link(obj)
        if not link:
            return None
        return getattr(link, 'end_date', None) or getattr(link.subscription, 'end_date', None)

    def _current_replacement_operation(self, obj):
        link = self._active_subscription_link(obj)
        if not link:
            return None

        # B is the replacement device in the return-for-repair operation.
        # Match the operation to the currently active contract so an old
        # replacement history cannot affect the current device role.
        operations = getattr(
            obj, '_prefetched_replacement_target_operations', None
        )
        if operations is not None:
            return next(
                (
                    operation for operation in operations
                    if operation.operation_type == 'return_for_repair'
                    and operation.subscription_id == link.subscription_id
                ),
                None,
            )

        return obj.replacement_operations.filter(
            operation_type='return_for_repair',
            subscription=link.subscription,
        ).order_by('-performed_at', '-id').first()

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_subscription_device_type(self, obj):
        link = self._display_subscription_link(obj)
        if not link:
            return 'free'

        replacement_operation = self._current_replacement_operation(obj)
        if replacement_operation and replacement_operation.replacement_type:
            return replacement_operation.replacement_type

        # Fallback for existing records created before DeviceOperation was
        # linked consistently: the replacement relation still contains the
        # authoritative replacement type.
        replacement_relations = getattr(
            obj, '_replacement_relations_as_replacement', None
        )
        if replacement_relations is None:
            relation = obj.replacement_relations_as_replacement.order_by(
                '-replacement_date', '-id'
            ).first()
        else:
            relation = replacement_relations[0] if replacement_relations else None
        if relation:
            return relation.replacement_type

        # The source device remains in the contract after replacement.
        # While it is out of operation, show its relationship as «replaced»
        # instead of incorrectly presenting it as the current primary device.
        source_relations = getattr(
            obj, '_replacement_relations_as_source', None
        )
        if source_relations is None:
            source_relation = obj.replacement_relations_as_source.order_by(
                '-replacement_date', '-id'
            ).first()
        else:
            source_relation = source_relations[0] if source_relations else None
        if source_relation and obj.management_status in {
            'faulty', 'in_repair', 'lost', 'stolen', 'ready'
        }:
            return 'replaced'

        return 'primary'

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_management_status(self, obj):
        request = self.context.get('request')
        if request and not getattr(request.user, 'is_site_admin', False):
            return None
        if self._is_in_warehouse(obj):
            return 'warehouse'

        replacement_operation = self._current_replacement_operation(obj)
        if replacement_operation and replacement_operation.replacement_type:
            if replacement_operation.replacement_type == 'temporary_repair':
                return 'installed'
            if replacement_operation.replacement_type == 'permanent_replacement':
                return 'installed'

        return obj.management_status

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_subscription_device_type_display(self, obj):
        value = self.get_subscription_device_type(obj)
        return {
            'primary': 'اصلی',
            'temporary_repair': 'جایگزین موقت',
            'permanent_replacement': 'جایگزین دائم',
            'replacement': 'جایگزین دائم',
            'replaced': 'اصلی',
            'free': 'آزاد',
        }.get(value)

    def _latest_replacement_relation(self, obj):
        relations = []
        for relation in getattr(obj, '_replacement_relations_as_source', []):
            relations.append(('source', relation))
        for relation in getattr(obj, '_replacement_relations_as_replacement', []):
            relations.append(('replacement', relation))
        if not relations:
            return None, None
        direction, relation = max(
            relations,
            key=lambda item: (item[1].replacement_date, item[1].id),
        )
        return direction, relation

    @extend_schema_field(serializers.IntegerField(allow_null=True, read_only=True))
    def get_replacement_device_id(self, obj):
        direction, relation = self._latest_replacement_relation(obj)
        if not relation:
            return None
        return relation.replacement_device_id if direction == 'source' else relation.source_device_id

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_replacement_device_imei(self, obj):
        direction, relation = self._latest_replacement_relation(obj)
        if not relation:
            return None
        return relation.replacement_device.imei if direction == 'source' else relation.source_device.imei

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_replacement_relation_direction(self, obj):
        direction, relation = self._latest_replacement_relation(obj)
        if not relation:
            return None
        return 'replaced_by' if direction == 'source' else 'replacement_for'

class DriverSerializer(serializers.ModelSerializer):
    release_active_assignment = serializers.BooleanField(write_only=True, required=False)
    national_id = serializers.CharField(required=False, allow_blank=True, max_length=10)
    mobile = serializers.CharField(max_length=11)
    # CharField keeps unchanged legacy values readable/editable without allowing new ones.
    license_type = serializers.CharField(required=False, allow_blank=True, max_length=50)

    organization_name = serializers.CharField(source='organization.name', read_only=True)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request')
        if request and getattr(request.user, 'is_branch_manager', False):
            data['organization'] = None
            data['organization_name'] = None
        return data
    branch_name = serializers.CharField(source='branch.name', read_only=True)
    full_name = serializers.SerializerMethodField()

    class Meta:
        model = Driver
        fields = [
            'id', 'first_name', 'last_name', 'full_name',
            'national_id', 'mobile',
            'personnel_code', 'position',
            'license_number', 'license_type', 'license_expiry',
            'organization', 'organization_name',
            'branch', 'branch_name', 'release_active_assignment',
            'is_archived', 'archived_at',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'is_archived', 'archived_at', 'created_at', 'updated_at']
        extra_kwargs = {
            'organization': {'required': False, 'allow_null': True},
        }

    def validate_national_id(self, value):
        normalized = value.strip().translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789'))
        if not normalized:
            return ''
        if len(normalized) != 10 or not normalized.isascii() or not normalized.isdigit():
            raise serializers.ValidationError('کد ملی باید دقیقاً ۱۰ رقم باشد.')
        return normalized

    def validate_license_type(self, value):
        allowed_values = {choice[0] for choice in Driver.LICENSE_TYPE_CHOICES}
        if value in allowed_values or value == '':
            return value
        if self.instance and value == self.instance.license_type:
            return value
        raise serializers.ValidationError('نوع گواهینامه انتخاب‌شده معتبر نیست.')

    def validate_mobile(self, value):
        normalized = value.strip().translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩', '01234567890123456789'))
        if len(normalized) != 11 or not normalized.startswith('09') or not normalized.isascii() or not normalized.isdigit():
            raise serializers.ValidationError('شماره موبایل باید دقیقاً ۱۱ رقم و با ۰۹ شروع شود.')
        return normalized

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_full_name(self, obj):
        return f'{obj.first_name} {obj.last_name}'

    def validate(self, attrs):
        request = self.context.get('request')
        user = request.user if request else None
        if not user:
            return attrs

        if user.is_site_admin:
            organization = attrs.get('organization', getattr(self.instance, 'organization', None))
            if not organization:
                raise serializers.ValidationError({
                    'organization': 'برای ثبت راننده، انتخاب شرکت الزامی است.'
                })
            organization_changed = bool(
                self.instance and organization.pk != self.instance.organization_id
            )
            if organization_changed:
                raise serializers.ValidationError({
                    'organization': 'شرکت راننده پس از ثبت قابل تغییر نیست.'
                })
            if (not self.instance or organization_changed) and organization.status != 'active':
                raise serializers.ValidationError({
                    'organization': 'ثبت راننده فقط برای شرکت فعال امکان‌پذیر است.'
                })
            branch = attrs.get('branch', getattr(self.instance, 'branch', None))
            if branch and branch.organization_id != organization.pk:
                raise serializers.ValidationError({
                    'branch': 'شعبه انتخاب‌شده متعلق به شرکت انتخاب‌شده نیست.'
                })
            branch_changed = self.instance is None or branch != self.instance.branch
            if branch_changed and branch is not None and branch.status != 'active':
                raise serializers.ValidationError({
                    'branch': 'راننده فقط به شعبه فعال قابل اتصال است.'
                })
            self._validate_active_assignment_transfer(branch, attrs)
            return attrs

        if not (user.is_main_user or user.is_branch_manager):
            raise serializers.ValidationError('اجازه مدیریت رانندگان را ندارید.')
        if not user.organization_id:
            raise serializers.ValidationError('حساب شما به سازمان معتبری متصل نیست.')

        if attrs.get('organization') and attrs['organization'].pk != user.organization_id:
            raise serializers.ValidationError({
                'organization': 'شما فقط می‌توانید برای سازمان خود راننده ثبت کنید.'
            })

        branch = attrs.get('branch', getattr(self.instance, 'branch', None))
        if user.is_branch_manager:
            if not user.branch_id:
                raise serializers.ValidationError('حساب مدیر شعبه به شعبه معتبری متصل نیست.')
            if branch and branch.pk != user.branch_id:
                raise serializers.ValidationError({
                    'branch': 'شما فقط می‌توانید رانندگان شعبه خود را مدیریت کنید.'
                })
            attrs['branch'] = user.branch
        elif branch and branch.organization_id != user.organization_id:
            raise serializers.ValidationError({
                'branch': 'شعبه انتخاب‌شده متعلق به سازمان شما نیست.'
            })

        organization = user.organization
        creating = self.instance is None
        branch_changed = creating or branch != getattr(self.instance, 'branch', None)
        if creating and organization.status != 'active':
            raise serializers.ValidationError({
                'organization': 'ثبت راننده فقط برای شرکت فعال امکان‌پذیر است.'
            })
        if branch_changed and branch is not None and branch.status != 'active':
            raise serializers.ValidationError({
                'branch': 'راننده فقط به شعبه فعال قابل اتصال است.'
            })

        self._validate_active_assignment_transfer(branch, attrs)
        return attrs

    def _validate_active_assignment_transfer(self, branch, attrs):
        if self.instance is None or branch == self.instance.branch:
            return
        active_assignment = self.instance.vehicle_assignments.filter(
            ended_at__isnull=True
        ).select_related('vehicle').first()
        if active_assignment and not attrs.get('release_active_assignment', False):
            raise serializers.ValidationError({
                'branch': (
                    f"این راننده هنوز به خودروی «{active_assignment.vehicle.plate}» تخصیص دارد. "
                    'برای انتقال، ابتدا تخصیص را پایان دهید یا گزینه آزادسازی و انتقال را تأیید کنید.'
                )
            })

    def create(self, validated_data):
        validated_data.pop('release_active_assignment', None)
        # organization رو از کاربر جاری پر کن
        request = self.context.get('request')
        if request and not request.user.is_site_admin and request.user.organization_id:
            validated_data['organization_id'] = request.user.organization_id
        return super().create(validated_data)

class DriverVehicleAssignmentSerializer(serializers.ModelSerializer):
    driver_name = serializers.SerializerMethodField()
    vehicle_plate = serializers.CharField(source='vehicle.plate', read_only=True)
    driver_branch_name = serializers.CharField(source='driver.branch.name', read_only=True)
    vehicle_branch_name = serializers.CharField(source='vehicle.branch.name', read_only=True)
    branch_name = serializers.CharField(source='branch.name', read_only=True, allow_null=True)

    class Meta:
        model = DriverVehicleAssignment
        fields = [
            'id', 'driver', 'driver_name',
            'vehicle', 'vehicle_plate',
            'branch', 'branch_name',
            'driver_branch_name', 'vehicle_branch_name',
            'started_at', 'ended_at', 'created_at',
        ]
        read_only_fields = [
            'id', 'branch', 'branch_name',
            'driver_name', 'vehicle_plate',
            'driver_branch_name', 'vehicle_branch_name', 'created_at',
        ]

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_driver_name(self, obj):
        return str(obj.driver)

    def validate(self, attrs):
        driver = attrs.get('driver', getattr(self.instance, 'driver', None))
        vehicle = attrs.get('vehicle', getattr(self.instance, 'vehicle', None))
        started_at = attrs.get('started_at', getattr(self.instance, 'started_at', None))
        ended_at = attrs.get('ended_at', getattr(self.instance, 'ended_at', None))

        if self.instance:
            immutable_fields = {'driver', 'vehicle', 'started_at'}
            attempted_changes = immutable_fields.intersection(attrs)
            if attempted_changes:
                raise serializers.ValidationError(
                    'راننده، خودرو و زمان شروع تخصیص پس از ثبت قابل تغییر نیستند؛ '
                    'برای تغییر راننده باید تخصیص قبلی پایان یابد و تخصیص جدید ثبت شود.'
                )
            if self.instance.ended_at is not None and (
                'ended_at' in attrs and attrs['ended_at'] != self.instance.ended_at
            ):
                raise serializers.ValidationError(
                    {'ended_at': 'زمان پایان تخصیص ثبت‌شده قابل تغییر یا بازگشایی نیست.'}
                )

        if self.instance is None and ended_at is not None:
            raise serializers.ValidationError({
                'ended_at': 'تخصیص جدید باید بدون زمان پایان ثبت شود؛ برای پایان آن، سابقه فعال را خاتمه دهید.'
            })

        if not driver or not vehicle:
            raise serializers.ValidationError('راننده و خودرو الزامی هستند.')
        if driver.is_archived:
            raise serializers.ValidationError({'driver': 'راننده بایگانی‌شده قابل تخصیص نیست.'})
        if vehicle.is_archived:
            raise serializers.ValidationError({'vehicle': 'خودروی بایگانی‌شده قابل تخصیص راننده نیست.'})

        if driver.organization_id != vehicle.organization_id:
            raise serializers.ValidationError({'vehicle': 'راننده و خودرو باید متعلق به یک سازمان باشند.'})

        request = self.context.get('request')
        user = request.user if request else None
        if user and not user.is_site_admin:
            if not user.organization_id or driver.organization_id != user.organization_id:
                raise serializers.ValidationError({'driver': 'این راننده متعلق به سازمان شما نیست.'})
            if user.is_branch_manager and driver.branch_id != user.branch_id:
                raise serializers.ValidationError({'driver': 'شما فقط می‌توانید رانندگان شعبه خود را مدیریت کنید.'})
            if user.is_branch_manager and vehicle.branch_id and vehicle.branch_id != user.branch_id:
                raise serializers.ValidationError({'vehicle': 'شما فقط می‌توانید خودروهای شعبه خود را مدیریت کنید.'})

        # Enforce the shared-branch rule for new assignments. Existing legacy
        # rows must remain closable even if their historical branch data is incomplete.
        if self.instance is None and (
            not driver.branch_id
            or not vehicle.branch_id
            or driver.branch_id != vehicle.branch_id
        ):
            raise serializers.ValidationError({'vehicle': 'ابتدا راننده و خودرو را به یک شعبه فعال مشترک متصل کنید؛ تخصیص بدون شعبه مشترک مجاز نیست.'})

        if ended_at and ended_at <= started_at:
            raise serializers.ValidationError({'ended_at': 'پایان تخصیص باید بعد از شروع تخصیص باشد.'})

        overlap = DriverVehicleAssignment.objects.all()
        if ended_at:
            overlap = overlap.filter(started_at__lt=ended_at)
        overlap = overlap.filter(
            Q(ended_at__isnull=True) | Q(ended_at__gt=started_at)
        )
        if self.instance:
            overlap = overlap.exclude(pk=self.instance.pk)
        if overlap.filter(driver=driver).exists():
            raise serializers.ValidationError({'driver': 'این راننده در بازه زمانی انتخاب‌شده به خودروی دیگری تخصیص دارد.'})
        if overlap.filter(vehicle=vehicle).exists():
            raise serializers.ValidationError({'vehicle': 'این بازه زمانی با تخصیص دیگری به این خودرو تداخل دارد.'})

        return attrs


class DeviceLifecycleEventSerializer(serializers.ModelSerializer):
    event_type_display = serializers.CharField(source='get_event_type_display', read_only=True)
    reason_display = serializers.CharField(source='get_reason_display', read_only=True)
    device_imei = serializers.CharField(source='device.imei', read_only=True)
    subscription_number = serializers.CharField(source='subscription.contract_number', read_only=True)
    organization_name = serializers.CharField(source='organization.name', read_only=True)
    user_name = serializers.CharField(source='user.full_name', read_only=True)
    vehicle_plate = serializers.CharField(source='vehicle.plate', read_only=True)
    branch_name = serializers.CharField(source='branch.name', read_only=True)
    performed_by_name = serializers.SerializerMethodField()

    class Meta:
        model = DeviceLifecycleEvent
        fields = [
            'id', 'device', 'device_operation', 'device_imei', 'event_type', 'event_type_display',
            'event_date', 'subscription', 'subscription_number',
            'organization', 'organization_name', 'user', 'user_name',
            'vehicle', 'vehicle_plate', 'branch', 'branch_name',
            'reason', 'reason_display', 'description',
            'previous_status', 'new_status', 'performed_by', 'performed_by_name',
            'created_at',
        ]
        read_only_fields = [
            'id', 'device_operation', 'device_imei', 'event_type_display', 'reason_display',
            'subscription_number', 'organization_name', 'user_name',
            'vehicle_plate', 'branch_name', 'previous_status', 'new_status',
            'performed_by', 'performed_by_name', 'created_at',
        ]

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_performed_by_name(self, obj):
        if not obj.performed_by:
            return None
        return obj.performed_by.full_name or obj.performed_by.username

class DeviceReplacementRelationSerializer(serializers.ModelSerializer):
    replacement_type_display = serializers.CharField(source='get_replacement_type_display', read_only=True)
    source_device_imei = serializers.CharField(source='source_device.imei', read_only=True)
    replacement_device_imei = serializers.CharField(source='replacement_device.imei', read_only=True)
    replacement_start_date = serializers.SerializerMethodField()
    replacement_end_date = serializers.SerializerMethodField()
    returned_by_name = serializers.SerializerMethodField()

    class Meta:
        model = DeviceReplacementRelation
        fields = [
            'id', 'source_device', 'source_device_imei',
            'replacement_device', 'replacement_device_imei',
            'replacement_type', 'replacement_type_display',
            'replacement_date', 'replacement_start_date', 'replacement_end_date',
            'returned_at', 'returned_by', 'returned_by_name', 'return_operation',
            'description', 'created_at',
        ]
        read_only_fields = [
            'id', 'source_device_imei', 'replacement_device_imei',
            'replacement_type_display', 'returned_at', 'returned_by',
            'returned_by_name', 'return_operation', 'created_at',
        ]

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_returned_by_name(self, obj):
        if not obj.returned_by_id:
            return None
        return obj.returned_by.full_name or obj.returned_by.username

    @extend_schema_field(serializers.DateField(read_only=True))
    def get_replacement_start_date(self, obj):
        return timezone.localdate(obj.replacement_date)

    @extend_schema_field(serializers.DateField(allow_null=True, read_only=True))
    def get_replacement_end_date(self, obj):
        # The source device's latest contract assignment at replacement time
        # defines the replacement's end date, including historical closed links.
        source_link = obj.source_device.subscription_links.filter(
            assigned_at__lte=obj.replacement_date,
        ).order_by('-assigned_at', '-id').first()
        return source_link.end_date if source_link else None

class DeviceOperationSerializer(serializers.ModelSerializer):
    operation_type_display = serializers.CharField(source='get_operation_type_display', read_only=True)
    device_imei = serializers.CharField(source='device.imei', read_only=True)
    replacement_device_imei = serializers.CharField(source='replacement_device.imei', read_only=True)
    subscription_number = serializers.CharField(source='subscription.contract_number', read_only=True)
    target_subscription_number = serializers.CharField(source='target_subscription.contract_number', read_only=True)
    performed_by_name = serializers.SerializerMethodField()

    class Meta:
        model = DeviceOperation
        fields = [
            'id', 'operation_type', 'operation_type_display',
            'device', 'device_imei',
            'replacement_device', 'replacement_device_imei',
            'subscription', 'subscription_number',
            'target_subscription', 'target_subscription_number',
            'target_organization', 'target_user', 'target_branch', 'target_vehicle',
            'replacement_type', 'reason', 'description',
            'old_status', 'new_status', 'performed_at',
            'performed_by', 'performed_by_name',
        ]
        read_only_fields = [
            'id', 'operation_type_display', 'device_imei', 'replacement_device_imei',
            'subscription_number', 'target_subscription_number',
            'old_status', 'new_status', 'performed_at', 'performed_by', 'performed_by_name',
        ]

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_performed_by_name(self, obj):
        if not obj.performed_by:
            return None
        return obj.performed_by.full_name or obj.performed_by.username

    def validate(self, data):
        if data.get('operation_type') in {'assign_branch', 'release_branch'}:
            raise serializers.ValidationError({
                'operation_type': 'تخصیص و خروج از شعبه باید از مسیر اختصاصی مدیریت شعبه دستگاه انجام شود.'
            })
        if any(device and device.is_archived for device in (data.get('device'), data.get('replacement_device'))):
            raise serializers.ValidationError('برای ثبت عملیات، دستگاه باید از بایگانی خارج باشد.')
        if data.get('replacement_device') and data['replacement_device'].pk == data['device'].pk:
            raise serializers.ValidationError({'replacement_device': 'دستگاه جایگزین نمی‌تواند همان دستگاه قبلی باشد.'})
        return data

    def create(self, validated_data):
        from .device_operations import execute_device_operation
        request = self.context.get('request')
        return execute_device_operation(
            performed_by=request.user,
            **validated_data,
        )


class DeviceOwnershipHistorySerializer(serializers.ModelSerializer):
    device_imei = serializers.CharField(source='device.imei', read_only=True)
    organization_name = serializers.CharField(source='organization.name', read_only=True, allow_null=True)
    owner_name = serializers.SerializerMethodField()

    class Meta:
        model = DeviceOwnershipHistory
        fields = [
            'id', 'device', 'device_imei',
            'organization', 'organization_name', 'owner_user', 'owner_name',
            'started_at', 'ended_at', 'reason', 'created_at',
        ]
        read_only_fields = fields

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_owner_name(self, obj):
        if not obj.owner_user_id:
            return None
        return obj.owner_user.full_name or obj.owner_user.username


class DeviceCustomerAccessPeriodSerializer(serializers.ModelSerializer):
    device_imei = serializers.CharField(source='device.imei', read_only=True)
    organization_name = serializers.CharField(source='organization.name', read_only=True, allow_null=True)
    user_name = serializers.SerializerMethodField()
    subscription_number = serializers.CharField(source='subscription.contract_number', read_only=True, allow_null=True)
    branch_name = serializers.CharField(source='branch.name', read_only=True, allow_null=True)

    class Meta:
        model = DeviceCustomerAccessPeriod
        fields = [
            'id', 'device', 'device_imei',
            'organization', 'organization_name', 'user', 'user_name',
            'subscription', 'subscription_number', 'branch', 'branch_name',
            'started_at', 'ended_at', 'reason', 'created_at',
        ]
        read_only_fields = fields

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_user_name(self, obj):
        if not obj.user_id:
            return None
        return obj.user.full_name or obj.user.username
