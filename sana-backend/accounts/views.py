from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.views import APIView
from rest_framework.throttling import ScopedRateThrottle
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView, TokenVerifyView
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema

from django.utils import timezone
from django.http import Http404
from django.db import connection, transaction
from django.db.models import Exists, OuterRef, Q, Sum, Value, DecimalField
from django.db.models.functions import Coalesce
from datetime import datetime, timedelta
import uuid

from .models import User, UserSession
from .serializers import (
    UserSerializer,
    UserCreateSerializer,
    UserUpdateSerializer,
    UserProfileUpdateSerializer,
    ChangePasswordSerializer,
    CustomTokenObtainPairSerializer,
    ContractAwareTokenVerifySerializer,
)
from .permissions import IsSiteAdmin, IsSiteAdminOrReadOnly, IsMainUserOrSiteAdmin
from .user_assignment import validate_branch_manager_slot

from organizations.models import (
    SubscriptionDevice,
    Organization, Branch, OrganizationAuditEvent, Subscription, SubscriptionOperation,
    SubscriptionPayment, SubscriptionInstallment,
)
from fleet.customer_access import (
    active_customer_access_periods,
    active_personal_contract_links,
    branch_manager_organization_id,
)
from fleet.models import (
    Device, DeviceOperation, DeviceLifecycleEvent, DeviceAlertState,
    DriverVehicleAssignment,
)


def paginate_notification_results(request, results, counts, *, default_limit=None):
    """Return bounded pages when requested, preserving the legacy response shape otherwise."""
    if 'page' not in request.query_params and 'page_size' not in request.query_params:
        payload = {'results': results, 'counts': counts}
        if default_limit is not None:
            payload['results'] = results[:default_limit]
        return Response(payload)

    try:
        page = int(request.query_params.get('page', 1))
        page_size = int(request.query_params.get('page_size', 20))
    except (TypeError, ValueError):
        return Response({'detail': 'شماره صفحه و اندازه صفحه باید عدد صحیح باشند.'}, status=400)

    if page < 1 or page_size < 1:
        return Response({'detail': 'شماره صفحه و اندازه صفحه باید بزرگ‌تر از صفر باشند.'}, status=400)

    page_size = min(page_size, 100)
    total = len(results)
    total_pages = (total + page_size - 1) // page_size
    start = (page - 1) * page_size
    end = start + page_size
    return Response({
        'results': results[start:end],
        'counts': counts,
        'pagination': {
            'count': total,
            'page': page,
            'page_size': page_size,
            'total_pages': total_pages,
            'next': page + 1 if end < total else None,
            'previous': page - 1 if page > 1 and start < total else (page - 1 if page > 1 and total else None),
        },
    })



def _user_tenant_audit_state(user):
    branch = (
        Branch.objects.select_related('organization').filter(pk=user.branch_id).first()
        if user.branch_id else None
    )
    organization_id = user.organization_id or (
        branch.organization_id if branch else None
    )
    return {
        'user_id': user.pk,
        'username': user.username,
        'full_name': user.full_name or user.username,
        'role': user.role,
        'account_type': user.account_type,
        'organization_id': organization_id,
        'branch_id': user.branch_id,
        'is_active': user.is_active,
        'archived': user.archived_at is not None,
    }


def _record_user_tenant_audit(user, actor, old_state=None, reason=''):
    new_state = _user_tenant_audit_state(user)
    if old_state == new_state:
        return
    contexts = set()
    for state in (old_state, new_state):
        if not state or not state.get('organization_id'):
            continue
        contexts.add((state['organization_id'], state.get('branch_id')))
    for organization_id, branch_id in sorted(contexts, key=lambda item: (item[0], item[1] or 0)):
        organization = Organization.objects.filter(pk=organization_id).first()
        if organization is None:
            continue
        branch = (
            Branch.objects.filter(pk=branch_id, organization_id=organization_id).first()
            if branch_id else None
        )
        OrganizationAuditEvent.objects.create(
            organization=organization,
            branch=branch,
            entity_type='branch' if branch else 'organization',
            entity_id=branch.pk if branch else organization.pk,
            entity_label=branch.name if branch else organization.name,
            event_type='assignment_changed',
            actor=actor,
            reason=reason if isinstance(reason, str) else '',
            changes={'user': {'old': old_state, 'new': new_state}},
        )


class CustomTokenObtainPairView(TokenObtainPairView):
    """لاگین با JWT — پاسخ شامل اطلاعات کاربر"""
    serializer_class = CustomTokenObtainPairSerializer
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'auth_login'


class CustomTokenRefreshView(TokenRefreshView):
    """Rate-limit refresh-token rotation to reduce automated abuse."""
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'auth_refresh'


class CustomTokenVerifyView(TokenVerifyView):
    """Verify a JWT against SANA's account and server-side session rules."""

    serializer_class = ContractAwareTokenVerifySerializer


