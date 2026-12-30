from django.utils import timezone
from django.db import connection, transaction
from django.db.models import Exists, OuterRef, Q, Prefetch
from datetime import timedelta
import json
from rest_framework import viewsets, filters, status, serializers
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, BasePermission
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .models import (
    Organization,
    Branch,
    OrganizationAuditEvent,
    Subscription,
    SubscriptionDevice,
    SubscriptionPayment,
    SubscriptionPaymentAllocation,
    SubscriptionPaymentReversal,
    SubscriptionPaymentReversalAllocation,
    SubscriptionOperation,
    SubscriptionOperationChange,
)
from .serializers import (
    OrganizationSerializer,
    OrganizationSettingsSerializer,
    OrganizationListSerializer,
    OrganizationAuditEventSerializer,
    BranchSerializer,
    BranchListSerializer,
    SubscriptionSerializer,
    SubscriptionListSerializer,
    SubscriptionWizardSerializer,
    SubscriptionDeviceSerializer,
    SubscriptionPaymentSerializer,
    SubscriptionOperationSerializer,
    SubscriptionOrganizationCustomerChangeSerializer,
    SubscriptionPersonalCustomerChangeSerializer,
)
from accounts.models import User
from accounts.permissions import IsSiteAdmin, IsMainUserOrSiteAdmin
from fleet.lifecycle import record_device_lifecycle_event
from fleet.models import Device
from fleet.device_operations import _close_customer_access
from fleet.customer_access import active_customer_access_periods, active_personal_contract_links, active_subscription_links, branch_manager_organization_id


def _lock_subscription_devices(subscription, add_devices=None):
    """Lock device rows in stable order after the parent company and contract are locked."""
    device_ids = set(
        subscription.subscription_devices.filter(
            unassigned_at__isnull=True
        ).values_list('device_id', flat=True)
    )
    if add_devices is None:
        add_devices = []
    if not isinstance(add_devices, list):
        raise serializers.ValidationError({
            'add_devices': 'فهرست دستگاه‌های جدید باید آرایه باشد.'
        })
    for item in add_devices:
        if not isinstance(item, dict):
            raise serializers.ValidationError({
                'add_devices': 'هر دستگاه باید به‌صورت یک شیء معتبر ارسال شود.'
            })
        device_id = item.get('device_id')
        if isinstance(device_id, bool) or device_id in (None, ''):
            raise serializers.ValidationError({
                'add_devices': 'شناسه دستگاه الزامی و باید عدد صحیح مثبت باشد.'
            })
        if not (
            (isinstance(device_id, int) and not isinstance(device_id, bool))
            or (isinstance(device_id, str) and device_id.isdecimal())
        ):
            raise serializers.ValidationError({
                'add_devices': 'شناسه دستگاه نامعتبر است.'
            })
        normalized_device_id = int(device_id)
        if normalized_device_id <= 0:
            raise serializers.ValidationError({
                'add_devices': 'شناسه دستگاه باید عدد صحیح مثبت باشد.'
            })
        device_ids.add(normalized_device_id)
    if device_ids:
        list(
            Device.objects.select_for_update()
            .filter(pk__in=device_ids)
            .order_by('pk')
            .values_list('pk', flat=True)
        )



def _validated_positive_id_list(value, field_name):
    if value is None:
        return []
    if not isinstance(value, list):
        raise serializers.ValidationError({
            field_name: 'مقدار باید فهرستی از شناسه‌های معتبر باشد.'
        })
    normalized = []
    for raw_id in value:
        if isinstance(raw_id, bool):
            raise serializers.ValidationError({field_name: 'شناسه نامعتبر است.'})
        if not (
            (isinstance(raw_id, int) and not isinstance(raw_id, bool))
            or (isinstance(raw_id, str) and raw_id.isdecimal())
        ):
            raise serializers.ValidationError({field_name: 'شناسه نامعتبر است.'})
        item_id = int(raw_id)
        if item_id <= 0:
            raise serializers.ValidationError({field_name: 'شناسه باید عدد صحیح مثبت باشد.'})
        if item_id in normalized:
            raise serializers.ValidationError({field_name: 'شناسه تکراری مجاز نیست.'})
        normalized.append(item_id)
    return normalized



def _organization_audit_snapshot(instance):
    if isinstance(instance, Organization):
        fields = (
            'name', 'code', 'registration_number', 'economy_code',
            'phone', 'email', 'address', 'website', 'status', 'map_matching_enabled',
        )
        return {field: getattr(instance, field) for field in fields}
    fields = ('organization_id', 'name', 'code', 'phone', 'address', 'status')
    return {field: getattr(instance, field) for field in fields}


def _record_organization_audit(instance, event_type, actor, old_values=None, reason=''):
    is_organization = isinstance(instance, Organization)
    organization = instance if is_organization else instance.organization
    current_values = _organization_audit_snapshot(instance)
    changes = {}
    if old_values is None:
        changes = {key: {'old': None, 'new': value} for key, value in current_values.items()}
    else:
        for key in sorted(set(old_values) | set(current_values)):
            old_value = old_values.get(key)
            new_value = current_values.get(key)
            if old_value != new_value:
                changes[key] = {'old': old_value, 'new': new_value}
    if not changes and event_type not in {'archived', 'restored'}:
        return None
    return OrganizationAuditEvent.objects.create(
        organization=organization,
        branch=None if is_organization else instance,
        entity_type='organization' if is_organization else 'branch',
        entity_id=instance.pk,
        entity_label=instance.name,
        event_type=event_type,
        actor=actor,
        reason=reason if isinstance(reason, str) else '',
        changes=changes,
    )


def _audit_reason(request):
    reason = getattr(request, 'data', {}).get('reason', '')
    return reason if isinstance(reason, str) else ''




def _lock_subscription_for_mutation(subscription_id):
    """Lock the parent company before the contract, matching company archival order."""
    organization_id = Subscription.objects.filter(
        pk=subscription_id,
    ).values_list('organization_id', flat=True).get()
    if organization_id:
        Organization.objects.select_for_update().get(pk=organization_id)
    return Subscription.objects.select_for_update().get(pk=subscription_id)


def _archived_company_mutation_response(subscription):
    if subscription.organization_id and Organization.objects.filter(
        pk=subscription.organization_id, status='archived'
    ).exists():
        return Response(
            {'detail': 'شرکت بایگانی‌شده فقط برای مشاهده سوابق در دسترس است؛ برای هر عملیات ابتدا شرکت را بازیابی کنید.'},
            status=status.HTTP_409_CONFLICT,
        )
    return None



def _record_subscription_audit(
    subscription, event_type, actor, *, entity_type='contract',
    entity=None, entity_label=None, reason='', changes=None,
):
    if not subscription.organization_id:
        return None
    if entity is None:
        entity_id = subscription.pk
        label = subscription.contract_number
    else:
        entity_id = entity.pk
        label = entity_label or getattr(entity, 'imei', None) or str(entity.pk)
    return OrganizationAuditEvent.objects.create(
        organization=subscription.organization,
        entity_type=entity_type,
        entity_id=entity_id,
        entity_label=label,
        event_type=event_type,
        actor=actor,
        reason=reason if isinstance(reason, str) else '',
        changes=changes or {},
    )


def _apply_customer_profile_changes(subscription, customer_changes, operation):
    """Validate and persist shared customer data, with a contract audit trail."""
    if customer_changes is None:
        return
    if not isinstance(customer_changes, dict):
        raise serializers.ValidationError({
            'customer_changes': 'اطلاعات مشتری باید به‌صورت یک شیء ارسال شود.'
        })
    if not customer_changes:
        return

    if subscription.customer_type == 'organization':
        target = subscription.organization
        change_serializer_class = SubscriptionOrganizationCustomerChangeSerializer
        entity_type = 'Organization'
    else:
        target = subscription.user
        change_serializer_class = SubscriptionPersonalCustomerChangeSerializer
        entity_type = 'User'

    if target is None:
        raise serializers.ValidationError({'customer_changes': 'مشتری قرارداد یافت نشد'})
    # The organization/user profile is shared by all contracts; lock it so
    # concurrent edits cannot overwrite each other's validated changes.
    target = target.__class__.objects.select_for_update().get(pk=target.pk)

    change_serializer = change_serializer_class(
        target, data=customer_changes, partial=True
    )
    unknown_fields = set(customer_changes) - set(change_serializer.fields)
    if unknown_fields:
        raise serializers.ValidationError({
            'customer_changes': f'فیلدهای غیرمجاز: {", ".join(sorted(unknown_fields))}'
        })
    change_serializer.is_valid(raise_exception=True)
    old_organization_values = (
        _organization_audit_snapshot(target)
        if isinstance(target, Organization) else None
    )

    for field, new_value in change_serializer.validated_data.items():
        old_value = getattr(target, field)
        if str(old_value) == str(new_value):
            continue
        SubscriptionOperationChange.objects.create(
            operation=operation,
            entity_type=entity_type,
            field_name=field,
            old_value='' if old_value is None else str(old_value),
            new_value='' if new_value is None else str(new_value),
        )
    change_serializer.save()
    if old_organization_values is not None:
        _record_organization_audit(
            target, 'updated', operation.performed_by,
            old_values=old_organization_values,
            reason=operation.notes,
        )


# ═══════════════════════════════════════════════
# Organization
# ═══════════════════════════════════════════════

