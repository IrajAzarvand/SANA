from rest_framework import serializers
from drf_spectacular.utils import extend_schema_field
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from decimal import Decimal, InvalidOperation
from django.utils import timezone
from django.db.models import Q, Sum
from fleet.lifecycle import record_device_lifecycle_event
from fleet.device_operations import _open_customer_access, _open_ownership, _validate_device_customer_assignment
from fleet.customer_access import active_customer_access_periods, authorized_devices_for_user
from fleet.models import DeviceCustomerAccessPeriod, DeviceOperation
from accounts.models import User
from accounts.user_assignment import validate_user_assignment
from .models import (
    Organization,
    Branch,
    OrganizationAuditEvent,
    Subscription,
    SubscriptionDevice,
    SubscriptionPayment,
    SubscriptionInstallmentPlan,
    SubscriptionInstallment,
    SubscriptionPaymentAllocation,
    SubscriptionPaymentReversal,
    SubscriptionPaymentReversalAllocation,
    SubscriptionOperation,
    SubscriptionOperationChange,
)


# ═══════════════════════════════════════════════
# Organization
# ═══════════════════════════════════════════════

class OrganizationStatusCompatibilityMixin:
    """Expose legacy inactive rows as suspended without rewriting stored data."""

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request')
        if not getattr(getattr(request, 'user', None), 'is_site_admin', False):
            data.pop('map_matching_enabled', None)
        if data.get('status') == 'inactive':
            data['status'] = 'suspended'
        return data


class OrganizationSerializer(OrganizationStatusCompatibilityMixin, serializers.ModelSerializer):
    branches_count = serializers.IntegerField(source='branches.count', read_only=True)
    vehicles_count = serializers.IntegerField(source='vehicles.count', read_only=True)
    devices_count = serializers.IntegerField(source='devices.count', read_only=True)
    users_count = serializers.IntegerField(source='users.count', read_only=True)
    subscriptions_count = serializers.IntegerField(source='subscriptions.count', read_only=True)
    drivers_count = serializers.IntegerField(source='drivers.count', read_only=True)
    vehicle_types_count = serializers.IntegerField(source='vehicle_types.count', read_only=True)

    def validate_status(self, value):
        if value == 'archived':
            raise serializers.ValidationError('برای بایگانی شرکت از عملیات آرشیو استفاده کنید.')
        return value

    class Meta:
        model = Organization
        fields = [
            'id', 'name', 'code',
            'registration_number', 'economy_code',
            'phone', 'email', 'address', 'website', 'logo',
            'status', 'map_matching_enabled', 'archived_at', 'archived_by', 'archived_from_status',
            'branches_count', 'vehicles_count', 'devices_count', 'users_count', 'subscriptions_count', 'drivers_count', 'vehicle_types_count',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'map_matching_enabled', 'archived_at', 'archived_by', 'archived_from_status', 'created_at', 'updated_at']


class SubscriptionOrganizationCustomerChangeSerializer(serializers.ModelSerializer):
    """Validated edits to the shared organization profile referenced by contracts."""

    class Meta:
        model = Organization
        fields = (
            'name', 'code', 'registration_number', 'economy_code',
            'phone', 'email', 'address', 'website',
        )


class SubscriptionPersonalCustomerChangeSerializer(serializers.ModelSerializer):
    """Validated edits to the shared personal user profile referenced by contracts."""

    class Meta:
        model = User
        fields = ('first_name', 'last_name', 'mobile', 'national_id', 'address')


class OrganizationSettingsSerializer(OrganizationStatusCompatibilityMixin, serializers.ModelSerializer):
    """Self-service organization profile; lifecycle and identifiers stay read-only."""

    branches_count = serializers.IntegerField(source='branches.count', read_only=True)
    vehicles_count = serializers.IntegerField(source='vehicles.count', read_only=True)
    devices_count = serializers.IntegerField(source='devices.count', read_only=True)
    users_count = serializers.IntegerField(source='users.count', read_only=True)
    subscriptions_count = serializers.IntegerField(source='subscriptions.count', read_only=True)
    drivers_count = serializers.IntegerField(source='drivers.count', read_only=True)
    vehicle_types_count = serializers.IntegerField(source='vehicle_types.count', read_only=True)

    class Meta:
        model = Organization
        fields = [
            'id', 'name', 'code',
            'registration_number', 'economy_code',
            'phone', 'email', 'address', 'website', 'logo',
            'status',
            'branches_count', 'vehicles_count', 'devices_count', 'users_count', 'subscriptions_count', 'drivers_count', 'vehicle_types_count',
            'created_at', 'updated_at',
        ]
        read_only_fields = [
            'id', 'code', 'logo', 'status', 'archived_at', 'archived_by', 'archived_from_status',
            'branches_count', 'vehicles_count', 'devices_count', 'users_count', 'subscriptions_count', 'drivers_count', 'vehicle_types_count',
            'created_at', 'updated_at',
        ]


class OrganizationListSerializer(OrganizationStatusCompatibilityMixin, serializers.ModelSerializer):
    branches_count = serializers.IntegerField(source='branches.count', read_only=True)
    vehicles_count = serializers.IntegerField(source='vehicles.count', read_only=True)
    devices_count = serializers.IntegerField(source='devices.count', read_only=True)
    users_count = serializers.IntegerField(source='users.count', read_only=True)
    subscriptions_count = serializers.IntegerField(source='subscriptions.count', read_only=True)
    drivers_count = serializers.IntegerField(source='drivers.count', read_only=True)
    vehicle_types_count = serializers.IntegerField(source='vehicle_types.count', read_only=True)

    class Meta:
        model = Organization
        fields = [
            'id', 'name', 'code', 'phone', 'status', 'map_matching_enabled',
            'branches_count', 'vehicles_count', 'devices_count', 'users_count', 'subscriptions_count', 'drivers_count', 'vehicle_types_count',
            'created_at',
        ]


class OrganizationAuditEventSerializer(serializers.ModelSerializer):
    actor_name = serializers.SerializerMethodField()

    class Meta:
        model = OrganizationAuditEvent
        fields = [
            'id', 'entity_type', 'entity_id', 'entity_label',
            'event_type', 'event_type_label', 'actor', 'actor_name', 'reason', 'changes',
            'created_at',
        ]
        read_only_fields = fields

    event_type_label = serializers.CharField(source='get_event_type_display', read_only=True)

    def get_actor_name(self, instance):
        actor = instance.actor
        if actor is None:
            return 'سامانه'
        return actor.full_name or actor.username


# ═══════════════════════════════════════════════
# Branch
# ═══════════════════════════════════════════════

def _branch_manager_name(instance):
    managers = getattr(instance, 'active_branch_managers', None)
    if managers is None:
        managers = instance.users.filter(
            role='branch_manager',
            archived_at__isnull=True,
        )
    manager = next(iter(managers), None)
    if manager is None:
        return None
    return manager.full_name or manager.username


class BranchSerializer(serializers.ModelSerializer):
    organization = serializers.PrimaryKeyRelatedField(
        queryset=Organization.objects.all(),
        required=False,
    )
    organization_name = serializers.CharField(source='organization.name', read_only=True)
    manager_name = serializers.SerializerMethodField()

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_manager_name(self, instance):
        return _branch_manager_name(instance)

    def validate_status(self, value):
        if value == 'archived':
            raise serializers.ValidationError('برای بایگانی شعبه از عملیات بایگانی استفاده کنید.')
        return value

    def validate(self, attrs):
        if self.instance is not None and self.instance.status == 'archived':
            raise serializers.ValidationError('شعبه بایگانی‌شده فقط از مسیر بازیابی قابل تغییر است.')
        organization = attrs.get('organization')
        request = self.context.get('request')
        user = getattr(request, 'user', None) if request else None
        if (
            self.instance is None
            and getattr(user, 'is_site_admin', False)
            and organization is None
        ):
            raise serializers.ValidationError({
                'organization': 'برای ایجاد شعبه، انتخاب سازمان الزامی است.'
            })
        # Company managers already have their submitted organization value
        # forcibly replaced with their own organization in BranchViewSet.
        # Preserve that established API behavior; reject cross-tenant moves
        # from site-admin requests rather than silently accepting them.
        if (
            self.instance is not None
            and organization is not None
            and organization.pk != self.instance.organization_id
            and not getattr(user, 'is_main_user', False)
        ):
            raise serializers.ValidationError({
                'organization': 'انتقال شعبه به شرکت دیگر مجاز نیست؛ ارتباط شعبه با شرکت پس از ایجاد ثابت می‌ماند.'
            })
        return attrs

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request')
        if request and (
            getattr(request.user, 'is_branch_manager', False)
            or getattr(request.user, 'is_main_user', False)
        ):
            is_branch_manager = getattr(request.user, 'is_branch_manager', False)
            if is_branch_manager:
                data['organization'] = None
                data['organization_name'] = None
            data['vehicles_count'] = instance.vehicles.filter(
                organization_id=instance.organization_id
            ).count()
            data['devices_count'] = active_customer_access_periods(
                organization_id=instance.organization_id,
                branch_id=instance.pk,
            ).values('device_id').distinct().count()
            data['drivers_count'] = instance.drivers.filter(
                organization_id=instance.organization_id
            ).count()
            if is_branch_manager:
                # Branch managers cannot browse user management.
                data['users_count'] = None
            else:
                data['users_count'] = instance.users.filter(
                    Q(organization_id=instance.organization_id)
                    | Q(organization__isnull=True)
                ).count()
        return data
    vehicles_count = serializers.IntegerField(source='vehicles.count', read_only=True)
    devices_count = serializers.IntegerField(source='devices.count', read_only=True)
    drivers_count = serializers.IntegerField(source='drivers.count', read_only=True)
    users_count = serializers.IntegerField(source='users.count', read_only=True)

    class Meta:
        model = Branch
        fields = [
            'id', 'organization', 'organization_name',
            'name', 'code', 'phone', 'address', 'status', 'manager_name',
            'archived_at', 'archived_by', 'archived_from_status',
            'vehicles_count', 'devices_count', 'drivers_count', 'users_count',
            'created_at', 'updated_at',
        ]
        read_only_fields = [
            'id', 'archived_at', 'archived_by', 'archived_from_status',
            'created_at', 'updated_at',
        ]


