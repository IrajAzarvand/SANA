import json
import math
import os
from bisect import bisect_right
from datetime import datetime, timedelta, time as datetime_time
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError, connection, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.db.models import Count, Exists, F, OuterRef, Prefetch, Q
from rest_framework import viewsets, filters, mixins, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.pagination import PageNumberPagination

from .models import VehicleType, Vehicle, DeviceModel, Device, Driver, DeviceLifecycleEvent, DeviceReplacementRelation, DeviceOperation, DeviceCustomerAccessPeriod, DeviceOwnershipHistory, DeviceAlertState, PersonalAlertPreference, DriverVehicleAssignment, SUPPORTED_TRACCAR_VERSION
from .serializers import (
    VehicleTypeSerializer,
    VehicleSerializer,
    VehicleListSerializer,
    DeviceModelSerializer,
    DeviceSerializer,
    DeviceListSerializer,
    BranchManagerDeviceSerializer,
    DriverSerializer,
    DeviceLifecycleEventSerializer,
    DeviceReplacementRelationSerializer,
    DeviceOperationSerializer,
    DeviceOwnershipHistorySerializer,
    DeviceCustomerAccessPeriodSerializer,
    DriverVehicleAssignmentSerializer,
    _device_vehicle_visible_to_user,
)
from organizations.models import SubscriptionDevice, Branch, Organization
from accounts.permissions import IsSiteAdmin, IsMainUserOrSiteAdmin
from .traccar_api import TraccarAPIError, traccar_current_positions, traccar_device_by_unique_id, traccar_device_positions, traccar_positions_for_devices, traccar_device_events, traccar_devices
from .customer_access import active_customer_access_periods, active_personal_contract_links, authorized_devices_for_user, map_matching_authorized_devices_for_user, branch_manager_organization_id


MAX_DATABASE_ID = (2 ** 63) - 1
LIVE_MAP_PLAYOUT_DELAY_SECONDS = 12
LIVE_MAP_PLAYOUT_HISTORY_LOOKBACK_SECONDS = 60


def _is_duplicate_vehicle_plate_integrity_error(exc):
    cause = getattr(exc, '__cause__', None)
    diagnostics = getattr(cause, 'diag', None)
    return getattr(diagnostics, 'constraint_name', None) == 'vehicle_plate_normalized_unique'


def _validated_positive_database_id(raw_value, field_name):
    """Validate API-supplied database identifiers before ORM conversion."""
    if raw_value in (None, ''):
        return None
    try:
        value = int(raw_value)
    except (TypeError, ValueError, OverflowError):
        raise ValidationError({
            field_name: 'شناسه باید یک عدد صحیح مثبت و معتبر باشد.'
        }) from None
    if value <= 0 or value > MAX_DATABASE_ID or str(value) != str(raw_value):
        raise ValidationError({
            field_name: 'شناسه باید یک عدد صحیح مثبت و معتبر باشد.'
        })
    return value



def paginate_alert_results(request, results, counts):
    """Return bounded alert pages when requested, preserving legacy callers."""
    if 'page' not in request.query_params and 'page_size' not in request.query_params:
        return Response({'results': results, 'counts': counts})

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
            'previous': page - 1 if page > 1 and total else None,
        },
    })



def traccar_position_timestamp(position):
    """Return Traccar's server-side receipt time for connection freshness."""
    return parse_datetime(str(position.get('serverTime') or ''))


def traccar_position_fix_timestamp(position):
    """Return the GPS fix time used to order and paginate historical positions."""
    return parse_datetime(str(position.get('fixTime') or ''))


LIVE_MAP_FIX_FRESHNESS_SECONDS = 300
LIVE_MAP_FUTURE_FIX_TOLERANCE_SECONDS = 60


def traccar_position_fix_age_seconds(position, now):
    """Return GPS-fix age in seconds; never substitute server receipt time."""
    fix_time = traccar_position_fix_timestamp(position)
    if fix_time is None:
        return None
    if timezone.is_naive(fix_time):
        fix_time = timezone.make_aware(fix_time)
    return (now - fix_time).total_seconds()


def traccar_position_is_current(position, now):
    """A valid coordinate is current only when its GPS fix timestamp is fresh."""
    if not position or position.get('valid', True) is not True:
        return False
    age_seconds = traccar_position_fix_age_seconds(position, now)
    return (
        age_seconds is not None
        and -LIVE_MAP_FUTURE_FIX_TOLERANCE_SECONDS
        <= age_seconds
        <= LIVE_MAP_FIX_FRESHNESS_SECONDS
    )


def traccar_position_protocol(position):
    """Return the decoder protocol reported by Traccar for a position."""
    return str(position.get('protocol') or '').strip().lower()


def traccar_connection_status(traccar_device, position, now, has_position):
    """Classify motion only when Traccar is online and the supplied GPS fix is usable.

    Connection state is exposed separately. A stale server receipt or GPS fix
    must not be interpreted as proof that the device is moving or disconnected.
    """
    if not traccar_device:
        return 'unknown'

    traccar_status = str(traccar_device.get('status') or '').strip().lower()
    if traccar_status == 'offline':
        return 'offline'
    if not position or not has_position:
        return 'unknown'

    received_at = traccar_position_timestamp(position)
    if received_at is None:
        return 'unknown'
    if timezone.is_naive(received_at):
        received_at = timezone.make_aware(received_at)

    age_seconds = (now - received_at).total_seconds()
    if age_seconds < 0:
        return 'unknown'
    if age_seconds > 300:
        # A stale last position does not prove that the device connection is down.
        return 'unknown'
    if traccar_status != 'online':
        return 'unknown'

    attributes = position.get('attributes') if isinstance(position.get('attributes'), dict) else {}
    motion = attributes.get('motion')
    raw_speed = position.get('speed')
    speed_kmh = None
    if raw_speed not in (None, ''):
        try:
            speed_kmh = float(raw_speed) * 1.852
        except (TypeError, ValueError, OverflowError):
            speed_kmh = None

    if motion is True or (speed_kmh is not None and speed_kmh >= 3):
        return 'moving'
    if motion is False or speed_kmh is not None:
        return 'stopped'
    return 'unknown'


def _validated_traccar_device_id(raw_value):
    """Validate an upstream Traccar device ID before using it in API requests."""
    try:
        device_id = int(raw_value)
    except (TypeError, ValueError, OverflowError):
        raise TraccarAPIError("Traccar returned an invalid device ID") from None
    if isinstance(raw_value, bool) or device_id <= 0 or str(device_id) != str(raw_value):
        raise TraccarAPIError("Traccar returned an invalid device ID")
    return device_id


def traccar_live_snapshot():
    """Share a very short-lived Traccar snapshot across concurrent map viewers."""
    cache_key = 'sana:traccar:live-snapshot:v1'
    snapshot = cache.get(cache_key)
    if snapshot is not None:
        return snapshot

    snapshot = (traccar_devices(), traccar_current_positions())
    # Map polling is configurable down to five seconds; a three-second cache
    # deduplicates bursts from multiple viewers without making positions stale.
    cache.set(cache_key, snapshot, timeout=3)
    return snapshot


def traccar_history_device_id(imei):
    """Resolve and briefly cache Traccar's internal device ID by exact IMEI.

    The caller still performs SANA device authorization on every request.
    Only the Traccar lookup result is cached; no client-supplied ID is trusted.
    """
    cache_key = f"sana:traccar:history-device-id:{str(imei).strip()}"
    cached_device_id = cache.get(cache_key)
    if cached_device_id is not None:
        try:
            return _validated_traccar_device_id(cached_device_id)
        except TraccarAPIError:
            cache.delete(cache_key)

    traccar_device = traccar_device_by_unique_id(imei)
    if traccar_device is None or traccar_device.get('id') is None:
        return None

    device_id = _validated_traccar_device_id(traccar_device['id'])
    cache.set(cache_key, device_id, timeout=120)
    return device_id


def parse_report_history_cursor(raw_cursor_time, raw_cursor_id):
    """Parse a strict (fixTime, Traccar position ID) API pagination cursor."""
    if not raw_cursor_time:
        if raw_cursor_id not in (None, '', '0'):
            raise ValueError('cursor_id بدون cursor_time معتبر نیست.')
        return None, 0

    cursor_time = parse_datetime(raw_cursor_time)
    try:
        cursor_id = int(raw_cursor_id)
    except (TypeError, ValueError):
        raise ValueError('شناسه نشانگر صفحه‌بندی نامعتبر است.') from None

    if cursor_time is None or cursor_id <= 0:
        raise ValueError('نشانگر صفحه‌بندی نامعتبر است.')
    if timezone.is_naive(cursor_time):
        cursor_time = timezone.make_aware(cursor_time)
    return cursor_time, cursor_id


def normalize_traccar_history_positions(positions, range_start, range_end, cursor_time=None, cursor_id=0):
    """Validate and order report history, retaining sanitized GPS break markers."""
    normalized = []
    seen_position_ids = set()

    for item in positions:
        try:
            point_id = int(item['id'])
            point_time = traccar_position_fix_timestamp(item)
        except (KeyError, TypeError, ValueError, OverflowError):
            continue

        if point_time is None:
            continue
        if timezone.is_naive(point_time):
            point_time = timezone.make_aware(point_time)
        if point_time < range_start or point_time > range_end:
            continue
        if point_id in seen_position_ids:
            continue
        seen_position_ids.add(point_id)

        if cursor_time is not None and (point_time, point_id) <= (cursor_time, cursor_id):
            continue

        # Invalid fixes are retained only as sanitized break markers. Never
        # expose their raw coordinates or attributes, and never let them
        # participate in map matching, playback, or report statistics.
        coordinates = None
        if item.get('valid', True) is True:
            try:
                latitude = float(item['latitude'])
                longitude = float(item['longitude'])
            except (KeyError, TypeError, ValueError, OverflowError):
                latitude = longitude = None
            if (
                latitude is not None and longitude is not None
                and math.isfinite(latitude) and math.isfinite(longitude)
                and -90 <= latitude <= 90 and -180 <= longitude <= 180
            ):
                coordinates = (latitude, longitude)

        latitude, longitude = coordinates if coordinates is not None else (None, None)
        normalized.append((point_time, point_id, item, latitude, longitude))

    normalized.sort(key=lambda row: (row[0], row[1]))
    return normalized