class CanManageOrganizationSettings(BasePermission):
    """Only site admins and organization owners can edit organization details."""

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user and user.is_authenticated
            and (user.is_site_admin or user.is_main_user)
        )


class OrganizationViewSet(viewsets.ModelViewSet):
    queryset = Organization.objects.all()
    permission_classes = [IsAuthenticated]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'code', 'registration_number']
    ordering_fields = ['name', 'created_at']

    def get_serializer_class(self):
        if (
            getattr(self, 'swagger_fake_view', False)
            and self.action in ['update', 'partial_update']
        ):
            # Schema generation has no authenticated role; expose the full
            # site-admin contract while runtime role checks remain unchanged.
            return OrganizationSerializer
        if (
            self.action in ['update', 'partial_update']
            and not getattr(self.request.user, 'is_site_admin', False)
        ):
            return OrganizationSettingsSerializer
        if self.action == 'list':
            return OrganizationListSerializer
        return OrganizationSerializer

    def get_queryset(self):
        user = self.request.user
        if not getattr(user, 'is_authenticated', False):
            return Organization.objects.none()
        if user.is_site_admin:
            return Organization.objects.all()
        if user.is_branch_manager:
            return Organization.objects.none()
        if user.is_main_user and user.organization_id:
            return Organization.objects.filter(id=user.organization_id).exclude(status='archived')
        return Organization.objects.none()

    def get_permissions(self):
        if self.action in ['create', 'destroy', 'restore', 'archive', 'map_matching_permission']:
            return [IsSiteAdmin()]
        if self.action in ['update', 'partial_update']:
            return [CanManageOrganizationSettings()]
        return super().get_permissions()

    def destroy(self, request, *args, **kwargs):
        return Response(
            {'detail': 'حذف فیزیکی شرکت مجاز نیست؛ از عملیات بایگانی استفاده کنید.'},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    @transaction.atomic
    def perform_create(self, serializer):
        organization = serializer.save()
        _record_organization_audit(
            organization, 'created', self.request.user,
            reason=_audit_reason(self.request),
        )

    def perform_update(self, serializer):
        with transaction.atomic():
            organization = Organization.objects.select_for_update().get(
                pk=serializer.instance.pk
            )
            if organization.status == 'archived':
                raise serializers.ValidationError(
                    'شرکت بایگانی‌شده فقط از مسیر بازیابی قابل تغییر است.'
                )
            serializer.instance = organization
            old_values = _organization_audit_snapshot(organization)
            organization = serializer.save()
            old_status = old_values.get('status')
            new_status = organization.status
            event_type = (
                'suspended' if old_status != 'suspended' and new_status == 'suspended'
                else 'activated' if old_status != 'active' and new_status == 'active'
                else 'status_changed' if old_status != new_status
                else 'updated'
            )
            _record_organization_audit(
                organization, event_type, self.request.user,
                old_values=old_values, reason=_audit_reason(self.request),
            )

    def perform_destroy(self, instance):
        # Organization deletion is archival: financial and operational history must survive.
        if instance.status == 'archived':
            return
        instance.archived_from_status = instance.status
        instance.status = 'archived'
        instance.archived_at = timezone.now()
        instance.archived_by = self.request.user
        instance.save(update_fields=['status', 'archived_at', 'archived_by', 'archived_from_status', 'updated_at'])

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def archive(self, request, pk=None):
        organization = Organization.objects.select_for_update().get(pk=self.get_object().pk)
        if organization.status == 'archived':
            return Response(
                {'detail': 'این شرکت قبلاً بایگانی شده است.'},
                status=status.HTTP_409_CONFLICT,
            )
        # Lock every contract before archiving the tenant. Contract mutations
        # lock their subscription row and re-check the parent company state.
        list(
            Subscription.objects.select_for_update()
            .filter(organization=organization)
            .order_by('pk')
            .values_list('pk', flat=True)
        )
        old_values = _organization_audit_snapshot(organization)
        self.perform_destroy(organization)
        _record_organization_audit(
            organization, 'archived', request.user,
            old_values=old_values, reason=_audit_reason(request),
        )
        return Response(self.get_serializer(organization).data)

    @action(detail=True, methods=['post'], url_path='map-matching-permission')
    @transaction.atomic
    def map_matching_permission(self, request, pk=None):
        """Set the organization-wide Map Matching permission (site-admin only)."""
        enabled = request.data.get('enabled')
        if not isinstance(enabled, bool):
            raise serializers.ValidationError({'enabled': 'مقدار enabled باید بولی باشد.'})

        organization = Organization.objects.select_for_update().get(pk=self.get_object().pk)
        if organization.status == 'archived':
            return Response(
                {'detail': 'برای شرکت بایگانی‌شده امکان تغییر مجوز وجود ندارد.'},
                status=status.HTTP_409_CONFLICT,
            )

        old_values = _organization_audit_snapshot(organization)
        if organization.map_matching_enabled != enabled:
            organization.map_matching_enabled = enabled
            organization.save(update_fields=['map_matching_enabled', 'updated_at'])
            _record_organization_audit(
                organization, 'updated', request.user,
                old_values=old_values,
                reason='تغییر مجوز تطبیق نقشه',
            )

        if not enabled:
            # Remove live-map watcher sessions owned by this tenant's users.
            # The worker independently enforces the flag, including mixed
            # site-admin sessions that may contain devices from many tenants.
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    DELETE FROM gps.map_matching_watchers
                    WHERE user_id IN (
                        SELECT account.id
                        FROM accounts_user AS account
                        LEFT JOIN organizations_branch AS branch
                            ON branch.id = account.branch_id
                        WHERE account.organization_id = %s
                           OR branch.organization_id = %s
                    )
                    """,
                    [organization.pk, organization.pk],
                )

        return Response({
            'id': organization.pk,
            'map_matching_enabled': organization.map_matching_enabled,
        })

    @action(detail=True, methods=['get'])
    def history(self, request, pk=None):
        organization = self.get_object()
        events = organization.audit_events.select_related('actor', 'branch')
        page = self.paginate_queryset(events)
        if page is not None:
            return self.get_paginated_response(
                OrganizationAuditEventSerializer(page, many=True).data
            )
        return Response(OrganizationAuditEventSerializer(events, many=True).data)

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def restore(self, request, pk=None):
        organization = Organization.objects.select_for_update().get(pk=self.get_object().pk)
        if organization.status != 'archived':
            return Response(
                {'detail': 'این شرکت در وضعیت بایگانی نیست.'},
                status=status.HTTP_409_CONFLICT,
            )
        old_values = _organization_audit_snapshot(organization)
        organization.status = {
            'active': 'active',
            'suspended': 'suspended',
            # Older databases may still contain this value because historical
            # migrations are intentionally not replayed on existing installs.
            'inactive': 'suspended',
        }.get(organization.archived_from_status, 'active')
        organization.archived_at = None
        organization.archived_by = None
        organization.archived_from_status = ''
        organization.save(update_fields=['status', 'archived_at', 'archived_by', 'archived_from_status', 'updated_at'])
        _record_organization_audit(
            organization, 'restored', request.user,
            old_values=old_values, reason=_audit_reason(request),
        )
        return Response(self.get_serializer(organization).data)


# ═══════════════════════════════════════════════
# Branch
# ═══════════════════════════════════════════════

class BranchViewSet(viewsets.ModelViewSet):
    queryset = Branch.objects.select_related('organization').all()
    permission_classes = [IsAuthenticated]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['name', 'code']
    ordering_fields = ['name', 'created_at']

    def get_serializer_class(self):
        if self.action == 'list':
            return BranchListSerializer
        return BranchSerializer

    def get_serializer(self, *args, **kwargs):
        # A company manager's branch is always created inside their own tenant.
        # Supply that organization before serializer validation so the API does
        # not require the client to send a field the server already knows.
        if self.action == 'create' and getattr(self.request.user, 'is_main_user', False):
            data = kwargs.get('data')
            if data is not None and 'organization' not in data:
                payload = data.copy()
                payload['organization'] = self.request.user.organization_id
                kwargs['data'] = payload
        return super().get_serializer(*args, **kwargs)

    def get_queryset(self):
        user = self.request.user
        if not getattr(user, 'is_authenticated', False):
            return Branch.objects.none()
        qs = Branch.objects.select_related('organization').prefetch_related(
            Prefetch(
                'users',
                queryset=User.objects.filter(
                    role='branch_manager', archived_at__isnull=True
                ).only('id', 'username', 'first_name', 'last_name', 'branch_id'),
                to_attr='active_branch_managers',
            )
        )
        if user.is_branch_manager and branch_manager_organization_id(user) is None:
            return qs.none()

        if user.is_site_admin:
            archived_filter = self.request.query_params.get('archived')
            if self.action == 'list':
                if archived_filter == 'true':
                    qs = qs.filter(status='archived')
                elif archived_filter == 'all':
                    pass
                else:
                    qs = qs.exclude(status='archived')
        elif user.is_main_user and user.organization_id:
            qs = qs.filter(organization_id=user.organization_id)
        elif user.is_branch_manager and user.branch_id:
            qs = qs.filter(id=user.branch_id)
        else:
            qs = qs.none()

        if not user.is_site_admin:
            qs = qs.exclude(organization__status='archived').exclude(status='archived')

        org = self.request.query_params.get('organization')
        if org:
            qs = qs.filter(organization_id=org)

        return qs

    def get_permissions(self):
        if self.action in ['destroy', 'archive', 'restore']:
            return [IsSiteAdmin()]
        if self.action in ['create', 'update', 'partial_update']:
            return [IsMainUserOrSiteAdmin()]
        return super().get_permissions()

    @transaction.atomic
    def perform_create(self, serializer):
        user = self.request.user
        organization_id = (
            user.organization_id
            if user.is_main_user
            else getattr(serializer.validated_data.get('organization'), 'pk', None)
        )
        if not organization_id:
            raise serializers.ValidationError('انتخاب شرکت برای ایجاد شعبه الزامی است.')
        target_organization = Organization.objects.select_for_update().get(pk=organization_id)
        if target_organization.status == 'archived':
            raise serializers.ValidationError(
                'شرکت بایگانی‌شده است و امکان ایجاد شعبه جدید ندارد.'
            )
        if user.is_main_user and not user.organization_id:
            raise serializers.ValidationError('حساب مدیر شرکت به سازمان معتبری متصل نیست.')
        branch = serializer.save(organization=target_organization)
        _record_organization_audit(
            branch, 'created', user, reason=_audit_reason(self.request),
        )

    def destroy(self, request, *args, **kwargs):
        return Response(
            {'detail': 'حذف فیزیکی شعبه مجاز نیست؛ از عملیات بایگانی استفاده کنید.'},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def archive(self, request, pk=None):
        branch = self.get_object()
        organization = Organization.objects.select_for_update().get(pk=branch.organization_id)
        if organization.status == 'archived':
            return Response(
                {'detail': 'شرکت بایگانی‌شده است؛ فقط سوابق شعبه قابل مشاهده است.'},
                status=status.HTTP_409_CONFLICT,
            )
        branch = Branch.objects.select_for_update().get(pk=branch.pk)
        if branch.status == 'archived':
            return Response(
                {'detail': 'این شعبه قبلاً بایگانی شده است.'},
                status=status.HTTP_409_CONFLICT,
            )
        old_values = _organization_audit_snapshot(branch)
        branch.archived_from_status = branch.status
        branch.status = 'archived'
        branch.archived_at = timezone.now()
        branch.archived_by = request.user
        branch.save(update_fields=[
            'status', 'archived_at', 'archived_by',
            'archived_from_status', 'updated_at',
        ])
        _record_organization_audit(
            branch, 'archived', request.user,
            old_values=old_values, reason=_audit_reason(request),
        )
        return Response(self.get_serializer(branch).data)

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def restore(self, request, pk=None):
        branch = self.get_object()
        organization = Organization.objects.select_for_update().get(pk=branch.organization_id)
        if organization.status == 'archived':
            return Response(
                {'detail': 'ابتدا شرکت را از بایگانی بازیابی کنید.'},
                status=status.HTTP_409_CONFLICT,
            )
        branch = Branch.objects.select_for_update().get(pk=branch.pk)
        if branch.status != 'archived':
            return Response(
                {'detail': 'این شعبه در وضعیت بایگانی نیست.'},
                status=status.HTTP_409_CONFLICT,
            )
        old_values = _organization_audit_snapshot(branch)
        branch.status = (
            branch.archived_from_status
            if branch.archived_from_status in {'active', 'inactive'}
            else 'inactive'
        )
        branch.archived_at = None
        branch.archived_by = None
        branch.archived_from_status = ''
        branch.save(update_fields=[
            'status', 'archived_at', 'archived_by',
            'archived_from_status', 'updated_at',
        ])
        _record_organization_audit(
            branch, 'restored', request.user,
            old_values=old_values, reason=_audit_reason(request),
        )
        return Response(self.get_serializer(branch).data)

    @action(detail=True, methods=['get'])
    def history(self, request, pk=None):
        branch = self.get_object()
        events = branch.audit_events.select_related('actor', 'branch')
        page = self.paginate_queryset(events)
        if page is not None:
            return self.get_paginated_response(
                OrganizationAuditEventSerializer(page, many=True).data
            )
        return Response(OrganizationAuditEventSerializer(events, many=True).data)

    def perform_update(self, serializer):
        user = self.request.user
        with transaction.atomic():
            organization = Organization.objects.select_for_update().get(
                pk=serializer.instance.organization_id
            )
            if organization.status == 'archived':
                raise serializers.ValidationError(
                    'شرکت بایگانی‌شده است و اطلاعات شعب آن فقط قابل مشاهده است.'
                )
            branch = Branch.objects.select_for_update().get(pk=serializer.instance.pk)
            if branch.status == 'archived':
                raise serializers.ValidationError('شعبه بایگانی‌شده فقط از مسیر بازیابی قابل تغییر است.')
            serializer.instance = branch
            old_values = _organization_audit_snapshot(branch)
            if user.is_main_user:
                # Never allow a company manager to move a branch into another tenant.
                branch = serializer.save(organization=user.organization)
            else:
                branch = serializer.save()
            old_status = old_values.get('status')
            new_status = branch.status
            event_type = (
                'suspended' if old_status != 'suspended' and new_status == 'suspended'
                else 'activated' if old_status != 'active' and new_status == 'active'
                else 'status_changed' if old_status != new_status
                else 'updated'
            )
            _record_organization_audit(
                branch, event_type, user,
                old_values=old_values, reason=_audit_reason(self.request),
            )


# ═══════════════════════════════════════════════
# Subscription
# ═══════════════════════════════════════════════

class SubscriptionViewSet(viewsets.ModelViewSet):
    queryset = Subscription.objects.select_related('organization', 'user').all()
    permission_classes = [IsAuthenticated]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = [
        'contract_number',
        'organization__name',
        'user__username',
        'user__first_name',
        'user__last_name',
    ]
    ordering_fields = ['created_at', 'end_date', 'start_date']

    def get_serializer_class(self):
        if self.action == 'list':
            return SubscriptionListSerializer
        if self.action == 'create':
            return SubscriptionWizardSerializer
        return SubscriptionSerializer

    def update(self, request, *args, **kwargs):
        return Response(
            {'detail': 'ویرایش مستقیم قرارداد مجاز نیست؛ از عملیات ثبت‌شده و قابل حسابرسی استفاده کنید.'},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def partial_update(self, request, *args, **kwargs):
        return self.update(request, *args, **kwargs)

    def get_queryset(self):
        user = self.request.user
        qs = Subscription.objects.select_related('organization', 'user')

        if user.is_site_admin:
            pass
        elif user.is_branch_manager:
            qs = qs.none()
        elif user.is_main_user and user.organization_id:
            qs = qs.filter(organization_id=user.organization_id)
        elif user.is_personal_user:
            qs = qs.filter(user=user)
        else:
            qs = qs.none()

        if not user.is_site_admin:
            qs = qs.exclude(organization__status='archived')

        # فیلترها
        status_filter = self.request.query_params.get('status')
        if status_filter:
            today = timezone.localdate()
            if status_filter == 'expired':
                qs = qs.filter(
                    Q(status='expired')
                    | Q(status='active', end_date__lt=today)
                )
            elif status_filter == 'pending':
                qs = qs.filter(status='active', start_date__gt=today, end_date__gte=today)
            elif status_filter == 'active':
                qs = qs.filter(
                    status='active',
                    start_date__lte=today,
                    end_date__gte=today,
                )
            elif status_filter in {'suspended', 'cancelled'}:
                qs = qs.filter(status=status_filter)
            else:
                qs = qs.none()

        customer_type = self.request.query_params.get('customer_type')
        if customer_type:
            qs = qs.filter(customer_type=customer_type)

        organization_filter = self.request.query_params.get('organization')
        if organization_filter:
            qs = qs.filter(organization_id=organization_filter)

        user_filter = self.request.query_params.get('user')
        if user_filter:
            qs = qs.filter(user_id=user_filter)

        expiring = self.request.query_params.get('expiring')
        if expiring == 'true':
            today = timezone.localdate()
            thirty_days = today + timedelta(days=30)
            qs = qs.filter(
                status='active',
                start_date__lte=today,
                end_date__gte=today,
                end_date__lte=thirty_days,
            )

        return qs

    def get_permissions(self):
        if self.action == 'next_number':
            # Contract sequence information is needed by company managers and
            # site admins only; personal customers and branch managers must
            # not be able to probe the global contract-number sequence.
            return [IsMainUserOrSiteAdmin()]
        if self.action in ['create', 'destroy', 'update', 'partial_update', 'renew', 'modify', 'revise_installment_plan', 'suspend', 'activate', 'cancel']:
            return [IsSiteAdmin()]
        return super().get_permissions()

    def update(self, request, *args, **kwargs):
        return Response(
            {'detail': 'ویرایش مستقیم قرارداد غیرفعال است؛ از مسیر ثبت عملیات ویرایش استفاده کنید.'},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def partial_update(self, request, *args, **kwargs):
        return self.update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        return Response(
            {'detail': 'حذف قرارداد غیرفعال است؛ برای خاتمه قرارداد از عملیات لغو استفاده کنید.'},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def create(self, request, *args, **kwargs):
        """ساخت قرارداد با Wizard"""
        serializer = SubscriptionWizardSerializer(data=request.data, context={'request': request})
        serializer.is_valid(raise_exception=True)
        subscription = serializer.save()

        # برگرداندن اطلاعات کامل
        response_serializer = SubscriptionSerializer(subscription, context={'request': request})
        return Response(response_serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'])
    def renew(self, request, pk=None):
        """تمدید قرارداد به‌عنوان یک SubscriptionOperation اتمیک."""
        subscription = self.get_object()
        new_end_date = request.data.get('new_end_date')
        notes = request.data.get('notes', '')
        if notes is None:
            notes = ''
        if not isinstance(notes, str):
            raise serializers.ValidationError({'notes': 'یادداشت باید متن باشد.'})
        add_devices = request.data.get('add_devices', [])
        if add_devices not in (None, []):
            raise serializers.ValidationError({
                'add_devices': 'در تمدید، مجموعه دستگاه‌های قرارداد تغییر نمی‌کند؛ افزودن دستگاه را پس از تمدید از عملیات مستقل انجام دهید.'
            })
        remove_ids = _validated_positive_id_list(
            request.data.get('remove_device_ids', []), 'remove_device_ids'
        )
        if remove_ids:
            raise serializers.ValidationError({
                'remove_device_ids': 'در تمدید، مجموعه دستگاه‌های قرارداد تغییر نمی‌کند؛ خروج دستگاه از قرارداد را پس از تمدید از عملیات مستقل انجام دهید.'
            })
        add_devices = []
        payments = request.data.get('payments', [])
        if not isinstance(payments, list) or any(not isinstance(item, dict) for item in payments):
            raise serializers.ValidationError({'payments': 'فهرست پرداخت‌ها نامعتبر است.'})
        if not new_end_date:
            return Response({'new_end_date': 'این فیلد الزامی است'}, status=status.HTTP_400_BAD_REQUEST)

        from datetime import date
        from .financial import allocate_payment, payment_unallocated_amount
        try:
            new_end_date = date.fromisoformat(new_end_date)
        except (TypeError, ValueError):
            return Response({'new_end_date': 'فرمت تاریخ نامعتبر است'}, status=status.HTTP_400_BAD_REQUEST)

        if new_end_date <= timezone.localdate() or new_end_date <= subscription.end_date:
            return Response(
                {'new_end_date': 'تاریخ پایان جدید باید بعد از تاریخ پایان فعلی و در آینده باشد'},
                status=status.HTTP_400_BAD_REQUEST
            )

        with transaction.atomic():
            subscription = _lock_subscription_for_mutation(subscription.pk)
            archived_response = _archived_company_mutation_response(subscription)
            if archived_response:
                return archived_response
            _lock_subscription_devices(subscription)
            # Recheck after acquiring the row lock to prevent a concurrent
            # cancellation from racing with renewal.
            if subscription.status == 'cancelled':
                return Response(
                    {'detail': 'قرارداد لغوشده قابل تمدید نیست؛ برای مشتری باید قرارداد جدید ایجاد شود.'},
                    status=status.HTTP_409_CONFLICT,
                )
            if new_end_date <= timezone.localdate() or new_end_date <= subscription.end_date:
                raise serializers.ValidationError({
                    'new_end_date': 'تاریخ پایان جدید باید بعد از تاریخ پایان فعلی و در آینده باشد'
                })
            old_effective_status = subscription.computed_status
            # Renewal extends the term but is not an activation action.
            # Preserve the effective expired state, including contracts whose
            # stored status is still active but whose end date has passed.
            renewed_stored_status = (
                'expired' if old_effective_status == 'expired' else subscription.status
            )
            if renewed_stored_status in {'suspended', 'cancelled', 'expired'}:
                new_effective_status = renewed_stored_status
            elif subscription.start_date > timezone.localdate():
                new_effective_status = 'pending'
            else:
                new_effective_status = 'active'

            operation = SubscriptionOperation.objects.create(
                subscription=subscription,
                operation_type='renew',
                performed_by=request.user,
                old_start_date=subscription.start_date,
                new_start_date=subscription.start_date,
                old_end_date=subscription.end_date,
                new_end_date=new_end_date,
                old_status=old_effective_status,
                new_status=new_effective_status,
                notes=notes,
            )

            # Record the exact device/branch/vehicle set present at the old expiry date.
            from fleet.models import DeviceCustomerAccessPeriod, DeviceLifecycleEvent
            old_end_date = subscription.end_date
            expiry_links = subscription.subscription_devices.filter(
                assigned_at__date__lte=old_end_date,
                start_date__lte=old_end_date,
                end_date__gte=old_end_date,
            ).filter(
                Q(unassigned_at__isnull=True) | Q(unassigned_at__date__gte=old_end_date)
            ).select_related('device__device_model', 'device__vehicle').order_by('pk')
            for link in expiry_links:
                access_period = DeviceCustomerAccessPeriod.objects.filter(
                    device_id=link.device_id,
                    subscription=subscription,
                    started_at__date__lte=old_end_date,
                ).filter(
                    Q(ended_at__isnull=True) | Q(ended_at__date__gte=old_end_date)
                ).select_related('branch').order_by('-started_at', '-pk').first()
                vehicle_event = DeviceLifecycleEvent.objects.filter(
                    device_id=link.device_id,
                    event_date__date__lte=old_end_date,
                    vehicle__isnull=False,
                ).select_related('vehicle').order_by('-event_date', '-pk').first()
                vehicle = vehicle_event.vehicle if vehicle_event else link.device.vehicle
                snapshot = {
                    'device_id': link.device_id,
                    'device_imei': link.device.imei,
                    'device_model': link.device.device_model.name if link.device.device_model else None,
                    'device_start_date': link.start_date.isoformat(),
                    'device_end_date': link.end_date.isoformat(),
                    'branch_id': access_period.branch_id if access_period else None,
                    'branch_name': access_period.branch.name if access_period and access_period.branch else None,
                    'vehicle_id': vehicle.pk if vehicle else None,
                    'vehicle_plate': vehicle.plate if vehicle else None,
                    'as_of': old_end_date.isoformat(),
                }
                SubscriptionOperationChange.objects.create(
                    operation=operation,
                    entity_type='SubscriptionExpirySnapshot',
                    field_name=str(link.pk),
                    old_value=json.dumps(snapshot, ensure_ascii=False),
                    new_value='',
                )

            # A device whose window exactly matched the old contract window
            # inherits the renewal. Any different window is a per-device override.
            auto_links = subscription.subscription_devices.filter(
                unassigned_at__isnull=True,
                start_date=subscription.start_date,
                end_date=subscription.end_date,
            ).exclude(id__in=remove_ids).order_by('pk')
            for link in auto_links:
                if link.end_date != new_end_date:
                    SubscriptionOperationChange.objects.create(
                        operation=operation,
                        entity_type='SubscriptionDevice',
                        field_name=f'{link.pk}.end_date',
                        old_value=str(link.end_date),
                        new_value=str(new_end_date),
                    )
                    link.end_date = new_end_date
                    link.save(update_fields=['end_date'])

            subscription.end_date = new_end_date
            if subscription.status != renewed_stored_status:
                subscription.status = renewed_stored_status
                subscription.save(update_fields=['end_date', 'status', 'updated_at'])
            else:
                subscription.save(update_fields=['end_date', 'updated_at'])

            # پرداخت‌های مربوط به همین تمدید
            for item in payments:
                payment_serializer = SubscriptionPaymentSerializer(
                    data={**item, 'subscription': subscription.id, 'operation': operation.id}
                )
                payment_serializer.is_valid(raise_exception=True)
                payment = payment_serializer.save()
                allocate_payment(payment)
                _record_payment_allocation_changes(operation, payment)
                _record_subscription_audit(
                    subscription, 'payment_received', request.user,
                    entity_type='payment', entity=payment,
                    entity_label=f'دریافتی #{payment.pk}',
                    changes={
                        'operation_id': operation.pk,
                        'amount': str(payment.amount),
                        'payment_date': payment.received_at.isoformat(),
                        'unallocated_amount': str(payment_unallocated_amount(payment)),
                    },
                )

            _apply_customer_profile_changes(
                subscription,
                request.data.get('customer_changes', {}),
                operation,
            )
            _record_subscription_audit(
                subscription, 'contract_renewed', request.user,
                reason=notes,
                changes={
                    'operation_id': operation.pk,
                    'old_end_date': operation.old_end_date.isoformat() if operation.old_end_date else None,
                    'new_end_date': operation.new_end_date.isoformat() if operation.new_end_date else None,
                    'payment_ids': list(operation.payments.values_list('pk', flat=True)),
                },
            )

        return Response(SubscriptionSerializer(subscription, context={'request': request}).data)

    @action(detail=True, methods=['post'])
    def modify(self, request, pk=None):
        """ویرایش قرارداد به‌عنوان یک SubscriptionOperation اتمیک."""
        subscription = self.get_object()

        contract_changes = request.data.get('contract_changes', {})
        customer_changes = request.data.get('customer_changes', {})
        payment_changes = request.data.get('payment_changes', [])
        add_devices = request.data.get('add_devices', [])
        if add_devices is None:
            add_devices = []
        remove_device_ids = _validated_positive_id_list(
            request.data.get('remove_device_ids', []), 'remove_device_ids'
        )
        notes = request.data.get('notes', '')
        if notes is None:
            notes = ''
        if not isinstance(notes, str):
            raise serializers.ValidationError({'notes': 'یادداشت باید متن باشد.'})
        if not isinstance(contract_changes, dict):
            raise serializers.ValidationError({
                'contract_changes': 'تغییرات قرارداد باید به‌صورت یک شیء ارسال شود.'
            })
        if not isinstance(payment_changes, list) or any(
            not isinstance(item, dict) for item in payment_changes
        ):
            raise serializers.ValidationError({
                'payment_changes': 'فهرست تغییرات پرداخت نامعتبر است.'
            })
        if payment_changes:
            raise serializers.ValidationError({
                'payment_changes': (
                    'پرداخت ثبت‌شده قابل ویرایش یا بازنویسی نیست؛ '
                    'برای اصلاح، ابتدا عملیات برگشت با ثبت دلیل انجام دهید و سپس پرداخت صحیح را جداگانه ثبت کنید.'
                )
            })

        allowed_contract = {'start_date', 'end_date', 'notes'}
        if any(field not in allowed_contract for field in contract_changes):
            raise serializers.ValidationError({'contract_changes': 'فقط start_date، end_date و notes قابل ویرایش هستند'})

        from datetime import date
        parsed_contract = {}
        for field, value in contract_changes.items():
            if field in {'start_date', 'end_date'}:
                if not isinstance(value, str) or not value:
                    raise serializers.ValidationError({field: 'تاریخ الزامی و فرمت آن نامعتبر است'})
                try:
                    parsed_contract[field] = date.fromisoformat(value)
                except (TypeError, ValueError):
                    raise serializers.ValidationError({field: 'فرمت تاریخ نامعتبر است'})
            else:
                if value is None:
                    value = ''
                if not isinstance(value, str):
                    raise serializers.ValidationError({
                        'contract_changes': 'یادداشت قرارداد باید متن باشد.'
                    })
                parsed_contract[field] = value

        new_start = parsed_contract.get('start_date', subscription.start_date)
        new_end = parsed_contract.get('end_date', subscription.end_date)
        if new_start > new_end:
            raise serializers.ValidationError({'contract_changes': 'تاریخ شروع قرارداد باید قبل از تاریخ پایان باشد'})

        payment_ids = _validated_positive_id_list(
            [item.get('id') for item in payment_changes], 'payment_changes'
        )
        allowed_payment_fields = {'id', 'amount', 'payment_date', 'description'}
        for item in payment_changes:
            unknown_fields = set(item) - allowed_payment_fields
            if unknown_fields:
                raise serializers.ValidationError({
                    'payment_changes': f'فیلدهای غیرمجاز: {", ".join(sorted(unknown_fields))}'
                })
        payment_items = dict(zip(payment_ids, payment_changes))

        with transaction.atomic():
            subscription = _lock_subscription_for_mutation(subscription.pk)
            archived_response = _archived_company_mutation_response(subscription)
            if archived_response:
                return archived_response
            _lock_subscription_devices(subscription, add_devices)
            # Payment rows are locked after the contract, in stable order. This
            # serializes edits against the allocation endpoint, which locks the
            # receipt before creating allocations.
            locked_payments = list(
                SubscriptionPayment.objects.select_for_update()
                .filter(subscription=subscription, pk__in=payment_ids)
                .order_by('pk')
            )
            if len(locked_payments) != len(payment_ids):
                raise serializers.ValidationError({
                    'payment_changes': 'یک یا چند دریافتی متعلق به این قرارداد نیست یا یافت نشد.'
                })
            payment_objects = {
                payment.pk: (payment, payment_items[payment.pk])
                for payment in locked_payments
            }
            # Re-evaluate all edit guards against the locked, current contract row.
            if subscription.status == 'cancelled':
                return Response(
                    {'detail': 'قرارداد لغوشده نهایی است و امکان ویرایش ندارد.'},
                    status=status.HTTP_409_CONFLICT,
                )
            if subscription.computed_status == 'expired' or subscription.status == 'expired':
                return Response(
                    {'detail': 'قرارداد منقضی فقط از مسیر تمدید قابل تغییر است.'},
                    status=status.HTTP_409_CONFLICT,
                )
            if add_devices and subscription.computed_status not in {'active', 'pending'}:
                return Response(
                    {'detail': 'افزودن دستگاه فقط برای قرارداد فعال یا در انتظار شروع مجاز است.'},
                    status=status.HTTP_409_CONFLICT,
                )
            new_start = parsed_contract.get('start_date', subscription.start_date)
            new_end = parsed_contract.get('end_date', subscription.end_date)
            if new_start > new_end:
                raise serializers.ValidationError({'contract_changes': 'تاریخ شروع قرارداد باید قبل از تاریخ پایان باشد'})
            if new_end > subscription.end_date:
                raise serializers.ValidationError({
                    'end_date': 'افزایش تاریخ پایان باید از مسیر تمدید قرارداد انجام شود.'
                })
            old_effective_status = subscription.computed_status
            operation = SubscriptionOperation.objects.create(
                subscription=subscription,
                operation_type='modify',
                performed_by=request.user,
                old_start_date=subscription.start_date,
                new_start_date=new_start,
                old_end_date=subscription.end_date,
                new_end_date=new_end,
                old_status=old_effective_status,
                new_status=old_effective_status,
                notes=notes,
            )

            # تغییرات قرارداد
            for field, new_value in parsed_contract.items():
                old_value = getattr(subscription, field)
                if str(old_value) != str(new_value):
                    SubscriptionOperationChange.objects.create(
                        operation=operation,
                        entity_type='Subscription',
                        field_name=field,
                        old_value='' if old_value is None else str(old_value),
                        new_value='' if new_value is None else str(new_value),
                    )
                    setattr(subscription, field, new_value)

            # A device inherits contract date changes only while its current
            # window exactly matches the contract's original window. Custom windows
            # remain untouched and must fit inside the revised contract period.
            for link in subscription.subscription_devices.filter(unassigned_at__isnull=True).exclude(
                id__in=remove_device_ids
            ).order_by('pk'):
                if link.start_date == operation.old_start_date and link.end_date == operation.old_end_date:
                    for field_name, new_value in (
                        ('start_date', new_start),
                        ('end_date', new_end),
                    ):
                        old_value = getattr(link, field_name)
                        if old_value != new_value:
                            SubscriptionOperationChange.objects.create(
                                operation=operation,
                                entity_type='SubscriptionDevice',
                                field_name=f'{link.pk}.{field_name}',
                                old_value=str(old_value),
                                new_value=str(new_value),
                            )
                            setattr(link, field_name, new_value)
                    link.save(update_fields=['start_date', 'end_date'])
                elif link.start_date < new_start or link.end_date > new_end:
                    raise serializers.ValidationError({
                        'contract_changes': (
                            f'بازه جدید قرارداد با تاریخ سفارشی دستگاه {link.device.imei} سازگار نیست. '
                            'ابتدا تاریخ اختصاص دستگاه را اصلاح کنید.'
                        )
                    })

            subscription.save()
            operation.new_status = subscription.computed_status
            operation.save(update_fields=['new_status'])

            # دستگاه‌های جدید
            for item in add_devices:
                device_id = item.get('device_id')
                if not device_id:
                    raise serializers.ValidationError({'add_devices': 'device_id الزامی است'})
                device_payload = {
                    'subscription': subscription.id,
                    'device': device_id,
                    'start_date': item.get('start_date', new_start),
                    'end_date': item.get('end_date', new_end),
                }
                if 'branch_id' in item:
                    device_payload['branch_id'] = item.get('branch_id')
                device_serializer = SubscriptionDeviceSerializer(
                    data=device_payload,
                    context={'request': request},
                )
                device_serializer.is_valid(raise_exception=True)
                link = device_serializer.save()
                link.added_by_operation = operation
                link.save(update_fields=['added_by_operation'])

            # دستگاه‌های حذف‌شده؛ رکورد تاریخی حفظ می‌شود.
            for link_id in remove_device_ids:
                link = subscription.subscription_devices.filter(
                    id=link_id, unassigned_at__isnull=True
                ).first()
                if not link:
                    raise serializers.ValidationError(
                        {'remove_device_ids': f'دستگاه قرارداد با شناسه {link_id} یافت نشد'}
                    )
                link.unassigned_at = timezone.now()
                link.removed_by_operation = operation
                link.save(update_fields=['unassigned_at', 'removed_by_operation'])
                _close_customer_access(link.device)
                record_device_lifecycle_event(
                    device=link.device,
                    event_type='removed_from_contract',
                    performed_by=request.user,
                    subscription=subscription,
                    organization=subscription.organization,
                    user=subscription.user,
                    description=f'دستگاه از قرارداد {subscription.contract_number} خارج شد؛ مالکیت دستگاه حفظ شد.',
                )

            _apply_customer_profile_changes(
                subscription, customer_changes, operation
            )

            # دریافتی‌ای که تخصیص مالی دارد قابل ویرایش مستقیم نیست؛
            # برای اصلاح آن باید در جریان مالی جداگانه برگشت/اصلاح ثبت شود.
            for payment, item in payment_objects.values():
                if payment.allocations.exists():
                    raise serializers.ValidationError({
                        'payment_changes': f'دریافتی {payment.id} تخصیص مالی دارد و قابل ویرایش مستقیم نیست'
                    })
                update_data = {
                    field: item[field]
                    for field in ('amount', 'payment_date', 'description')
                    if field in item
                }
                if not update_data:
                    continue
                payment_serializer = SubscriptionPaymentSerializer(
                    payment, data=update_data, partial=True
                )
                payment_serializer.is_valid(raise_exception=True)
                for field, new_value in payment_serializer.validated_data.items():
                    old_value = getattr(payment, field)
                    if str(old_value) == str(new_value):
                        continue
                    SubscriptionOperationChange.objects.create(
                        operation=operation,
                        entity_type='SubscriptionPayment',
                        field_name=field,
                        old_value='' if old_value is None else str(old_value),
                        new_value='' if new_value is None else str(new_value),
                    )
                payment_serializer.save()

            _record_subscription_audit(
                subscription, 'contract_modified', request.user,
                reason=notes,
                changes={
                    'operation_id': operation.pk,
                    'start_date': subscription.start_date.isoformat(),
                    'end_date': subscription.end_date.isoformat(),
                    'added_device_ids': list(operation.added_devices.values_list('device_id', flat=True)),
                    'removed_device_ids': list(operation.removed_devices.values_list('device_id', flat=True)),
                },
            )
        return Response(SubscriptionSerializer(subscription, context={'request': request}).data)

    @action(detail=True, methods=['post'])
    def revise_installment_plan(self, request, pk=None):
        """Revise only the unpaid remainder; old schedule versions stay intact."""
        from .financial import revise_installment_plan, installment_allocated_amount

        subscription = self.get_object()
        with transaction.atomic():
            subscription = _lock_subscription_for_mutation(subscription.pk)
            archived_response = _archived_company_mutation_response(subscription)
            if archived_response:
                return archived_response
            if subscription.status == 'cancelled':
                return Response(
                    {'detail': 'برنامه اقساط قرارداد لغوشده قابل بازتنظیم نیست.'},
                    status=status.HTTP_409_CONFLICT,
                )
            from .models import SubscriptionInstallmentPlan
            import json
            previous_plan = SubscriptionInstallmentPlan.objects.filter(
                subscription=subscription, status='active',
            ).prefetch_related('installments__allocations').first()

            def plan_snapshot(plan):
                if not plan:
                    return None
                return {
                    'version': plan.version,
                    'scheduled_amount': str(plan.scheduled_amount),
                    'installment_count': plan.installment_count,
                    'interval_months': plan.interval_months,
                    'calculation_mode': plan.calculation_mode,
                    'surplus_policy': plan.surplus_policy,
                    'installments': [
                        {
                            'id': item.pk,
                            'number': item.number,
                            'amount': str(item.amount),
                            'due_date': item.due_date.isoformat(),
                            'allocated_amount': str(installment_allocated_amount(item)),
                        }
                        for item in plan.installments.filter(status='active').order_by('number')
                    ],
                }

            old_plan_snapshot = plan_snapshot(previous_plan)
            operation = SubscriptionOperation.objects.create(
                subscription=subscription,
                operation_type='modify',
                performed_by=request.user,
                old_start_date=subscription.start_date,
                new_start_date=subscription.start_date,
                old_end_date=subscription.end_date,
                new_end_date=subscription.end_date,
                old_status=subscription.computed_status,
                new_status=subscription.computed_status,
                notes='بازتنظیم برنامه اقساط بر اساس مانده واقعی پس از کسر تمام دریافتی‌های قرارداد؛ نسخه‌های قبلی حفظ شدند.',
            )
            old_price = subscription.price
            new_plan = revise_installment_plan(
                subscription,
                request.data,
                created_by=request.user,
            )
            subscription.refresh_from_db()
            if old_price != subscription.price:
                SubscriptionOperationChange.objects.create(
                    operation=operation,
                    entity_type='Subscription',
                    field_name='price',
                    old_value=str(old_price),
                    new_value=str(subscription.price),
                )
            SubscriptionOperationChange.objects.create(
                operation=operation,
                entity_type='SubscriptionInstallmentPlan',
                field_name='schedule',
                old_value=json.dumps(old_plan_snapshot, ensure_ascii=False, default=str) if old_plan_snapshot else '',
                new_value=json.dumps(plan_snapshot(new_plan), ensure_ascii=False, default=str) if new_plan else '',
            )
            _record_subscription_audit(
                subscription, 'contract_modified', request.user,
                reason='بازتنظیم برنامه اقساط',
                changes={
                    'operation_id': operation.pk,
                    'installment_plan_id': new_plan.pk if new_plan else None,
                    'price': str(subscription.price),
                },
            )
        return Response(SubscriptionSerializer(subscription, context={'request': request}).data)

    @action(detail=True, methods=['get'])
    def operations(self, request, pk=None):
        subscription = self.get_object()
        qs = subscription.operations.select_related('performed_by').prefetch_related('changes')
        return Response(SubscriptionOperationSerializer(qs, many=True, context={'request': request}).data)

    

    @action(detail=True, methods=['post'])
    def suspend(self, request, pk=None):
        """تعلیق قرارداد"""
        subscription = self.get_object()
        with transaction.atomic():
            subscription = _lock_subscription_for_mutation(subscription.pk)
            archived_response = _archived_company_mutation_response(subscription)
            if archived_response:
                return archived_response
            if subscription.computed_status == 'expired' or subscription.status in {'cancelled', 'expired'}:
                return Response(
                    {'detail': 'قرارداد لغوشده یا منقضی‌شده قابل تعلیق نیست.'},
                    status=status.HTTP_409_CONFLICT,
                )
            if subscription.status == 'suspended':
                return Response(
                    {'detail': 'این قرارداد از قبل در وضعیت تعلیق قرار دارد.'},
                    status=status.HTTP_409_CONFLICT,
                )
            reason = request.data.get('notes', request.data.get('reason', ''))
            if not isinstance(reason, str) or not reason.strip():
                raise serializers.ValidationError({
                    'notes': 'ثبت دلیل تعلیق الزامی است.'
                })
            operation = SubscriptionOperation.objects.create(
                subscription=subscription, operation_type='suspend',
                performed_by=request.user, old_status=subscription.computed_status,
                new_status='suspended', notes=reason.strip(),
            )
            subscription.status = 'suspended'
            subscription.save(update_fields=['status', 'updated_at'])
            _record_subscription_audit(
                subscription, 'contract_suspended', request.user,
                reason=reason.strip(), changes={'operation_id': operation.pk},
            )
        return Response(SubscriptionSerializer(subscription, context={'request': request}).data)

    @action(detail=True, methods=['post'])
    def activate(self, request, pk=None):
        """فعال‌سازی مجدد قرارداد"""
        subscription = self.get_object()
        with transaction.atomic():
            subscription = _lock_subscription_for_mutation(subscription.pk)
            archived_response = _archived_company_mutation_response(subscription)
            if archived_response:
                return archived_response
            if subscription.status != 'suspended':
                return Response(
                    {'detail': 'فقط قرارداد تعلیق‌شده از این مسیر قابل فعال‌سازی است؛ قرارداد لغوشده یا منقضی نیازمند تمدید/فرآیند مستقل است.'},
                    status=status.HTTP_409_CONFLICT,
                )
            if subscription.end_date < timezone.localdate():
                return Response(
                    {'detail': 'قرارداد منقضی‌شده از مسیر فعال‌سازی عادی قابل بازگشت نیست.'},
                    status=status.HTTP_409_CONFLICT,
                )
            old_effective_status = subscription.computed_status
            subscription.status = 'active'
            subscription.save(update_fields=['status', 'updated_at'])
            operation = SubscriptionOperation.objects.create(
                subscription=subscription, operation_type='activate',
                performed_by=request.user, old_status=old_effective_status,
                new_status=subscription.computed_status,
            )
            _record_subscription_audit(
                subscription, 'contract_activated', request.user,
                changes={'operation_id': operation.pk},
            )
        return Response(SubscriptionSerializer(subscription, context={'request': request}).data)

    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        """لغو قرارداد و پایان‌دادن به تخصیص دستگاه‌های فعال آن."""
        subscription = self.get_object()
        with transaction.atomic():
            subscription = _lock_subscription_for_mutation(subscription.pk)
            archived_response = _archived_company_mutation_response(subscription)
            if archived_response:
                return archived_response
            _lock_subscription_devices(subscription)
            if subscription.status == 'cancelled':
                return Response(
                    {'detail': 'این قرارداد قبلاً لغو شده است.'},
                    status=status.HTTP_409_CONFLICT,
                )
            if subscription.computed_status == 'expired':
                return Response(
                    {'detail': 'قرارداد منقضی‌شده نیازی به لغو ندارد و وضعیت آن حفظ می‌شود.'},
                    status=status.HTTP_409_CONFLICT,
                )
            operation = SubscriptionOperation.objects.create(
                subscription=subscription, operation_type='cancel',
                performed_by=request.user, old_status=subscription.computed_status, new_status='cancelled'
            )
            subscription.status = 'cancelled'
            subscription.save(update_fields=['status', 'updated_at'])

            active_links = SubscriptionDevice.objects.select_related('device').filter(
                subscription=subscription,
                unassigned_at__isnull=True,
            )
            unassigned_at = timezone.now()
            for link in active_links:
                link.unassigned_at = unassigned_at
                link.removed_by_operation = operation
                link.save(update_fields=['unassigned_at', 'removed_by_operation'])
                _close_customer_access(link.device)
                record_device_lifecycle_event(
                    device=link.device,
                    event_type='removed_from_contract',
                    performed_by=request.user,
                    subscription=subscription,
                    organization=subscription.organization,
                    user=subscription.user,
                    description=f'دستگاه به‌دلیل لغو قرارداد {subscription.contract_number} از قرارداد خارج شد؛ مالکیت دستگاه حفظ شد.',
                )
            _record_subscription_audit(
                subscription, 'contract_cancelled', request.user,
                changes={
                    'operation_id': operation.pk,
                    'released_device_ids': list(operation.removed_devices.values_list('device_id', flat=True)),
                },
            )
        return Response(SubscriptionSerializer(subscription, context={'request': request}).data)

    @action(detail=False, methods=['get'])
    def next_number(self, request):
        """
        تولید شماره قرارداد بعدی
        GET /api/subscriptions/next_number/?type=organization
        """
        customer_type = request.query_params.get('type', 'organization')
        if customer_type not in ['organization', 'personal']:
            customer_type = 'organization'
        
        number = Subscription.generate_contract_number(customer_type)
        return Response({'contract_number': number})

    def destroy(self, request, *args, **kwargs):
        return Response(
            {'detail': 'حذف مستقیم قرارداد غیرفعال است؛ برای خاتمه قرارداد از عملیات لغو استفاده کنید.'},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    
# ═══════════════════════════════════════════════
# SubscriptionDevice
# ═══════════════════════════════════════════════

class SubscriptionDeviceViewSet(viewsets.ModelViewSet):
    queryset = SubscriptionDevice.objects.select_related(
        'subscription', 'device'
    ).all()
    serializer_class = SubscriptionDeviceSerializer
    permission_classes = [IsAuthenticated]

    def get_serializer_context(self):
        context = super().get_serializer_context()
        return context

    
    def get_queryset(self):
        user = self.request.user
        qs = SubscriptionDevice.objects.select_related('subscription', 'device')

        if user.is_site_admin:
            pass
        elif user.is_branch_manager:
            qs = qs.none()
        elif user.is_main_user and user.organization_id:
            qs = qs.filter(subscription__organization_id=user.organization_id)
        elif user.is_personal_user:
            qs = qs.filter(subscription__user=user)
        else:
            qs = qs.none()

        if not user.is_site_admin:
            qs = qs.exclude(subscription__organization__status='archived')

        subscription = self.request.query_params.get('subscription')
        if subscription:
            qs = qs.filter(subscription_id=subscription)

        active_only = self.request.query_params.get('active')
        if active_only == 'true':
            now = timezone.now()
            if user.is_site_admin:
                qs = qs.filter(
                    pk__in=active_subscription_links(now=now).values('pk')
                )
            elif user.is_main_user and user.organization_id:
                access = active_customer_access_periods(
                    organization_id=user.organization_id,
                    now=now,
                ).filter(
                    device_id=OuterRef('device_id'),
                    subscription_id=OuterRef('subscription_id'),
                )
                qs = qs.filter(Exists(access))
            elif user.is_personal_user:
                qs = qs.filter(
                    pk__in=active_personal_contract_links(
                        user_id=user.pk, now=now
                    ).values('pk')
                )
            else:
                qs = qs.none()

        return qs

    def get_permissions(self):
        if self.action in ['create', 'destroy', 'update', 'partial_update', 'allocate', 'release']:
            return [IsSiteAdmin()]
        return super().get_permissions()

    def update(self, request, *args, **kwargs):
        return Response(
            {'detail': 'ویرایش مستقیم ارتباط دستگاه با قرارداد غیرفعال است؛ از عملیات ویرایش قرارداد استفاده کنید.'},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def partial_update(self, request, *args, **kwargs):
        return self.update(request, *args, **kwargs)

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        with transaction.atomic():
            try:
                subscription = _lock_subscription_for_mutation(request.data.get('subscription'))
            except (Subscription.DoesNotExist, TypeError, ValueError):
                serializer.is_valid(raise_exception=True)
                raise
            archived_response = _archived_company_mutation_response(subscription)
            if archived_response:
                return archived_response
            if subscription.computed_status not in {'active', 'pending'}:
                return Response(
                    {'detail': 'افزودن دستگاه فقط برای قرارداد فعال یا در انتظار شروع مجاز است.'},
                    status=status.HTTP_409_CONFLICT,
                )
            serializer.is_valid(raise_exception=True)
            device = Device.objects.select_for_update().get(
                pk=serializer.validated_data['device'].pk
            )
            from fleet.device_operations import _validate_device_customer_assignment
            _validate_device_customer_assignment(device, subscription)
            start_date = serializer.validated_data['start_date']
            end_date = serializer.validated_data['end_date']
            if (
                start_date < subscription.start_date
                or end_date > subscription.end_date
                or start_date > end_date
            ):
                raise serializers.ValidationError({
                    'non_field_errors': 'بازه اتصال دستگاه باید کاملاً داخل بازه قرارداد باشد.'
                })
            operation = SubscriptionOperation.objects.create(
                subscription=subscription,
                operation_type='add_device',
                performed_by=request.user,
                old_end_date=subscription.end_date,
                new_end_date=subscription.end_date,
            )
            instance = serializer.save(
                device=device,
                subscription=subscription,
                added_by_operation=operation,
            )
            _record_subscription_audit(
                subscription, 'device_added', request.user,
                entity_type='device', entity=device,
                changes={
                    'operation_id': operation.pk,
                    'subscription_device_id': instance.pk,
                    'start_date': instance.start_date.isoformat(),
                    'end_date': instance.end_date.isoformat(),
                },
            )
        return Response(self.get_serializer(instance).data, status=status.HTTP_201_CREATED)

    def destroy(self, request, *args, **kwargs):
        return Response(
            {'detail': 'حذف فیزیکی ارتباط دستگاه با قرارداد مجاز نیست؛ از عملیات خروج از قرارداد استفاده کنید.'},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    @action(detail=True, methods=['post'])
    def release(self, request, pk=None):
        """خروج دستگاه از قرارداد؛ مالکیت دستگاه حفظ می‌شود."""
        instance = self.get_object()
        subscription = instance.subscription
        with transaction.atomic():
            subscription = _lock_subscription_for_mutation(subscription.pk)
            archived_response = _archived_company_mutation_response(subscription)
            if archived_response:
                return archived_response
            if subscription.computed_status == 'expired' or subscription.status in {'expired', 'cancelled'}:
                return Response(
                    {'detail': 'دستگاه قرارداد منقضی یا لغوشده از این مسیر قابل تغییر نیست.'},
                    status=status.HTTP_409_CONFLICT,
                )
            Device.objects.select_for_update().get(pk=instance.device_id)
            instance = SubscriptionDevice.objects.select_for_update().get(pk=instance.pk)
            if instance.unassigned_at is not None:
                return Response(
                    {'detail': 'این دستگاه قبلاً از قرارداد خارج شده است.'},
                    status=status.HTTP_409_CONFLICT,
                )
            operation = SubscriptionOperation.objects.create(
                subscription=subscription,
                operation_type='remove_device',
                performed_by=request.user,
                old_end_date=subscription.end_date,
                new_end_date=subscription.end_date,
            )
            instance.unassigned_at = timezone.now()
            instance.removed_by_operation = operation
            instance.save(update_fields=['unassigned_at', 'removed_by_operation'])
            _close_customer_access(instance.device)

            record_device_lifecycle_event(
                device=instance.device,
                event_type='removed_from_contract',
                performed_by=request.user,
                subscription=subscription,
                organization=subscription.organization,
                user=subscription.user,
                description=f'دستگاه از قرارداد {subscription.contract_number} خارج شد؛ مالکیت دستگاه حفظ شد.',
            )
            _record_subscription_audit(
                subscription, 'device_removed', request.user,
                entity_type='device', entity=instance.device,
                changes={
                    'operation_id': operation.pk,
                    'subscription_device_id': instance.pk,
                    'unassigned_at': instance.unassigned_at.isoformat(),
                },
            )
        return Response(status=status.HTTP_204_NO_CONTENT)

# ═══════════════════════════════════════════════
# SubscriptionPayment
# ═══════════════════════════════════════════════

from .financial import record_payment_allocation_changes as _record_payment_allocation_changes


class SubscriptionPaymentViewSet(viewsets.ModelViewSet):
    queryset = SubscriptionPayment.objects.select_related('subscription').all()
    serializer_class = SubscriptionPaymentSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        qs = SubscriptionPayment.objects.select_related('subscription')

        if user.is_site_admin:
            pass
        elif user.is_branch_manager:
            qs = qs.none()
        elif user.is_main_user and user.organization_id:
            qs = qs.filter(subscription__organization_id=user.organization_id)
        elif user.is_personal_user:
            qs = qs.filter(subscription__user=user)
        else:
            qs = qs.none()

        if not user.is_site_admin:
            qs = qs.exclude(subscription__organization__status='archived')

        subscription = self.request.query_params.get('subscription')
        if subscription:
            qs = qs.filter(subscription_id=subscription)

        return qs

    def create(self, request, *args, **kwargs):
        from .financial import allocate_payment, subscription_received_total, payment_unallocated_amount

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        subscription = serializer.validated_data['subscription']
        allocation_mode = request.data.get('allocation_mode', 'automatic')
        allocations = request.data.get('allocations')
        with transaction.atomic():
            subscription = _lock_subscription_for_mutation(subscription.pk)
            archived_response = _archived_company_mutation_response(subscription)
            if archived_response:
                return archived_response
            if subscription.status == 'cancelled':
                return Response(
                    {'detail': 'برای قرارداد لغوشده امکان ثبت دریافتی جدید وجود ندارد.'},
                    status=status.HTTP_409_CONFLICT,
                )
            operation = SubscriptionOperation.objects.create(
                subscription=subscription,
                operation_type='payment',
                performed_by=request.user,
                old_end_date=subscription.end_date,
                new_end_date=subscription.end_date,
                notes=f'ثبت دریافتی به مبلغ {serializer.validated_data["amount"]}',
            )
            instance = serializer.save(subscription=subscription, operation=operation)
            if allocation_mode == 'contract_advance':
                from decimal import Decimal
                received_before = max(
                    subscription_received_total(subscription) - Decimal(instance.amount),
                    Decimal('0'),
                )
                contract_balance_before = max(Decimal(subscription.price) - received_before, Decimal('0'))
                allocate_payment(
                    instance,
                    allocation_type='contract_advance',
                    allocation_amount=min(Decimal(instance.amount), contract_balance_before),
                )
            elif allocation_mode == 'credit':
                # Deliberately leave the receipt unallocated as customer credit.
                pass
            else:
                allocate_payment(
                    instance,
                    mode=allocation_mode,
                    allocations=allocations,
                )
            _record_payment_allocation_changes(operation, instance)
            _record_subscription_audit(
                subscription, 'payment_received', request.user,
                entity_type='payment', entity=instance, entity_label=f'دریافتی #{instance.pk}',
                changes={
                    'operation_id': operation.pk,
                    'amount': str(instance.amount),
                    'payment_date': instance.received_at.isoformat(),
                    'unallocated_amount': str(payment_unallocated_amount(instance)),
                },
            )
        return Response(self.get_serializer(instance).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'])
    def allocate(self, request, pk=None):
        """Apply an existing unallocated receipt to selected or oldest unpaid installments."""
        from .financial import allocate_payment

        payment = self.get_object()
        allocation_mode = request.data.get('allocation_mode', 'automatic')
        allocations = request.data.get('allocations')
        with transaction.atomic():
            subscription = _lock_subscription_for_mutation(payment.subscription_id)
            archived_response = _archived_company_mutation_response(subscription)
            if archived_response:
                return archived_response
            if subscription.status == 'cancelled':
                return Response(
                    {'detail': 'برای قرارداد لغوشده امکان تخصیص مجدد دریافتی وجود ندارد.'},
                    status=status.HTTP_409_CONFLICT,
                )
            payment = SubscriptionPayment.objects.select_for_update().get(
                pk=payment.pk, subscription=subscription,
            )
            previously_recorded_ids = list(
                payment.allocations.values_list('pk', flat=True)
            )
            operation = SubscriptionOperation.objects.create(
                subscription=subscription,
                operation_type='payment',
                performed_by=request.user,
                old_end_date=subscription.end_date,
                new_end_date=subscription.end_date,
                notes=f'تخصیص مجدد دریافتی شماره {payment.id}',
            )
            allocate_payment(
                payment,
                mode=allocation_mode,
                allocations=allocations,
            )
            _record_payment_allocation_changes(
                operation, payment, previously_recorded_ids=previously_recorded_ids,
            )
            _record_subscription_audit(
                subscription, 'payment_allocated', request.user,
                entity_type='payment', entity=payment, entity_label=f'دریافتی #{payment.pk}',
                changes={
                    'operation_id': operation.pk,
                    'allocation_ids': list(payment.allocations.values_list('pk', flat=True)),
                },
            )
        payment.refresh_from_db()
        return Response(self.get_serializer(payment).data)


    @action(detail=True, methods=['post'])
    def reverse(self, request, pk=None):
        """Create an immutable partial or full reversal; never edit the original receipt."""
        from decimal import Decimal
        from django.db.models import Sum
        from .financial import payment_reversed_amount

        payment = self.get_object()
        reason = request.data.get('reason')
        if not isinstance(reason, str) or not reason.strip():
            raise serializers.ValidationError({'reason': 'ثبت دلیل برگشت پرداخت الزامی است.'})

        raw_amount = request.data.get('amount')
        with transaction.atomic():
            subscription = _lock_subscription_for_mutation(payment.subscription_id)
            archived_response = _archived_company_mutation_response(subscription)
            if archived_response:
                return archived_response
            payment = SubscriptionPayment.objects.select_for_update().get(
                pk=payment.pk, subscription=subscription,
            )

            previously_reversed = payment_reversed_amount(payment)
            remaining_receipt = Decimal(payment.amount) - previously_reversed
            if raw_amount in (None, ''):
                reversal_amount = remaining_receipt
            else:
                try:
                    reversal_amount = Decimal(str(raw_amount))
                except (TypeError, ValueError, ArithmeticError):
                    raise serializers.ValidationError({'amount': 'مبلغ برگشت نامعتبر است.'})
            if (
                not reversal_amount.is_finite()
                or reversal_amount != reversal_amount.to_integral_value()
                or reversal_amount <= 0
                or reversal_amount > remaining_receipt
            ):
                raise serializers.ValidationError({
                    'amount': 'مبلغ برگشت باید عدد صحیح، مثبت و حداکثر برابر مانده برگشت‌نخورده پرداخت باشد.'
                })

            gross_allocated = payment.allocations.aggregate(
                total=Sum('amount')
            )['total'] or Decimal('0')
            reversed_allocated = SubscriptionPaymentReversalAllocation.objects.filter(
                allocation__payment=payment,
            ).aggregate(total=Sum('amount'))['total'] or Decimal('0')
            previously_reversed_unallocated = previously_reversed - reversed_allocated
            unallocated_available = max(
                Decimal(payment.amount) - Decimal(gross_allocated)
                - Decimal(previously_reversed_unallocated),
                Decimal('0'),
            )

            reverse_unallocated = min(reversal_amount, unallocated_available)
            remaining_to_reverse = reversal_amount - reverse_unallocated
            allocation_reversal_plan = []
            allocations = list(
                payment.allocations.select_for_update().order_by('-created_at', '-pk')
            )
            for allocation in allocations:
                if remaining_to_reverse <= 0:
                    break
                already_reversed = allocation.reversal_rows.aggregate(
                    total=Sum('amount')
                )['total'] or Decimal('0')
                available_for_reversal = Decimal(allocation.amount) - Decimal(already_reversed)
                if available_for_reversal <= 0:
                    continue
                amount_to_reverse = min(remaining_to_reverse, available_for_reversal)
                allocation_reversal_plan.append((allocation, amount_to_reverse))
                remaining_to_reverse -= amount_to_reverse

            if remaining_to_reverse > 0:
                raise serializers.ValidationError({
                    'amount': 'مبلغ برگشت با مانده آزاد و تخصیص‌های برگشت‌پذیر پرداخت سازگار نیست.'
                })

            operation = SubscriptionOperation.objects.create(
                subscription=subscription,
                operation_type='payment_reversal',
                performed_by=request.user,
                old_end_date=subscription.end_date,
                new_end_date=subscription.end_date,
                old_status=subscription.computed_status,
                new_status=subscription.computed_status,
                notes=reason.strip(),
            )
            reversal = SubscriptionPaymentReversal.objects.create(
                payment=payment,
                operation=operation,
                amount=reversal_amount,
                reason=reason.strip(),
                performed_by=request.user,
            )
            for allocation, amount_to_reverse in allocation_reversal_plan:
                SubscriptionPaymentReversalAllocation.objects.create(
                    reversal=reversal,
                    allocation=allocation,
                    amount=amount_to_reverse,
                )

            reversal_payload = {
                'payment_id': payment.pk,
                'reversal_id': reversal.pk,
                'amount': str(reversal.amount),
                'unallocated_reversed': str(reverse_unallocated),
                'allocation_reversals': [
                    {
                        'allocation_id': allocation.pk,
                        'amount': str(amount_to_reverse),
                    }
                    for allocation, amount_to_reverse in allocation_reversal_plan
                ],
                'reason': reversal.reason,
                'created_at': reversal.created_at.isoformat(),
            }
            SubscriptionOperationChange.objects.create(
                operation=operation,
                entity_type='SubscriptionPaymentReversal',
                field_name=f'reversal:{reversal.pk}',
                old_value='',
                new_value=json.dumps(reversal_payload, ensure_ascii=False),
            )
            _record_subscription_audit(
                subscription, 'payment_reversal', request.user,
                entity_type='payment', entity=payment, entity_label=f'دریافتی #{payment.pk}',
                reason=reason.strip(),
                changes=reversal_payload,
            )

        payment.refresh_from_db()
        return Response(self.get_serializer(payment).data)

    def update(self, request, *args, **kwargs):
        return Response(
            {'detail': 'ویرایش مستقیم دریافتی غیرفعال است؛ از عملیات اصلاح قرارداد استفاده کنید.'},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def partial_update(self, request, *args, **kwargs):
        return self.update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        return Response(
            {'detail': 'حذف مستقیم دریافتی غیرفعال است تا سابقه مالی حفظ شود.'},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def get_permissions(self):
        if self.action in ['create', 'destroy', 'update', 'partial_update', 'allocate', 'reverse']:
            return [IsSiteAdmin()]
        return super().get_permissions()