class BranchListSerializer(serializers.ModelSerializer):
    organization_name = serializers.CharField(source='organization.name', read_only=True)
    manager_name = serializers.SerializerMethodField()

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_manager_name(self, instance):
        return _branch_manager_name(instance)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request')
        if request and (
            getattr(request.user, 'is_branch_manager', False)
            or getattr(request.user, 'is_main_user', False)
        ):
            is_branch_manager = getattr(request.user, 'is_branch_manager', False)
            if is_branch_manager:
                data['organization'] = None
                data['organization_name'] = None
            data['vehicles_count'] = instance.vehicles.filter(
                organization_id=instance.organization_id
            ).count()
            data['devices_count'] = active_customer_access_periods(
                organization_id=instance.organization_id,
                branch_id=instance.pk,
            ).values('device_id').distinct().count()
            data['drivers_count'] = instance.drivers.filter(
                organization_id=instance.organization_id
            ).count()
            if is_branch_manager:
                data['users_count'] = None
            else:
                data['users_count'] = instance.users.filter(
                    Q(organization_id=instance.organization_id)
                    | Q(organization__isnull=True)
                ).count()
        return data
    vehicles_count = serializers.IntegerField(source='vehicles.count', read_only=True)
    devices_count = serializers.IntegerField(source='devices.count', read_only=True)
    drivers_count = serializers.IntegerField(source='drivers.count', read_only=True)
    users_count = serializers.IntegerField(source='users.count', read_only=True)

    class Meta:
        model = Branch
        fields = [
            'id', 'organization', 'organization_name',
            'name', 'code', 'phone', 'status', 'manager_name',
            'archived_at', 'archived_by',
            'vehicles_count', 'devices_count', 'drivers_count', 'users_count',
            'created_at',
        ]


# ═══════════════════════════════════════════════
# SubscriptionDevice
# ═══════════════════════════════════════════════

class SubscriptionDeviceReplacementRelationSchemaSerializer(serializers.Serializer):
    direction = serializers.CharField(read_only=True)
    label = serializers.CharField(read_only=True)
    replacement_type = serializers.CharField(read_only=True)
    replacement_type_display = serializers.CharField(read_only=True)
    replacement_date = serializers.DateTimeField(read_only=True)
    replacement_start_date = serializers.DateField(read_only=True)
    replacement_end_date = serializers.DateField(read_only=True, allow_null=True)
    related_device_id = serializers.IntegerField(read_only=True)
    related_device_imei = serializers.CharField(read_only=True)
    related_device_model = serializers.CharField(read_only=True, allow_null=True)
    related_device_sim = serializers.CharField(read_only=True, allow_null=True)
    related_device_status = serializers.CharField(read_only=True, allow_null=True)
    related_device_status_display = serializers.CharField(read_only=True, allow_null=True)