class VehicleTypeViewSet(viewsets.ModelViewSet):
    queryset = VehicleType.objects.all()
    serializer_class = VehicleTypeSerializer
    permission_classes = [IsAuthenticated]

    def get_permissions(self):
        if self.action in ['create', 'update', 'partial_update', 'destroy', 'archive']:
            return [IsMainUserOrSiteAdmin()]
        if self.action == 'restore':
            return [IsSiteAdmin()]
        return super().get_permissions()

    def get_queryset(self):
        user = self.request.user
        include_archived = (
            user.is_site_admin
            and self.action == 'list'
            and self.request.query_params.get('include_archived') in {'1', 'true', 'yes'}
        )
        if user.is_site_admin:
            queryset = VehicleType.objects.all()
            return queryset if include_archived or self.action == 'restore' else queryset.filter(is_archived=False)
        organization_id = user.organization_id
        if user.is_branch_manager:
            organization_id = branch_manager_organization_id(user)
            if organization_id is None:
                return VehicleType.objects.none()
            # Branch managers may select only vehicle types owned by their
            # organization; shared catalog entries are for customer accounts.
            return VehicleType.objects.filter(
                organization_id=organization_id, is_archived=False
            ).exclude(organization__status='archived')
        if user.is_personal_user:
            return VehicleType.objects.filter(organization__isnull=True, is_archived=False)
        if organization_id:
            # Organization customers may use shared vehicle types as well as
            # types maintained by their own organization.
            return VehicleType.objects.filter(
                Q(organization__isnull=True) | Q(organization_id=organization_id),
                is_archived=False,
            ).exclude(organization__status='archived')
        return VehicleType.objects.none()

    def destroy(self, request, *args, **kwargs):
        return Response(
            {'detail': 'حذف فیزیکی نوع خودرو مجاز نیست؛ از عملیات بایگانی استفاده کنید.'},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def archive(self, request, pk=None):
        vehicle_type = self.get_object()
        vehicle_type = VehicleType.objects.select_for_update().get(pk=vehicle_type.pk)
        if request.user.is_main_user and vehicle_type.organization_id != request.user.organization_id:
            return Response(
                {'detail': 'مدیر شرکت فقط می‌تواند انواع خودروی متعلق به شرکت خودش را بایگانی کند.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        if vehicle_type.is_archived:
            return Response({'detail': 'این نوع خودرو قبلاً بایگانی شده است.'}, status=status.HTTP_409_CONFLICT)
        vehicle_type.is_archived = True
        vehicle_type.archived_at = timezone.now()
        vehicle_type.archived_by = request.user
        vehicle_type.save(update_fields=['is_archived', 'archived_at', 'archived_by'])
        return Response(self.get_serializer(vehicle_type).data)

    @action(detail=True, methods=['post'])
    @transaction.atomic
    def restore(self, request, pk=None):
        vehicle_type = self.get_object()
        vehicle_type = VehicleType.objects.select_for_update().get(pk=vehicle_type.pk)
        if not vehicle_type.is_archived:
            return Response({'detail': 'این نوع خودرو بایگانی نشده است.'}, status=status.HTTP_409_CONFLICT)
        vehicle_type.is_archived = False
        vehicle_type.restored_at = timezone.now()
        vehicle_type.restored_by = request.user
        vehicle_type.save(update_fields=['is_archived', 'restored_at', 'restored_by'])
        return Response(self.get_serializer(vehicle_type).data)


def _close_active_driver_vehicle_assignments(assignments):
    """Close active links before a branch transfer while preserving their history."""
    ended_at = timezone.now()
    for assignment in assignments.select_for_update().order_by('pk'):
        if ended_at <= assignment.started_at:
            raise ValidationError({
                'branch': 'تخصیص دارای زمان شروع آینده است؛ انتقال تا زمان شروع آن امکان‌پذیر نیست.'
            })
        assignment.ended_at = ended_at
        assignment.save(update_fields=['ended_at'])


class VehicleViewSet(viewsets.ModelViewSet):
    queryset = Vehicle.objects.select_related('vehicle_type', 'organization', 'branch', 'owner_user').all()
    permission_classes = [IsAuthenticated]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['plate']
    ordering_fields = ['plate', 'created_at']

    def get_serializer_class(self):
        if getattr(self.request.user, 'is_branch_manager', False):
            return VehicleListSerializer
        if self.action == 'list':
            return VehicleListSerializer
        return VehicleSerializer

    def get_queryset(self):
        user = self.request.user
        if not getattr(user, 'is_authenticated', False):
            return Vehicle.objects.none()
        qs = Vehicle.objects.select_related('vehicle_type', 'organization', 'branch', 'owner_user')
        include_archived = user.is_site_admin and self.action == 'list' and self.request.query_params.get('include_archived') in {'1', 'true', 'yes'}
        if not include_archived and self.action != 'restore':
            qs = qs.filter(is_archived=False)
        if user.is_branch_manager and branch_manager_organization_id(user) is None:
            return qs.none()

        if user.is_site_admin:
            pass
        elif user.is_main_user and user.organization:
            qs = qs.filter(organization=user.organization).exclude(organization__status='archived')
        elif user.is_branch_manager and user.branch:
            qs = qs.filter(branch=user.branch, organization_id=user.branch.organization_id).exclude(organization__status='archived')
        elif user.is_personal_user:
            qs = qs.filter(owner_user=user)
        else:
            qs = qs.none()

        if not user.is_site_admin:
            qs = qs.exclude(organization__status='archived')

        # Validate identifier filters before they reach the ORM. Malformed
        # values must produce a client error, never an uncaught conversion error.
        for parameter, field in (
            ('branch', 'branch_id'),
            ('organization', 'organization_id'),
            ('owner_user', 'owner_user_id'),
            ('vehicle_type', 'vehicle_type_id'),
        ):
            raw_value = self.request.query_params.get(parameter)
            if raw_value in (None, ''):
                continue
            try:
                value = int(raw_value)
            except (TypeError, ValueError, OverflowError):
                raise ValidationError({
                    parameter: 'شناسه فیلتر باید یک عدد صحیح مثبت باشد.'
                }) from None
            if value <= 0 or value > MAX_DATABASE_ID or str(value) != str(raw_value):
                raise ValidationError({
                    parameter: 'شناسه فیلتر باید یک عدد صحیح مثبت باشد.'
                })
            qs = qs.filter(**{field: value})

        # Every attached device reserves the vehicle, regardless of management status.
        qs = qs.annotate(has_device_reserving_vehicle=Exists(
            Device.objects.filter(vehicle_id=OuterRef('pk'))
        ))

        return qs

    def get_permissions(self):
        if self.action in ['create', 'update', 'partial_update']:
            request = getattr(self, 'request', None)
            user = getattr(request, 'user', None)
            if user is not None and getattr(user, 'is_personal_user', False):
                return [IsAuthenticated()]
            return [IsMainUserOrSiteAdmin()]
        if self.action == 'archive':
            request = getattr(self, 'request', None)
            user = getattr(request, 'user', None)
            if user is not None and getattr(user, 'is_personal_user', False):
                return [IsAuthenticated()]
            return [IsMainUserOrSiteAdmin()]
        if self.action == 'destroy':
            return [IsMainUserOrSiteAdmin()]
        if self.action == 'restore':
            return [IsSiteAdmin()]
        return super().get_permissions()

    def destroy(self, request, *args, **kwargs):
        return Response({'detail': 'حذف فیزیکی خودرو مجاز نیست؛ از عملیات بایگانی استفاده کنید.'}, status=405)

    def perform_create(self, serializer):
        try:
            with transaction.atomic():
                serializer.save()
        except IntegrityError as exc:
            if not _is_duplicate_vehicle_plate_integrity_error(exc):
                raise
            raise ValidationError({'plate': 'این پلاک قبلاً برای خودروی دیگری ثبت شده است.'}) from None

    @action(detail=True, methods=['get', 'post'], url_path='device-assignment')
    def device_assignment(self, request, pk=None):
        user = request.user
        if not (
            getattr(user, 'is_site_admin', False)
            or getattr(user, 'is_main_user', False)
            or getattr(user, 'is_personal_user', False)
        ):
            return Response(
                {'detail': 'اجازه اختصاص دستگاه به خودرو را ندارید.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        vehicle = self.get_object()
        if vehicle.organization_id:
            customer_device_ids = active_customer_access_periods(
                organization_id=vehicle.organization_id
            ).values_list('device_id', flat=True)
        elif vehicle.owner_user_id:
            customer_device_ids = active_personal_contract_links(
                user_id=vehicle.owner_user_id
            ).values_list('device_id', flat=True)
        else:
            raise ValidationError({'vehicle': 'مالک قانونی خودرو مشخص نیست؛ اختصاص دستگاه ممکن نیست.'})

        if request.method == 'GET':
            attached_devices = list(
                Device.objects.filter(vehicle_id=vehicle.pk)
                .order_by('pk')
                .values('id', 'imei', 'management_status', 'branch__name')
            )
            if len(attached_devices) > 1:
                return Response(
                    {'detail': 'بیش از یک دستگاه به این خودرو متصل است؛ ابتدا باید سوابق موجود بررسی شود.'},
                    status=status.HTTP_409_CONFLICT,
                )
            candidates = Device.objects.filter(
                pk__in=customer_device_ids,
                vehicle__isnull=True,
                is_archived=False,
            ).exclude(
                management_status__in=[
                    'faulty', 'in_repair', 'ready', 'lost', 'stolen', 'unusable', 'disposed',
                ]
            )
            # A company vehicle may only receive devices from its exact
            # branch. Branchless vehicles receive only branchless devices.
            candidates = candidates.filter(branch_id=vehicle.branch_id)
            candidates = candidates.order_by('imei')
            return Response({
                'vehicle': {'id': vehicle.pk, 'plate': vehicle.plate},
                'current_device': attached_devices[0] if attached_devices else None,
                'available_devices': list(candidates.values(
                    'id', 'imei', 'management_status', 'branch__name'
                )),
            })

        device_id = _validated_positive_database_id(
            request.data.get('device_id'), 'device_id'
        )
        if device_id is None:
            raise ValidationError({'device_id': 'انتخاب دستگاه الزامی است.'})
        replaced_device_id = _validated_positive_database_id(
            request.data.get('replace_device_id'), 'replace_device_id'
        )
        device = Device.objects.filter(pk=device_id).first()
        if device is None:
            raise ValidationError({'device_id': 'دستگاه انتخاب‌شده پیدا نشد.'})
        if not customer_device_ids.filter(device_id=device_id).exists():
            raise ValidationError({
                'device_id': 'دستگاه باید به مشتری همین خودرو و با قرارداد فعال و دسترسی معتبر اختصاص داده شده باشد.'
            })
        replaced_device = None
        if replaced_device_id is not None:
            replaced_device = Device.objects.filter(pk=replaced_device_id).first()
            if replaced_device is None:
                raise ValidationError({'replace_device_id': 'دستگاه فعلی خودرو پیدا نشد؛ فهرست را تازه‌سازی کنید.'})

        from .device_operations import execute_device_operation

        execute_device_operation(
            device=device,
            operation_type='transfer_vehicle',
            performed_by=user,
            target_vehicle=vehicle,
            replaced_vehicle_device=replaced_device,
            vehicle_assignment=True,
            reason='replacement' if replaced_device else 'other',
            description=(
                f'اختصاص دستگاه {device.imei} به خودرو {vehicle.plate}'
                if replaced_device is None
                else f'جایگزینی دستگاه {replaced_device.imei} با دستگاه {device.imei} در خودرو {vehicle.plate}'
            ),
        )
        return Response({
            'detail': 'دستگاه با موفقیت به خودرو اختصاص داده شد.',
            'vehicle_id': vehicle.pk,
            'device_id': device.pk,
            'replaced_device_id': replaced_device.pk if replaced_device else None,
        })

    @action(detail=True, methods=['post'], url_path='archive')
    def archive(self, request, pk=None):
        with transaction.atomic():
            vehicle = self.get_object()
            # Match device-operation lock ordering (device rows, then vehicle)
            # to avoid deadlocks with concurrent attach/transfer operations.
            list(
                Device.objects.select_for_update()
                .filter(vehicle_id=vehicle.pk)
                .order_by('pk')
                .values_list('pk', flat=True)
            )
            vehicle = Vehicle.objects.select_for_update().get(pk=vehicle.pk)
            if vehicle.is_archived:
                return Response({'detail': 'این خودرو قبلاً بایگانی شده است.'}, status=409)
            confirmation = str(request.data.get('confirm_plate') or '').strip()
            if confirmation != vehicle.plate:
                raise ValidationError({'confirm_plate': 'پلاک واردشده با پلاک خودرو مطابقت ندارد.'})
            if Device.objects.filter(vehicle_id=vehicle.pk).exists():
                raise ValidationError({'detail': 'ابتدا تمام دستگاه‌های متصل را از خودرو جدا کنید؛ سپس خودرو قابل بایگانی است.'})
            if DriverVehicleAssignment.objects.filter(vehicle_id=vehicle.pk, ended_at__isnull=True).exists():
                raise ValidationError({'detail': 'ابتدا تخصیص فعال راننده به این خودرو را پایان دهید.'})
            vehicle.is_archived = True
            vehicle.archived_at = timezone.now()
            vehicle.archived_by = request.user
            vehicle.save(update_fields=['is_archived', 'archived_at', 'archived_by', 'updated_at'])
        return Response({'detail': 'خودرو با موفقیت بایگانی شد.', 'id': vehicle.pk})

    @action(detail=True, methods=['post'], url_path='restore')
    def restore(self, request, pk=None):
        with transaction.atomic():
            vehicle = self.get_object()
            vehicle = Vehicle.objects.select_for_update().get(pk=vehicle.pk)
            if not vehicle.is_archived:
                return Response({'detail': 'این خودرو بایگانی نشده است.'}, status=409)
            vehicle.is_archived = False
            vehicle.restored_at = timezone.now()
            vehicle.restored_by = request.user
            vehicle.save(update_fields=['is_archived', 'restored_at', 'restored_by', 'updated_at'])
        return Response({'detail': 'خودرو با موفقیت از بایگانی خارج شد.', 'id': vehicle.pk})

    def perform_update(self, serializer):
        # Lock devices, then assigned drivers, then the vehicle. This preserves
        # the lock order used by device operations and assignment creation.
        with transaction.atomic():
            vehicle_id = serializer.instance.pk
            list(
                Device.objects.select_for_update()
                .filter(vehicle_id=vehicle_id)
                .order_by('pk')
                .values_list('pk', flat=True)
            )
            active_driver_ids = list(
                DriverVehicleAssignment.objects.filter(
                    vehicle_id=vehicle_id, ended_at__isnull=True
                ).order_by('driver_id').values_list('driver_id', flat=True)
            )
            list(
                Driver.objects.select_for_update()
                .filter(pk__in=active_driver_ids).order_by('pk')
                .values_list('pk', flat=True)
            )
            vehicle = Vehicle.objects.select_for_update().get(pk=vehicle_id)
            release_active_assignment = serializer.validated_data.pop(
                'release_active_assignment', False
            )
            target_branch = serializer.validated_data.get('branch', vehicle.branch)
            branch_changed = target_branch != vehicle.branch
            active_assignments = DriverVehicleAssignment.objects.filter(
                vehicle_id=vehicle_id, ended_at__isnull=True
            )
            if branch_changed and active_assignments.exists():
                if not release_active_assignment:
                    raise ValidationError({
                        'branch': 'این خودرو هنوز راننده فعال دارد؛ ابتدا تخصیص راننده را پایان دهید یا آزادسازی و انتقال را تأیید کنید.'
                    })
                _close_active_driver_vehicle_assignments(active_assignments)
            if branch_changed and target_branch is not None and Device.objects.filter(
                vehicle_id=vehicle_id
            ).exclude(branch_id=target_branch.pk).exists():
                raise ValidationError({
                    'branch': 'ابتدا دستگاه‌های متصل را از مسیر رسمی چرخه عمر به شعبه مقصد منتقل یا از خودرو جدا کنید.'
                })
            serializer.instance = vehicle
            try:
                with transaction.atomic():
                    serializer.save()
            except IntegrityError as exc:
                if not _is_duplicate_vehicle_plate_integrity_error(exc):
                    raise
                raise ValidationError({'plate': 'این پلاک قبلاً برای خودروی دیگری ثبت شده است.'}) from None


class DeviceModelViewSet(viewsets.ReadOnlyModelViewSet):
    """Legacy model metadata is readable, but model CRUD is no longer part of device registration."""
    serializer_class = DeviceModelSerializer

    def get_queryset(self):
        authorized_devices = authorized_devices_for_user(self.request.user)
        return DeviceModel.objects.filter(
            is_verified=True,
            traccar_version=SUPPORTED_TRACCAR_VERSION,
        ).annotate(
            devices_count=Count(
                'devices',
                filter=Q(devices__in=authorized_devices),
                distinct=True,
            )
        )
    pagination_class = None
    permission_classes = [IsAuthenticated]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['manufacturer', 'name', 'code', 'protocol']
    ordering_fields = ['manufacturer', 'name', 'created_at']


def _map_matched_positions_by_traccar_ids(position_ids):
    """Load stored road matches for Traccar positions without exposing their source."""
    if not position_ids:
        return {}

    with connection.cursor() as cursor:
        # Map matching is an optional enrichment maintained outside Django's
        # test schema. History must remain available when that schema/table has
        # not been provisioned yet.
        cursor.execute("SELECT to_regclass('gps.map_matched_position')")
        if cursor.fetchone()[0] is None:
            return {}

        cursor.execute(
            """
            SELECT traccar_position_id, matched_latitude, matched_longitude,
                   matched_at
            FROM gps.map_matched_position
            WHERE traccar_position_id = ANY(%s)
            """,
            [position_ids],
        )
        return {
            int(row[0]): {
                'matched_latitude': float(row[1]),
                'matched_longitude': float(row[2]),
                'matched_at': row[3].isoformat() if row[3] else None,
            }
            for row in cursor.fetchall()
        }


def _latest_map_matched_positions_by_device(device_ids):
    """Return each device's latest successful road coordinate from the existing table."""
    normalized_ids = sorted({int(value) for value in (device_ids or []) if int(value) > 0})
    if not normalized_ids:
        return {}
    with connection.cursor() as cursor:
        cursor.execute("SELECT to_regclass('gps.map_matched_position')")
        if cursor.fetchone()[0] is None:
            return {}
        cursor.execute(
            """
            SELECT DISTINCT ON (device_id)
                device_id, matched_latitude, matched_longitude, matched_at
            FROM gps.map_matched_position
            WHERE device_id = ANY(%s)
            ORDER BY device_id, device_time DESC, traccar_position_id DESC
            """,
            [normalized_ids],
        )
        return {
            int(row[0]): {
                'latitude': float(row[1]),
                'longitude': float(row[2]),
                'matched_at': row[3].isoformat() if row[3] else None,
            }
            for row in cursor.fetchall()
        }


_LIVE_MAP_ROUTE_MAX_POINTS = 20
_LIVE_MAP_ROUTE_WINDOW_SECONDS = 180
_LIVE_MAP_ROUTE_CACHE_SECONDS = 3


def _live_map_matched_route_shape(device_id, before=None):
    """Build a short-lived road-following shape from already matched live points.

    The geometry is deliberately transient: it is read from the existing
    successful-match rows and returned only to the authorized followed device.
    No route geometry or new state is persisted.
    """
    playout_before = before or (timezone.now() - timedelta(seconds=LIVE_MAP_PLAYOUT_DELAY_SECONDS))
    if timezone.is_naive(playout_before):
        playout_before = timezone.make_aware(playout_before)
    cache_key = f'sana:live-map:matched-route:{int(device_id)}:{int(playout_before.timestamp() * 1000000)}'
    cached = cache.get(cache_key)
    if cached is not None:
        return cached or None

    try:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT device_time, matched_latitude, matched_longitude
                FROM gps.map_matched_position
                WHERE device_id = %s
                  AND device_time >= statement_timestamp() - (%s * INTERVAL '1 second')
                  AND device_time <= %s
                ORDER BY device_time DESC, traccar_position_id DESC
                LIMIT %s
                """,
                [int(device_id), _LIVE_MAP_ROUTE_WINDOW_SECONDS, playout_before, _LIVE_MAP_ROUTE_MAX_POINTS],
            )
            rows = cursor.fetchall()
    except Exception:
        return None

    if len(rows) < 2:
        cache.set(cache_key, '', timeout=_LIVE_MAP_ROUTE_CACHE_SECONDS)
        return None

    points = []
    for device_time, latitude, longitude in reversed(rows):
        if device_time is None:
            continue
        if timezone.is_naive(device_time):
            device_time = timezone.make_aware(device_time)
        try:
            lat, lon = float(latitude), float(longitude)
        except (TypeError, ValueError, OverflowError):
            continue
        if not (math.isfinite(lat) and math.isfinite(lon)
                and -90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        if points and (device_time - points[-1][0]).total_seconds() > 45:
            points = []
        if points and (
            device_time <= points[-1][0]
            or int(device_time.timestamp()) <= int(points[-1][0].timestamp())
        ):
            continue
        if points and abs(lat - points[-1][1]) < 0.000002 and abs(lon - points[-1][2]) < 0.000002:
            continue
        points.append((device_time, lat, lon))

    if len(points) < 2:
        cache.set(cache_key, '', timeout=_LIVE_MAP_ROUTE_CACHE_SECONDS)
        return None

    endpoint = (os.environ.get('SANA_GPS_VALHALLA_API_URL') or 'http://127.0.0.1:8003').rstrip('/')
    parsed = urlparse(endpoint)
    if parsed.scheme != 'http' or parsed.hostname not in {'127.0.0.1', 'localhost', '::1'}:
        return None

    payload = {
        'shape': [
            {'lat': lat, 'lon': lon, 'time': int(device_time.timestamp())}
            for device_time, lat, lon in points
        ],
        'costing': 'auto',
        'shape_match': 'map_snap',
        'trace_options': {'gps_accuracy': 10, 'search_radius': 30},
        'filters': {
            'attributes': [
                'shape',
                'matched.point',
                'matched.type',
                'matched.begin_route_discontinuity',
                'matched.end_route_discontinuity',
            ],
            'action': 'include',
        },
    }
    request = Request(
        f'{endpoint}/trace_attributes',
        data=json.dumps(payload).encode('utf-8'),
        headers={'Content-Type': 'application/json', 'Accept': 'application/json'},
        method='POST',
    )
    try:
        with urlopen(request, timeout=1.5) as response:
            result = json.loads(response.read().decode('utf-8'))
    except (HTTPError, URLError, TimeoutError, OSError, UnicodeDecodeError, json.JSONDecodeError):
        cache.set(cache_key, '', timeout=_LIVE_MAP_ROUTE_CACHE_SECONDS)
        return None

    shape = result.get('shape') if isinstance(result, dict) else None
    matched_points = result.get('matched_points') if isinstance(result, dict) else None
    if (
        not isinstance(shape, str) or not shape or len(shape) > 100000
        or not isinstance(matched_points, list) or len(matched_points) != len(points)
        or any(
            not isinstance(point, dict)
            or point.get('type') not in {'matched', 'interpolated'}
            or point.get('begin_route_discontinuity')
            or point.get('end_route_discontinuity')
            for point in matched_points
        )
    ):
        cache.set(cache_key, '', timeout=_LIVE_MAP_ROUTE_CACHE_SECONDS)
        return None
    cache.set(cache_key, shape, timeout=_LIVE_MAP_ROUTE_CACHE_SECONDS)
    return shape


class DevicePagination(PageNumberPagination):
    page_size = 100
    page_size_query_param = 'page_size'
    max_page_size = 200


class DeviceViewSet(viewsets.ModelViewSet):
    queryset = Device.objects.select_related('device_model', 'organization', 'branch', 'vehicle', 'owner_user').all()
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'device_list'
    pagination_class = DevicePagination
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['imei', 'sim_number', 'device_model__manufacturer', 'device_model__name', 'vehicle__plate']
    ordering_fields = ['created_at', 'imei']

    @action(detail=True, methods=['get', 'post'], url_path='vehicle-assignment')
    def vehicle_assignment(self, request, pk=None):
        user = request.user
        if not (
            getattr(user, 'is_site_admin', False)
            or getattr(user, 'is_main_user', False)
            or getattr(user, 'is_personal_user', False)
        ):
            return Response(
                {'detail': 'اجازه اختصاص خودرو به دستگاه را ندارید.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        device = self.get_object()
        if device.is_archived:
            raise ValidationError({'device': 'دستگاه بایگانی‌شده قابل اتصال به خودرو نیست.'})

        if device.management_status in {'faulty', 'in_repair', 'ready', 'lost', 'stolen', 'unusable', 'disposed'}:
            raise ValidationError({'device': 'وضعیت فعلی دستگاه برای اتصال یا انتقال به خودرو مجاز نیست.'})

        active_link = device.subscription_links.filter(
            unassigned_at__isnull=True
        ).select_related('subscription', 'subscription__organization', 'subscription__user').order_by(
            '-assigned_at', '-id'
        ).first()
        if active_link is None:
            raise ValidationError({'subscription': 'دستگاه باید قرارداد فعال و معتبر فعلی داشته باشد.'})
        subscription = active_link.subscription
        today = timezone.localdate()
        if (
            subscription.status != 'active'
            or subscription.start_date > today
            or subscription.end_date < today
            or active_link.start_date > today
            or active_link.end_date < today
        ):
            raise ValidationError({'subscription': 'قرارداد فعلی دستگاه فعال یا معتبر نیست.'})

        from .device_operations import _validate_current_contract_for_reassignment
        _validate_current_contract_for_reassignment(device, subscription, active_link)

        if subscription.customer_type == 'organization':
            organization = subscription.organization
            if (
                organization is None
                or organization.status != 'active'
                or subscription.user_id is not None
                or device.branch_id and (
                    device.branch.organization_id != organization.pk
                    or device.branch.status != 'active'
                )
            ):
                raise ValidationError({'device': 'اطلاعات مشتری یا شعبه دستگاه معتبر نیست.'})
            vehicles = Vehicle.objects.filter(
                organization_id=organization.pk,
                owner_user__isnull=True,
                branch_id=device.branch_id,
            )
        elif subscription.customer_type == 'personal':
            owner = subscription.user
            if (
                owner is None
                or not owner.is_active
                or not owner.is_personal_user
                or subscription.organization_id is not None
                or device.branch_id is not None
            ):
                raise ValidationError({'device': 'اطلاعات مشتری شخصی دستگاه معتبر نیست.'})
            vehicles = Vehicle.objects.filter(
                owner_user_id=owner.pk,
                organization__isnull=True,
                branch__isnull=True,
            )
        else:
            raise ValidationError({'subscription': 'نوع مشتری قرارداد دستگاه معتبر نیست.'})

        vehicles = vehicles.filter(is_archived=False).exclude(
            devices__isnull=False
        ).order_by('plate').distinct()
        if device.vehicle_id:
            vehicles = vehicles.exclude(pk=device.vehicle_id)

        current_vehicle = None
        if device.vehicle_id:
            current_vehicle_object = Vehicle.objects.filter(pk=device.vehicle_id).first()
            if current_vehicle_object is None:
                raise ValidationError({'device': 'خودروی فعلی دستگاه پیدا نشد؛ سوابق نیازمند بررسی است.'})
            if (
                current_vehicle_object.is_archived
                or current_vehicle_object.branch_id != device.branch_id
                or (
                    subscription.customer_type == 'organization'
                    and (
                        current_vehicle_object.organization_id != organization.pk
                        or current_vehicle_object.owner_user_id is not None
                    )
                )
                or (
                    subscription.customer_type == 'personal'
                    and (
                        current_vehicle_object.owner_user_id != owner.pk
                        or current_vehicle_object.organization_id is not None
                        or current_vehicle_object.branch_id is not None
                    )
                )
            ):
                return Response(
                    {'detail': 'خودروی فعلی با مشتری یا شعبه دستگاه مطابقت ندارد؛ سوابق نیازمند بررسی است.'},
                    status=status.HTTP_409_CONFLICT,
                )
            if Device.objects.filter(vehicle_id=current_vehicle_object.pk).count() > 1:
                return Response(
                    {'detail': 'بیش از یک دستگاه به خودروی فعلی متصل است؛ ابتدا سوابق موجود بررسی شود.'},
                    status=status.HTTP_409_CONFLICT,
                )
            current_vehicle = {
                'id': current_vehicle_object.pk,
                'plate': current_vehicle_object.plate,
                'branch__name': current_vehicle_object.branch.name if current_vehicle_object.branch_id else None,
            }

        if request.method == 'GET':
            return Response({
                'device': {'id': device.pk, 'imei': device.imei},
                'current_vehicle': current_vehicle,
                'available_vehicles': list(vehicles.values('id', 'plate', 'branch__name')),
            })

        target_vehicle_id = _validated_positive_database_id(
            request.data.get('vehicle_id'), 'vehicle_id'
        )
        if target_vehicle_id is None:
            raise ValidationError({'vehicle_id': 'انتخاب خودرو الزامی است.'})
        if current_vehicle and request.data.get('confirm_transfer') is not True:
            raise ValidationError({
                'confirm_transfer': 'برای انتقال دستگاه از خودروی فعلی، تأیید صریح لازم است.'
            })

        target_vehicle = vehicles.filter(pk=target_vehicle_id).first()
        if target_vehicle is None:
            raise ValidationError({
                'vehicle_id': 'خودروی انتخاب‌شده آزاد نیست یا به همان مشتری و شعبه دستگاه تعلق ندارد؛ فهرست را تازه‌سازی کنید.'
            })

        from .device_operations import execute_device_operation

        execute_device_operation(
            device=device,
            operation_type='transfer_vehicle',
            performed_by=user,
            target_vehicle=target_vehicle,
            strict_vehicle_branch=True,
            reason='other',
            description=(
                f'انتقال دستگاه {device.imei} از خودروی '
                f'{current_vehicle["plate"] if current_vehicle else "بدون خودرو"} '
                f'به خودروی {target_vehicle.plate} از صفحه دستگاه‌ها'
            ),
        )
        return Response({
            'detail': 'دستگاه با موفقیت به خودروی انتخاب‌شده منتقل شد.',
            'device_id': device.pk,
            'vehicle_id': target_vehicle.pk,
            'previous_vehicle_id': current_vehicle['id'] if current_vehicle else None,
        })

    def _get_traccar_devices(self):
        """Fetch Traccar's device catalog at most once per list request."""
        if not hasattr(self, '_traccar_devices_cache'):
            try:
                self._traccar_devices_cache = {
                    str(item.get('uniqueId') or '').strip(): item
                    for item in traccar_devices()
                    if str(item.get('uniqueId') or '').strip()
                }
            except TraccarAPIError:
                self._traccar_devices_cache = {}
        return self._traccar_devices_cache

    def get_serializer_class(self):
        if getattr(self.request.user, 'is_branch_manager', False):
            return BranchManagerDeviceSerializer
        if self.action == 'list':
            return DeviceListSerializer
        return DeviceSerializer

    def get_object(self):
        lookup_url_kwarg = self.lookup_url_kwarg or self.lookup_field
        self.kwargs[lookup_url_kwarg] = _validated_positive_database_id(
            self.kwargs.get(lookup_url_kwarg), 'id'
        )
        return super().get_object()

    def get_queryset(self):
        user = self.request.user
        if not getattr(user, 'is_authenticated', False):
            return Device.objects.none()
        qs = Device.objects.select_related(
            'device_model', 'organization', 'branch', 'vehicle', 'owner_user',
            'current_holder_organization', 'current_holder_user',
        )

        if user.is_branch_manager and branch_manager_organization_id(user) is None:
            return qs.none()

        if not user.is_site_admin and user.organization_id and user.organization.status == 'archived':
            return qs.none()

        # Replacement history can expose the other device's IMEI. For
        # non-admin users, prefetch only relations whose two devices are
        # both inside the same currently authorized device scope.
        if user.is_site_admin:
            replacement_scope = Q()
        elif user.is_main_user and user.organization_id:
            now = timezone.now()
            authorized_device_ids = active_customer_access_periods(
                organization_id=user.organization_id, now=now
            ).values_list('device_id', flat=True)
            replacement_scope = Q(
                source_device_id__in=authorized_device_ids,
                replacement_device_id__in=authorized_device_ids,
            )
        elif user.is_branch_manager and user.branch_id:
            now = timezone.now()
            authorized_device_ids = active_customer_access_periods(
                organization_id=user.branch.organization_id,
                branch_id=user.branch_id,
                now=now,
            ).values_list('device_id', flat=True)
            replacement_scope = Q(
                source_device_id__in=authorized_device_ids,
                replacement_device_id__in=authorized_device_ids,
            )
        elif user.is_personal_user:
            now = timezone.now()
            authorized_device_ids = active_personal_contract_links(
                user_id=user.pk, now=now
            ).values_list('device_id', flat=True)
            replacement_scope = Q(
                source_device_id__in=authorized_device_ids,
                replacement_device_id__in=authorized_device_ids,
            )
        else:
            replacement_scope = Q(pk__in=[])

        # Contract details embedded in a device row must belong to the same
        # tenant that authorized the device itself.
        subscription_link_queryset = SubscriptionDevice.objects.select_related(
            'subscription'
        ).order_by('-assigned_at', '-id')
        if user.is_main_user and user.organization_id:
            subscription_link_queryset = subscription_link_queryset.filter(
                subscription__organization_id=user.organization_id
            )
        elif user.is_branch_manager and user.branch_id:
            subscription_link_queryset = subscription_link_queryset.filter(
                subscription__organization_id=user.branch.organization_id
            )
        elif user.is_personal_user:
            subscription_link_queryset = active_personal_contract_links(
                user_id=user.pk, now=timezone.now()
            )

        # The list serializer needs a compact, preloaded snapshot of the
        # subscription and replacement history. Keep these prefetches off
        # detail/actions so unrelated endpoints do not pay for list-only data.
        if self.action == 'list':
            replacement_operation_types = (
                'return_for_repair',
                'temporary_replacement',
                'permanent_replacement',
            )
            qs = qs.prefetch_related(
                Prefetch(
                    'replacement_relations_as_source',
                    queryset=DeviceReplacementRelation.objects.filter(
                        replacement_scope
                    ).select_related(
                        'replacement_device'
                    ).order_by('-replacement_date', '-id'),
                    to_attr='_replacement_relations_as_source',
                ),
                Prefetch(
                    'replacement_relations_as_replacement',
                    queryset=DeviceReplacementRelation.objects.filter(
                        replacement_scope
                    ).select_related(
                        'source_device'
                    ).order_by('-replacement_date', '-id'),
                    to_attr='_replacement_relations_as_replacement',
                ),
                Prefetch(
                    'subscription_links',
                    queryset=subscription_link_queryset,
                    to_attr='_prefetched_subscription_links',
                ),
                Prefetch(
                    'operations',
                    queryset=DeviceOperation.objects.filter(
                        replacement_device__isnull=False,
                        subscription__isnull=False,
                        operation_type__in=replacement_operation_types,
                    ).select_related('subscription').order_by('-performed_at', '-id'),
                    to_attr='_prefetched_replacement_source_operations',
                ),
                Prefetch(
                    'replacement_operations',
                    queryset=DeviceOperation.objects.filter(
                        subscription__isnull=False,
                        operation_type__in=replacement_operation_types,
                    ).select_related('subscription').order_by('-performed_at', '-id'),
                    to_attr='_prefetched_replacement_target_operations',
                ),
            )
            if user.is_main_user and user.organization_id:
                active_periods = active_customer_access_periods(
                    organization_id=user.organization_id,
                    now=timezone.now(),
                ).select_related('subscription').order_by('-started_at', '-id')
                qs = qs.prefetch_related(Prefetch(
                    'customer_access_periods',
                    queryset=active_periods,
                    to_attr='_active_customer_access_periods',
                ))
            elif user.is_branch_manager and user.branch_id:
                active_periods = active_customer_access_periods(
                    organization_id=user.branch.organization_id,
                    branch_id=user.branch_id,
                    now=timezone.now(),
                ).select_related('subscription').order_by('-started_at', '-id')
                qs = qs.prefetch_related(Prefetch(
                    'customer_access_periods',
                    queryset=active_periods,
                    to_attr='_active_customer_access_periods',
                ))

        if user.is_site_admin:
            if self.action == 'list':
                archived_filter = self.request.query_params.get('archived')
                if archived_filter == 'true':
                    qs = qs.filter(is_archived=True)
                elif archived_filter == 'all':
                    pass
                else:
                    qs = qs.filter(is_archived=False)
        elif user.is_main_user and user.organization:
            now = timezone.now()
            qs = qs.filter(
                pk__in=active_customer_access_periods(
                    organization_id=user.organization_id, now=now
                ).values('device_id')
            )
        elif user.is_branch_manager and user.branch:
            now = timezone.now()
            qs = qs.filter(
                pk__in=active_customer_access_periods(
                    organization_id=user.branch.organization_id,
                    branch_id=user.branch_id,
                    now=now,
                ).values('device_id')
            )
        elif user.is_personal_user:
            now = timezone.now()
            active_access = active_customer_access_periods(
                user_id=user.pk, now=now
            ).filter(device=OuterRef('pk'))
            active_contract_link = active_personal_contract_links(
                user_id=user.pk, now=now
            ).filter(device=OuterRef('pk'))
            qs = qs.filter(
                Q(Exists(active_access)) | Q(Exists(active_contract_link))
            )
        else:
            qs = qs.none()

        if not user.is_site_admin:
            qs = qs.exclude(organization__status='archived')

        # ─── فیلترها ───

        # فیلتر شعبه
        branch_id = _validated_positive_database_id(
            self.request.query_params.get('branch'), 'branch'
        )
        if branch_id is not None:
            qs = qs.filter(branch_id=branch_id)

        # فیلتر سازمان
        organization_id = _validated_positive_database_id(
            self.request.query_params.get('organization'), 'organization'
        )
        if organization_id is not None:
            qs = qs.filter(organization_id=organization_id)

        # فیلتر وضعیت مدیریتی
        status = self.request.query_params.get('management_status')
        if status:
            qs = qs.filter(management_status=status)

        # فیلتر «فقط انبار» — دستگاه‌هایی که هیچ اتصال فعالی به قرارداد ندارن
        in_warehouse = self.request.query_params.get('in_warehouse')
        if in_warehouse in {'true', 'false'}:
            active_links = SubscriptionDevice.objects.filter(
                device=OuterRef('pk'),
                unassigned_at__isnull=True,
            )
            qs = qs.annotate(has_active_link=Exists(active_links))
            warehouse_devices = Q(
                management_status='warehouse',
                has_active_link=False,
            )
            qs = qs.filter(
                warehouse_devices if in_warehouse == 'true' else ~warehouse_devices
            )

        # Filter by the effective active contract assignment, not merely by
        # management_status or an open historical link.
        active = self.request.query_params.get('active')
        if active in {'true', 'false'}:
            now = timezone.now()
            today = timezone.localdate(now)
            active_links = SubscriptionDevice.objects.filter(
                device=OuterRef('pk'),
                unassigned_at__isnull=True,
                assigned_at__lte=now,
                start_date__lte=today,
                end_date__gte=today,
                subscription__status='active',
                subscription__start_date__lte=today,
                subscription__end_date__gte=today,
            )
            qs = qs.annotate(
                has_active_assignment=Exists(active_links)
            ).filter(has_active_assignment=(active == 'true'))

        if not user.is_site_admin:
            qs = qs.exclude(organization__status='archived')

        return qs

    def list(self, request, *args, **kwargs):
        """List authorized SANA devices and use Traccar for last-seen timestamps."""
        queryset = self.filter_queryset(self.get_queryset())
        page = self.paginate_queryset(queryset)
        devices = list(page if page is not None else queryset)

        # Traccar is the source of GPS receipt timestamps; SANA only adds this
        # transient serializer attribute and does not persist a duplicate timestamp.
        for device in devices:
            device.last_data_received_at = None
            device.traccar_protocol = None

        # Keep the device list available during a temporary Traccar outage.
        traccar_by_imei = self._get_traccar_devices()

        # /positions supplies serverTime: when Traccar received the position.
        # GPS-originated fixTime/deviceTime are deliberately not used for this field.
        received_at_by_traccar_id = {}
        protocol_by_traccar_id = {}
        if traccar_by_imei:
            try:
                for position in traccar_current_positions():
                    try:
                        traccar_id = int(position.get('deviceId'))
                    except (TypeError, ValueError):
                        continue

                    # Position.protocol is Traccar's actual decoder protocol.
                    # Read it independently from serverTime: a valid protocol
                    # remains useful even if a position has no receipt timestamp.
                    protocol = traccar_position_protocol(position)
                    if protocol:
                        protocol_by_traccar_id[traccar_id] = protocol

                    received_at = parse_datetime(str(position.get('serverTime') or ''))
                    if received_at is not None:
                        received_at_by_traccar_id[traccar_id] = received_at
            except TraccarAPIError:
                # Without /positions, neither live protocol nor receipt time is available.
                pass

        for device in devices:
            traccar_device = traccar_by_imei.get(str(device.imei).strip())
            traccar_id = traccar_device.get('id') if traccar_device else None
            received_at = None
            if traccar_id is not None:
                try:
                    received_at = received_at_by_traccar_id.get(int(traccar_id))
                except (TypeError, ValueError):
                    pass
            # No fallback to /devices.lastUpdate: serverTime is the
            # authoritative receipt timestamp and may legitimately be absent.
            device.last_data_received_at = received_at
            if traccar_id is not None:
                try:
                    device.traccar_protocol = protocol_by_traccar_id.get(int(traccar_id))
                except (TypeError, ValueError):
                    device.traccar_protocol = None

        serializer = self.get_serializer(devices, many=True)
        if page is not None:
            return self.get_paginated_response(serializer.data)
        return Response(serializer.data)


    @action(detail=False, methods=['get', 'put'], url_path='alert-preferences', throttle_classes=[ScopedRateThrottle], throttle_scope='personal_alert_preferences')
    def alert_preferences(self, request):
        """Read or update the signed-in user's own Traccar alert filters."""
        if not (
            request.user.is_personal_user
            or request.user.is_site_admin
            or request.user.is_main_user
            or request.user.is_branch_manager
        ):
            return Response({'detail': 'اجازه مدیریت تنظیمات اعلان‌ها را ندارید.'}, status=403)
        if not isinstance(request.data, dict):
            return Response({'detail': 'ساختار درخواست باید یک شیء JSON باشد.'}, status=400)

        if request.method == 'GET':
            preference = PersonalAlertPreference.objects.filter(user=request.user).first()
            disabled = [
                event_type for event_type in preference.disabled_event_types
                if event_type != 'maintenance'
            ] if preference else []
            return Response({'disabled_event_types': disabled})

        disabled = request.data.get('disabled_event_types', [])
        if (
            not isinstance(disabled, list)
            or any(not isinstance(item, str) for item in disabled)
            or len(disabled) > 100
        ):
            return Response({'detail': 'فهرست انواع هشدار نامعتبر است.'}, status=400)

        allowed_types = set(["commandResult","deviceOnline","deviceUnknown","deviceOffline","deviceInactive","queuedCommandSent","deviceMoving","deviceStopped","deviceOverspeed","overspeed","deviceFuelDrop","deviceFuelIncrease","geofenceEnter","geofenceExit","geofenceCrossed","proximityEnter","proximityExit","unaccompaniedMotion","alarm","ignitionOn","ignitionOff","driverChanged","media"])
        if any(item not in allowed_types for item in disabled):
            return Response({'detail': 'یکی از انواع هشدار انتخاب‌شده معتبر نیست.'}, status=400)

        preference, _created = PersonalAlertPreference.objects.update_or_create(
            user=request.user,
            defaults={'disabled_event_types': sorted(set(disabled))},
        )
        return Response({'disabled_event_types': preference.disabled_event_types})

    @action(detail=False, methods=['get', 'post'], url_path='alerts', throttle_classes=[ScopedRateThrottle], throttle_scope='personal_alerts')
    def alerts(self, request):
        """Read authorized Traccar events and persist only per-user workflow state."""
        if not (
            request.user.is_personal_user
            or request.user.is_site_admin
            or request.user.is_main_user
            or request.user.is_branch_manager
        ):
            return Response({'detail': 'اجازه مشاهده هشدارها را ندارید.'}, status=403)

        branch_tenant_id = None
        if request.user.is_branch_manager:
            branch_tenant_id = branch_manager_organization_id(request.user)
            if branch_tenant_id is None:
                return Response(
                    {'detail': 'حساب مدیر شعبه به سازمان معتبر متصل نیست.'},
                    status=403,
                )

        if request.method == 'POST':
            if not isinstance(request.data, dict):
                return Response({'detail': 'ساختار درخواست باید یک شیء JSON باشد.'}, status=400)
            if request.data.get('mark_all') is True:
                now = timezone.now()
                if request.user.is_personal_user:
                    visible_device_ids = active_personal_contract_links(
                        user_id=request.user.pk, now=now
                    ).values_list('device_id', flat=True)
                elif request.user.is_site_admin:
                    visible_device_ids = Device.objects.values_list('pk', flat=True)
                elif request.user.is_main_user:
                    visible_device_ids = active_customer_access_periods(
                        organization_id=request.user.organization_id, now=now
                    ).values_list('device_id', flat=True)
                else:
                    visible_device_ids = active_customer_access_periods(
                        organization_id=branch_tenant_id,
                        branch_id=request.user.branch_id,
                        now=now,
                    ).values_list('device_id', flat=True)

                disabled_event_types = set()
                if (
                    request.user.is_personal_user
                    or request.user.is_site_admin
                    or request.user.is_main_user
                    or request.user.is_branch_manager
                ):
                    preference = PersonalAlertPreference.objects.filter(
                        user=request.user
                    ).only('disabled_event_types').first()
                    disabled_event_types = set(preference.disabled_event_types or []) if preference else set()

                unread_states = DeviceAlertState.objects.filter(
                    user=request.user,
                    device_id__in=visible_device_ids,
                    notification_type='gps',
                    status='unread',
                ).exclude(event_type='maintenance')
                if disabled_event_types:
                    unread_states = unread_states.exclude(event_type__in=disabled_event_types)
                updated = unread_states.update(status='read', read_at=now)
                return Response({'updated': updated, 'unread_total': 0})

            raw_device_id = request.data.get('device_id')
            event_id = str(request.data.get('event_id') or '').strip()
            requested_status = str(request.data.get('status') or '').strip()
            if requested_status not in {'read', 'reviewed', 'resolved', 'acknowledged'} or not event_id:
                return Response({'detail': 'شناسه رویداد و وضعیت معتبر الزامی است.'}, status=400)
            try:
                device_id = _validated_positive_database_id(raw_device_id, 'device_id')
            except ValidationError:
                return Response({'detail': 'شناسه دستگاه نامعتبر است.'}, status=400)
            if device_id is None:
                return Response({'detail': 'شناسه دستگاه نامعتبر است.'}, status=400)

            device = self.get_queryset().filter(pk=device_id).first()
            if device is None:
                return Response({'detail': 'دستگاه یافت نشد یا مجوز مشاهده آن را ندارید.'}, status=404)
            state = DeviceAlertState.objects.filter(
                user=request.user, device=device, traccar_event_id=event_id
            ).exclude(event_type='maintenance').first()
            if state is None:
                return Response({'detail': 'رویداد موردنظر یافت نشد.'}, status=404)
            now = timezone.now()
            normalized_status = 'reviewed' if requested_status == 'acknowledged' else requested_status
            allowed_from = {
                'read': {'unread', 'read'},
                'reviewed': {'unread', 'read', 'reviewed'},
                'resolved': {'unread', 'read', 'reviewed'},
            }
            if normalized_status == 'resolved':
                # Resolving an alert is an operational action, not a read or
                # review action. Preserve the user's independent workflow state.
                if state.resolved_at is None:
                    state.resolved_at = now
                    state.save(update_fields=['resolved_at'])
            elif state.status in allowed_from.get(normalized_status, set()):
                state.status = normalized_status
                if normalized_status in {'read', 'reviewed'}:
                    state.read_at = state.read_at or now
                if normalized_status == 'reviewed':
                    state.reviewed_at = state.reviewed_at or now
                    state.acknowledged_at = state.acknowledged_at or now
                state.save(update_fields=['status', 'read_at', 'reviewed_at', 'acknowledged_at'])
            return Response({
                'device_id': device.pk,
                'event_id': state.traccar_event_id,
                'status': state.status,
                'acknowledged_at': state.acknowledged_at,
                'resolved_at': state.resolved_at,
                'is_resolved': state.resolved_at is not None,
            })

        now = timezone.now()
        today = timezone.localdate(now)
        default_start = now - timedelta(days=30)
        raw_start = parse_datetime(request.query_params.get('from', '')) if request.query_params.get('from') else default_start
        raw_end = parse_datetime(request.query_params.get('to', '')) if request.query_params.get('to') else now
        if raw_start is None or raw_end is None:
            return Response({'detail': 'بازه زمانی هشدارها نامعتبر است.'}, status=400)
        if timezone.is_naive(raw_start):
            raw_start = timezone.make_aware(raw_start)
        if timezone.is_naive(raw_end):
            raw_end = timezone.make_aware(raw_end)
        if raw_start > raw_end or raw_end > now + timedelta(minutes=1):
            return Response({'detail': 'بازه زمانی انتخاب‌شده معتبر نیست.'}, status=400)
        if raw_end - raw_start > timedelta(days=90):
            return Response({'detail': 'بازه زمانی هشدارها نمی‌تواند بیشتر از ۹۰ روز باشد.'}, status=400)

        if request.user.is_personal_user:
            active_links = active_personal_contract_links(
                user_id=request.user.pk, now=now
            )
            devices = list(Device.objects.filter(
                pk__in=active_links.values('device_id')
            ).distinct().select_related('vehicle'))
        elif request.user.is_site_admin:
            devices = list(self.get_queryset().select_related('vehicle'))
        else:
            if request.user.is_main_user:
                access_scope = active_customer_access_periods(
                    organization_id=request.user.organization_id, now=now
                )
            elif request.user.is_branch_manager:
                access_scope = active_customer_access_periods(
                    organization_id=branch_tenant_id,
                    branch_id=request.user.branch_id,
                    now=now,
                )
            else:
                access_scope = DeviceCustomerAccessPeriod.objects.none()
            devices = list(Device.objects.filter(
                customer_access_periods__in=access_scope,
            ).distinct().select_related('vehicle'))
        if not devices:
            empty_counts = {
                'all': 0, 'all_total': 0, 'unread': 0, 'unread_total': 0,
                'read': 0, 'reviewed': 0, 'resolved': 0,
            }
            return paginate_alert_results(request, [], empty_counts)

        authorized_device_ids = [device.pk for device in devices]
        preference = PersonalAlertPreference.objects.filter(
            user=request.user
        ).only('disabled_event_types').first()
        disabled_event_types = set(preference.disabled_event_types or []) if preference else set()

        def get_persisted_alert_counts():
            states = DeviceAlertState.objects.filter(
                user=request.user,
                device_id__in=authorized_device_ids,
                notification_type='gps',
            ).exclude(event_type='maintenance')
            if disabled_event_types:
                states = states.exclude(event_type__in=disabled_event_types)
            return {
                'all_total': states.count(),
                'unread_total': states.filter(status='unread').count(),
            }

        links_by_device = {}
        access_by_device = {}
        if request.user.is_personal_user:
            links = active_personal_contract_links(
                user_id=request.user.pk, now=now
            ).filter(device__in=devices).order_by('assigned_at', 'id')
            for link in links:
                links_by_device.setdefault(link.device_id, []).append(link)
        elif not request.user.is_site_admin:
            if request.user.is_main_user:
                access_periods = active_customer_access_periods(
                    organization_id=request.user.organization_id, now=now
                ).filter(device__in=devices).select_related('subscription')
            else:
                access_periods = active_customer_access_periods(
                    organization_id=branch_tenant_id,
                    branch_id=request.user.branch_id,
                    now=now,
                ).filter(device__in=devices).select_related('subscription')
            for period in access_periods.order_by('started_at', 'id'):
                access_by_device.setdefault(period.device_id, []).append(period)

        active_links_by_key = {}
        if access_by_device:
            subscription_ids = {
                period.subscription_id
                for periods in access_by_device.values()
                for period in periods
                if period.subscription_id
            }
            if subscription_ids:
                active_links = SubscriptionDevice.objects.filter(
                    subscription_id__in=subscription_ids,
                    device_id__in=access_by_device.keys(),
                    assigned_at__lte=now,
                    unassigned_at__isnull=True,
                    start_date__lte=today,
                    end_date__gte=today,
                ).order_by('-assigned_at', '-id')
                for link in active_links:
                    active_links_by_key.setdefault(
                        (link.subscription_id, link.device_id),
                        link,
                    )



        results = []
        try:
            device_context = {}
            for device in devices:
                periods = []
                if request.user.is_personal_user:
                    for link in links_by_device.get(device.pk, []):
                        contract_start = timezone.make_aware(datetime.combine(
                            max(link.start_date, link.subscription.start_date), datetime_time.min
                        ))
                        contract_end = timezone.make_aware(datetime.combine(
                            min(link.end_date, link.subscription.end_date), datetime_time.max
                        ))
                        # The actual assignment timestamp is the lower boundary;
                        # a later unassignment/reassignment closes this ownership window.
                        contract_start = max(contract_start, link.assigned_at)
                        contract_end = min(contract_end, link.unassigned_at or now, now)
                        event_start = max(raw_start, contract_start)
                        event_end = min(raw_end, contract_end)
                        if event_start <= event_end:
                            periods.append({'start': event_start, 'end': event_end})
                elif request.user.is_site_admin:
                    event_start = raw_start
                    event_end = min(raw_end, now)
                    if event_start <= event_end:
                        periods.append({'start': event_start, 'end': event_end})
                else:
                    # Use the exact current contract link for this access period.
                    for access_period in access_by_device.get(device.pk, []):
                        subscription = access_period.subscription
                        link = active_links_by_key.get((subscription.pk, device.pk))
                        if link is None:
                            continue
                        contract_start = timezone.make_aware(datetime.combine(
                            max(link.start_date, subscription.start_date),
                            datetime_time.min,
                        ))
                        contract_end = timezone.make_aware(datetime.combine(
                            min(link.end_date, subscription.end_date),
                            datetime_time.max,
                        ))
                        event_start = max(
                            raw_start,
                            access_period.started_at,
                            link.assigned_at,
                            contract_start,
                        )
                        event_end = min(
                            raw_end,
                            access_period.ended_at or now,
                            link.unassigned_at or now,
                            contract_end,
                            now,
                        )
                        if event_start <= event_end:
                            periods.append({'start': event_start, 'end': event_end})

                if periods:
                    device_context[device.pk] = {
                        'device': device,
                        'periods': periods,
                    }

            if not device_context:
                persisted_counts = get_persisted_alert_counts()
                empty_counts = {
                    'all': 0, **persisted_counts, 'unread': 0,
                    'read': 0, 'reviewed': 0, 'resolved': 0,
                }
                return paginate_alert_results(request, [], empty_counts)

            traccar_by_unique_id = {
                str(item.get('uniqueId') or '').strip(): item
                for item in traccar_devices()
                if str(item.get('uniqueId') or '').strip() and item.get('id') is not None
            }
            context_by_traccar_id = {}
            for context in device_context.values():
                traccar_device = traccar_by_unique_id.get(str(context['device'].imei).strip())
                if traccar_device is None:
                    continue
                try:
                    traccar_id = int(traccar_device['id'])
                except (TypeError, ValueError):
                    continue
                context_by_traccar_id[traccar_id] = context

            if context_by_traccar_id:
                event_start = min(
                    period['start']
                    for item in context_by_traccar_id.values()
                    for period in item['periods']
                )
                event_end = max(
                    period['end']
                    for item in context_by_traccar_id.values()
                    for period in item['periods']
                )
                traccar_ids = list(context_by_traccar_id)
                events = []
                for offset in range(0, len(traccar_ids), 100):
                    events.extend(traccar_device_events(
                        traccar_ids[offset:offset + 100],
                        event_start.isoformat().replace('+00:00', 'Z'),
                        event_end.isoformat().replace('+00:00', 'Z'),
                    ))
            else:
                events = []
            eligible_events = []
            online_times_by_device = {}

            # Validate and scope Traccar events before querying alert-state rows.
            for event in sorted(events, key=lambda item: str(item.get('eventTime') or '')):
                try:
                    traccar_id = int(event.get('deviceId'))
                except (TypeError, ValueError):
                    continue
                context = context_by_traccar_id.get(traccar_id)
                if context is None:
                    continue

                device = context['device']
                event_id = str(event.get('id') or '').strip()
                event_type = str(event.get('type') or '').strip()
                if event_type == 'maintenance':
                    continue
                event_time = parse_datetime(str(event.get('eventTime') or ''))
                if not event_id or not event_type or event_time is None:
                    continue
                if timezone.is_naive(event_time):
                    event_time = timezone.make_aware(event_time)
                if not any(
                    period['start'] <= event_time <= period['end']
                    for period in context['periods']
                ):
                    continue

                eligible_events.append({
                    'event': event,
                    'device': device,
                    'event_id': event_id,
                    'event_type': event_type,
                    'event_time': event_time,
                })
                if event_type == 'deviceOnline':
                    online_times_by_device.setdefault(device.pk, []).append(event_time)

            # Fetch existing states once, then create missing states in batches.
            device_ids = {item['device'].pk for item in eligible_events}
            event_ids = {item['event_id'] for item in eligible_events}
            states_by_key = {}
            if device_ids and event_ids:
                existing_states = DeviceAlertState.objects.filter(
                    user=request.user,
                    device_id__in=device_ids,
                    traccar_event_id__in=event_ids,
                )
                for state in existing_states:
                    states_by_key[(state.device_id, state.traccar_event_id)] = state

            states_to_create = []
            states_to_update = []
            for item in eligible_events:
                key = (item['device'].pk, item['event_id'])
                state = states_by_key.get(key)
                if state is None:
                    states_to_create.append(DeviceAlertState(
                        user=request.user,
                        device=item['device'],
                        event_key=f"gps:{item['device'].pk}:{item['event_id']}",
                        notification_type='gps',
                        traccar_event_id=item['event_id'],
                        event_type=item['event_type'],
                        event_time=item['event_time'],
                    ))
                    continue

                changed = False
                if state.event_type != item['event_type']:
                    state.event_type = item['event_type']
                    changed = True
                if state.event_time != item['event_time']:
                    state.event_time = item['event_time']
                    changed = True
                if changed:
                    states_to_update.append(state)

            if states_to_create:
                DeviceAlertState.objects.bulk_create(
                    states_to_create,
                    batch_size=500,
                    ignore_conflicts=True,
                )
            if states_to_update:
                DeviceAlertState.objects.bulk_update(
                    states_to_update,
                    fields=['event_type', 'event_time'],
                    batch_size=500,
                )

            # Re-read once so concurrent inserts and existing rows have
            # authoritative persisted state objects for response construction.
            if device_ids and event_ids:
                states_by_key = {
                    (state.device_id, state.traccar_event_id): state
                    for state in DeviceAlertState.objects.filter(
                        user=request.user,
                        device_id__in=device_ids,
                        traccar_event_id__in=event_ids,
                    )
                }

            # Resolve earlier offline alerts in batches, preserving the first
            # subsequent online event as the resolution timestamp.
            if online_times_by_device:
                online_times_by_device = {
                    device_id: sorted(times)
                    for device_id, times in online_times_by_device.items()
                }
                offline_scope = Q(pk__in=[])
                for device_id, online_times in online_times_by_device.items():
                    if online_times:
                        offline_scope |= Q(
                            device_id=device_id,
                            event_time__lt=online_times[-1],
                        )
                offline_states = list(
                    DeviceAlertState.objects.filter(
                        user=request.user,
                        event_type='deviceOffline',
                        resolved_at__isnull=True,
                    ).filter(offline_scope)
                )
                states_to_resolve = []
                for offline_state in offline_states:
                    online_times = online_times_by_device.get(offline_state.device_id, [])
                    online_index = bisect_right(online_times, offline_state.event_time)
                    if online_index >= len(online_times):
                        continue
                    resolving_time = online_times[online_index]
                    # Operational resolution is independent from the user's
                    # read/review workflow. An online event must never mark an
                    # unread offline alert as read or reviewed.
                    offline_state.resolved_at = resolving_time
                    states_to_resolve.append(offline_state)

                    cached_state = states_by_key.get(
                        (offline_state.device_id, offline_state.traccar_event_id)
                    )
                    if cached_state is not None:
                        cached_state.resolved_at = resolving_time

                if states_to_resolve:
                    DeviceAlertState.objects.bulk_update(
                        states_to_resolve,
                        fields=['resolved_at'],
                        batch_size=500,
                    )

            for item in eligible_events:
                device = item['device']
                state = states_by_key.get((device.pk, item['event_id']))
                if state is None:
                    continue
                if item['event_type'] in disabled_event_types:
                    continue

                results.append({
                    'id': state.traccar_event_id,
                    'device_id': device.pk,
                    'device_imei': device.imei,
                    'vehicle_plate': (
                        device.vehicle.plate
                        if device.vehicle_id and _device_vehicle_visible_to_user(device, request.user)
                        else None
                    ),
                    'type': state.event_type,
                    'event_time': state.event_time,
                    'traccar_device_id': item['event'].get('deviceId'),
                    'position_id': item['event'].get('positionId'),
                    'geofence_id': item['event'].get('geofenceId'),
                    'maintenance_id': item['event'].get('maintenanceId'),
                    'status': state.status,
                    'acknowledged_at': state.acknowledged_at,
                    'resolved_at': state.resolved_at,
                    'is_resolved': state.resolved_at is not None,
                    'attributes': item['event'].get('attributes') if isinstance(item['event'].get('attributes'), dict) else {},
                })
        except TraccarAPIError:
            return Response({'detail': 'دریافت رویدادها از Traccar در حال حاضر ممکن نیست.'}, status=503)

        results.sort(key=lambda item: (item['event_time'], item['id']), reverse=True)
        persisted_counts = get_persisted_alert_counts()
        counts = {
            'all': len(results),
            **persisted_counts,
            'unread': sum(item['status'] == 'unread' for item in results),
            'read': sum(item['status'] == 'read' for item in results),
            'reviewed': sum(item['status'] == 'reviewed' for item in results),
            'resolved': sum(item['is_resolved'] for item in results),
        }
        return paginate_alert_results(request, results, counts)

    @action(detail=False, methods=['get'], url_path='report-history', throttle_classes=[ScopedRateThrottle], throttle_scope='personal_report_history')
    def report_history(self, request):
        """Return authorized device history for map playback; customer dates are contract-bounded."""
        raw_device_id = request.query_params.get('device_id')
        if not raw_device_id:
            return Response({'detail': 'انتخاب دستگاه الزامی است.'}, status=400)
        try:
            device_id = _validated_positive_database_id(raw_device_id, 'device_id')
        except ValidationError:
            return Response({'detail': 'شناسه دستگاه نامعتبر است.'}, status=400)

        device = self.get_queryset().filter(pk=device_id).select_related('vehicle').first()
        if device is None:
            return Response({'detail': 'دستگاه یافت نشد یا مجوز مشاهده آن را ندارید.'}, status=404)

        range_start = range_end = None
        if not request.user.is_site_admin:
            now = timezone.now()
            today = timezone.localdate()
            links = list(
                SubscriptionDevice.objects.filter(
                    device=device,
                    assigned_at__lte=now,
                    unassigned_at__isnull=True,
                    subscription__status='active',
                ).select_related('subscription').order_by('-start_date', '-id')
            )
            links = [
                link for link in links
                if link.subscription.status == 'active'
                and link.start_date <= today <= link.end_date
                and link.subscription.start_date <= today <= link.subscription.end_date
            ]
            access_query = DeviceCustomerAccessPeriod.objects.filter(
                device=device,
                started_at__lte=now,
            ).filter(
                Q(ended_at__isnull=True) | Q(ended_at__gte=now)
            )

            if request.user.is_personal_user:
                personal_link = active_personal_contract_links(
                    user_id=request.user.pk, now=now
                ).filter(device=device).first()
                link = personal_link
                if link is None:
                    return Response({'detail': 'گزارش این دستگاه فقط در بازه قرارداد فعال قابل مشاهده است.'}, status=403)

                range_start = max(
                    timezone.make_aware(datetime.combine(
                        max(link.start_date, link.subscription.start_date),
                        datetime_time.min,
                    )),
                    link.assigned_at,
                )
                range_end = min(
                    timezone.make_aware(datetime.combine(
                        min(link.end_date, link.subscription.end_date),
                        datetime_time.max,
                    )),
                    timezone.make_aware(datetime.combine(today, datetime_time.max)),
                )
            else:
                if request.user.is_branch_manager:
                    # Legacy branch-manager accounts may have organization_id=NULL;
                    # the branch's organization is the authoritative tenant link.
                    branch_organization_id = request.user.branch.organization_id
                    access_query = active_customer_access_periods(
                        organization_id=branch_organization_id,
                        branch_id=request.user.branch_id,
                        now=now,
                    ).filter(device=device)
                    links = [
                        link for link in links
                        if link.subscription.organization_id == branch_organization_id
                    ]
                elif request.user.is_main_user:
                    access_query = active_customer_access_periods(
                        organization_id=request.user.organization_id,
                        now=now,
                    ).filter(device=device)
                    links = [
                        link for link in links
                        if link.subscription.organization_id == request.user.organization_id
                    ]
                else:
                    links = []

                access = access_query.order_by('-started_at', '-id').first()
                if access is None:
                    return Response({'detail': 'برای این دستگاه قرارداد و دسترسی فعال پیدا نشد.'}, status=403)

                # The access period and contract-device link must refer to
                # the exact same contract, not merely the same organization.
                link = next(
                    (item for item in links if item.subscription_id == access.subscription_id),
                    None,
                )
                if link is None:
                    return Response({'detail': 'اتصال معتبر دستگاه به قرارداد این دسترسی پیدا نشد.'}, status=403)

                start_date = max(
                    link.start_date,
                    link.subscription.start_date,
                    timezone.localdate(link.assigned_at),
                    timezone.localdate(access.started_at),
                )
                end_date = min(link.end_date, link.subscription.end_date)
                if access.ended_at:
                    end_date = min(end_date, timezone.localdate(access.ended_at))
                contract_start = timezone.make_aware(datetime.combine(start_date, datetime_time.min))
                contract_end = timezone.make_aware(datetime.combine(end_date, datetime_time.max))
                range_start = max(contract_start, access.started_at, link.assigned_at)
                range_end = min(contract_end, access.ended_at) if access.ended_at else contract_end
                today_end = timezone.make_aware(datetime.combine(today, datetime_time.max))
                range_end = min(range_end, today_end)

        if request.query_params.get('metadata') == 'true':
            return Response({
                'device': {
                    'id': device.pk,
                    'imei': device.imei,
                    'sim_number': device.sim_number,
                    'vehicle_plate': (
                        device.vehicle.plate
                        if device.vehicle_id and _device_vehicle_visible_to_user(device, request.user)
                        else None
                    ),
                },
                'range_start': range_start.isoformat() if range_start else None,
                'range_end': range_end.isoformat() if range_end else None,
                'unrestricted': bool(request.user.is_site_admin),
            })

        raw_start = parse_datetime(request.query_params.get('from', ''))
        raw_end = parse_datetime(request.query_params.get('to', ''))
        if raw_start is None or raw_end is None:
            return Response({'detail': 'تاریخ و ساعت شروع و پایان الزامی است.'}, status=400)
        if timezone.is_naive(raw_start):
            raw_start = timezone.make_aware(raw_start)
        if timezone.is_naive(raw_end):
            raw_end = timezone.make_aware(raw_end)
        if raw_start > raw_end:
            return Response({'detail': 'زمان شروع باید قبل از زمان پایان باشد.'}, status=400)
        if range_start and (raw_start < range_start or raw_end > range_end):
            return Response({
                'detail': 'بازه انتخابی خارج از محدوده مجاز قرارداد یا دسترسی دستگاه است.',
                'range_start': range_start.isoformat(),
                'range_end': range_end.isoformat(),
            }, status=403)

        try:
            cursor_fix_time, cursor_id = parse_report_history_cursor(
                request.query_params.get('cursor_fix_time'),
                request.query_params.get('cursor_id'),
            )
        except ValueError:
            return Response({'detail': 'نشانگر صفحه‌بندی نامعتبر است.'}, status=400)

        # Traccar 6.16.0 does not support a request-level limit/offset.
        # PositionResource applies report.maxPositions (50,000 by default)
        # and orders only by fixTime. Keep SANA's smaller page size locally,
        # and detect a saturated Traccar response so we never silently treat
        # its server-side cap as the end of the selected history.
        limit = 5000
        query_start = cursor_fix_time or raw_start
        try:
            traccar_device_id = traccar_history_device_id(device.imei)
            if traccar_device_id is None:
                return Response({'detail': 'دستگاه در Traccar ثبت نشده است.'}, status=404)
            traccar_positions = traccar_device_positions(
                traccar_device_id,
                query_start.isoformat().replace('+00:00', 'Z'),
                raw_end.isoformat().replace('+00:00', 'Z'),
            )
        except TraccarAPIError:
            return Response({'detail': 'دریافت تاریخچه از Traccar موقتاً ممکن نیست.'}, status=503)

        traccar_response_saturated = (
            len(traccar_positions) >= settings.TRACCAR_REPORT_MAX_POSITIONS
        )

        def fix_time_key(item):
            value = traccar_position_fix_timestamp(item)
            if value is None:
                return None
            if timezone.is_naive(value):
                value = timezone.make_aware(value)
            try:
                position_id = int(item.get('id') or 0)
            except (TypeError, ValueError):
                position_id = 0
            return value, position_id

        positions = [
            item for item in traccar_positions
            if fix_time_key(item) is not None
            and (
                cursor_fix_time is None
                or fix_time_key(item) > (cursor_fix_time, cursor_id)
            )
        ]
        positions.sort(key=fix_time_key)
        has_more = len(positions) > limit or traccar_response_saturated
        page_positions = positions[:limit]
        next_cursor = None
        if has_more and not page_positions:
            return Response({
                'detail': (
                    'Traccar به سقف تعداد موقعیت‌های یک گزارش رسیده و از نشانگر فعلی '
                    'موقعیت جدیدتری برنگردانده است؛ دریافت کامل این بازه با محدودیت نسخه فعلی Traccar ممکن نیست.'
                )
            }, status=422)
        if has_more and page_positions:
            latest_key = fix_time_key(page_positions[-1])
            next_cursor = {
                'cursor_fix_time': latest_key[0].isoformat(),
                'cursor_id': latest_key[1],
            }

        normalized = normalize_traccar_history_positions(
            page_positions, raw_start, raw_end,
        )
        point_ids = [row[1] for row in normalized if row[3] is not None and row[4] is not None]
        matches = _map_matched_positions_by_traccar_ids(point_ids)

        points = []
        for point_time, point_id, item, latitude, longitude in normalized:
            if latitude is None or longitude is None:
                points.append({
                    'id': point_id,
                    'traccar_position_id': point_id,
                    'device_time': point_time.isoformat(),
                    'gps_valid': False,
                    'latitude': None,
                    'longitude': None,
                    'matched_latitude': None,
                    'matched_longitude': None,
                })
                continue

            attributes = item.get('attributes') if isinstance(item.get('attributes'), dict) else {}
            match = matches.get(point_id, {})
            points.append({
                'id': point_id,
                'traccar_position_id': point_id,
                'device_time': point_time.isoformat(),
                'server_received_at': item.get('serverTime'),
                'latitude': latitude,
                'longitude': longitude,
                'matched_latitude': match.get('matched_latitude'),
                'matched_longitude': match.get('matched_longitude'),
                'matched_at': match.get('matched_at'),
                'gps_valid': bool(item.get('valid', True)),
                'accuracy': item.get('accuracy'),
                'speed': float(item.get('speed') or 0) * 1.852,
                'heading': item.get('course'),
                'altitude': item.get('altitude'),
                'motion': attributes.get('motion'),
                'ignition': attributes.get('ignition'),
                'satellites': attributes.get('sat'),
                'battery_voltage': attributes.get('battery'),
                'external_voltage': attributes.get('power'),
                'gsm_signal': attributes.get('rssi'),
                'odometer': attributes.get('odometer'),
                'engine_hours': attributes.get('hours'),
                'fuel_level': attributes.get('fuel'),
                'attributes': attributes,
            })

        return Response({
            'device': {
                'id': device.pk,
                'imei': device.imei,
                'sim_number': device.sim_number,
                'vehicle_plate': (
                        device.vehicle.plate
                        if device.vehicle_id and _device_vehicle_visible_to_user(device, request.user)
                        else None
                    ),
            },
            'points': points,
            'next_cursor': next_cursor,
            'range_start': range_start.isoformat() if range_start else None,
            'range_end': range_end.isoformat() if range_end else None,
            'unrestricted': bool(request.user.is_site_admin),
        })

    @action(detail=False, methods=['post'], url_path='map-matching-activity', throttle_classes=[ScopedRateThrottle], throttle_scope='personal_map_activity')
    @transaction.atomic
    def map_matching_activity(self, request):
        """Heartbeat for a visible map; the GPS worker expires abandoned sessions."""
        session_id = request.data.get('session_id')
        active = request.data.get('active', True)
        if not isinstance(session_id, str) or not session_id or len(session_id) > 100:
            return Response({'detail': 'شناسه نشست نقشه نامعتبر است.'}, status=400)
        if not isinstance(active, bool):
            return Response({'detail': 'مقدار active باید بولی باشد.'}, status=400)
        authorized_device_ids = []
        if active:
            authorized_user = request.user
            # Serialize customer heartbeats with the site-admin permission
            # endpoint. Otherwise a heartbeat that checked the old enabled
            # value could recreate a watcher immediately after revocation.
            if getattr(request.user, 'is_personal_user', False):
                authorized_user = type(request.user).objects.select_for_update().get(
                    pk=request.user.pk
                )
            elif getattr(request.user, 'is_main_user', False):
                if request.user.organization_id:
                    Organization.objects.select_for_update().filter(
                        pk=request.user.organization_id
                    ).first()
            elif getattr(request.user, 'is_branch_manager', False):
                organization_id = branch_manager_organization_id(request.user)
                if organization_id:
                    Organization.objects.select_for_update().filter(
                        pk=organization_id
                    ).first()

            authorized_device_ids = sorted(set(
                map_matching_authorized_devices_for_user(authorized_user)
                .filter(is_archived=False)
                .values_list('pk', flat=True)
            ))
            if not authorized_device_ids:
                # Access may have been revoked since the previous heartbeat.
                # Remove this session immediately instead of waiting for TTL.
                with connection.cursor() as cursor:
                    cursor.execute(
                        """
                        DELETE FROM gps.map_matching_watchers
                        WHERE session_id = %s AND user_id = %s
                        """,
                        [session_id, request.user.pk],
                    )
                return Response(
                    {'detail': 'برای فعال‌سازی تطبیق نقشه، دست‌کم یک دستگاه مجاز باید در دسترس باشد.'},
                    status=403,
                )

        with connection.cursor() as cursor:
            if active:
                cursor.execute(
                    """
                    INSERT INTO gps.map_matching_watchers AS watcher
                        (session_id, user_id, device_ids, expires_at, updated_at)
                    VALUES (%s, %s, %s::bigint[], CURRENT_TIMESTAMP + INTERVAL '45 seconds', CURRENT_TIMESTAMP)
                    ON CONFLICT (session_id) DO UPDATE
                    SET device_ids = EXCLUDED.device_ids,
                        expires_at = EXCLUDED.expires_at,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE watcher.user_id = EXCLUDED.user_id
                    """,
                    [session_id, request.user.pk, authorized_device_ids],
                )
                if cursor.rowcount == 0:
                    return Response(
                        {'active': False, 'detail': 'این شناسه نشست متعلق به کاربر دیگری است.'},
                        status=409,
                    )
            else:
                cursor.execute(
                    "DELETE FROM gps.map_matching_watchers WHERE session_id = %s AND user_id = %s",
                    [session_id, request.user.pk],
                )
        return Response({'active': active})

    @action(detail=False, methods=['get'], url_path='map-positions', throttle_classes=[ScopedRateThrottle], throttle_scope='personal_map_positions')
    def map_positions(self, request):
        """Return one live-map record for every device the current user may access."""
        queryset = self.filter_queryset(self.get_queryset())
        # Archived devices are excluded from live operations for every role.
        # They remain available in archive views and historical reports.
        queryset = queryset.filter(is_archived=False)
        devices = list(queryset.select_related('vehicle', 'branch', 'organization', 'owner_user'))
        if not devices:
            return Response([])

        contract_grouping_by_device = {}
        if getattr(getattr(request, 'user', None), 'is_site_admin', False):
            today = timezone.localdate()
            now = timezone.now()
            links = SubscriptionDevice.objects.filter(
                device_id__in=[device.pk for device in devices],
                assigned_at__lte=now,
            ).select_related('subscription__organization', 'subscription__user').order_by(
                'device_id', '-assigned_at', '-id'
            )
            links_by_device = {}
            for link in links:
                links_by_device.setdefault(link.device_id, []).append(link)

            for device_id, device_links in links_by_device.items():
                current_link = next((
                    link for link in device_links
                    if link.unassigned_at is None
                    and link.start_date <= today <= link.end_date
                    and link.subscription.computed_status == 'active'
                ), None)
                selected_link = current_link or device_links[0]
                subscription = selected_link.subscription
                organization = subscription.organization
                owner_user = subscription.user
                customer_type = subscription.customer_type
                contract_grouping_by_device[device_id] = {
                    'customer_type': customer_type,
                    'contract_status': subscription.computed_status,
                    'organization_id': organization.pk if organization else None,
                    'organization_name': organization.name if organization else None,
                    'owner_user_id': owner_user.pk if owner_user else None,
                    'owner_name': (
                        getattr(owner_user, 'full_name', '')
                        or getattr(owner_user, 'username', '')
                        or None
                    ),
                    'owner_username': getattr(owner_user, 'username', None),
                }

        # Resolve active drivers in one bounded query, and only for vehicles
        # whose details are visible to the requesting user.
        visible_vehicle_ids = {
            device.vehicle_id
            for device in devices
            if device.vehicle_id and _device_vehicle_visible_to_user(device, request.user)
        }
        active_driver_by_vehicle = {}
        if visible_vehicle_ids:
            assignments = DriverVehicleAssignment.objects.filter(
                vehicle_id__in=visible_vehicle_ids,
                ended_at__isnull=True,
                driver__is_archived=False,
            ).select_related('driver').order_by('vehicle_id', '-started_at', '-id')
            for assignment in assignments:
                active_driver_by_vehicle.setdefault(
                    assignment.vehicle_id, assignment.driver
                )

        sana_by_imei = {str(device.imei).strip(): device for device in devices}
        try:
            traccar_devices_list, traccar_positions = traccar_live_snapshot()
        except TraccarAPIError:
            return Response(
                {'detail': 'دریافت موقعیت زنده از Traccar موقتاً ممکن نیست.'},
                status=503,
            )

        traccar_by_imei = {}
        for item in traccar_devices_list:
            try:
                traccar_id = int(item.get('id'))
            except (TypeError, ValueError):
                continue
            unique_id = str(item.get('uniqueId') or '').strip()
            if unique_id:
                traccar_by_imei[unique_id] = (traccar_id, item)

        eligible_traccar_ids = {
            traccar_id
            for unique_id, (traccar_id, _item) in traccar_by_imei.items()
            if unique_id in sana_by_imei
        }

        # Traccar normally returns one latest position per device. If an
        # API/proxy returns duplicates, choose the newest GPS fix, not the
        # newest server receipt: delayed historical uploads must not win.
        # Ignore every Traccar device outside this user's authorized SANA set.
        position_by_traccar_id = {}
        for position in traccar_positions:
            try:
                traccar_id = int(position.get('deviceId'))
            except (TypeError, ValueError):
                continue
            if traccar_id not in eligible_traccar_ids:
                continue
            fix_at = traccar_position_fix_timestamp(position)
            received_at = traccar_position_timestamp(position)
            if fix_at is not None and timezone.is_naive(fix_at):
                fix_at = timezone.make_aware(fix_at)
            if received_at is not None and timezone.is_naive(received_at):
                received_at = timezone.make_aware(received_at)

            previous = position_by_traccar_id.get(traccar_id)
            previous_fix_at = traccar_position_fix_timestamp(previous) if previous else None
            previous_received_at = traccar_position_timestamp(previous) if previous else None
            if previous_fix_at is not None and timezone.is_naive(previous_fix_at):
                previous_fix_at = timezone.make_aware(previous_fix_at)
            if previous_received_at is not None and timezone.is_naive(previous_received_at):
                previous_received_at = timezone.make_aware(previous_received_at)

            is_newer_fix = (
                fix_at is not None
                and (previous_fix_at is None or fix_at > previous_fix_at)
            )
            same_fix_newer_receipt = (
                fix_at == previous_fix_at
                and received_at is not None
                and (previous_received_at is None or received_at > previous_received_at)
            )
            if previous is None or is_newer_fix or same_fix_newer_receipt:
                position_by_traccar_id[traccar_id] = position

        # The live map deliberately plays a bounded GPS timeline behind
        # Traccar's newest fix. This gives the matching worker time to persist
        # a road match before that fix reaches the visible marker.
        now = timezone.now()
        query_params = getattr(request, 'query_params', {})
        playout_enabled = query_params.get('playout') == '1'
        playout_cutoff = now - timedelta(seconds=LIVE_MAP_PLAYOUT_DELAY_SECONDS)
        display_position_by_traccar_id = dict(position_by_traccar_id)
        playout_pending_ids = set()
        if playout_enabled:
            history_device_ids = []
            for traccar_id, latest_position in position_by_traccar_id.items():
                latest_fix_time = traccar_position_fix_timestamp(latest_position)
                if latest_fix_time is not None and timezone.is_naive(latest_fix_time):
                    latest_fix_time = timezone.make_aware(latest_fix_time)
                latest_has_valid_coordinates = False
                if latest_position and latest_position.get('valid', True) is True:
                    try:
                        latest_latitude = float(latest_position.get('latitude'))
                        latest_longitude = float(latest_position.get('longitude'))
                        latest_has_valid_coordinates = (
                            math.isfinite(latest_latitude)
                            and math.isfinite(latest_longitude)
                            and -90 <= latest_latitude <= 90
                            and -180 <= latest_longitude <= 180
                        )
                    except (TypeError, ValueError, OverflowError):
                        latest_has_valid_coordinates = False
                if (
                    latest_fix_time is None
                    or latest_fix_time > playout_cutoff
                    or not latest_has_valid_coordinates
                ):
                    history_device_ids.append(traccar_id)

            if history_device_ids:
                history_start = playout_cutoff - timedelta(
                    seconds=LIVE_MAP_PLAYOUT_HISTORY_LOOKBACK_SECONDS
                )
                try:
                    historical_positions = traccar_positions_for_devices(
                        history_device_ids,
                        history_start.isoformat(timespec='milliseconds').replace('+00:00', 'Z'),
                        playout_cutoff.isoformat(timespec='milliseconds').replace('+00:00', 'Z'),
                    )
                except TraccarAPIError:
                    # Fail closed: never reveal a newer raw fix just because
                    # the delayed history request failed. The client retains
                    # its last displayed point until a safe point is available.
                    historical_positions = []

                delayed_by_traccar_id = {}
                for historical_position in historical_positions:
                    try:
                        historical_traccar_id = int(historical_position.get('deviceId'))
                        historical_position_id = int(historical_position.get('id'))
                    except (TypeError, ValueError, OverflowError):
                        continue
                    if historical_traccar_id not in history_device_ids:
                        continue
                    if historical_position.get('valid', True) is not True:
                        continue
                    try:
                        historical_latitude = float(historical_position.get('latitude'))
                        historical_longitude = float(historical_position.get('longitude'))
                    except (TypeError, ValueError, OverflowError):
                        continue
                    if not (
                        math.isfinite(historical_latitude)
                        and math.isfinite(historical_longitude)
                        and -90 <= historical_latitude <= 90
                        and -180 <= historical_longitude <= 180
                    ):
                        continue
                    historical_fix_time = traccar_position_fix_timestamp(historical_position)
                    if historical_fix_time is None:
                        continue
                    if timezone.is_naive(historical_fix_time):
                        historical_fix_time = timezone.make_aware(historical_fix_time)
                    if not (history_start <= historical_fix_time <= playout_cutoff):
                        continue
                    previous = delayed_by_traccar_id.get(historical_traccar_id)
                    previous_time = (
                        traccar_position_fix_timestamp(previous) if previous else None
                    )
                    previous_id = int(previous.get('id')) if previous else 0
                    if previous_time is not None and timezone.is_naive(previous_time):
                        previous_time = timezone.make_aware(previous_time)
                    if (
                        previous is None
                        or historical_fix_time > previous_time
                        or (historical_fix_time == previous_time and historical_position_id > previous_id)
                    ):
                        delayed_by_traccar_id[historical_traccar_id] = historical_position

                for traccar_id in history_device_ids:
                    delayed_position = delayed_by_traccar_id.get(traccar_id)
                    if delayed_position is None:
                        display_position_by_traccar_id.pop(traccar_id, None)
                        playout_pending_ids.add(traccar_id)
                    else:
                        display_position_by_traccar_id[traccar_id] = delayed_position

        matched_position_ids = []
        for position in display_position_by_traccar_id.values():
            try:
                matched_position_ids.append(int(position['id']))
            except (KeyError, TypeError, ValueError):
                continue

        matches = _map_matched_positions_by_traccar_ids(matched_position_ids)
        output = []
        for device in devices:
            traccar_link = traccar_by_imei.get(str(device.imei).strip())
            traccar_id, traccar_device = traccar_link if traccar_link else (None, None)
            latest_position = position_by_traccar_id.get(traccar_id) if traccar_id is not None else None
            position = display_position_by_traccar_id.get(traccar_id) if traccar_id is not None else None

            # Connection freshness belongs to the newest Traccar report;
            # coordinates and matching state belong to the delayed playout fix.
            server_received_at = traccar_position_timestamp(latest_position) if latest_position else None
            if server_received_at is not None and timezone.is_naive(server_received_at):
                server_received_at = timezone.make_aware(server_received_at)

            latitude = longitude = None
            position_id = None
            valid = False
            attributes = {}
            match = None
            speed_kmh = None
            heading = None
            device_time = None

            if position:
                # The Traccar position ID is needed only for road matching.
                # A missing ID must not discard otherwise valid coordinates.
                try:
                    position_id = int(position.get('id'))
                except (TypeError, ValueError, OverflowError):
                    position_id = None

                try:
                    raw_latitude = float(position.get('latitude'))
                    raw_longitude = float(position.get('longitude'))
                    if (
                        math.isfinite(raw_latitude) and math.isfinite(raw_longitude)
                        and -90 <= raw_latitude <= 90
                        and -180 <= raw_longitude <= 180
                    ):
                        latitude, longitude = raw_latitude, raw_longitude
                except (TypeError, ValueError, OverflowError):
                    pass

                attributes = position.get('attributes') if isinstance(position.get('attributes'), dict) else {}
                valid = bool(position.get('valid', True))
                raw_speed = position.get('speed')
                if raw_speed not in (None, ''):
                    try:
                        speed_kmh = round(float(raw_speed) * 1.852, 1)
                    except (TypeError, ValueError, OverflowError):
                        speed_kmh = None
                heading = position.get('course')
                device_time = position.get('fixTime') or position.get('deviceTime')
                # This is the delayed playout fix, not Traccar's newest
                # fix. A stored match may replace these raw coordinates below;
                # otherwise this exact historical fix remains the safe fallback.
                match = matches.get(position_id) if position_id is not None else None
                if match is not None:
                    try:
                        matched_latitude = float(match['matched_latitude'])
                        matched_longitude = float(match['matched_longitude'])
                    except (KeyError, TypeError, ValueError, OverflowError):
                        match = None
                    else:
                        if (
                            math.isfinite(matched_latitude)
                            and math.isfinite(matched_longitude)
                            and -90 <= matched_latitude <= 90
                            and -180 <= matched_longitude <= 180
                        ):
                            latitude = matched_latitude
                            longitude = matched_longitude
                        else:
                            match = None

            has_position = bool(valid) and latitude is not None and longitude is not None
            latest_has_position = False
            if latest_position and latest_position.get('valid', True) is True:
                try:
                    latest_latitude = float(latest_position.get('latitude'))
                    latest_longitude = float(latest_position.get('longitude'))
                    latest_has_position = (
                        math.isfinite(latest_latitude)
                        and math.isfinite(latest_longitude)
                        and -90 <= latest_latitude <= 90
                        and -180 <= latest_longitude <= 180
                    )
                except (TypeError, ValueError, OverflowError):
                    latest_has_position = False

            fix_age_seconds = (
                traccar_position_fix_age_seconds(latest_position, now)
                if latest_position else None
            )
            position_is_current = (
                latest_has_position and traccar_position_is_current(latest_position, now)
            )
            if not latest_position:
                gps_fix_status = 'missing'
            elif latest_position.get('valid', True) is not True or not latest_has_position:
                gps_fix_status = 'invalid'
            elif fix_age_seconds is None:
                gps_fix_status = 'unknown'
            elif not position_is_current:
                gps_fix_status = 'stale'
            else:
                gps_fix_status = 'current'

            latest_fix_time = traccar_position_fix_timestamp(latest_position) if latest_position else None
            if latest_fix_time is not None and timezone.is_naive(latest_fix_time):
                latest_fix_time = timezone.make_aware(latest_fix_time)
            gps_update_status = (
                'unknown' if not playout_enabled
                else 'missing' if latest_position is None
                else 'invalid' if not latest_has_position
                else 'unknown' if latest_fix_time is None
                else 'waiting' if latest_fix_time <= playout_cutoff
                else 'receiving'
            )

            branch_id = None
            branch_name = None
            request_user = getattr(request, 'user', None)
            organization_id = getattr(request_user, 'organization_id', None)
            device_branch_id = getattr(device, 'branch_id', None)
            device_branch = getattr(device, 'branch', None)
            can_view_device_branch = bool(
                getattr(request_user, 'is_site_admin', False)
                or (
                    getattr(request_user, 'is_main_user', False)
                    and organization_id
                    and (
                        not device_branch_id
                        or (
                            device_branch
                            and device_branch.organization_id == organization_id
                        )
                    )
                )
                or (
                    getattr(request_user, 'is_branch_manager', False)
                    and getattr(request_user, 'branch_id', None)
                    and device_branch_id == request_user.branch_id
                    and device_branch
                    and device_branch.organization_id == getattr(
                        getattr(request_user, 'branch', None), 'organization_id', None
                    )
                )
            )
            if can_view_device_branch:
                if device_branch_id and device_branch:
                    branch_id = device_branch_id
                    branch_name = device_branch.name
                elif not device_branch_id:
                    branch_name = 'بدون شعبه'

            # Site-admin grouping follows the device's contract history, not
            # optional ownership fields on the device itself.
            ownership_metadata = contract_grouping_by_device.get(device.pk, {
                'customer_type': 'no_contract',
                'contract_status': None,
                'organization_id': None,
                'organization_name': None,
                'owner_user_id': None,
                'owner_name': None,
                'owner_username': None,
            }) if getattr(request_user, 'is_site_admin', False) else {}

            traccar_status = str((traccar_device or {}).get('status') or '').strip().lower()
            connection_status = (
                traccar_status
                if traccar_status in {'online', 'offline'}
                else 'unknown'
            )
            # Motion is inferred only from a fresh GPS fix. An online device
            # can legitimately have stale GPS coordinates while uploading backlog.
            status = traccar_connection_status(
                traccar_device, latest_position, now, latest_has_position and position_is_current
            )

            vehicle_visible = bool(
                device.vehicle_id
                and _device_vehicle_visible_to_user(device, request.user)
            )
            active_driver = (
                active_driver_by_vehicle.get(device.vehicle_id)
                if vehicle_visible else None
            )

            output.append({
                'device_id': device.pk,
                'imei': device.imei,
                # SIM ownership and registration live in SANA, not in the
                # optional Traccar device.phone field.
                'sim_number': getattr(device, 'sim_number', '') or None,
                # Keep Traccar's optional phone value for API compatibility;
                # the live-map UI must display sim_number above.
                'phone': (traccar_device or {}).get('phone'),
                'vehicle_id': device.vehicle_id,
                'vehicle_plate': (
                    device.vehicle.plate if vehicle_visible else None
                ),
                'driver_name': str(active_driver) if active_driver else None,
                # Branch labels are exposed only to roles authorized for the
                # device's tenant; ownership grouping fields are site-admin only.
                'branch_id': branch_id,
                'branch_name': branch_name,
                **ownership_metadata,
                'latitude': latitude,
                'longitude': longitude,
                'has_position': has_position,
                'position_is_current': position_is_current,
                'gps_fix_status': gps_fix_status,
                'fix_age_seconds': (
                    round(fix_age_seconds) if fix_age_seconds is not None else None
                ),
                'gps_update_status': gps_update_status,
                'playout_pending': bool(traccar_id in playout_pending_ids),
                'display_delay_seconds': LIVE_MAP_PLAYOUT_DELAY_SECONDS if playout_enabled else 0,
                'connection_status': connection_status,
                'position_is_matched': match is not None,
                'matched_at': match['matched_at'] if match else None,
                'speed': speed_kmh,
                'heading': heading,
                'last_seen': server_received_at.isoformat() if server_received_at else None,
                'device_time': device_time,
                'attributes': attributes,
                'traccar_status': traccar_status or None,
                'status': status,
            })

        # GPS positions must return immediately. Building the optional road
        # geometry may call Valhalla and is intentionally served by the
        # independent live-map-route endpoint below.
        output.sort(key=lambda item: item['device_id'])
        return Response(output)

    @action(
        detail=True,
        methods=['get'],
        url_path='live-map-route',
        throttle_classes=[ScopedRateThrottle],
        throttle_scope='personal_map_routes',
    )
    def live_map_route(self, request, pk=None):
        """Return transient road geometry independently from live GPS positions."""
        device = self.get_object()
        if device.is_archived:
            return Response(
                {'detail': 'دستگاه بایگانی‌شده در نقشه زنده قابل استفاده نیست.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        requested_before = parse_datetime(request.query_params.get('before') or '')
        latest_allowed_before = timezone.now() - timedelta(
            seconds=LIVE_MAP_PLAYOUT_DELAY_SECONDS
        )
        if requested_before is not None and timezone.is_naive(requested_before):
            requested_before = timezone.make_aware(requested_before)
        route_before = (
            min(requested_before, latest_allowed_before)
            if requested_before is not None else latest_allowed_before
        )
        route_shape = _live_map_matched_route_shape(device.pk, before=route_before)
        return Response({
            'device_id': device.pk,
            'matched_route_shape': route_shape,
        })

    def _current_organization_branch_period(self, device, user, now):
        """Resolve the exact active organization access period for branch operations."""
        if user.is_main_user:
            organization_id = user.organization_id
            if not organization_id:
                return None
            return active_customer_access_periods(
                organization_id=organization_id,
                now=now,
            ).filter(device_id=device.pk).select_related(
                'organization', 'subscription'
            ).first()

        if not user.is_site_admin:
            return None

        # Site admins may operate across tenants, but the tenant is derived
        # from this device's latest current customer-access period, never
        # from a client-supplied organization or branch identifier.
        candidate = DeviceCustomerAccessPeriod.objects.filter(
            device_id=device.pk,
            started_at__lte=now,
        ).filter(
            Q(ended_at__isnull=True) | Q(ended_at__gte=now)
        ).order_by('-started_at', '-id').first()
        if candidate is None or candidate.organization_id is None:
            return None

        return active_customer_access_periods(
            organization_id=candidate.organization_id,
            now=now,
        ).filter(pk=candidate.pk).select_related(
            'organization', 'subscription'
        ).first()

    @action(detail=True, methods=['post'], url_path='assign-branch')
    def assign_branch(self, request, pk=None):
        """Assign an unbranched organization-contract device to its customer's branch."""
        from datetime import datetime
        from django.utils.dateparse import parse_date
        from .lifecycle import record_device_lifecycle_event

        user = request.user
        if not (user.is_site_admin or (user.is_main_user and user.organization_id)):
            return Response(
                {'detail': 'فقط مدیر شرکت یا مدیر سایت می‌تواند دستگاه را به شعبه اختصاص دهد.'},
                status=403,
            )

        raw_branch_id = request.data.get('branch_id')
        if raw_branch_id in (None, ''):
            raise ValidationError({'branch_id': 'شناسه شعبه الزامی و باید معتبر باشد.'})
        branch_id = _validated_positive_database_id(raw_branch_id, 'branch_id')

        raw_end_date = request.data.get('end_date')
        end_date = None
        if raw_end_date not in (None, ''):
            end_date = parse_date(str(raw_end_date))
            if end_date is None:
                return Response(
                    {'end_date': 'تاریخ پایان باید با قالب YYYY-MM-DD ارسال شود.'},
                    status=400,
                )

        with transaction.atomic():
            visible_device = self.get_object()
            device = Device.objects.select_for_update().get(pk=visible_device.pk)
            if device.is_archived:
                return Response({'detail': 'دستگاه بایگانی‌شده قابل تخصیص شعبه نیست.'}, status=409)
            if device.branch_id is not None:
                return Response(
                    {'detail': 'این دستگاه قبلاً به شعبه‌ای اختصاص یافته است.'},
                    status=409,
                )

            now = timezone.now()
            today = timezone.localdate(now)
            current_period = self._current_organization_branch_period(device, user, now)
            if (
                current_period is None
                or current_period.branch_id is not None
                or current_period.subscription_id is None
            ):
                return Response(
                    {'detail': 'دستگاه باید به قرارداد فعال سازمانی متصل و بدون شعبه باشد.'},
                    status=409,
                )
            if current_period.organization.status != 'active':
                return Response(
                    {'detail': 'سازمان غیرفعال است و امکان تخصیص دستگاه به شعبه وجود ندارد.'},
                    status=403,
                )

            branch = current_period.organization.branches.select_for_update().filter(
                pk=branch_id, status='active'
            ).first()
            if branch is None:
                return Response(
                    {'branch_id': 'شعبه فعال متعلق به سازمان مشتری دستگاه یافت نشد.'},
                    status=400,
                )

            vehicle = None
            if device.vehicle_id:
                vehicle = Vehicle.objects.select_for_update().get(pk=device.vehicle_id)
                if (
                    vehicle.organization_id != current_period.organization_id
                    or vehicle.owner_user_id is not None
                ):
                    return Response(
                        {'branch_id': 'خودروی متصل باید متعلق به سازمان مشتری فعلی دستگاه باشد.'},
                        status=409,
                    )

            link = SubscriptionDevice.objects.filter(
                device_id=device.pk,
                subscription_id=current_period.subscription_id,
                assigned_at__lte=now,
                unassigned_at__isnull=True,
                start_date__lte=today,
                end_date__gte=today,
            ).select_related('subscription').order_by('-assigned_at', '-id').first()
            if link is None:
                return Response(
                    {'detail': 'اتصال فعال دستگاه به قرارداد پیدا نشد.'},
                    status=409,
                )

            assignment_end = None
            fallback_start = None
            if end_date is not None:
                if end_date < today:
                    return Response(
                        {'end_date': 'تاریخ پایان تخصیص نمی‌تواند در گذشته باشد.'},
                        status=400,
                    )
                latest_allowed_end = min(link.end_date, link.subscription.end_date)
                if end_date > latest_allowed_end:
                    return Response(
                        {'end_date': 'تاریخ پایان تخصیص نمی‌تواند بعد از پایان قرارداد یا تخصیص دستگاه باشد.'},
                        status=400,
                    )
                assignment_end = timezone.make_aware(
                    datetime.combine(end_date, datetime_time.max)
                )
                fallback_start = timezone.make_aware(
                    datetime.combine(end_date + timedelta(days=1), datetime_time.min)
                )

            DeviceCustomerAccessPeriod.objects.filter(
                pk=current_period.pk, ended_at__isnull=True
            ).update(ended_at=now)
            branch_period = DeviceCustomerAccessPeriod.objects.create(
                device=device,
                organization=current_period.organization,
                user=current_period.user,
                subscription=current_period.subscription,
                branch=branch,
                started_at=now,
                ended_at=assignment_end,
                reason='branch_assignment',
            )
            # Branch assignment changes operational location only. Legal
            # device ownership (Device.organization / owner_user) is untouched.
            # A device attached to a vehicle moves as one unit. Both rows
            # are locked in device -> vehicle order and updated in this transaction.
            if vehicle is not None:
                vehicle.branch = branch
                vehicle.save(update_fields=['branch', 'updated_at'])
            device.branch = branch
            device.save(update_fields=['branch', 'updated_at'])

            operation_description = (
                f'اختصاص دستگاه به شعبه «{branch.name}».'
            )
            operation = DeviceOperation.objects.create(
                operation_type='assign_branch',
                device=device,
                subscription=link.subscription,
                target_branch=branch,
                reason='other',
                description=operation_description,
                old_status=device.management_status,
                performed_by=user,
            )

            fallback_period = None
            if fallback_start is not None:
                fallback_period = DeviceCustomerAccessPeriod.objects.create(
                    device=device,
                    organization=current_period.organization,
                    user=current_period.user,
                    subscription=current_period.subscription,
                    branch=None,
                    started_at=fallback_start,
                    reason='branch_assignment_end',
                )

            record_device_lifecycle_event(
                device_operation=operation,
                device=device,
                event_type='assigned_to_branch',
                performed_by=user,
                subscription=link.subscription,
                organization=current_period.organization,
                user=current_period.user,
                vehicle=vehicle,
                branch=branch,
                reason='other',
                description=operation_description,
            )
            operation.new_status = device.management_status
            operation.save(update_fields=['new_status'])

        return Response({
            'device_id': device.pk,
            'branch_id': branch.pk,
            'access_period_id': branch_period.pk,
            'operation_id': operation.pk,
            'started_at': branch_period.started_at,
            'ended_at': branch_period.ended_at,
            'organization_access_resumes_at': (
                fallback_period.started_at if fallback_period else None
            ),
        }, status=201)

    @action(detail=True, methods=['post'], url_path='change-branch')
    def change_branch(self, request, pk=None):
        """Change or clear branch assignment only within the active customer organization."""
        from datetime import datetime
        from django.utils.dateparse import parse_date

        user = request.user
        if not (user.is_site_admin or (user.is_main_user and user.organization_id)):
            return Response(
                {'detail': 'فقط مدیر شرکت یا مدیر سایت می‌تواند تخصیص شعبه دستگاه را تغییر دهد.'},
                status=403,
            )

        if 'branch_id' not in request.data:
            return Response(
                {'branch_id': 'شناسه شعبه را ارسال کنید؛ برای خروج از شعبه مقدار null بفرستید.'},
                status=400,
            )
        raw_branch_id = request.data.get('branch_id')
        branch = None
        if raw_branch_id == '':
            raise ValidationError({'branch_id': 'برای خروج از شعبه فقط مقدار null معتبر است.'})
        if raw_branch_id is not None:
            branch_id = _validated_positive_database_id(raw_branch_id, 'branch_id')

        raw_end_date = request.data.get('end_date')
        end_date = None
        if raw_end_date not in (None, ''):
            end_date = parse_date(str(raw_end_date))
            if end_date is None:
                return Response(
                    {'end_date': 'تاریخ پایان باید با قالب YYYY-MM-DD ارسال شود.'},
                    status=400,
                )

        with transaction.atomic():
            visible_device = self.get_object()
            device = Device.objects.select_for_update().get(pk=visible_device.pk)
            if device.is_archived:
                return Response({'detail': 'دستگاه بایگانی‌شده قابل انتقال بین شعب نیست.'}, status=409)
            now = timezone.now()
            today = timezone.localdate(now)
            current_period = self._current_organization_branch_period(device, user, now)
            if (
                current_period is None
                or current_period.branch_id is None
                or current_period.subscription_id is None
            ):
                return Response(
                    {'detail': 'دستگاه در حال حاضر به شعبه‌ای تخصیص ندارد.'},
                    status=409,
                )
            if current_period.organization.status != 'active':
                return Response(
                    {'detail': 'سازمان غیرفعال است و امکان تغییر تخصیص شعبه وجود ندارد.'},
                    status=403,
                )

            if raw_branch_id is not None:
                branch = current_period.organization.branches.select_for_update().filter(
                    pk=branch_id, status='active'
                ).first()
                if branch is None:
                    return Response(
                        {'branch_id': 'شعبه فعال متعلق به سازمان مشتری دستگاه یافت نشد.'},
                        status=400,
                    )
                if branch.pk == current_period.branch_id:
                    return Response(
                        {'branch_id': 'شعبه مقصد با شعبه فعلی یکسان است.'},
                        status=400,
                    )

            vehicle = None
            if device.vehicle_id:
                vehicle = Vehicle.objects.select_for_update().get(pk=device.vehicle_id)
                if (
                    vehicle.organization_id != current_period.organization_id
                    or vehicle.owner_user_id is not None
                ):
                    return Response(
                        {'branch_id': 'خودروی متصل باید متعلق به سازمان مشتری فعلی دستگاه باشد.'},
                        status=409,
                    )

            link = SubscriptionDevice.objects.filter(
                device_id=device.pk,
                subscription_id=current_period.subscription_id,
                assigned_at__lte=now,
                unassigned_at__isnull=True,
                start_date__lte=today,
                end_date__gte=today,
            ).select_related('subscription').order_by('-assigned_at', '-id').first()
            if link is None:
                return Response(
                    {'detail': 'اتصال فعال دستگاه به قرارداد پیدا نشد.'},
                    status=409,
                )

            assignment_end_date = (
                end_date if end_date is not None
                else (
                    timezone.localtime(current_period.ended_at).date()
                    if current_period.ended_at is not None else None
                )
            )
            assignment_end = None
            fallback_start = None
            if branch is not None and assignment_end_date is not None:
                if assignment_end_date < today:
                    return Response(
                        {'end_date': 'تاریخ پایان تخصیص نمی‌تواند در گذشته باشد.'},
                        status=400,
                    )
                latest_allowed_end = min(link.end_date, link.subscription.end_date)
                if assignment_end_date > latest_allowed_end:
                    return Response(
                        {'end_date': 'تاریخ پایان تخصیص نمی‌تواند بعد از پایان قرارداد یا تخصیص دستگاه باشد.'},
                        status=400,
                    )
                from datetime import time as datetime_time, timedelta
                assignment_end = timezone.make_aware(
                    datetime.combine(assignment_end_date, datetime_time.max)
                )
                fallback_start = timezone.make_aware(
                    datetime.combine(assignment_end_date + timedelta(days=1), datetime_time.min)
                )

            from .lifecycle import record_device_lifecycle_event

            operation_description = str(request.data.get('description') or '').strip()
            if not operation_description:
                target_branch_name = branch.name if branch is not None else 'بدون شعبه'
                operation_description = (
                    f'انتقال دستگاه از شعبه «{current_period.branch.name}» '
                    f'به «{target_branch_name}».'
                )
            operation = DeviceOperation.objects.create(
                operation_type='transfer_branch' if branch is not None else 'release_branch',
                device=device,
                subscription=link.subscription,
                target_branch=branch,
                reason='other',
                description=operation_description,
                old_status=device.management_status,
                performed_by=user,
            )

            DeviceCustomerAccessPeriod.objects.filter(
                pk=current_period.pk,
            ).update(ended_at=now)
            DeviceCustomerAccessPeriod.objects.filter(
                device_id=device.pk,
                subscription_id=current_period.subscription_id,
                branch__isnull=True,
                reason='branch_assignment_end',
                ended_at__isnull=True,
                started_at__gt=now,
            ).update(ended_at=F('started_at'))

            new_period = DeviceCustomerAccessPeriod.objects.create(
                device=device,
                organization=current_period.organization,
                user=current_period.user,
                subscription=current_period.subscription,
                branch=branch,
                started_at=now,
                ended_at=assignment_end,
                reason='branch_changed' if branch is not None else 'branch_cleared',
            )
            # Move the attached vehicle and device together; the enclosing
            # transaction also protects the access-period history.
            if vehicle is not None:
                vehicle.branch = branch
                vehicle.save(update_fields=['branch', 'updated_at'])
            device.branch = branch
            device.save(update_fields=['branch', 'updated_at'])

            fallback_period = None
            if fallback_start is not None:
                fallback_period = DeviceCustomerAccessPeriod.objects.create(
                    device=device,
                    organization=current_period.organization,
                    user=current_period.user,
                    subscription=current_period.subscription,
                    branch=None,
                    started_at=fallback_start,
                    reason='branch_assignment_end',
                )

            if operation is not None:
                record_device_lifecycle_event(
                    device_operation=operation,
                    device=device,
                    event_type='transferred' if branch is not None else 'released_from_branch',
                    performed_by=user,
                    subscription=link.subscription,
                    organization=current_period.organization,
                    user=current_period.user,
                    vehicle=vehicle,
                    branch=branch,
                    reason='other',
                    description=operation_description,
                )
                operation.new_status = device.management_status
                operation.save(update_fields=['new_status'])

        return Response({
            'device_id': device.pk,
            'branch_id': branch.pk if branch else None,
            'operation_id': operation.pk,
            'access_period_id': new_period.pk,
            'started_at': new_period.started_at,
            'ended_at': new_period.ended_at,
            'organization_access_resumes_at': (
                fallback_period.started_at if fallback_period else None
            ),
        }, status=201)

    def get_permissions(self):
        if self.action in ['create', 'update', 'partial_update', 'archive', 'restore', 'destroy']:
            return [IsSiteAdmin()]
        return super().get_permissions()

    @action(detail=True, methods=['post'], url_path='archive')
    def archive(self, request, pk=None):
        instance = self.get_object()
        confirmed_imei = str(request.data.get('confirm_imei') or '').strip()
        if confirmed_imei != instance.imei:
            return Response({'detail': 'برای بایگانی دستگاه، IMEI را دقیقاً در confirm_imei ارسال کنید.'}, status=400)
        with transaction.atomic():
            instance = Device.objects.select_for_update().get(pk=instance.pk)
            if instance.is_archived:
                return Response({'detail': 'این دستگاه قبلاً بایگانی شده است.'}, status=409)
            has_open_contract_link = SubscriptionDevice.objects.filter(device=instance, unassigned_at__isnull=True).exists()
            has_open_access = DeviceCustomerAccessPeriod.objects.filter(device=instance, ended_at__isnull=True).exists()
            if (has_open_contract_link or has_open_access or instance.vehicle_id or instance.branch_id
                    or instance.current_holder_organization_id or instance.current_holder_user_id):
                return Response({'detail': 'ابتدا دستگاه را از قرارداد، خودرو، شعبه و تحویل‌گیرنده فعلی به‌صورت رسمی آزاد کنید؛ سپس امکان بایگانی وجود دارد.'}, status=409)
            instance.is_archived = True
            instance.archived_at = timezone.now()
            instance.archived_by = request.user
            instance.save(update_fields=['is_archived', 'archived_at', 'archived_by', 'updated_at'])
        return Response(self.get_serializer(instance).data)

    @action(detail=True, methods=['post'], url_path='restore')
    def restore(self, request, pk=None):
        instance = self.get_object()
        if not instance.is_archived:
            return Response({'detail': 'این دستگاه در وضعیت بایگانی نیست.'}, status=409)
        instance.is_archived = False
        instance.restored_at = timezone.now()
        instance.restored_by = request.user
        instance.save(update_fields=['is_archived', 'restored_at', 'restored_by', 'updated_at'])
        return Response(self.get_serializer(instance).data)

    def destroy(self, request, *args, **kwargs):
        return Response({'detail': 'حذف دائمی دستگاه مجاز نیست؛ از عملیات بایگانی استفاده کنید.'}, status=405)


class DriverViewSet(viewsets.ModelViewSet):
    queryset = Driver.objects.select_related('organization', 'branch').all()
    serializer_class = DriverSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ['first_name', 'last_name', 'mobile', 'personnel_code']
    ordering_fields = ['last_name', 'created_at']

    def get_permissions(self):
        if self.action in ['create', 'update', 'partial_update', 'destroy', 'archive']:
            return [IsMainUserOrSiteAdmin()]
        if self.action == 'restore':
            return [IsSiteAdmin()]
        return super().get_permissions()

    def get_queryset(self):
        user = self.request.user
        qs = Driver.objects.select_related('organization', 'branch')
        include_archived = (
            user.is_site_admin
            and self.action == 'list'
            and self.request.query_params.get('include_archived') in {'1', 'true', 'yes'}
        )
        if not include_archived and self.action != 'restore':
            qs = qs.filter(is_archived=False)
        if user.is_branch_manager and branch_manager_organization_id(user) is None:
            return qs.none()

        if user.is_site_admin:
            pass
        elif user.is_main_user and user.organization:
            qs = qs.filter(organization=user.organization)
        elif user.is_branch_manager and user.branch:
            qs = qs.filter(branch=user.branch, organization_id=user.branch.organization_id)
        else:
            qs = qs.none()

        if not user.is_site_admin:
            qs = qs.exclude(organization__status='archived')

        # Validate the optional branch identifier before passing it to the ORM.
        # Invalid values must return a controlled 400 response, not an uncaught
        # ValueError/TypeError from the database field conversion.
        raw_branch = self.request.query_params.get('branch')
        if raw_branch not in (None, ''):
            try:
                branch_id = int(raw_branch)
            except (TypeError, ValueError, OverflowError):
                raise ValidationError({
                    'branch': 'شناسه شعبه باید یک عدد صحیح مثبت باشد.'
                }) from None
            if branch_id <= 0 or branch_id > MAX_DATABASE_ID or str(branch_id) != str(raw_branch):
                raise ValidationError({
                    'branch': 'شناسه شعبه باید یک عدد صحیح مثبت باشد.'
                })
            qs = qs.filter(branch_id=branch_id)

        return qs


    @transaction.atomic
    def perform_create(self, serializer):
        user = self.request.user
        organization_id = (
            serializer.validated_data.get('organization').pk
            if user.is_site_admin and serializer.validated_data.get('organization')
            else user.organization_id
        )
        if not organization_id:
            raise ValidationError({
                'organization': 'برای ثبت راننده، انتخاب شرکت الزامی است.'
            })

        organization = Organization.objects.select_for_update().get(pk=organization_id)
        if organization.status != 'active':
            raise ValidationError({
                'organization': 'ثبت راننده فقط برای شرکت فعال امکان‌پذیر است.'
            })

        branch = serializer.validated_data.get('branch')
        if branch is not None:
            branch = Branch.objects.select_for_update().get(pk=branch.pk)
            if branch.organization_id != organization.pk:
                raise ValidationError({
                    'branch': 'شعبه انتخاب‌شده متعلق به شرکت انتخاب‌شده نیست.'
                })
            if branch.status != 'active':
                raise ValidationError({
                    'branch': 'راننده فقط به شعبه فعال قابل اتصال است.'
                })

        serializer.save(organization=organization, branch=branch)

    def perform_update(self, serializer):
        with transaction.atomic():
            driver = Driver.objects.select_for_update().get(pk=serializer.instance.pk)
            release_active_assignment = serializer.validated_data.pop(
                'release_active_assignment', False
            )
            target_branch = serializer.validated_data.get('branch', driver.branch)
            branch_changed = target_branch != driver.branch
            active_assignments = DriverVehicleAssignment.objects.filter(
                driver_id=driver.pk, ended_at__isnull=True
            )
            if branch_changed and active_assignments.exists():
                if not release_active_assignment:
                    assignment = active_assignments.select_related('vehicle').first()
                    raise ValidationError({
                        'branch': f'این راننده هنوز به خودروی «{assignment.vehicle.plate}» تخصیص دارد؛ ابتدا تخصیص را پایان دهید یا آزادسازی و انتقال را تأیید کنید.'
                    })
                _close_active_driver_vehicle_assignments(active_assignments)
            serializer.instance = driver
            serializer.save()

    def destroy(self, request, *args, **kwargs):
        return Response({'detail': 'حذف دائمی راننده مجاز نیست؛ از عملیات بایگانی استفاده کنید.'}, status=405)

    @action(detail=True, methods=['post'], url_path='archive')
    def archive(self, request, pk=None):
        with transaction.atomic():
            driver = self.get_object()
            driver = Driver.objects.select_for_update().get(pk=driver.pk)
            if driver.is_archived:
                return Response({'detail': 'این راننده قبلاً بایگانی شده است.'}, status=409)
            confirmation = str(request.data.get('confirm_name') or '').strip()
            full_name = f'{driver.first_name} {driver.last_name}'.strip()
            if confirmation != full_name:
                raise ValidationError({'confirm_name': 'نام واردشده با نام کامل راننده مطابقت ندارد.'})
            if DriverVehicleAssignment.objects.filter(driver_id=driver.pk, ended_at__isnull=True).exists():
                raise ValidationError({'detail': 'ابتدا تخصیص فعال راننده به خودرو را پایان دهید؛ سپس راننده قابل بایگانی است.'})
            driver.is_archived = True
            driver.archived_at = timezone.now()
            driver.archived_by = request.user
            driver.save(update_fields=['is_archived', 'archived_at', 'archived_by', 'updated_at'])
        return Response({'detail': 'راننده با موفقیت بایگانی شد.', 'id': driver.pk})

    @action(detail=True, methods=['post'], url_path='restore')
    def restore(self, request, pk=None):
        with transaction.atomic():
            driver = self.get_object()
            driver = Driver.objects.select_for_update().get(pk=driver.pk)
            if not driver.is_archived:
                return Response({'detail': 'این راننده بایگانی نشده است.'}, status=409)
            driver.is_archived = False
            driver.restored_at = timezone.now()
            driver.restored_by = request.user
            driver.save(update_fields=['is_archived', 'restored_at', 'restored_by', 'updated_at'])
        return Response({'detail': 'راننده با موفقیت از بایگانی خارج شد.', 'id': driver.pk})

class DriverVehicleAssignmentViewSet(viewsets.ModelViewSet):
    """تاریخچه و مدیریت تخصیص راننده به خودرو."""
    queryset = DriverVehicleAssignment.objects.select_related(
        'driver', 'driver__organization', 'driver__branch',
        'vehicle', 'vehicle__organization', 'vehicle__branch', 'branch',
    ).all()
    serializer_class = DriverVehicleAssignmentSerializer
    permission_classes = [IsAuthenticated]
    # Assignment rows are historical records; expose no hard-delete endpoint.
    http_method_names = ['get', 'post', 'put', 'patch', 'head', 'options']
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ['started_at', 'ended_at', 'created_at']

    def get_queryset(self):
        user = self.request.user
        qs = self.queryset
        if user.is_branch_manager and branch_manager_organization_id(user) is None:
            return qs.none()
        if user.is_site_admin:
            pass
        elif user.is_main_user and user.organization_id:
            qs = qs.filter(
                driver__organization_id=user.organization_id,
                vehicle__organization_id=user.organization_id,
            ).exclude(driver__organization__status='archived')
        elif user.is_branch_manager and user.branch_id:
            qs = qs.filter(
                driver__organization_id=user.branch.organization_id,
                vehicle__organization_id=user.branch.organization_id,
                branch_id=user.branch_id,
            ).exclude(driver__organization__status='archived')
        else:
            qs = qs.none()

        # Validate identifier filters before they reach the ORM so malformed
        # query parameters return HTTP 400 instead of an uncaught conversion error.
        for parameter, field in (
            ('driver', 'driver_id'),
            ('vehicle', 'vehicle_id'),
        ):
            raw_value = self.request.query_params.get(parameter)
            if raw_value in (None, ''):
                continue
            try:
                value = int(raw_value)
            except (TypeError, ValueError, OverflowError):
                raise ValidationError({
                    parameter: 'شناسه فیلتر باید یک عدد صحیح مثبت باشد.'
                }) from None
            if value <= 0 or value > MAX_DATABASE_ID or str(value) != str(raw_value):
                raise ValidationError({
                    parameter: 'شناسه فیلتر باید یک عدد صحیح مثبت باشد.'
                })
            qs = qs.filter(**{field: value})

        active = self.request.query_params.get('active')
        if active == 'true':
            qs = qs.filter(ended_at__isnull=True)

        return qs

    def get_permissions(self):
        if self.action in ['create', 'update', 'partial_update', 'destroy']:
            return [IsMainUserOrSiteAdmin()]
        return super().get_permissions()


    @staticmethod
    def _validate_assignment_conflicts(driver, vehicle, started_at, ended_at, exclude_pk=None):
        # Called only after locking the driver and vehicle rows. Every API writer
        # takes these same locks before this check, closing the validation race.
        overlaps = DriverVehicleAssignment.objects.all()
        if ended_at is not None:
            overlaps = overlaps.filter(started_at__lt=ended_at)
        overlaps = overlaps.filter(
            Q(ended_at__isnull=True) | Q(ended_at__gt=started_at)
        )
        if exclude_pk is not None:
            overlaps = overlaps.exclude(pk=exclude_pk)
        if overlaps.filter(driver=driver).exists():
            raise ValidationError({
                'driver': 'این راننده در بازه زمانی انتخاب‌شده به خودروی دیگری تخصیص دارد.'
            })
        if overlaps.filter(vehicle=vehicle).exists():
            raise ValidationError({
                'vehicle': 'این بازه زمانی با تخصیص دیگری به این خودرو تداخل دارد.'
            })

    def perform_create(self, serializer):
        driver = serializer.validated_data.get('driver')
        vehicle = serializer.validated_data.get('vehicle')
        if not self.request.user.is_site_admin and (
            (driver and driver.organization.status == 'archived')
            or (vehicle and vehicle.organization_id and vehicle.organization.status == 'archived')
        ):
            raise ValidationError('شرکت بایگانی شده و امکان ثبت تخصیص جدید ندارد.')
        with transaction.atomic():
            if driver is not None:
                driver = Driver.objects.select_for_update().get(pk=driver.pk)
                if driver.is_archived:
                    raise ValidationError({'driver': 'راننده بایگانی‌شده قابل تخصیص نیست.'})
            if vehicle is not None:
                vehicle = Vehicle.objects.select_for_update().get(pk=vehicle.pk)
                if vehicle.is_archived:
                    raise ValidationError({'vehicle': 'خودروی بایگانی‌شده قابل تخصیص راننده نیست.'})
            if not driver.branch_id or not vehicle.branch_id or driver.branch_id != vehicle.branch_id:
                raise ValidationError({'vehicle': 'ابتدا راننده و خودرو را به یک شعبه فعال مشترک متصل کنید؛ تخصیص بدون شعبه مشترک مجاز نیست.'})
            self._validate_assignment_conflicts(
                driver, vehicle,
                serializer.validated_data['started_at'],
                serializer.validated_data.get('ended_at'),
            )
            serializer.save()

    def perform_update(self, serializer):
        driver = serializer.validated_data.get('driver', serializer.instance.driver)
        vehicle = serializer.validated_data.get('vehicle', serializer.instance.vehicle)
        with transaction.atomic():
            if driver is not None:
                locked_driver = Driver.objects.select_for_update().get(pk=driver.pk)
                if locked_driver.is_archived:
                    raise ValidationError({'driver': 'راننده بایگانی‌شده قابل تخصیص نیست.'})
            if vehicle is not None:
                locked_vehicle = Vehicle.objects.select_for_update().get(pk=vehicle.pk)
                if locked_vehicle.is_archived:
                    raise ValidationError({'vehicle': 'خودروی بایگانی‌شده قابل تخصیص راننده نیست.'})
            self._validate_assignment_conflicts(
                driver, vehicle,
                serializer.instance.started_at,
                serializer.validated_data.get('ended_at', serializer.instance.ended_at),
                exclude_pk=serializer.instance.pk,
            )
            serializer.save()

class DeviceLifecycleEventViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """تاریخچه داخلی چرخه عمر دستگاه؛ فقط برای ادمین سایت."""
    queryset = DeviceLifecycleEvent.objects.select_related(
        'device', 'subscription', 'organization', 'user', 'vehicle', 'branch', 'performed_by'
    ).all()
    serializer_class = DeviceLifecycleEventSerializer
    permission_classes = [IsSiteAdmin]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ['event_date', 'created_at']

    def get_queryset(self):
        if not self.request.user.is_site_admin:
            return self.queryset.none()
        qs = self.queryset
        device_id = _validated_positive_database_id(
            self.request.query_params.get('device'), 'device'
        )
        if device_id is not None:
            qs = qs.filter(device_id=device_id)
        event_type = self.request.query_params.get('event_type')
        if event_type:
            qs = qs.filter(event_type=event_type)
        return qs

class DeviceReplacementRelationViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """تاریخچه فقط‌خواندنی روابط جایگزینی دستگاه‌ها."""
    queryset = DeviceReplacementRelation.objects.select_related(
        'source_device', 'replacement_device', 'returned_by'
    ).all()
    serializer_class = DeviceReplacementRelationSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ['replacement_date', 'created_at']

    def get_queryset(self):
        user = self.request.user
        qs = self.queryset
        if user.is_site_admin:
            pass
        elif user.is_branch_manager and user.branch_id:
            organization_id = branch_manager_organization_id(user)
            if organization_id is None:
                return qs.none()
            now = timezone.now()
            authorized_device_ids = active_customer_access_periods(
                organization_id=organization_id,
                branch_id=user.branch_id,
                now=now,
            ).values_list('device_id', flat=True)
            # Both sides must be currently accessible; otherwise a relation
            # could reveal the IMEI of a device no longer assigned to this branch.
            qs = qs.filter(
                source_device_id__in=authorized_device_ids,
                replacement_device_id__in=authorized_device_ids,
            )
        elif user.is_main_user and user.organization_id:
            now = timezone.now()
            authorized_device_ids = active_customer_access_periods(
                organization_id=user.organization_id, now=now
            ).values_list('device_id', flat=True)
            qs = qs.filter(
                source_device_id__in=authorized_device_ids,
                replacement_device_id__in=authorized_device_ids,
            )
        elif user.is_personal_user:
            now = timezone.now()
            authorized_device_ids = active_personal_contract_links(
                user_id=user.pk, now=now
            ).values_list('device_id', flat=True)
            qs = qs.filter(
                source_device_id__in=authorized_device_ids,
                replacement_device_id__in=authorized_device_ids,
            )
        else:
            qs = qs.none()
        device_id = _validated_positive_database_id(
            self.request.query_params.get('device'), 'device'
        )
        if device_id is not None:
            qs = qs.filter(source_device_id=device_id) | qs.filter(replacement_device_id=device_id)
        return qs.distinct()



class DeviceOperationViewSet(viewsets.ModelViewSet):
    """عملیات واقعی و سوابق داخلی دستگاه؛ فقط برای ادمین سایت."""
    queryset = DeviceOperation.objects.select_related(
        'device', 'replacement_device', 'subscription', 'target_subscription',
        'target_organization', 'target_user', 'target_branch', 'target_vehicle', 'performed_by'
    ).all()
    serializer_class = DeviceOperationSerializer
    permission_classes = [IsSiteAdmin]
    http_method_names = ['get', 'post', 'head', 'options']

    def get_object(self):
        lookup_url_kwarg = self.lookup_url_kwarg or self.lookup_field
        self.kwargs[lookup_url_kwarg] = _validated_positive_database_id(
            self.kwargs.get(lookup_url_kwarg), 'id'
        )
        return super().get_object()

    def get_queryset(self):
        if not self.request.user.is_site_admin:
            return self.queryset.none()
        qs = self.queryset
        device_id = _validated_positive_database_id(
            self.request.query_params.get('device'), 'device'
        )
        if device_id is not None:
            qs = qs.filter(device_id=device_id) | qs.filter(replacement_device_id=device_id)
        return qs.distinct()


class DeviceOwnershipHistoryViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """سوابق مالکیت قانونی دستگاه؛ فقط‌خواندنی و محدود به مدیر کل سایت."""
    serializer_class = DeviceOwnershipHistorySerializer
    permission_classes = [IsSiteAdmin]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ['started_at', 'ended_at', 'created_at']

    def get_queryset(self):
        if not self.request.user.is_site_admin:
            return DeviceOwnershipHistory.objects.none()
        queryset = DeviceOwnershipHistory.objects.select_related(
            'device', 'organization', 'owner_user'
        ).all()
        device_id = _validated_positive_database_id(
            self.request.query_params.get('device'), 'device'
        )
        if device_id is not None:
            queryset = queryset.filter(device_id=device_id)
        return queryset


class DeviceCustomerAccessPeriodViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    """سوابق دسترسی مشتری به دستگاه؛ فقط‌خواندنی و محدود به مدیر کل سایت."""
    serializer_class = DeviceCustomerAccessPeriodSerializer
    permission_classes = [IsSiteAdmin]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ['started_at', 'ended_at', 'created_at']

    def get_queryset(self):
        if not self.request.user.is_site_admin:
            return DeviceCustomerAccessPeriod.objects.none()
        queryset = DeviceCustomerAccessPeriod.objects.select_related(
            'device', 'organization', 'user', 'subscription', 'branch'
        ).all()
        device_id = _validated_positive_database_id(
            self.request.query_params.get('device'), 'device'
        )
        if device_id is not None:
            queryset = queryset.filter(device_id=device_id)
        return queryset