class UserViewSet(viewsets.ModelViewSet):
    # Declare the attribute so DRF's router accepts action-level throttle_scope overrides.
    throttle_scope = None
    queryset = User.objects.select_related('organization', 'branch').all()
    permission_classes = [IsAuthenticated, IsSiteAdminOrReadOnly]

    def get_permissions(self):
        if getattr(self, 'action', None) == 'map_matching_permission':
            return [IsAuthenticated(), IsSiteAdmin()]
        if getattr(self, 'action', None) in ['create', 'update', 'partial_update', 'destroy', 'archive', 'restore']:
            return [IsAuthenticated(), IsMainUserOrSiteAdmin()]

        # The self-profile endpoint is safe for every authenticated role;
        # its serializer limits writes to the current user's contact details.
        if getattr(self, 'action', None) in ['me', 'change_password', 'notifications', 'announcements']:
            return [IsAuthenticated()]
        return super().get_permissions()

    def get_serializer_class(self):
        if self.action == 'me' and self.request.method == 'PATCH':
            return UserProfileUpdateSerializer
        if self.action == 'create':
            return UserCreateSerializer
        if self.action in ['update', 'partial_update']:
            return UserUpdateSerializer
        return UserSerializer

    def get_queryset(self):
        user = self.request.user

        # ادمین کل سایت همه رو می‌بینه
        if user.is_site_admin:
            qs = User.objects.all()
        # مدیر شرکت فقط کاربران سازمان خودش
        elif user.is_main_user and user.organization_id:
            # Include directly linked users and legacy branch managers whose
            # organization FK is empty and whose branch belongs to this tenant.
            # A conflicting direct organization FK must never be overridden by
            # a branch relation pointing at another tenant.
            qs = User.objects.filter(
                role='branch_manager',
            ).filter(
                (
                    Q(organization_id=user.organization_id)
                    & (
                        Q(branch__isnull=True)
                        | Q(branch__organization_id=user.organization_id)
                    )
                )
                | Q(organization__isnull=True, branch__organization_id=user.organization_id)
            ).filter(
                Q(organization__isnull=True)
                | ~Q(organization_id__in=Organization.objects.filter(status='archived').values('pk'))
            ).filter(
                Q(branch__isnull=True)
                | ~Q(branch__organization_id__in=Organization.objects.filter(status='archived').values('pk'))
            ).distinct()
        # مدیر شعبه فقط کاربران شعبه خودش
        elif user.is_branch_manager and user.branch:
            qs = User.objects.filter(id=user.id)
        # کاربر شخصی فقط خودش
        else:
            qs = User.objects.filter(id=user.id)

        # فیلترها
        role = self.request.query_params.get('role')
        if role:
            qs = qs.filter(role=role)

        account_type = self.request.query_params.get('account_type')
        if account_type:
            qs = qs.filter(account_type=account_type)

        organization = self.request.query_params.get('organization')
        if organization:
            qs = qs.filter(
                (
                    Q(organization_id=organization)
                    & (
                        Q(branch__isnull=True)
                        | Q(branch__organization_id=organization)
                    )
                )
                | Q(organization__isnull=True, branch__organization_id=organization)
            ).distinct()

        if user.is_main_user:
            qs = qs.exclude(role__in=['site_admin', 'main_user'])
        archived = self.request.query_params.get('archived')
        if archived == 'true' or self.action == 'restore':
            qs = qs.filter(archived_at__isnull=False)
        else:
            qs = qs.filter(archived_at__isnull=True)
        return qs.select_related('organization', 'branch', 'archived_by').order_by('pk')

    @transaction.atomic
    def perform_create(self, serializer):
        from rest_framework.exceptions import ValidationError

        target_branch = serializer.validated_data.get('branch')
        target_organization = serializer.validated_data.get('organization')
        organization_id = getattr(target_organization, 'pk', None) or (
            target_branch.organization_id if target_branch else None
        )
        organization = (
            Organization.objects.select_for_update().get(pk=organization_id)
            if organization_id else None
        )
        branch = (
            Branch.objects.select_for_update().get(pk=target_branch.pk)
            if target_branch else None
        )
        if organization and organization.status == 'archived':
            raise ValidationError({'organization': 'شرکت بایگانی‌شده فقط برای مشاهده سوابق در دسترس است.'})
        if branch and branch.status == 'archived':
            raise ValidationError({'branch': 'شعبه بایگانی‌شده فقط برای مشاهده سوابق در دسترس است.'})
        if 'organization' in serializer.validated_data:
            serializer.validated_data['organization'] = organization
        elif branch:
            serializer.validated_data['organization'] = organization
        if 'branch' in serializer.validated_data:
            serializer.validated_data['branch'] = branch

        instance = serializer.save()
        _record_user_tenant_audit(
            instance, self.request.user,
            old_state=None,
            reason=self.request.data.get('reason', ''),
        )

    @transaction.atomic
    def perform_update(self, serializer):
        from rest_framework.exceptions import ValidationError

        previous = serializer.instance
        target_branch = serializer.validated_data.get('branch', previous.branch)
        target_organization = serializer.validated_data.get(
            'organization', previous.organization
        )
        target_branch_id = getattr(target_branch, 'pk', None)
        target_organization_id = getattr(target_organization, 'pk', None) or (
            target_branch.organization_id if target_branch else None
        )
        old_audit_state = _user_tenant_audit_state(previous)
        organization_ids = sorted({
            value for value in (
                old_audit_state.get('organization_id'),
                target_organization_id,
            ) if value is not None
        })
        locked_organizations = {
            organization_id: Organization.objects.select_for_update().get(pk=organization_id)
            for organization_id in organization_ids
        }
        branch_ids = sorted({
            value for value in (previous.branch_id, target_branch_id)
            if value is not None
        })
        locked_branches = {
            branch_id: Branch.objects.select_for_update().get(pk=branch_id)
            for branch_id in branch_ids
        }

        if any(org.status == 'archived' for org in locked_organizations.values()):
            raise ValidationError(
                'کاربران شرکت بایگانی‌شده فقط برای مشاهده سوابق در دسترس هستند.'
            )
        if any(branch.status == 'archived' for branch in locked_branches.values()):
            raise ValidationError(
                'کاربران شعبه بایگانی‌شده فقط برای مشاهده سوابق در دسترس هستند.'
            )

        locked_user = User.objects.select_for_update().get(pk=previous.pk)
        if (
            locked_user.organization_id != previous.organization_id
            or locked_user.branch_id != previous.branch_id
        ):
            raise ValidationError(
                'انتساب سازمان یا شعبه هم‌زمان تغییر کرده است؛ لطفاً عملیات را دوباره انجام دهید.'
            )
        serializer.instance = locked_user
        if 'organization' in serializer.validated_data:
            serializer.validated_data['organization'] = (
                locked_organizations.get(target_organization_id)
                if target_organization_id else None
            )
        if 'branch' in serializer.validated_data:
            serializer.validated_data['branch'] = (
                locked_branches.get(target_branch_id) if target_branch_id else None
            )

        old_audit_state = _user_tenant_audit_state(locked_user)
        previous_access_state = (
            locked_user.role,
            locked_user.account_type,
            locked_user.organization_id,
            locked_user.branch_id,
            locked_user.is_active,
        )
        instance = serializer.save()
        current_access_state = (
            instance.role,
            instance.account_type,
            instance.organization_id,
            instance.branch_id,
            instance.is_active,
        )
        if current_access_state != previous_access_state:
            UserSession.objects.filter(
                user=instance,
                revoked_at__isnull=True,
            ).update(revoked_at=timezone.now())
        _record_user_tenant_audit(
            instance, self.request.user,
            old_state=old_audit_state,
            reason=self.request.data.get('reason', ''),
        )

    def destroy(self, request, *args, **kwargs):
        return Response(
            {'detail': 'حذف فیزیکی حساب کاربری مجاز نیست؛ از عملیات بایگانی استفاده کنید.'},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def perform_destroy(self, instance):
        self._archive_user(instance)

    @transaction.atomic
    def _archive_user(self, instance):
        from rest_framework.exceptions import ValidationError

        audit_state = _user_tenant_audit_state(instance)
        organization = None
        if audit_state.get('organization_id'):
            organization = Organization.objects.select_for_update().get(
                pk=audit_state['organization_id']
            )
            if organization.status == 'archived':
                raise ValidationError(
                    'کاربران شرکت بایگانی‌شده فقط برای مشاهده سوابق در دسترس هستند.'
                )
        branch = None
        if instance.branch_id:
            branch = Branch.objects.select_for_update().get(pk=instance.branch_id)
            if branch.status == 'archived':
                raise ValidationError(
                    'کاربران شعبه بایگانی‌شده فقط برای مشاهده سوابق در دسترس هستند.'
                )

        if instance.pk == self.request.user.pk:
            raise ValidationError('امکان بایگانی حساب کاربری خودتان وجود ندارد.')

        # Lock active administrators in one deterministic order. Do not lock
        # the target first: concurrent attempts to archive two administrators
        # must not acquire the same rows in opposite orders.
        locked_admins = []
        if instance.role == 'site_admin' and instance.is_active:
            locked_admins = list(
                User.objects.select_for_update().filter(
                    role='site_admin', is_active=True
                ).order_by('pk')
            )
            user = next((item for item in locked_admins if item.pk == instance.pk), None)
            if user is None:
                user = User.objects.select_for_update().get(pk=instance.pk)
            elif len(locked_admins) <= 1:
                raise ValidationError('حداقل یک مدیر سایت فعال باید در سامانه باقی بماند.')
        else:
            user = User.objects.select_for_update().get(pk=instance.pk)

        if (
            user.organization_id != instance.organization_id
            or user.branch_id != instance.branch_id
        ):
            raise ValidationError(
                'انتساب سازمان یا شعبه هم‌زمان تغییر کرده است؛ لطفاً عملیات را دوباره انجام دهید.'
            )

        # Re-check the caller's current tenant scope after locking the target
        # and before changing its archive state.
        if not self.get_queryset().filter(pk=user.pk).exists():
            raise Http404

        now = timezone.now()
        if user.archived_at is None:
            user.archived_was_active = user.is_active
            user.archived_at = now
            user.archived_by = self.request.user
            user.is_active = False
            user.save(update_fields=[
                'archived_was_active', 'archived_at', 'archived_by',
                'is_active', 'updated_at',
            ])

        # Revoke even on an idempotent archive call; an inconsistent or
        # manually-created active session must never survive the archive state.
        UserSession.objects.filter(
            user=user, revoked_at__isnull=True
        ).update(revoked_at=now)
        return user

    @action(detail=True, methods=['post'], url_path='map-matching-permission')
    @transaction.atomic
    def map_matching_permission(self, request, pk=None):
        """Set an individual personal customer's Map Matching permission."""
        enabled = request.data.get('enabled')
        if not isinstance(enabled, bool):
            raise ValidationError({'enabled': 'مقدار enabled باید بولی باشد.'})

        target = User.objects.select_for_update().get(pk=self.get_object().pk)
        if not target.is_personal_user:
            return Response(
                {'detail': 'این مجوز فقط برای مشتریان شخصی قابل تنظیم است.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if target.archived_at is not None:
            return Response(
                {'detail': 'برای کاربر بایگانی‌شده امکان تغییر مجوز وجود ندارد.'},
                status=status.HTTP_409_CONFLICT,
            )

        if target.map_matching_enabled != enabled:
            target.map_matching_enabled = enabled
            target.save(update_fields=['map_matching_enabled', 'updated_at'])

        if not enabled:
            with connection.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM gps.map_matching_watchers WHERE user_id = %s",
                    [target.pk],
                )

        return Response({
            'id': target.pk,
            'map_matching_enabled': target.map_matching_enabled,
        })

    @action(detail=True, methods=['post'])
    def archive(self, request, pk=None):
        user = self.get_object()
        old_audit_state = _user_tenant_audit_state(user)
        user = self._archive_user(user)
        _record_user_tenant_audit(
            user, request.user, old_state=old_audit_state,
            reason=request.data.get('reason', ''),
        )
        return Response(UserSerializer(user).data)

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def restore(self, request, pk=None):
        from rest_framework.exceptions import ValidationError

        requested_user = self.get_object()

        # Follow the same tenant-row -> user-row lock order used by the
        # organization assignment admin flow. Re-check the assignment after
        # locking the user; if it changed while locks were being acquired,
        # abort rather than restore against stale tenant state.
        branch_organization_id = (
            Branch.objects.filter(pk=requested_user.branch_id)
            .values_list('organization_id', flat=True).first()
            if requested_user.branch_id else None
        )
        organization_id = requested_user.organization_id or branch_organization_id
        organization = None
        if organization_id:
            organization = Organization.objects.select_for_update().get(
                pk=organization_id
            )
            if organization.status == 'archived':
                raise ValidationError(
                    'کاربران شرکت بایگانی‌شده فقط پس از بازیابی شرکت قابل بازیابی هستند.'
                )

        branch = None
        if requested_user.branch_id:
            branch = Branch.objects.select_for_update(of=('self',)).get(
                pk=requested_user.branch_id
            )
            if branch.status == 'archived':
                raise ValidationError(
                    'ابتدا شرکت را بازیابی کنید و سپس شعبه را از بایگانی خارج کنید.'
                )

        user = User.objects.select_for_update(of=('self',)).get(pk=requested_user.pk)
        if (
            user.branch_id != requested_user.branch_id
            or user.organization_id != requested_user.organization_id
        ):
            raise ValidationError(
                'انتساب سازمان یا شعبه هم‌زمان تغییر کرده است؛ لطفاً بازیابی را دوباره انجام دهید.'
            )

        # The scoped queryset is checked again after acquiring the row lock so
        # a concurrent tenant reassignment cannot turn an earlier permission
        # check into permission to restore a foreign account.
        if not self.get_queryset().filter(pk=user.pk).exists():
            raise Http404

        if user.archived_at is None:
            return Response(
                {'detail': 'این کاربر بایگانی نشده است.'},
                status=status.HTTP_409_CONFLICT,
            )

        if branch and user.organization_id and branch.organization_id != user.organization_id:
            raise ValidationError(
                'ارتباط سازمان و شعبه این حساب ناسازگار است؛ ابتدا اطلاعات انتساب را اصلاح کنید.'
            )

        tenant_is_active = not organization or organization.status == 'active'
        if branch and branch.status != 'active':
            tenant_is_active = False

        # An archived branch manager no longer occupies the branch's manager
        # slot. Do not restore that appointment if another manager has since
        # been appointed to the same branch.
        if user.role == 'branch_manager':
            from django.core.exceptions import ValidationError as DjangoValidationError
            try:
                validate_branch_manager_slot(branch, user_id=user.pk)
            except DjangoValidationError as exc:
                detail = getattr(exc, 'message_dict', None) or exc.messages
                raise ValidationError(detail) from exc

        # Restore the account record even if its tenant is inactive, but never
        # reactivate access until both organization and branch are active.
        old_audit_state = _user_tenant_audit_state(user)
        user.is_active = bool(user.archived_was_active and tenant_is_active)
        user.archived_at = None
        user.archived_by = None
        user.is_staff = user.role == 'site_admin'
        user.is_superuser = user.role == 'site_admin'
        user.save(update_fields=[
            'is_active', 'archived_at', 'archived_by',
            'is_staff', 'is_superuser', 'updated_at',
        ])
        _record_user_tenant_audit(
            user, request.user, old_state=old_audit_state,
            reason=request.data.get('reason', ''),
        )
        # Sessions revoked by archive intentionally remain revoked.
        return Response(UserSerializer(user).data)

    @action(detail=False, methods=['get'], url_path='username-availability')
    def username_availability(self, request):
        """Check username uniqueness across every account type without exposing user data."""
        if not request.user.is_site_admin:
            return Response(
                {'detail': 'اجازه دسترسی به این بررسی را ندارید'},
                status=status.HTTP_403_FORBIDDEN,
            )

        username = str(request.query_params.get('username', '') or '').strip()
        if not username:
            return Response(
                {'detail': 'نام کاربری الزامی است'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        exists = User.objects.filter(username=username).exists()
        return Response({'available': not exists, 'exists': exists})

    @action(detail=False, methods=['get', 'patch'])
    def me(self, request):
        """Read or update the authenticated user's own profile."""
        if request.method == 'PATCH':
            serializer = UserProfileUpdateSerializer(
                request.user,
                data=request.data,
                partial=True,
            )
            serializer.is_valid(raise_exception=True)
            serializer.save()
        return Response(UserSerializer(request.user, context={'request': request}).data)


    @action(detail=False, methods=['get', 'post'], url_path='notifications', throttle_classes=[ScopedRateThrottle], throttle_scope='panel_notifications')
    def notifications(self, request):
        """Unified business notification API backed by fleet.DeviceAlertState."""
        if request.method == 'POST' and not isinstance(request.data, dict):
            return Response({'detail': 'ساختار درخواست باید یک شیء JSON باشد.'}, status=400)
        user = request.user
        events = self._build_panel_notifications(user)
        keys = [item['id'] for item in events]

        if request.method == 'POST':
            now = timezone.now()
            if request.data.get('mark_all') is True:
                if keys:
                    existing_keys = set(DeviceAlertState.objects.filter(
                        user=user,
                        event_key__in=keys,
                    ).values_list('event_key', flat=True))
                    missing_states = [
                        DeviceAlertState(
                            user=user,
                            event_key=item['id'],
                            notification_type=item.get('kind', 'business'),
                            event_type=item.get('kind', 'business'),
                            event_time=item['created_at'],
                            status='read',
                            read_at=now,
                        )
                        for item in events
                        if item['id'] not in existing_keys
                    ]
                    if missing_states:
                        DeviceAlertState.objects.bulk_create(
                            missing_states,
                            batch_size=500,
                            ignore_conflicts=True,
                        )
                    DeviceAlertState.objects.filter(
                        user=user,
                        event_key__in=keys,
                        status='unread',
                    ).update(status='read', read_at=now)
                    updated = len(keys)
                else:
                    updated = 0
                return Response({'updated': updated, 'total': len(keys), 'unread_total': 0})

            event_key = str(request.data.get('event_key') or '').strip()
            requested_status = str(request.data.get('status') or 'read').strip()
            if requested_status not in {'read', 'reviewed', 'resolved'} or not event_key or len(event_key) > 200:
                return Response({'detail': 'شناسه اعلان یا وضعیت نامعتبر است.'}, status=400)
            item = next((event for event in events if event['id'] == event_key), None)
            if item is None:
                return Response({'detail': 'اعلان یافت نشد یا دسترسی ندارید.'}, status=404)
            defaults = {
                'notification_type': item.get('kind', 'business'),
                'event_type': item.get('kind', 'business'),
                'event_time': item['created_at'],
                'status': requested_status,
            }
            if requested_status in {'read', 'reviewed', 'resolved'}:
                defaults['read_at'] = now
            if requested_status in {'reviewed', 'resolved'}:
                defaults['reviewed_at'] = now
            if requested_status == 'resolved':
                defaults['resolved_at'] = now
            state = DeviceAlertState.objects.filter(user=user, event_key=event_key).first()
            if state is None:
                state = DeviceAlertState.objects.create(user=user, event_key=event_key, **defaults)
            elif state.status != 'resolved':
                allowed_from = {
                    'read': {'unread', 'read'},
                    'reviewed': {'unread', 'read', 'reviewed'},
                    'resolved': {'unread', 'read', 'reviewed'},
                }
                if state.status in allowed_from.get(requested_status, set()):
                    defaults['read_at'] = state.read_at or now if requested_status in {'read', 'reviewed', 'resolved'} else state.read_at
                    defaults['reviewed_at'] = state.reviewed_at or now if requested_status in {'reviewed', 'resolved'} else state.reviewed_at
                    defaults['resolved_at'] = state.resolved_at or now if requested_status == 'resolved' else state.resolved_at
                    for field, value in defaults.items():
                        setattr(state, field, value)
                    state.save()
            return Response({
                'id': state.event_key,
                'status': state.status,
                'is_read': state.status != 'unread',
                'read_at': state.read_at,
                'reviewed_at': state.reviewed_at,
                'resolved_at': state.resolved_at,
            })

        state_by_key = {
            state.event_key: state
            for state in DeviceAlertState.objects.filter(user=user, event_key__in=keys)
        }
        for item in events:
            state = state_by_key.get(item['id'])
            item['status'] = state.status if state else 'unread'
            item['is_read'] = bool(state and state.status != 'unread')
            item['read_at'] = state.read_at if state else None
            item['reviewed_at'] = state.reviewed_at if state else None
            item['resolved_at'] = state.resolved_at if state else None
        counts = {
            'all': len(events),
            'all_total': len(events),
            'unread': sum(item['status'] == 'unread' for item in events),
            'unread_total': sum(item['status'] == 'unread' for item in events),
            'read': sum(item['status'] == 'read' for item in events),
            'reviewed': sum(item['status'] == 'reviewed' for item in events),
            'resolved': sum(item['status'] == 'resolved' for item in events),
        }
        return paginate_notification_results(request, events, counts, default_limit=200)

    @action(detail=False, methods=['get', 'post'], url_path='announcements', throttle_classes=[ScopedRateThrottle], throttle_scope='panel_notifications')
    def announcements(self, request):
        """Publish immutable site announcements and manage each recipient's read state."""
        user = request.user
        announcement_states = DeviceAlertState.objects.filter(
            user=user,
            notification_type='announcement',
            announcement_id__isnull=False,
        )

        if request.method == 'GET':
            published_scope = request.query_params.get('published') == '1'
            recipient_ids_by_announcement = {}
            if published_scope:
                if not user.is_site_admin:
                    return Response(
                        {'detail': 'فقط مدیر کل سایت می‌تواند سوابق انتشار را مشاهده کند.'},
                        status=status.HTTP_403_FORBIDDEN,
                    )
                states = list(
                    DeviceAlertState.objects.filter(
                        notification_type='announcement',
                        announcement_id__isnull=False,
                    ).select_related('announcement_publisher')
                    .order_by('announcement_id', '-id')
                    .distinct('announcement_id')
                )
                states.sort(
                    key=lambda state: state.announcement_published_at or state.event_time,
                    reverse=True,
                )
                announcement_ids = [state.announcement_id for state in states]
                for announcement_id, recipient_id in DeviceAlertState.objects.filter(
                    notification_type='announcement',
                    announcement_id__in=announcement_ids,
                ).values_list('announcement_id', 'user_id'):
                    recipient_ids_by_announcement.setdefault(announcement_id, []).append(recipient_id)
            else:
                states = announcement_states.select_related(
                    'announcement_publisher'
                ).order_by('-announcement_published_at', '-id')
            results = [{
                'id': state.event_key,
                'announcement_id': str(state.announcement_id),
                'title': state.announcement_title,
                'body': state.announcement_body,
                'published_at': state.announcement_published_at,
                'publisher': (
                    state.announcement_publisher.full_name
                    or state.announcement_publisher.username
                    if state.announcement_publisher_id else ''
                ),
                'audience': state.announcement_audience,
                'audience_organization_id': state.announcement_audience_organization_id,
                'audience_branch_id': state.announcement_audience_branch_id,
                'revision_of': (
                    str(state.announcement_revision_of)
                    if state.announcement_revision_of else None
                ),
                'revision_note': state.announcement_revision_note,
                **({
                    'recipient_user_ids': recipient_ids_by_announcement.get(state.announcement_id, [])
                } if published_scope else {}),
                'status': state.status,
                'is_read': state.status != 'unread',
                'read_at': state.read_at,
            } for state in states]
            counts = {
                'all': len(results),
                'all_total': len(results),
                'unread': sum(item['status'] == 'unread' for item in results),
                'unread_total': sum(item['status'] == 'unread' for item in results),
                'read': sum(item['status'] != 'unread' for item in results),
            }
            return paginate_notification_results(
                request, results, counts, default_limit=200
            )

        if not isinstance(request.data, dict):
            return Response(
                {'detail': 'ساختار درخواست باید یک شیء JSON باشد.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if request.data.get('mark_all') is True:
            now = timezone.now()
            updated = announcement_states.filter(status='unread').update(
                status='read',
                read_at=now,
            )
            return Response({'updated': updated})

        if request.data.get('status') == 'read':
            announcement_id = str(request.data.get('announcement_id') or '').strip()
            try:
                parsed_id = uuid.UUID(announcement_id)
            except (TypeError, ValueError, AttributeError):
                return Response(
                    {'detail': 'شناسه اطلاعیه نامعتبر است.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            state = announcement_states.filter(announcement_id=parsed_id).first()
            if state is None:
                return Response(
                    {'detail': 'اطلاعیه یافت نشد یا دسترسی ندارید.'},
                    status=status.HTTP_404_NOT_FOUND,
                )
            if state.status == 'unread':
                state.status = 'read'
                state.read_at = timezone.now()
                state.save(update_fields=['status', 'read_at'])
            return Response({
                'announcement_id': str(state.announcement_id),
                'status': state.status,
                'is_read': state.status != 'unread',
                'read_at': state.read_at,
            })

        # Publishing is deliberately restricted to active site administrators.
        if not user.is_site_admin or not user.is_active:
            return Response(
                {'detail': 'فقط مدیر کل فعال سایت می‌تواند اطلاعیه منتشر کند.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        title = str(request.data.get('title') or '').strip()
        body = str(request.data.get('body') or '').strip()
        audience = str(request.data.get('audience') or '').strip()
        if not title or len(title) > 200 or not body or len(body) > 20000:
            return Response(
                {'detail': 'عنوان (حداکثر ۲۰۰ نویسه) و متن اطلاعیه الزامی است.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if audience not in {'all', 'site_admin', 'personal', 'organization', 'branch', 'users'}:
            return Response(
                {'detail': 'گروه مخاطبان اطلاعیه نامعتبر است.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        recipients = User.objects.filter(
            is_active=True,
            archived_at__isnull=True,
        )
        organization_id = None
        branch_id = None

        if audience == 'site_admin':
            recipients = recipients.filter(role='site_admin')
        elif audience == 'personal':
            recipients = recipients.filter(role='personal_user')
        elif audience == 'organization':
            raw_organization_id = request.data.get('organization_id')
            try:
                organization_id = int(raw_organization_id)
            except (TypeError, ValueError, OverflowError):
                organization_id = None
            organization = Organization.objects.filter(
                pk=organization_id, status='active'
            ).first() if organization_id else None
            if organization is None:
                return Response(
                    {'detail': 'سازمان فعال و معتبر انتخاب نشده است.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            recipients = recipients.filter(
                (
                    Q(organization_id=organization.pk)
                    & (Q(branch__isnull=True) | Q(branch__organization_id=organization.pk))
                )
                | Q(organization__isnull=True, branch__organization_id=organization.pk)
            )
        elif audience == 'branch':
            raw_branch_id = request.data.get('branch_id')
            try:
                branch_id = int(raw_branch_id)
            except (TypeError, ValueError, OverflowError):
                branch_id = None
            branch = Branch.objects.select_related('organization').filter(
                pk=branch_id, status='active', organization__status='active'
            ).first() if branch_id else None
            if branch is None:
                return Response(
                    {'detail': 'شعبه فعال و معتبر انتخاب نشده است.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            organization_id = branch.organization_id
            recipients = recipients.filter(
                branch_id=branch.pk,
            ).filter(
                Q(organization_id__isnull=True)
                | Q(organization_id=branch.organization_id)
            )
        elif audience == 'users':
            raw_user_ids = request.data.get('user_ids')
            if not isinstance(raw_user_ids, list) or not raw_user_ids or len(raw_user_ids) > 1000:
                return Response(
                    {'detail': 'برای مخاطبان انتخابی باید فهرست معتبر کاربران ارسال شود.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            try:
                user_ids = list(dict.fromkeys(int(value) for value in raw_user_ids))
            except (TypeError, ValueError, OverflowError):
                return Response(
                    {'detail': 'فهرست شناسه کاربران نامعتبر است.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if any(value <= 0 for value in user_ids):
                return Response(
                    {'detail': 'شناسه کاربران باید عدد صحیح مثبت باشد.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            recipients = recipients.filter(pk__in=user_ids)
            eligible_user_ids = set(recipients.values_list('pk', flat=True))
            if eligible_user_ids != set(user_ids):
                return Response(
                    {'detail': 'همه کاربران انتخاب‌شده فعال و قابل دریافت اطلاعیه نیستند.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        recipient_ids = list(recipients.order_by('pk').values_list('pk', flat=True))
        if not recipient_ids:
            return Response(
                {'detail': 'برای این گروه مخاطبی واجد شرایط وجود ندارد.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        revision_of = None
        raw_revision_of = request.data.get('revision_of')
        revision_note = str(request.data.get('revision_note') or '').strip()
        if raw_revision_of:
            try:
                revision_of = uuid.UUID(str(raw_revision_of))
            except (TypeError, ValueError, AttributeError):
                return Response(
                    {'detail': 'شناسه اطلاعیه مرجع برای اصلاحیه نامعتبر است.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if not DeviceAlertState.objects.filter(
                notification_type='announcement',
                announcement_id=revision_of,
            ).exists():
                return Response(
                    {'detail': 'اطلاعیه مرجع اصلاحیه یافت نشد.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if not revision_note:
                return Response(
                    {'detail': 'توضیح اصلاحات برای اطلاعیه اصلاحی الزامی است.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        now = timezone.now()
        announcement_id = uuid.uuid4()
        event_key = f'announcement:{announcement_id}'
        states = [
            DeviceAlertState(
                user_id=recipient_id,
                event_key=event_key,
                notification_type='announcement',
                event_type='announcement',
                event_time=now,
                status='unread',
                announcement_id=announcement_id,
                announcement_title=title,
                announcement_body=body,
                announcement_publisher=user,
                announcement_published_at=now,
                announcement_audience=audience,
                announcement_audience_organization_id=organization_id,
                announcement_audience_branch_id=branch_id,
                announcement_revision_of=revision_of,
                announcement_revision_note=revision_note,
            )
            for recipient_id in recipient_ids
        ]
        with transaction.atomic():
            DeviceAlertState.objects.bulk_create(states, batch_size=500)

        return Response({
            'announcement_id': str(announcement_id),
            'published_at': now,
            'recipient_count': len(recipient_ids),
            'detail': 'اطلاعیه با موفقیت منتشر شد.',
        }, status=status.HTTP_201_CREATED)

    @staticmethod
    def _build_panel_notifications(user):
        """Build persisted business events and current financial reminders within the user's tenant."""
        now = timezone.now()
        today = timezone.localdate()
        cutoff = now - timedelta(days=30)
        is_admin = user.is_site_admin
        is_personal = user.is_personal_user
        is_main = user.is_main_user and bool(user.organization_id)
        is_branch = user.is_branch_manager and branch_manager_organization_id(user) is not None

        if is_admin:
            subscriptions = Subscription.objects.all()
            organizations = Organization.objects.all()
            branches = Branch.objects.all()
            users = User.objects.exclude(pk=user.pk)
            devices = Device.objects.all()
            subscription_ops = SubscriptionOperation.objects.select_related(
                'subscription', 'subscription__organization', 'subscription__user', 'performed_by'
            ).filter(performed_at__gte=cutoff)
        elif is_personal:
            subscriptions = Subscription.objects.filter(user=user, customer_type='personal')
            organizations = Organization.objects.none()
            branches = Branch.objects.none()
            users = User.objects.none()
            # Only devices covered by a currently valid personal contract
            # and a currently valid device-to-contract assignment belong in
            # the customer's present-day business notification scope.
            devices = Device.objects.filter(
                pk__in=active_personal_contract_links(
                    user_id=user.pk, now=now
                ).values('device_id')
            )
            subscription_ops = SubscriptionOperation.objects.select_related(
                'subscription', 'subscription__user', 'performed_by'
            ).filter(subscription__in=subscriptions, performed_at__gte=cutoff)
        elif is_main:
            organization_id = user.organization_id
            subscriptions = Subscription.objects.filter(
                organization_id=organization_id, customer_type='organization'
            )
            organizations = Organization.objects.filter(pk=organization_id)
            branches = Branch.objects.filter(organization_id=organization_id)
            users = User.objects.filter(role='branch_manager').filter(
                (
                    Q(organization_id=organization_id)
                    & (Q(branch__isnull=True) | Q(branch__organization_id=organization_id))
                )
                | Q(organization__isnull=True, branch__organization_id=organization_id)
            ).exclude(pk=user.pk).distinct()
            devices = Device.objects.filter(
                pk__in=active_customer_access_periods(
                    organization_id=organization_id, now=now
                ).values('device_id')
            )
            subscription_ops = SubscriptionOperation.objects.select_related(
                'subscription', 'subscription__organization', 'performed_by'
            ).filter(subscription__organization_id=organization_id, performed_at__gte=cutoff)
        elif is_branch:
            organization_id = branch_manager_organization_id(user)
            branch_id = user.branch_id
            subscriptions = Subscription.objects.none()
            organizations = Organization.objects.none()
            branches = Branch.objects.filter(pk=branch_id) if branch_id else Branch.objects.none()
            users = User.objects.none()
            devices = Device.objects.filter(
                pk__in=active_customer_access_periods(
                    organization_id=organization_id,
                    branch_id=branch_id,
                    now=now,
                ).values('device_id')
            ) if branch_id else Device.objects.none()
            # Branch managers must not receive contract lifecycle or financial events.
            subscription_ops = SubscriptionOperation.objects.none()
        else:
            return []

        items = []

        def add(key, title, message, timestamp, path, *, persistent=False, kind='business'):
            if timestamp and (persistent or timestamp >= cutoff):
                items.append({
                    'id': key,
                    'title': title,
                    'message': message,
                    'created_at': timestamp,
                    'path': path,
                    'kind': kind,
                })

        # Contract lifecycle and management operations.
        for operation in subscription_ops.exclude(operation_type='payment'):
            subscription = operation.subscription
            customer_name = (
                subscription.organization.name if subscription.organization_id
                else (subscription.user.full_name or subscription.user.username if subscription.user_id else 'مشتری')
            )
            add(
                f'subscription-operation:{operation.pk}',
                f'قرارداد: {operation.get_operation_type_display()}',
                f'{subscription.contract_number} · {customer_name}',
                operation.performed_at,
                f'/panel/subscriptions/{subscription.pk}',
            )

        # Real receipts are distinct from installment reminders and are visible only
        # to the contract owner/tenant and site administrators.
        payments = SubscriptionPayment.objects.select_related(
            'subscription', 'subscription__organization', 'subscription__user'
        ).filter(subscription__in=subscriptions, created_at__gte=cutoff).order_by('-created_at')
        for payment in payments:
            subscription = payment.subscription
            add(
                f'payment-received:{payment.pk}',
                'پرداخت قرارداد ثبت شد',
                f'قرارداد {subscription.contract_number} · مبلغ {payment.amount:,.0f} ریال',
                payment.created_at,
                f'/panel/subscriptions/{subscription.pk}',
                kind='financial',
            )

        # Current active schedule only: superseded plans disappear from the feed.
        # Allocation totals ensure a fully-paid installment never generates a reminder.
        installments = SubscriptionInstallment.objects.filter(
            plan__subscription__in=subscriptions,
            plan__subscription__status='active',
            plan__status='active',
            status='active',
        ).select_related('plan', 'plan__subscription').annotate(
            allocated_amount=Coalesce(
                Sum('allocations__amount'),
                Value(0),
                output_field=DecimalField(max_digits=15, decimal_places=0),
            )
        ).order_by('due_date', 'number')

        for installment in installments:
            remaining = (installment.amount or 0) - (installment.allocated_amount or 0)
            if remaining <= 0:
                continue
            subscription = installment.plan.subscription
            days_until_due = (installment.due_date - today).days
            if days_until_due < 0:
                stage = 'overdue'
                title = 'قسط سررسیدگذشته و تسویه‌نشده'
                message = (
                    f'قرارداد {subscription.contract_number} · قسط {installment.number} · '
                    f'مانده {remaining:,.0f} ریال · سررسید {installment.due_date}'
                )
            elif days_until_due == 0:
                stage = 'due-today'
                title = 'سررسید قسط امروز است'
                message = (
                    f'قرارداد {subscription.contract_number} · قسط {installment.number} · '
                    f'مانده {remaining:,.0f} ریال · سررسید {installment.due_date}'
                )
            elif days_until_due <= 7:
                stage = 'due-soon'
                title = 'سررسید قسط نزدیک است'
                message = (
                    f'قرارداد {subscription.contract_number} · قسط {installment.number} · '
                    f'مانده {remaining:,.0f} ریال · سررسید {installment.due_date} · {days_until_due} روز باقی‌مانده'
                )
            else:
                continue
            add(
                f'installment:{installment.pk}:plan-{installment.plan_id}:{installment.due_date}:{stage}',
                title,
                message,
                now,
                f'/panel/subscriptions/{subscription.pk}',
                persistent=True,
                kind='financial',
            )

        # Contract expiry reminder: keep the existing 30-day dashboard policy and
        # provide a stable notification key so polling does not create duplicates.
        for subscription in subscriptions.filter(status='active', end_date__gte=today, end_date__lte=today + timedelta(days=30)):
            days_left = (subscription.end_date - today).days
            add(
                f'contract-expiring:{subscription.pk}:{subscription.end_date.isoformat()}',
                'موعد پایان قرارداد نزدیک است',
                f'قرارداد {subscription.contract_number} · {days_left} روز تا پایان قرارداد',
                now,
                f'/panel/subscriptions/{subscription.pk}',
                persistent=True,
                kind='financial',
            )

        for subscription in subscriptions.filter(
            status__in=['active', 'expired'],
            end_date__lt=today,
            end_date__gte=today - timedelta(days=30),
        ):
            expired_at = timezone.make_aware(datetime.combine(subscription.end_date, datetime.min.time()))
            add(
                f'contract-expired:{subscription.pk}:{subscription.end_date.isoformat()}',
                'قرارداد منقضی شده است',
                f'قرارداد {subscription.contract_number} در تاریخ {subscription.end_date} پایان یافته است',
                expired_at,
                f'/panel/subscriptions/{subscription.pk}',
                persistent=True,
                kind='financial',
            )

        # Active installment-plan revisions are explicit business events.
        for plan in subscriptions.filter(installment_plans__status='active').values_list(
            'installment_plans__id', 'installment_plans__version',
            'installment_plans__created_at', 'contract_number', 'id'
        ).distinct():
            plan_id, version, created_at, contract_number, subscription_id = plan
            add(
                f'installment-plan:{plan_id}',
                'برنامه اقساط قرارداد ثبت یا اصلاح شد',
                f'قرارداد {contract_number} · نسخه {version}',
                created_at,
                f'/panel/subscriptions/{subscription_id}',
                kind='financial',
            )

        # Organization, branch, user, and device activity remains role-scoped.
        device_operations = DeviceOperation.objects.select_related(
            'device', 'target_organization', 'target_branch', 'performed_by'
        ).filter(performed_at__gte=cutoff)
        lifecycle_events = DeviceLifecycleEvent.objects.select_related(
            'device', 'organization', 'branch', 'performed_by'
        ).filter(event_date__gte=cutoff, device_operation__isnull=True)
        if is_personal:
            # Historical device activity is visible only when this exact device
            # was assigned to one of this customer's personal contracts at the
            # time the event occurred. Current ownership alone is insufficient:
            # it would expose another customer's old device history after a transfer.
            operation_contract_access = SubscriptionDevice.objects.filter(
                device_id=OuterRef('device_id'),
                subscription__in=subscriptions,
                subscription__start_date__lte=OuterRef('performed_at__date'),
                subscription__end_date__gte=OuterRef('performed_at__date'),
                start_date__lte=OuterRef('performed_at__date'),
                end_date__gte=OuterRef('performed_at__date'),
                assigned_at__lte=OuterRef('performed_at'),
            ).filter(
                Q(unassigned_at__isnull=True)
                | Q(unassigned_at__gte=OuterRef('performed_at'))
            )
            lifecycle_contract_access = SubscriptionDevice.objects.filter(
                device_id=OuterRef('device_id'),
                subscription__in=subscriptions,
                subscription__start_date__lte=OuterRef('event_date__date'),
                subscription__end_date__gte=OuterRef('event_date__date'),
                start_date__lte=OuterRef('event_date__date'),
                end_date__gte=OuterRef('event_date__date'),
                assigned_at__lte=OuterRef('event_date'),
            ).filter(
                Q(unassigned_at__isnull=True)
                | Q(unassigned_at__gte=OuterRef('event_date'))
            )
            device_operations = device_operations.filter(Exists(operation_contract_access))
            lifecycle_events = lifecycle_events.filter(Exists(lifecycle_contract_access))
        elif is_main or is_branch:
            # Tenant/branch labels on an operation are not an independent
            # authorization grant. Device identifiers are visible only while
            # the device itself is inside the user's active access scope.
            device_operations = device_operations.filter(device__in=devices)
            lifecycle_events = lifecycle_events.filter(device__in=devices)

        # Internal driver assignment changes are SANA business events, not Traccar telemetry.
        driver_assignments = DriverVehicleAssignment.objects.select_related(
            'driver', 'driver__organization', 'driver__branch',
            'vehicle', 'vehicle__organization', 'vehicle__branch',
        ).filter(Q(created_at__gte=cutoff) | Q(ended_at__gte=cutoff))
        if is_admin:
            pass
        elif is_main:
            driver_assignments = driver_assignments.filter(
                driver__organization_id=user.organization_id,
                vehicle__organization_id=user.organization_id,
                driver__organization__status='active',
                vehicle__organization__status='active',
            )
        elif is_branch:
            driver_assignments = driver_assignments.filter(
                driver__organization_id=organization_id,
                driver__branch_id=branch_id,
                vehicle__organization_id=organization_id,
                vehicle__branch_id=branch_id,
                driver__organization__status='active',
                vehicle__organization__status='active',
            )
        else:
            driver_assignments = driver_assignments.none()

        for assignment in driver_assignments:
            driver_name = str(assignment.driver)
            vehicle_label = assignment.vehicle.plate
            if assignment.created_at >= cutoff:
                start_label = timezone.localtime(assignment.started_at).strftime(
                    '%Y-%m-%d %H:%M'
                )
                add(
                    f'driver-assignment-started:{assignment.pk}',
                    'راننده به خودرو تخصیص یافت',
                    f'{driver_name} · خودرو {vehicle_label} · شروع تخصیص {start_label}',
                    assignment.created_at,
                    '/panel/alerts' if is_admin else '/panel/drivers',
                )
            if assignment.ended_at and cutoff <= assignment.ended_at <= now:
                end_label = timezone.localtime(assignment.ended_at).strftime(
                    '%Y-%m-%d %H:%M'
                )
                add(
                    f'driver-assignment-ended:{assignment.pk}',
                    'تخصیص راننده به پایان رسید',
                    f'{driver_name} · خودرو {vehicle_label} · پایان تخصیص {end_label}',
                    assignment.ended_at,
                    '/panel/alerts' if is_admin else '/panel/drivers',
                )

        for operation in device_operations:
            add(
                f'device-operation:{operation.pk}',
                f'دستگاه: {operation.get_operation_type_display()}',
                f'IMEI {operation.device.imei}' + (f' · {operation.description}' if operation.description else ''),
                operation.performed_at,
                '/panel/devices',
            )
        for event in lifecycle_events:
            add(
                f'device-lifecycle:{event.pk}',
                event.get_event_type_display(),
                f'IMEI {event.device.imei}' + (f' · {event.description}' if event.description else ''),
                event.event_date,
                '/panel/devices',
            )

        for organization in organizations:
            if is_admin and organization.created_at >= cutoff:
                add(f'organization-created:{organization.pk}', 'سازمان جدید ثبت شد', organization.name, organization.created_at, '/panel/companies')
            if organization.updated_at >= cutoff and organization.updated_at > organization.created_at + timedelta(seconds=1):
                add(f'organization-updated:{organization.pk}:{organization.updated_at.isoformat()}', 'اطلاعات سازمان به‌روزرسانی شد', organization.name, organization.updated_at, '/panel/companies' if is_admin else '/panel/settings')

        for branch in branches:
            if branch.created_at >= cutoff:
                add(f'branch-created:{branch.pk}', 'شعبه جدید ایجاد شد', branch.name, branch.created_at, '/panel/branches' if is_admin or is_main else '/panel/dashboard')
            if branch.updated_at >= cutoff and branch.updated_at > branch.created_at + timedelta(seconds=1):
                add(f'branch-updated:{branch.pk}:{branch.updated_at.isoformat()}', 'اطلاعات شعبه تغییر کرد', branch.name, branch.updated_at, '/panel/branches' if is_admin or is_main else '/panel/dashboard')

        for account in users:
            account_label = account.full_name or account.username
            if account.date_joined >= cutoff:
                add(f'user-created:{account.pk}', 'کاربر جدید اضافه شد', account_label, account.date_joined, '/panel/users' if is_admin or is_main else '/panel/dashboard')
            if account.updated_at >= cutoff and account.updated_at > account.date_joined + timedelta(seconds=1):
                add(
                    f'user-updated:{account.pk}:{account.updated_at.isoformat()}',
                    'اطلاعات کاربر به‌روزرسانی شد',
                    account_label,
                    account.updated_at,
                    '/panel/users' if is_admin or is_main else '/panel/dashboard',
                )

        items.sort(key=lambda item: item['created_at'], reverse=True)
        return items

    @action(detail=False, methods=['post'], throttle_classes=[ScopedRateThrottle], throttle_scope='password_change')
    def change_password(self, request):
        """Change the authenticated user's own password."""
        serializer = ChangePasswordSerializer(
            data=request.data,
            context={'request': request},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response({'detail': 'رمز عبور با موفقیت تغییر کرد'})


class LogoutView(APIView):
    """Revoke the current browser/device session on the server."""

    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses={200: OpenApiTypes.OBJECT})
    def post(self, request):
        session_id = getattr(request.auth, 'payload', {}).get('sid')
        if session_id:
            UserSession.objects.filter(
                pk=session_id,
                user=request.user,
                revoked_at__isnull=True,
            ).update(revoked_at=timezone.now())
        return Response({'detail': 'از حساب کاربری خارج شدید.'})