class SubscriptionDeviceSerializer(serializers.ModelSerializer):
    branch_id = serializers.PrimaryKeyRelatedField(
        source='branch',
        queryset=Branch.objects.filter(status='active'),
        required=False,
        allow_null=True,
        write_only=True,
    )
    device_imei = serializers.SerializerMethodField()
    device_model = serializers.SerializerMethodField()
    device_model_manufacturer = serializers.SerializerMethodField()
    device_sim = serializers.SerializerMethodField()
    vehicle_plate = serializers.SerializerMethodField()
    management_status = serializers.SerializerMethodField()
    management_status_display = serializers.SerializerMethodField()
    replacement_relation = serializers.SerializerMethodField()
    is_active = serializers.BooleanField(read_only=True)
    is_expired = serializers.BooleanField(read_only=True)
    days_until_expiry = serializers.IntegerField(read_only=True)

    class Meta:
        model = SubscriptionDevice
        fields = [
            'id',
            'subscription',
            'branch_id',
            'device', 'device_imei', 'device_model', 'device_model_manufacturer', 'device_sim',
            'vehicle_plate',
            'management_status', 'management_status_display', 'replacement_relation',
            'start_date', 'end_date',
            'assigned_at', 'unassigned_at',
            'is_active', 'is_expired', 'days_until_expiry',
        ]
        read_only_fields = ['id', 'assigned_at', 'unassigned_at']
        extra_kwargs = {
            'start_date': {'required': False},
            'end_date': {'required': False},
        }

    def _is_site_admin(self):
        request = self.context.get('request')
        user = getattr(request, 'user', None) if request else None
        return bool(
            user and getattr(user, 'is_authenticated', False)
            and getattr(user, 'is_site_admin', False)
        )

    def _can_view_device_details(self, obj):
        # Accept either a SubscriptionDevice row or a related Device row.
        device_id = getattr(obj, 'device_id', getattr(obj, 'pk', None))
        if device_id is None:
            return False

        cache = getattr(self, '_device_visibility_cache', None)
        if cache is None:
            cache = self._device_visibility_cache = {}
        if device_id in cache:
            return cache[device_id]

        request = self.context.get('request')
        user = getattr(request, 'user', None) if request else None
        if not user or not getattr(user, 'is_authenticated', False):
            cache[device_id] = False
        elif self._is_site_admin():
            cache[device_id] = True
        else:
            cache[device_id] = authorized_devices_for_user(user).filter(
                pk=device_id
            ).exists()
        return cache[device_id]

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_device_imei(self, obj):
        return obj.device.imei if self._can_view_device_details(obj) else None

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_device_model(self, obj):
        if not self._can_view_device_details(obj):
            return None
        return obj.device.device_model.name if obj.device.device_model else None

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_device_model_manufacturer(self, obj):
        if not self._can_view_device_details(obj):
            return None
        return obj.device.device_model.manufacturer if obj.device.device_model else None

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_device_sim(self, obj):
        return obj.device.sim_number if self._can_view_device_details(obj) else None

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_vehicle_plate(self, obj):
        if not self._can_view_device_details(obj) or not obj.device.vehicle_id:
            return None
        request = self.context.get('request')
        user = getattr(request, 'user', None) if request else None
        from fleet.serializers import _device_vehicle_visible_to_user
        if not _device_vehicle_visible_to_user(obj.device, user):
            return None
        return obj.device.vehicle.plate

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_management_status(self, obj):
        return obj.device.management_status if self._is_site_admin() else None

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_management_status_display(self, obj):
        return obj.device.get_management_status_display() if self._is_site_admin() else None

    @extend_schema_field(SubscriptionDeviceReplacementRelationSchemaSerializer(allow_null=True))
    def get_replacement_relation(self, obj):
        device = obj.device
        is_admin = self._is_site_admin()
        if not self._can_view_device_details(obj):
            return None

        def related_is_visible(related_device):
            return is_admin or self._can_view_device_details(related_device)

        def serialize_relation(relation, related, direction, label):
            if not related_is_visible(related):
                return None
            if direction == 'replacement':
                source_link = relation.source_device.subscription_links.filter(
                    subscription=obj.subscription,
                    assigned_at__lte=relation.replacement_date,
                ).order_by('-assigned_at', '-id').first()
                if source_link is None:
                    return None
                replacement_end_date = source_link.end_date
            else:
                if relation.replacement_date < obj.assigned_at:
                    return None
                if obj.unassigned_at and relation.replacement_date > obj.unassigned_at:
                    return None
                replacement_end_date = obj.end_date
            return {
                'direction': direction,
                'label': label,
                'replacement_type': relation.replacement_type,
                'replacement_type_display': relation.get_replacement_type_display(),
                'replacement_date': relation.replacement_date,
                'replacement_start_date': timezone.localdate(relation.replacement_date),
                'replacement_end_date': replacement_end_date,
                'related_device_id': related.id,
                'related_device_imei': related.imei,
                'related_device_model': related.device_model.name if related.device_model else None,
                'related_device_sim': related.sim_number,
                'related_device_status': related.management_status if is_admin else None,
                'related_device_status_display': related.get_management_status_display() if is_admin else None,
            }

        # An incoming relation makes this device a replacement, even if it was
        # subsequently used as the source of another replacement.
        for relation in device.replacement_relations_as_replacement.all():
            result = serialize_relation(
                relation,
                relation.source_device,
                'replacement',
                'جایگزین موقت' if relation.replacement_type == 'temporary_repair' else 'جایگزین دائم',
            )
            if result:
                return result

        for relation in device.replacement_relations_as_source.all():
            result = serialize_relation(
                relation,
                relation.replacement_device,
                'replaced',
                'دستگاه اصلی - جایگزین شده',
            )
            if result:
                return result

        return None

    def validate(self, data):
        # Device assignment dates default to the full contract window.
        subscription = data.get('subscription') or getattr(self.instance, 'subscription', None)
        if subscription is None:
            raise serializers.ValidationError({'subscription': 'قرارداد الزامی است.'})
        start_date = data.get('start_date', getattr(self.instance, 'start_date', subscription.start_date))
        end_date = data.get('end_date', getattr(self.instance, 'end_date', subscription.end_date))
        if start_date > end_date:
            raise serializers.ValidationError({'end_date': 'تاریخ پایان دستگاه باید بعد از تاریخ شروع باشد.'})
        if start_date < subscription.start_date or end_date > subscription.end_date:
            raise serializers.ValidationError({'start_date': 'بازه اختصاص دستگاه باید داخل بازه قرارداد باشد.'})

        data['start_date'] = start_date
        data['end_date'] = end_date

        # چک کن دستگاه قبلاً توی قرارداد فعال دیگه نباشه
        device = data.get('device')
        if device and self.instance is None:
            active_link = device.subscription_links.filter(unassigned_at__isnull=True).first()
            if active_link:
                raise serializers.ValidationError({
                    'device': f'دستگاه {device.imei} در قرارداد فعال دیگری است'
                })
        if device and subscription:
            _validate_device_customer_assignment(device, subscription)

        branch = data.get('branch')
        if branch is not None:
            if (
                subscription.customer_type != 'organization'
                or subscription.organization_id is None
                or branch.organization_id != subscription.organization_id
                or branch.status != 'active'
            ):
                raise serializers.ValidationError({
                    'branch_id': 'شعبه باید فعال و متعلق به سازمان قرارداد انتخاب‌شده باشد.'
                })
            if device and device.vehicle_id:
                vehicle = device.vehicle
                if (
                    vehicle.organization_id != subscription.organization_id
                    or vehicle.owner_user_id is not None
                ):
                    raise serializers.ValidationError({
                        'branch_id': 'خودروی متصل به دستگاه باید متعلق به سازمان قرارداد باشد.'
                    })
        # چک ترتیب تاریخ‌ها
        if data.get('start_date') and data.get('end_date'):
            if data['start_date'] > data['end_date']:
                raise serializers.ValidationError({
                    'end_date': 'تاریخ پایان باید بعد از تاریخ شروع باشد'
                })

        # هر دستگاه قرارداد باید کاملاً داخل بازه قرارداد باشد.
        if subscription and data.get('start_date') and data.get('end_date'):
            if data['start_date'] < subscription.start_date:
                raise serializers.ValidationError({
                    'start_date': 'تاریخ شروع دستگاه نمی‌تواند قبل از شروع قرارداد باشد'
                })
            if data['end_date'] > subscription.end_date:
                raise serializers.ValidationError({
                    'end_date': 'تاریخ پایان دستگاه نمی‌تواند بعد از پایان قرارداد باشد'
                })

        return data

    def create(self, validated_data):
        from django.db import transaction

        device = validated_data['device']
        subscription = validated_data['subscription']
        branch_was_supplied = 'branch' in validated_data
        branch = validated_data.pop('branch', None)
        old_management_status = device.management_status
        _validate_device_customer_assignment(device, subscription)

        if branch is not None and (
            subscription.customer_type != 'organization'
            or branch.organization_id != subscription.organization_id
            or branch.status != 'active'
        ):
            raise serializers.ValidationError({
                'branch_id': 'شعبه باید فعال و متعلق به سازمان قرارداد انتخاب‌شده باشد.'
            })

        with transaction.atomic():
            try:
                instance = super().create(validated_data)
            except DjangoValidationError as exc:
                raise serializers.ValidationError({'device': exc.messages}) from exc
            device = instance.device
            subscription = instance.subscription

            # Contract and optional branch assignment are created together so
            # future-dated device links do not depend on the live branch API.
            device.branch = branch
            if device.vehicle_id and (branch is not None or branch_was_supplied):
                vehicle = device.vehicle
                vehicle.branch = branch
                vehicle.save(update_fields=['branch', 'updated_at'])

            # Contract assignment changes the current holder, never legal ownership.
            if subscription.organization:
                device.current_holder_organization = subscription.organization
                device.current_holder_user = None
            elif subscription.user:
                device.current_holder_organization = None
                device.current_holder_user = subscription.user

            if device.management_status == 'warehouse':
                device.management_status = 'installed'

            device.save()
            if device.organization_id or device.owner_user_id:
                _open_ownership(
                    device,
                    organization=device.organization,
                    user=device.owner_user,
                    reason='contract_assignment',
                )
            _open_customer_access(
                device,
                subscription=subscription,
                branch=branch,
                organization=subscription.organization,
                user=subscription.user,
                reason='contract_assignment',
            )
            request = self.context.get('request')
            if branch is not None:
                branch_operation = DeviceOperation.objects.create(
                    operation_type='assign_branch',
                    device=device,
                    subscription=subscription,
                    target_branch=branch,
                    reason='other',
                    description=f'اختصاص دستگاه به شعبه «{branch.name}» هم‌زمان با اتصال به قرارداد «{subscription.contract_number}».',
                    old_status=old_management_status,
                    performed_by=request.user if request else None,
                )
                branch_operation.new_status = device.management_status
                branch_operation.save(update_fields=['new_status'])

            record_device_lifecycle_event(
                device=device,
                event_type='assigned_to_contract',
                performed_by=request.user if request else None,
                subscription=subscription,
                organization=subscription.organization,
                user=subscription.user,
                description=f'دستگاه به قرارداد {subscription.contract_number} اضافه شد.',
            )
            return instance

    
# ═══════════════════════════════════════════════
# SubscriptionPayment
# ═══════════════════════════════════════════════

class SubscriptionPaymentAllocationSerializer(serializers.ModelSerializer):
    installment_number = serializers.IntegerField(source='installment.number', read_only=True)
    due_date = serializers.DateField(source='installment.due_date', read_only=True)

    class Meta:
        model = SubscriptionPaymentAllocation
        fields = ['id', 'allocation_type', 'installment', 'installment_number', 'due_date', 'amount', 'created_at']
        read_only_fields = fields


class SubscriptionPaymentReversalAllocationSerializer(serializers.ModelSerializer):
    class Meta:
        model = SubscriptionPaymentReversalAllocation
        fields = ['id', 'allocation', 'amount', 'created_at']
        read_only_fields = fields


class SubscriptionPaymentReversalSerializer(serializers.ModelSerializer):
    performed_by_name = serializers.SerializerMethodField()
    allocation_reversals = SubscriptionPaymentReversalAllocationSerializer(many=True, read_only=True)

    class Meta:
        model = SubscriptionPaymentReversal
        fields = [
            'id', 'amount', 'reason', 'performed_by', 'performed_by_name',
            'operation', 'allocation_reversals', 'created_at',
        ]
        read_only_fields = fields

    def get_performed_by_name(self, instance):
        actor = instance.performed_by
        return actor.full_name or actor.username


class SubscriptionPaymentSerializer(serializers.ModelSerializer):
    payment_date = serializers.DateField(source='received_at')
    allocations = SubscriptionPaymentAllocationSerializer(many=True, read_only=True)
    reversals = SubscriptionPaymentReversalSerializer(many=True, read_only=True)
    unallocated_amount = serializers.SerializerMethodField()

    class Meta:
        model = SubscriptionPayment
        fields = [
            'id', 'subscription', 'amount', 'payment_date',
            'description', 'operation', 'allocations', 'reversals',
            'unallocated_amount', 'created_at',
        ]
        read_only_fields = ['id', 'created_at', 'allocations', 'reversals', 'unallocated_amount']
        extra_kwargs = {'amount': {'min_value': 1}}

    def validate_payment_date(self, value):
        if value > timezone.localdate():
            raise serializers.ValidationError('تاریخ دریافت وجه نمی‌تواند در آینده باشد')
        return value

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_unallocated_amount(self, obj):
        from .financial import payment_unallocated_amount
        return str(payment_unallocated_amount(obj))


class SubscriptionInstallmentSerializer(serializers.ModelSerializer):
    paid_amount = serializers.SerializerMethodField()
    remaining_amount = serializers.SerializerMethodField()
    is_overdue = serializers.SerializerMethodField()

    class Meta:
        model = SubscriptionInstallment
        fields = ['id', 'number', 'amount', 'due_date', 'status', 'paid_amount', 'remaining_amount', 'is_overdue']
        read_only_fields = fields

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_paid_amount(self, obj):
        from .financial import installment_allocated_amount
        return str(installment_allocated_amount(obj))

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_remaining_amount(self, obj):
        from .financial import installment_remaining_amount
        return str(installment_remaining_amount(obj))

    @extend_schema_field(serializers.BooleanField(read_only=True))
    def get_is_overdue(self, obj):
        return obj.due_date < timezone.localdate() and Decimal(self.get_remaining_amount(obj)) > 0


class SubscriptionInstallmentPlanSerializer(serializers.ModelSerializer):
    installments = SubscriptionInstallmentSerializer(many=True, read_only=True)

    class Meta:
        model = SubscriptionInstallmentPlan
        fields = [
            'id', 'version', 'scheduled_amount', 'installment_count',
            'interval_months', 'calculation_mode', 'surplus_policy',
            'status', 'created_at', 'created_by', 'installments',
        ]
        read_only_fields = fields


# ═══════════════════════════════════════════════
# SubscriptionOperation
# ═══════════════════════════════════════════════

class SubscriptionOperationChangeSerializer(serializers.ModelSerializer):
    class Meta:
        model = SubscriptionOperationChange
        fields = ['id', 'entity_type', 'field_name', 'old_value', 'new_value']
        read_only_fields = ['id']


class SubscriptionOperationAssociationSnapshotSchemaSerializer(serializers.Serializer):
    device_id = serializers.IntegerField(read_only=True, allow_null=True)
    device_imei = serializers.CharField(read_only=True, allow_null=True)
    device_model = serializers.CharField(read_only=True, allow_null=True)
    device_start_date = serializers.DateField(read_only=True)
    device_end_date = serializers.DateField(read_only=True)
    branch_id = serializers.IntegerField(read_only=True, allow_null=True)
    branch_name = serializers.CharField(read_only=True, allow_null=True)
    vehicle_id = serializers.IntegerField(read_only=True, allow_null=True)
    vehicle_plate = serializers.CharField(read_only=True, allow_null=True)
    as_of = serializers.DateField(read_only=True)


class SubscriptionOperationDeviceLinkSchemaSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    device_id = serializers.IntegerField(read_only=True)
    device_imei = serializers.CharField(read_only=True, allow_null=True)
    device_model = serializers.CharField(read_only=True, allow_null=True)
    device_sim = serializers.CharField(read_only=True, allow_null=True)
    vehicle_plate = serializers.CharField(read_only=True, allow_null=True)
    start_date = serializers.DateField(read_only=True)
    end_date = serializers.DateField(read_only=True)
    assigned_at = serializers.DateTimeField(read_only=True)
    unassigned_at = serializers.DateTimeField(read_only=True, allow_null=True)


class SubscriptionOperationSerializer(serializers.ModelSerializer):
    operation_type_display = serializers.CharField(source='get_operation_type_display', read_only=True)
    performed_by_name = serializers.SerializerMethodField()
    changes = serializers.SerializerMethodField()
    association_snapshot = serializers.SerializerMethodField()
    added_devices = serializers.SerializerMethodField()
    removed_devices = serializers.SerializerMethodField()
    payments = SubscriptionPaymentSerializer(many=True, read_only=True)

    class Meta:
        model = SubscriptionOperation
        fields = [
            'id', 'subscription', 'operation_type', 'operation_type_display',
            'performed_at', 'performed_by', 'performed_by_name',
            'old_start_date', 'new_start_date', 'old_end_date', 'new_end_date',
            'old_status', 'new_status', 'notes', 'changes', 'association_snapshot',
            'added_devices', 'removed_devices', 'payments',
        ]
        read_only_fields = ['id', 'performed_at', 'performed_by']

    @extend_schema_field(SubscriptionOperationChangeSerializer(many=True))
    def get_changes(self, obj):
        return SubscriptionOperationChangeSerializer(
            obj.changes.exclude(entity_type='SubscriptionExpirySnapshot'),
            many=True,
            context=self.context,
        ).data

    @extend_schema_field(SubscriptionOperationAssociationSnapshotSchemaSerializer(many=True))
    def get_association_snapshot(self, obj):
        import json

        request = self.context.get('request')
        user = request.user if request else None
        subscription = obj.subscription
        # This is immutable history belonging to the contract's customer.
        # Current device authorization is intentionally not used here: it ends
        # when a contract expires or a device is later removed/transferred.
        can_view_snapshot = bool(
            user
            and getattr(user, 'is_authenticated', False)
            and (
                getattr(user, 'is_site_admin', False)
                or (
                    getattr(user, 'is_main_user', False)
                    and subscription.organization_id
                    and user.organization_id == subscription.organization_id
                )
                or (
                    getattr(user, 'is_personal_user', False)
                    and subscription.user_id
                    and user.pk == subscription.user_id
                )
            )
        )

        snapshots = []
        for change in obj.changes.filter(entity_type='SubscriptionExpirySnapshot').order_by('id'):
            try:
                snapshot = json.loads(change.old_value)
            except (TypeError, ValueError):
                continue
            if not can_view_snapshot:
                snapshot.update({
                    'device_id': None,
                    'device_imei': None,
                    'device_model': None,
                    'branch_id': None,
                    'branch_name': None,
                    'vehicle_id': None,
                    'vehicle_plate': None,
                })
            snapshots.append(snapshot)
        return snapshots

    def _serialize_device_links(self, links):
        from fleet.serializers import _device_vehicle_visible_to_user

        request = self.context.get('request')
        user = request.user if request else None
        if user and getattr(user, 'is_site_admin', False):
            visible_device_ids = None
        elif user and getattr(user, 'is_authenticated', False):
            from fleet.customer_access import authorized_devices_for_user
            visible_device_ids = set(
                authorized_devices_for_user(user).values_list('pk', flat=True)
            )
        else:
            visible_device_ids = set()

        serialized = []
        for link in links.select_related('device__device_model', 'device__vehicle').all():
            device = link.device
            can_view_current_details = (
                visible_device_ids is None
                or device.pk in visible_device_ids
            )
            serialized.append({
                'id': link.id,
                'device_id': link.device_id,
                'device_imei': device.imei if can_view_current_details else None,
                'device_model': (
                    device.device_model.name
                    if can_view_current_details and device.device_model else None
                ),
                'device_sim': device.sim_number if can_view_current_details else None,
                'vehicle_plate': (
                    device.vehicle.plate
                    if (
                        can_view_current_details
                        and device.vehicle_id
                        and _device_vehicle_visible_to_user(device, user)
                    ) else None
                ),
                'start_date': link.start_date,
                'end_date': link.end_date,
                'assigned_at': link.assigned_at,
                'unassigned_at': link.unassigned_at,
            })
        return serialized

    @extend_schema_field(SubscriptionOperationDeviceLinkSchemaSerializer(many=True))
    def get_added_devices(self, obj):
        return self._serialize_device_links(obj.added_devices)

    @extend_schema_field(SubscriptionOperationDeviceLinkSchemaSerializer(many=True))
    def get_removed_devices(self, obj):
        return self._serialize_device_links(obj.removed_devices)

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_performed_by_name(self, obj):
        if not obj.performed_by:
            return None
        return obj.performed_by.full_name or obj.performed_by.username


# Subscription
# ═══════════════════════════════════════════════

def _subscription_due_balances(obj):
    """Return net overdue/future balances after applying unallocated contract credit."""
    from decimal import Decimal
    from .financial import installment_allocated_amount

    plan = obj.installment_plans.filter(status='active').first()
    if not plan:
        return Decimal('0'), Decimal('0')

    today = timezone.localdate()
    overdue = Decimal('0')
    future = Decimal('0')
    active_installments = list(plan.installments.filter(status='active'))
    for installment in active_installments:
        allocated = installment_allocated_amount(installment)
        remaining = max(Decimal(installment.amount) - allocated, Decimal('0'))
        if installment.due_date < today:
            overdue += remaining
        else:
            future += remaining

    # Only receipts after the active schedule was created affect its displayed
    # remainder. Reversals reduce received credit and reopen reversed allocations.
    post_plan_payments = obj.payments.filter(
        created_at__gt=plan.created_at,
    ).prefetch_related('reversals')
    post_plan_receipts = sum(
        (
            Decimal(payment.amount)
            - sum((Decimal(item.amount) for item in payment.reversals.all()), Decimal('0'))
            for payment in post_plan_payments
        ),
        Decimal('0'),
    )
    applied_to_active_plan = sum(
        (installment_allocated_amount(item) for item in active_installments),
        Decimal('0'),
    )
    credit = max(
        Decimal(post_plan_receipts) - Decimal(applied_to_active_plan),
        Decimal('0'),
    )

    overdue_credit = min(overdue, credit)
    overdue -= overdue_credit
    future = max(future - max(credit - overdue_credit, Decimal('0')), Decimal('0'))
    return overdue, future


def _subscription_total_payment_amount(subscription):
    from .financial import subscription_received_total
    return subscription_received_total(subscription)


class SubscriptionSerializer(serializers.ModelSerializer):
    """سریالایزر کامل قرارداد با nested"""

    customer_name = serializers.CharField(source='get_customer_name', read_only=True)
    organization_name = serializers.CharField(source='organization.name', read_only=True)
    organization_code = serializers.CharField(source='organization.code', read_only=True)
    organization_phone = serializers.CharField(source='organization.phone', read_only=True)
    organization_email = serializers.CharField(source='organization.email', read_only=True)
    user_name = serializers.CharField(source='user.full_name', read_only=True)
    user_mobile = serializers.CharField(source='user.mobile', read_only=True)
    user_national_id = serializers.CharField(source='user.national_id', read_only=True)
    user_address = serializers.CharField(source='user.address', read_only=True)
    organization_registration_number = serializers.CharField(source='organization.registration_number', read_only=True)
    organization_economy_code = serializers.CharField(source='organization.economy_code', read_only=True)
    organization_address = serializers.CharField(source='organization.address', read_only=True)
    organization_status = serializers.SerializerMethodField()

    # status محاسبه‌شده
    status = serializers.CharField(source='computed_status', read_only=True)
    days_until_expiry = serializers.IntegerField(read_only=True)
    is_active = serializers.BooleanField(read_only=True)
    is_expiring_soon = serializers.BooleanField(read_only=True)

    # فقط دستگاه‌های فعال (unassigned_at=None)
    devices = serializers.SerializerMethodField()
    payments = SubscriptionPaymentSerializer(many=True, read_only=True)
    operations = SubscriptionOperationSerializer(many=True, read_only=True)
    installment_plan = serializers.SerializerMethodField()
    installment_plan_history = serializers.SerializerMethodField()

    device_count = serializers.SerializerMethodField()
    active_device_count = serializers.SerializerMethodField()
    total_payment_amount = serializers.SerializerMethodField()
    paid_payment_amount = serializers.SerializerMethodField()
    future_payment_amount = serializers.SerializerMethodField()
    outstanding_payment_amount = serializers.SerializerMethodField()
    overdue_balance = serializers.SerializerMethodField()
    future_due_balance = serializers.SerializerMethodField()
    unallocated_credit = serializers.SerializerMethodField()


    class Meta:
        model = Subscription
        fields = [
            'id', 'contract_number',
            'customer_type',
            'organization', 'organization_name', 'organization_code',
            'organization_phone', 'organization_email',
            'user', 'user_name', 'user_mobile', 'user_national_id', 'user_address',
            'organization_registration_number', 'organization_economy_code', 'organization_address', 'organization_status',
            'customer_name',
            'start_date', 'end_date',
            'price', 'status', 'notes',
            'days_until_expiry', 'is_active', 'is_expiring_soon',
            'device_count', 'active_device_count',
            'total_payment_amount', 'paid_payment_amount', 'future_payment_amount',
            'outstanding_payment_amount', 'overdue_balance',
            'future_due_balance', 'unallocated_credit', 'installment_plan', 'installment_plan_history',
            'devices', 'payments', 'operations',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    @extend_schema_field(SubscriptionDeviceSerializer(many=True))
    def get_devices(self, obj):
        """فقط لینک‌های فعال (unassigned_at=None) رو برگردون"""
        active_links = (
            obj.subscription_devices
            .filter(unassigned_at__isnull=True)
            .select_related('device__device_model', 'device__vehicle')
            .prefetch_related(
                'device__replacement_relations_as_source__replacement_device__device_model',
                'device__replacement_relations_as_replacement__source_device__device_model',
            )
        )
        return SubscriptionDeviceSerializer(
            active_links, many=True, context=self.context
        ).data

    @extend_schema_field(serializers.IntegerField(read_only=True))
    def get_device_count(self, obj):
        return obj.subscription_devices.filter(unassigned_at__isnull=True).count()

    @extend_schema_field(serializers.IntegerField(read_only=True))
    def get_active_device_count(self, obj):
        return obj.active_device_count

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_total_payment_amount(self, obj):
        return str(_subscription_total_payment_amount(obj))

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_paid_payment_amount(self, obj):
        return str(_subscription_total_payment_amount(obj))

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_future_payment_amount(self, obj):
        return str(self.get_future_due_balance(obj))

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_outstanding_payment_amount(self, obj):
        return str(max(obj.price - _subscription_total_payment_amount(obj), Decimal('0')))

    @extend_schema_field(SubscriptionInstallmentPlanSerializer(allow_null=True))
    def get_installment_plan(self, obj):
        plan = obj.installment_plans.filter(status='active').prefetch_related('installments__allocations').first()
        return SubscriptionInstallmentPlanSerializer(plan).data if plan else None

    @extend_schema_field(SubscriptionInstallmentPlanSerializer(many=True))
    def get_installment_plan_history(self, obj):
        plans = obj.installment_plans.prefetch_related('installments__allocations').order_by('-version')
        return SubscriptionInstallmentPlanSerializer(plans, many=True).data

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_overdue_balance(self, obj):
        return str(_subscription_due_balances(obj)[0])

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_future_due_balance(self, obj):
        return str(_subscription_due_balances(obj)[1])

    @extend_schema_field(serializers.CharField(read_only=True, allow_null=True))
    def get_organization_status(self, obj):
        if not obj.organization_id:
            return None
        value = obj.organization.status
        return 'suspended' if value == 'inactive' else value

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_unallocated_credit(self, obj):
        from .financial import payment_unallocated_amount
        return str(sum(
            (payment_unallocated_amount(payment) for payment in obj.payments.all()),
            Decimal('0'),
        ))

class SubscriptionListSerializer(serializers.ModelSerializer):
    """سریالایزر سبک برای لیست"""

    customer_name = serializers.CharField(source='get_customer_name', read_only=True)
    status = serializers.CharField(source='computed_status', read_only=True)
    days_until_expiry = serializers.IntegerField(read_only=True)
    is_expiring_soon = serializers.BooleanField(read_only=True)
    device_count = serializers.SerializerMethodField()
    active_device_count = serializers.SerializerMethodField()
    total_payment_amount = serializers.SerializerMethodField()
    paid_payment_amount = serializers.SerializerMethodField()
    future_payment_amount = serializers.SerializerMethodField()
    outstanding_payment_amount = serializers.SerializerMethodField()
    overdue_balance = serializers.SerializerMethodField()
    future_due_balance = serializers.SerializerMethodField()
    unallocated_credit = serializers.SerializerMethodField()

    class Meta:
        model = Subscription
        fields = [
            'id', 'contract_number',
            'customer_type',
            'customer_name',
            'start_date', 'end_date',
            'price', 'status',
            'days_until_expiry', 'is_expiring_soon',
            'device_count', 'active_device_count',
            'total_payment_amount', 'paid_payment_amount',
            'future_payment_amount', 'outstanding_payment_amount',
            'overdue_balance', 'future_due_balance', 'unallocated_credit',
        ]

    @extend_schema_field(serializers.IntegerField(read_only=True))
    def get_device_count(self, obj):
        return obj.subscription_devices.filter(unassigned_at__isnull=True).count()

    @extend_schema_field(serializers.IntegerField(read_only=True))
    def get_active_device_count(self, obj):
        return obj.active_device_count

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_total_payment_amount(self, obj):
        return str(_subscription_total_payment_amount(obj))

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_paid_payment_amount(self, obj):
        return str(_subscription_total_payment_amount(obj))

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_future_payment_amount(self, obj):
        return str(self.get_future_due_balance(obj))

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_outstanding_payment_amount(self, obj):
        return str(max(obj.price - _subscription_total_payment_amount(obj), Decimal('0')))

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_overdue_balance(self, obj):
        return str(_subscription_due_balances(obj)[0])

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_future_due_balance(self, obj):
        return str(_subscription_due_balances(obj)[1])

    @extend_schema_field(serializers.CharField(read_only=True))
    def get_unallocated_credit(self, obj):
        from .financial import payment_unallocated_amount
        return str(sum(
            (payment_unallocated_amount(payment) for payment in obj.payments.all()),
            Decimal('0'),
        ))


# ═══════════════════════════════════════════════
# Wizard — ساخت قرارداد یکجا
# ═══════════════════════════════════════════════

class SubscriptionWizardDeviceSerializer(serializers.Serializer):
    """اطلاعات یک دستگاه در Wizard"""
    device_id = serializers.IntegerField(min_value=1)
    start_date = serializers.DateField()
    end_date = serializers.DateField()


class SubscriptionWizardPaymentSerializer(serializers.Serializer):
    """دریافتی واقعی هنگام عقد قرارداد"""
    amount = serializers.DecimalField(max_digits=15, decimal_places=0, min_value=1)
    payment_date = serializers.DateField()
    description = serializers.CharField(required=False, allow_blank=True)

    def validate_payment_date(self, value):
        if value > timezone.localdate():
            raise serializers.ValidationError('تاریخ دریافت وجه نمی‌تواند در آینده باشد')
        return value


class SubscriptionWizardSerializer(serializers.Serializer):
    """
    سریالایزر چندمنظوره برای ساخت قرارداد کامل با Wizard
    شامل: مشتری + قرارداد + دستگاه‌ها + پرداخت
    """

    # نوع مشتری
    customer_type = serializers.ChoiceField(choices=['organization', 'personal'])
    # انتخاب کاربر موجود (اختیاری)
    existing_user_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)
    # انتخاب سازمان موجود مستقل از انتخاب مدیر شرکت است.
    organization_id = serializers.IntegerField(required=False, allow_null=True, min_value=1)


    # اطلاعات مشتری (اگه سازمانی)
    organization_name = serializers.CharField(required=False, allow_blank=True, max_length=200)
    organization_code = serializers.CharField(required=False, allow_blank=True, max_length=50)
    registration_number = serializers.CharField(required=False, allow_blank=True, max_length=50)
    economy_code = serializers.CharField(required=False, allow_blank=True, max_length=50)
    organization_phone = serializers.CharField(required=False, allow_blank=True, max_length=20)
    organization_email = serializers.EmailField(required=False, allow_blank=True)
    organization_address = serializers.CharField(required=False, allow_blank=True)

    # اطلاعات کاربر (مدیر شرکت یا کاربر شخصی)
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(min_length=8, write_only=True, required=False)
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    mobile = serializers.CharField(max_length=20)
    national_id = serializers.CharField(required=False, allow_blank=True, max_length=20)
    address = serializers.CharField(required=False, allow_blank=True)

    # اطلاعات قرارداد
    contract_number = serializers.CharField(max_length=50)
    price = serializers.DecimalField(
        max_digits=15, decimal_places=0, min_value=1, required=True
    )
    start_date = serializers.DateField()
    end_date = serializers.DateField()
    notes = serializers.CharField(required=False, allow_blank=True)

    # دستگاه‌ها
    devices = SubscriptionWizardDeviceSerializer(many=True, default=list)

    # پرداخت
    payments = SubscriptionWizardPaymentSerializer(many=True, default=list)
    installment_plan = serializers.JSONField(required=False, allow_null=True)

    def validate_username(self, value):
        from accounts.models import User

        # اگه existing_user_id داریم، username از قبل ثبت شده — چک نکن
        if self.initial_data.get('existing_user_id') not in (None, ''):
            return value

        # فقط وقتی که کاربر جدید می‌سازیم، یهتا بودن username رو چک کن
        if User.objects.filter(username=value).exists():
            raise serializers.ValidationError('این نام کاربری قبلاً استفاده شده است')
        return value

    def validate_contract_number(self, value):
        if Subscription.objects.filter(contract_number=value).exists():
            raise serializers.ValidationError('این شماره قرارداد قبلاً استفاده شده است')
        return value

    def validate(self, data):
        from accounts.models import User

        customer_type = data['customer_type']
        existing_user_id = data.get('existing_user_id')
        organization_id = data.get('organization_id')
        selected_user = None
        selected_organization = None

        if customer_type == 'organization':
            if organization_id:
                try:
                    selected_organization = Organization.objects.get(id=organization_id)
                except Organization.DoesNotExist:
                    raise serializers.ValidationError({
                        'organization_id': 'سازمان انتخاب‌شده یافت نشد'
                    })
                if not data.get('organization_name', selected_organization.name).strip():
                    raise serializers.ValidationError({
                        'organization_name': 'نام سازمان الزامی است'
                    })

                if selected_organization.status != 'active':
                    raise serializers.ValidationError({
                        'organization_id': 'برای ثبت قرارداد جدید، انتخاب شرکت غیرفعال یا بایگانی‌شده مجاز نیست'
                    })
            else:
                if not data.get('organization_name', '').strip():
                    raise serializers.ValidationError({
                        'organization_name': 'برای ساخت سازمان جدید، نام سازمان الزامی است'
                    })
        elif organization_id:
            raise serializers.ValidationError({
                'organization_id': 'برای مشتری شخصی نباید سازمان انتخاب شود'
            })

        if existing_user_id:
            try:
                selected_user = User.objects.select_related('organization').get(id=existing_user_id)
            except User.DoesNotExist:
                raise serializers.ValidationError({
                    'existing_user_id': 'کاربر انتخاب‌شده یافت نشد'
                })

            if selected_user.account_type != customer_type:
                raise serializers.ValidationError({
                    'existing_user_id': 'نوع حساب کاربر با نوع مشتری انتخاب‌شده مطابقت ندارد'
                })
            if not selected_user.is_active or selected_user.archived_at is not None:
                raise serializers.ValidationError({
                    'existing_user_id': 'استفاده از حساب غیرفعال یا بایگانی‌شده برای قرارداد جدید مجاز نیست'
                })
            if customer_type == 'personal':
                if selected_user.role != 'personal_user':
                    raise serializers.ValidationError({
                        'existing_user_id': 'برای مشتری شخصی فقط حساب با نقش کاربر شخصی قابل انتخاب است'
                    })
                if selected_user.organization_id or selected_user.branch_id:
                    raise serializers.ValidationError({
                        'existing_user_id': 'حساب شخصی نباید به شرکت یا شعبه سازمانی متصل باشد'
                    })
            elif selected_user.branch_id:
                raise serializers.ValidationError({
                    'existing_user_id': 'مدیر شرکت نباید به شعبه خاصی متصل باشد'
                })
            if customer_type == 'organization' and selected_user.role != 'main_user':
                raise serializers.ValidationError({
                    'existing_user_id': 'کاربر انتخاب‌شده مدیر اصلی یک سازمان نیست'
                })
            if customer_type == 'organization':
                linked_organization = selected_organization or selected_user.organization
                if linked_organization and linked_organization.status != 'active':
                    raise serializers.ValidationError({
                        'existing_user_id': 'مدیر انتخاب‌شده به شرکت غیرفعال یا بایگانی‌شده متصل است'
                    })
            if selected_user.username != data.get('username'):
                raise serializers.ValidationError({
                    'username': 'نام کاربری با حساب انتخاب‌شده مطابقت ندارد'
                })

            if customer_type == 'organization':
                if selected_organization:
                    if selected_user.organization_id and selected_user.organization_id != selected_organization.id:
                        raise serializers.ValidationError({
                            'existing_user_id': 'مدیر انتخاب‌شده عضو سازمان دیگری است؛ برای جلوگیری از جابه‌جایی ناخواسته، مدیر دیگری انتخاب کنید'
                        })
                elif selected_user.organization_id:
                    raise serializers.ValidationError({
                        'organization_id': 'مدیر انتخاب‌شده به یک سازمان موجود متصل است؛ همان سازمان را انتخاب کنید'
                    })
        else:
            if not data.get('password'):
                raise serializers.ValidationError({
                    'password': 'برای ساخت حساب جدید، رمز عبور الزامی است'
                })
            password_user = User(
                username=data.get('username', ''),
                first_name=data.get('first_name', ''),
                last_name=data.get('last_name', ''),
            )
            try:
                validate_password(data['password'], user=password_user)
            except DjangoValidationError as exc:
                raise serializers.ValidationError({'password': exc.messages})

        # Check a new company code only after validating the selected manager.
        # If an existing manager is already linked to another company, report
        # that tenant mismatch before a secondary duplicate-code error.
        if customer_type == 'organization' and not organization_id:
            organization_code = data.get('organization_code', '').strip()
            if organization_code and Organization.objects.filter(code=organization_code).exists():
                raise serializers.ValidationError({
                    'organization_code': 'این کد شرکت قبلاً ثبت شده است'
                })

        if data['start_date'] > data['end_date']:
            raise serializers.ValidationError({
                'end_date': 'تاریخ پایان باید بعد از تاریخ شروع باشد'
            })

        contract_price = data.get('price', 0)
        initial_receipts = sum((item['amount'] for item in data.get('payments', [])), 0)
        plan_data = data.get('installment_plan')
        if plan_data is not None and not isinstance(plan_data, dict):
            raise serializers.ValidationError({
                'installment_plan': 'برنامه اقساط باید یک شیء معتبر باشد'
            })
        if plan_data:
            scheduled_amount = contract_price - initial_receipts
            if scheduled_amount <= 0:
                raise serializers.ValidationError({
                    'installment_plan': 'پس از کسر پیش‌پرداخت، مبلغی برای تقسیط باقی نمانده است'
                })
            plan_data = dict(plan_data)
            plan_data['scheduled_amount'] = scheduled_amount
            mode = plan_data.get('calculation_mode', 'equal')
            try:
                count = int(plan_data.get('installment_count') or 0)
                interval = int(plan_data.get('interval_months') or 0)
            except (TypeError, ValueError):
                raise serializers.ValidationError({'installment_plan': 'تعداد و فاصله اقساط باید عدد صحیح باشند'})
            if not 1 <= count <= 120:
                raise serializers.ValidationError({'installment_plan': 'تعداد اقساط باید بین ۱ تا ۱۲۰ باشد'})
            if not 1 <= interval <= 120:
                raise serializers.ValidationError({'installment_plan': 'فاصله اقساط باید بین ۱ تا ۱۲۰ ماه باشد'})
            if mode == 'custom':
                custom = plan_data.get('custom_amounts') or []
                try:
                    custom_values = [Decimal(str(value)) for value in custom]
                except (InvalidOperation, TypeError, ValueError):
                    raise serializers.ValidationError({'installment_plan': 'مبالغ دلخواه اقساط نامعتبر هستند'})
                if (
                    len(custom_values) != count
                    or any(
                        not value.is_finite()
                        or value <= 0
                        or value != value.to_integral_value()
                        for value in custom_values
                    )
                    or sum(custom_values, Decimal('0')) != scheduled_amount
                ):
                    raise serializers.ValidationError({'installment_plan': 'مبالغ دلخواه باید عدد صحیح و مثبت باشند و مجموعشان دقیقاً برابر مانده قرارداد باشد'})
            elif mode != 'equal':
                raise serializers.ValidationError({'installment_plan': 'روش محاسبه اقساط نامعتبر است'})
            if plan_data.get('surplus_policy', 'credit') not in ('credit', 'future'):
                raise serializers.ValidationError({'installment_plan': 'نحوه مدیریت مازاد دریافتی نامعتبر است'})

        national_id = data.get('national_id', '')
        if national_id and len(national_id) > 20:
            raise serializers.ValidationError({
                'national_id': 'کد ملی نباید بیشتر از ۲۰ کاراکتر باشد'
            })

        mobile = data.get('mobile', '')
        if mobile and len(mobile) > 20:
            raise serializers.ValidationError({
                'mobile': 'موبایل نباید بیشتر از ۲۰ کاراکتر باشد'
            })

        from fleet.models import Device

        devices_data = data.get('devices', [])
        if not devices_data:
            raise serializers.ValidationError({
                'devices': 'برای ثبت قرارداد، انتخاب حداقل یک دستگاه الزامی است'
            })

        device_ids = [item['device_id'] for item in devices_data]
        if len(device_ids) != len(set(device_ids)):
            raise serializers.ValidationError({
                'devices': 'یک دستگاه را بیش از یک بار انتخاب کرده‌اید'
            })

        devices_by_id = Device.objects.in_bulk(device_ids)
        for i, device_data in enumerate(devices_data):
            device_id = device_data['device_id']
            device = devices_by_id.get(device_id)
            if not device:
                raise serializers.ValidationError({
                    'devices': f'دستگاه با شناسه {device_id} یافت نشد'
                })

            if device_data['start_date'] > device_data['end_date']:
                raise serializers.ValidationError({
                    'devices': f'دستگاه {i+1}: تاریخ پایان باید بعد از تاریخ شروع باشد'
                })
            if (
                device_data['start_date'] < data['start_date']
                or device_data['end_date'] > data['end_date']
            ):
                raise serializers.ValidationError({
                    'devices': f'بازه زمانی دستگاه {device.imei} باید داخل بازه قرارداد باشد'
                })

            if device.management_status != 'warehouse':
                raise serializers.ValidationError({
                    'devices': f'دستگاه {device.imei} در وضعیت انبار نیست و قابل تخصیص به قرارداد جدید نیست'
                })
            if device.subscription_links.filter(unassigned_at__isnull=True).exists():
                raise serializers.ValidationError({
                    'devices': f'دستگاه {device.imei} قبلاً به یک قرارداد فعال متصل شده است'
                })

        return data

    
    def create(self, validated_data):
        from accounts.models import User, UserSession
        from fleet.models import Device
        from django.db import transaction
        from .financial import allocate_payment, create_installment_plan, record_payment_allocation_changes

        devices_data = validated_data.pop('devices', [])
        payments_data = validated_data.pop('payments', [])
        installment_plan_data = validated_data.pop('installment_plan', None)
        customer_type = validated_data['customer_type']

        with transaction.atomic():
            # قفل‌کردن دستگاه‌ها و بررسی دوباره وضعیت انبار داخل تراکنش؛
            # این بررسی جلوی تخصیص هم‌زمان یک دستگاه در دو Wizard را می‌گیرد.
            device_ids = [item['device_id'] for item in devices_data]
            locked_devices = {
                device.pk: device
                for device in Device.objects.select_for_update()
                .filter(pk__in=device_ids)
                .order_by('pk')
            }
            if len(locked_devices) != len(set(device_ids)):
                raise serializers.ValidationError({
                    'devices': 'یک یا چند دستگاه انتخاب‌شده دیگر در سامانه وجود ندارند'
                })

            for device_id in device_ids:
                device = locked_devices[device_id]
                if device.management_status != 'warehouse':
                    raise serializers.ValidationError({
                        'devices': f'دستگاه {device.imei} دیگر در انبار موجود نیست'
                    })
                if device.subscription_links.filter(unassigned_at__isnull=True).exists():
                    raise serializers.ValidationError({
                        'devices': f'دستگاه {device.imei} در این فاصله به قرارداد دیگری متصل شده است'
                    })

            # ─── ۱. انتخاب یا ساخت Organization ───
            organization = None
            organization_id = validated_data.pop('organization_id', None)
            if customer_type == 'organization':
                if organization_id:
                    organization = Organization.objects.select_for_update().get(id=organization_id)
                    # Selecting an existing organization for a new contract
                    # must never mutate its shared profile. Profile edits belong
                    # to the dedicated organization settings workflow.
                else:
                    org_code = validated_data.get('organization_code', '').strip()
                    if not org_code:
                        # Organization.code is limited to 50 characters. Long
                        # usernames must not produce an invalid generated code.
                        base_code = f"ORG-{validated_data['username'].upper()}"
                        org_code = base_code[:50]
                        counter = 1
                        while Organization.objects.filter(code=org_code).exists():
                            suffix = f"-{counter}"
                            org_code = f"{base_code[:50 - len(suffix)]}{suffix}"
                            counter += 1

                    organization = Organization.objects.create(
                        name=validated_data['organization_name'],
                        code=org_code,
                        registration_number=validated_data.get('registration_number', ''),
                        economy_code=validated_data.get('economy_code', ''),
                        phone=validated_data.get('organization_phone', ''),
                        email=validated_data.get('organization_email', ''),
                        address=validated_data.get('organization_address', ''),
                        status='active',
                    )
                    request = self.context.get('request')
                    OrganizationAuditEvent.objects.create(
                        organization=organization,
                        entity_type='organization',
                        entity_id=organization.pk,
                        entity_label=organization.name,
                        event_type='created',
                        actor=request.user if request else None,
                        changes={
                            field: {'old': None, 'new': value}
                            for field, value in {
                                'name': organization.name,
                                'code': organization.code,
                                'registration_number': organization.registration_number,
                                'economy_code': organization.economy_code,
                                'phone': organization.phone,
                                'email': organization.email,
                                'address': organization.address,
                                'website': organization.website,
                                'status': organization.status,
                            }.items()
                        },
                    )

            # ─── ۲. ساخت User ───
            existing_user_id = validated_data.pop('existing_user_id', None)

            if existing_user_id:
                # Selecting an existing account for a new contract must not
                # mutate its shared profile. Profile edits belong to the
                # dedicated account-management workflow.
                user = User.objects.select_for_update().get(id=existing_user_id)

                # مدیر موجود فقط در صورت نداشتن سازمان به سازمان انتخاب‌شده وصل می‌شود.
                # انتقال از یک سازمان به سازمان دیگر عمداً مجاز نیست.
                if customer_type == 'personal':
                    if (
                        user.role != 'personal_user'
                        or user.account_type != 'personal'
                        or user.organization_id
                        or user.branch_id
                        or not user.is_active
                        or user.archived_at is not None
                    ):
                        raise serializers.ValidationError({
                            'existing_user_id': 'حساب انتخاب‌شده دیگر شرایط حساب شخصی معتبر را ندارد'
                        })
                elif (
                    user.role != 'main_user'
                    or user.account_type != 'organization'
                    or user.branch_id
                    or not user.is_active
                    or user.archived_at is not None
                ):
                    raise serializers.ValidationError({
                        'existing_user_id': 'حساب انتخاب‌شده دیگر شرایط مدیر شرکت معتبر را ندارد'
                    })

                if organization and organization.status != 'active':
                    raise serializers.ValidationError({
                        'organization_id': 'برای ثبت قرارداد جدید، شرکت باید فعال باشد'
                    })

                if organization:
                    if user.organization_id and user.organization_id != organization.id:
                        raise serializers.ValidationError({
                            'existing_user_id': 'مدیر انتخاب‌شده عضو سازمان دیگری است'
                        })
                    if not user.organization_id:
                        old_user_audit_state = {
                            'user_id': user.pk,
                            'username': user.username,
                            'full_name': user.full_name or user.username,
                            'role': user.role,
                            'account_type': user.account_type,
                            'organization_id': None,
                            'branch_id': user.branch_id,
                            'is_active': user.is_active,
                            'archived': user.archived_at is not None,
                        }
                        user.organization = organization
                        user.save(update_fields=['organization'])
                        OrganizationAuditEvent.objects.create(
                            organization=organization,
                            entity_type='organization',
                            entity_id=organization.pk,
                            entity_label=organization.name,
                            event_type='assignment_changed',
                            actor=self.context.get('request').user if self.context.get('request') else None,
                            changes={
                                'user': {
                                    'old': old_user_audit_state,
                                    'new': {
                                        **old_user_audit_state,
                                        'organization_id': organization.pk,
                                    },
                                },
                            },
                        )
                        # Tenant reassignment invalidates existing JWT/session scope.
                        UserSession.objects.filter(
                            user=user,
                            revoked_at__isnull=True,
                        ).update(revoked_at=timezone.now())
            else:
                # کاربر جدید باید از همان قواعد نقش و اتصال شرکت/شعبه پیروی کند.
                role = 'main_user' if customer_type == 'organization' else 'personal_user'
                account_type = customer_type
                try:
                    validate_user_assignment(
                        role,
                        account_type,
                        organization=organization,
                        branch=None,
                        require_active=True,
                    )
                except DjangoValidationError as exc:
                    detail = getattr(exc, 'message_dict', None) or exc.messages
                    raise serializers.ValidationError(detail) from exc

                # کاربر جدید بساز
                user = User.objects.create_user(
                    username=validated_data['username'],
                    password=validated_data['password'],
                    first_name=validated_data['first_name'],
                    last_name=validated_data['last_name'],
                    mobile=validated_data['mobile'],
                    national_id=validated_data.get('national_id', ''),
                    address=validated_data.get('address', ''),
                    account_type=customer_type,
                    role='main_user' if customer_type == 'organization' else 'personal_user',
                    organization=organization,
                )
                if organization:
                    request = self.context.get('request')
                    OrganizationAuditEvent.objects.create(
                        organization=organization,
                        entity_type='organization',
                        entity_id=organization.pk,
                        entity_label=organization.name,
                        event_type='assignment_changed',
                        actor=request.user if request else None,
                        changes={
                            'user': {
                                'old': None,
                                'new': {
                                    'user_id': user.pk,
                                    'username': user.username,
                                    'full_name': user.full_name or user.username,
                                    'role': user.role,
                                    'account_type': user.account_type,
                                    'organization_id': organization.pk,
                                    'branch_id': user.branch_id,
                                    'is_active': user.is_active,
                                    'archived': user.archived_at is not None,
                                },
                            },
                        },
                    )

            # ─── ۳. ساخت Subscription ───
            subscription = Subscription.objects.create(
                contract_number=validated_data['contract_number'],
                customer_type=customer_type,
                organization=organization,
                user=user if customer_type == 'personal' else None,
                start_date=validated_data['start_date'],
                end_date=validated_data['end_date'],
                price=validated_data.get('price', 0),
                notes=validated_data.get('notes', ''),
                status='active',
            )

            # ایجاد قرارداد خودش یک عملیات قابل حسابرسی است.
            operation = SubscriptionOperation.objects.create(
                subscription=subscription,
                operation_type='create',
                performed_by=self.context.get('request').user if self.context.get('request') else None,
                old_start_date=None,
                new_start_date=subscription.start_date,
                old_end_date=None,
                new_end_date=subscription.end_date,
                old_status='',
                new_status=subscription.status,
                notes=subscription.notes,
            )
            if organization:
                request = self.context.get('request')
                OrganizationAuditEvent.objects.create(
                    organization=organization,
                    entity_type='contract',
                    entity_id=subscription.pk,
                    entity_label=subscription.contract_number,
                    event_type='contract_created',
                    actor=request.user if request else None,
                    reason=subscription.notes,
                    changes={
                        'operation_id': operation.pk,
                        'start_date': subscription.start_date.isoformat(),
                        'end_date': subscription.end_date.isoformat(),
                        'price': str(subscription.price),
                    },
                )

            # ─── ۴. اضافه کردن دستگاه‌ها ───
            for device_data in devices_data:
                device = locked_devices[device_data['device_id']]
                _validate_device_customer_assignment(device, subscription)

                try:
                    SubscriptionDevice.objects.create(
                        subscription=subscription,
                        device=device,
                        start_date=device_data['start_date'],
                        end_date=device_data['end_date'],
                        added_by_operation=operation,
                    )
                except DjangoValidationError as exc:
                    raise serializers.ValidationError({'device': exc.messages}) from exc

                # Contract assignment changes the current holder, never legal ownership.
                if organization:
                    device.current_holder_organization = organization
                    device.current_holder_user = None
                else:
                    device.current_holder_organization = None
                    device.current_holder_user = user

                device.management_status = 'installed'
                # Initial allocation to a contract is intentionally unbranched.
                device.branch = None
                device.save()
                if device.organization_id or device.owner_user_id:
                    _open_ownership(
                        device,
                        organization=device.organization,
                        user=device.owner_user,
                        reason='contract_assignment',
                    )
                _open_customer_access(
                    device,
                    subscription=subscription,
                    branch=None,
                    organization=organization,
                    user=user if customer_type == 'personal' else None,
                    reason='contract_assignment',
                )
                record_device_lifecycle_event(
                    device=device,
                    event_type='assigned_to_contract',
                    performed_by=self.context.get('request').user if self.context.get('request') else None,
                    subscription=subscription,
                    organization=subscription.organization,
                    user=subscription.user,
                    description=f'دستگاه به قرارداد {subscription.contract_number} اضافه شد.',
                )
                if organization:
                    request = self.context.get('request')
                    OrganizationAuditEvent.objects.create(
                        organization=organization,
                        entity_type='device',
                        entity_id=device.pk,
                        entity_label=device.imei,
                        event_type='device_added',
                        actor=request.user if request else None,
                        changes={
                            'operation_id': operation.pk,
                            'subscription_id': subscription.pk,
                            'subscription_device_id': subscription.subscription_devices.filter(
                                device=device, unassigned_at__isnull=True
                            ).order_by('-pk').values_list('pk', flat=True).first(),
                            'start_date': device_data['start_date'].isoformat(),
                            'end_date': device_data['end_date'].isoformat(),
                        },
                    )

            # ─── ۵. ثبت دریافتی‌های واقعی زمان عقد قرارداد ───
            advance_remaining = subscription.price
            for payment_data in payments_data:
                payment = SubscriptionPayment.objects.create(
                    subscription=subscription,
                    amount=payment_data['amount'],
                    received_at=payment_data['payment_date'],
                    description=payment_data.get('description', ''),
                    operation=operation,
                )
                # پیش‌پرداخت فقط تا سقف مبلغ قرارداد اعمال می‌شود؛ اضافه آن اعتبار می‌ماند.
                advance_amount = min(payment.amount, max(advance_remaining, 0))
                allocate_payment(
                    payment,
                    allocation_type='contract_advance',
                    allocation_amount=advance_amount,
                )
                record_payment_allocation_changes(operation, payment)
                if organization:
                    request = self.context.get('request')
                    OrganizationAuditEvent.objects.create(
                        organization=organization,
                        entity_type='payment',
                        entity_id=payment.pk,
                        entity_label=f'دریافتی #{payment.pk}',
                        event_type='payment_received',
                        actor=request.user if request else None,
                        changes={
                            'operation_id': operation.pk,
                            'amount': str(payment.amount),
                            'payment_date': payment.received_at.isoformat(),
                            'allocation_type': 'contract_advance',
                            'allocated_amount': str(advance_amount),
                            'unallocated_amount': str(max(payment.amount - advance_amount, 0)),
                        },
                    )
                advance_remaining -= advance_amount

            # ─── ۶. ساخت نسخه اول برنامه اقساط ───
            if installment_plan_data:
                installment_plan_data['scheduled_amount'] = (
                    subscription.price - sum((item['amount'] for item in payments_data), 0)
                )
                create_installment_plan(
                    subscription,
                    installment_plan_data,
                    created_by=self.context.get('request').user if self.context.get('request') else None,
                )

            return subscription


