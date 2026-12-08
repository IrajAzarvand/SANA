from collections.abc import Mapping

from rest_framework import serializers, status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from rest_framework.throttling import ScopedRateThrottle
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, inline_serializer
from django.db.models import Count, Exists, OuterRef, Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from datetime import timedelta

from accounts.models import User
from organizations.models import Organization, Branch, Subscription, SubscriptionDevice
from fleet.models import Vehicle, Device, Driver, DeviceCustomerAccessPeriod
from fleet.customer_access import (
    active_customer_access_periods,
    active_personal_contract_links,
    branch_manager_organization_id,
)
from fleet.traccar_api import TraccarAPIError, traccar_current_positions, traccar_devices
from .models import SiteSettings


_TRACCAR_SNAPSHOT_UNSET = object()


class DashboardStatsView(APIView):
    """آمار داشبورد بر اساس نقش کاربر"""
    permission_classes = [IsAuthenticated]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'dashboard_stats'

    @extend_schema(responses={200: OpenApiTypes.OBJECT})
    def get(self, request):
        user = request.user
        today = timezone.localdate()
        thirty_days_later = today + timedelta(days=30)

        # ادمین کل سایت
        if user.is_site_admin:
            # قراردادهای نزدیک به انقضا
            expiring_soon = Subscription.objects.filter(
                status='active',
                end_date__gte=today,
                end_date__lte=thirty_days_later,
            ).count()

            # قراردادهای منقضی شده ولی هنوز status=active
            expired = Subscription.objects.filter(
                status='active',
                end_date__lt=today,
            ).count()

            return Response({
                'companies': Organization.objects.count(),
                'vehicles': Vehicle.objects.count(),
                'devices': Device.objects.count(),
                'drivers': Driver.objects.count(),
                'users': User.objects.count(),
                'branches': Branch.objects.count(),
                'subscriptions_total': Subscription.objects.count(),
                'subscriptions_active': Subscription.objects.filter(status='active').count(),
                'subscriptions_expiring_soon': expiring_soon,
                'subscriptions_expired': expired,
                'devices_by_status': self.get_devices_by_status(None),
                'vehicles_by_status': self.get_vehicles_by_status(None),
            })

        # مدیر شرکت
        if user.is_main_user and user.organization_id:
            org = user.organization_id
            subscriptions = Subscription.objects.filter(organization_id=org)
            now = timezone.now()
            organization_access_periods = list(
                active_customer_access_periods(
                    organization_id=org, now=now
                ).select_related('branch')
            )
            organization_device_ids = {period.device_id for period in organization_access_periods}
            organization_devices = list(
                Device.objects.filter(
                    pk__in=organization_device_ids,
                    is_archived=False,
                ).only('id', 'imei')
            )
            gps_snapshot = self.get_traccar_snapshot() if organization_devices else None
            gps_status = self.get_personal_gps_status(
                organization_devices, traccar_snapshot=gps_snapshot
            )
            devices_by_branch = {}
            for period in organization_access_periods:
                if period.branch_id:
                    devices_by_branch.setdefault(period.branch_id, set()).add(period.device_id)

            devices_by_id = {device.pk: device for device in organization_devices}
            branches = list(
                Branch.objects.filter(organization_id=org).order_by('name', 'id')
            )
            branch_ids = [branch.pk for branch in branches]
            branch_vehicle_counts = {
                item['branch_id']: item['count']
                for item in Vehicle.objects.filter(
                    organization_id=org,
                    branch_id__in=branch_ids,
                    is_archived=False,
                ).values('branch_id').annotate(count=Count('id'))
            }
            branch_driver_counts = {
                item['branch_id']: item['count']
                for item in Driver.objects.filter(
                    organization_id=org,
                    branch_id__in=branch_ids,
                    is_archived=False,
                ).values('branch_id').annotate(count=Count('id'))
            }
            authorized_branch_vehicle_devices = active_customer_access_periods(
                organization_id=org, now=now
            ).filter(
                branch_id=OuterRef('branch_id'),
                device__vehicle_id=OuterRef('pk'),
                device__is_archived=False,
            )
            branch_vehicle_status_counts = {
                branch_id: {'with_device': 0, 'without_device': 0}
                for branch_id in branch_ids
            }
            for item in (
                Vehicle.objects.filter(
                    organization_id=org,
                    branch_id__in=branch_ids,
                    is_archived=False,
                )
                .annotate(
                    has_authorized_device=Exists(authorized_branch_vehicle_devices)
                )
                .values('branch_id', 'has_authorized_device')
                .annotate(count=Count('id'))
            ):
                key = 'with_device' if item['has_authorized_device'] else 'without_device'
                branch_vehicle_status_counts[item['branch_id']][key] = item['count']

            branch_performance = []
            for branch in branches:
                branch_device_ids = devices_by_branch.get(branch.pk, set())
                branch_devices = [
                    devices_by_id[device_id]
                    for device_id in branch_device_ids
                    if device_id in devices_by_id
                ]
                branch_performance.append({
                    'id': branch.pk,
                    'name': branch.name,
                    'code': branch.code,
                    'status': branch.status,
                    'vehicles': branch_vehicle_counts.get(branch.pk, 0),
                    'drivers': branch_driver_counts.get(branch.pk, 0),
                    'devices': len(branch_devices),
                    'gps_status': self.get_personal_gps_status(
                        branch_devices, traccar_snapshot=gps_snapshot
                    ),
                    'vehicles_by_status': branch_vehicle_status_counts[branch.pk],
                })
            active_sub = subscriptions.filter(
                status='active',
                start_date__lte=today,
                end_date__gte=today,
            ).order_by('-end_date').first()

            return Response({
                'vehicles': Vehicle.objects.filter(organization_id=org, is_archived=False).count(),
                'devices': len(organization_devices),
                'drivers': Driver.objects.filter(organization_id=org, is_archived=False).count(),
                'users': User.objects.filter(
                    (
                        Q(organization_id=org)
                        & (Q(branch__isnull=True) | Q(branch__organization_id=org))
                    )
                    | Q(organization__isnull=True, branch__organization_id=org)
                ).distinct().count(),
                'branches': Branch.objects.filter(organization_id=org).count(),
                'subscriptions_total': subscriptions.count(),
                'subscriptions_active': subscriptions.filter(status='active').count(),
                'subscriptions_expiring_soon': subscriptions.filter(
                    status='active',
                    end_date__gte=today,
                    end_date__lte=thirty_days_later,
                ).count(),
                'current_subscription': {
                    'contract_number': active_sub.contract_number,
                    'end_date': active_sub.end_date,
                    'days_until_expiry': active_sub.days_until_expiry,
                    'is_expiring_soon': active_sub.is_expiring_soon,
                } if active_sub else None,
                'gps_status': gps_status,
                'vehicles_by_status': self.get_vehicles_by_status(org),
                'branch_performance': branch_performance,
            })

        # مدیر شعبه
        if user.is_branch_manager and user.branch_id:
            # A branch is authoritative only when it agrees with the account's
            # direct organization binding (or the account is a legacy null-org manager).
            branch_organization_id = branch_manager_organization_id(user)
            if branch_organization_id is None:
                return Response({
                    'vehicles': 0,
                    'devices': 0,
                    'drivers': 0,
                    'current_subscription': None,
                    'gps_status': self.get_personal_gps_status([]),
                    'vehicles_by_status': {
                        'with_device': 0,
                        'without_device': 0,
                    },
                })

            branch = user.branch
            now = timezone.now()
            subscriptions = Subscription.objects.none()
            branch_devices = list(
                Device.objects.filter(
                    pk__in=active_customer_access_periods(
                        organization_id=branch_organization_id,
                        branch_id=branch.pk,
                        now=now,
                    ).values('device_id'),
                    is_archived=False,
                ).only('id', 'imei')
            )
            gps_status = self.get_personal_gps_status(branch_devices)
            active_sub = subscriptions.filter(
                status='active',
                start_date__lte=today,
                end_date__gte=today,
            ).order_by('-end_date').first()

            return Response({
                'vehicles': Vehicle.objects.filter(branch_id=branch.id, organization_id=branch_organization_id, is_archived=False).count(),
                'devices': len(branch_devices),
                'drivers': Driver.objects.filter(branch_id=branch.id, organization_id=branch_organization_id, is_archived=False).count(),
                'current_subscription': {
                    'contract_number': active_sub.contract_number,
                    'end_date': active_sub.end_date,
                    'days_until_expiry': active_sub.days_until_expiry,
                    'is_expiring_soon': active_sub.is_expiring_soon,
                } if active_sub else None,
                'gps_status': gps_status,
                'vehicles_by_status': self.get_vehicles_by_status(branch=branch),
            })

        # مشتری شخصی
        if user.is_personal_user:
            now = timezone.now()
            active_access = active_customer_access_periods(
                user_id=user.pk, now=now
            ).filter(device=OuterRef('pk'))
            active_contract_link = active_personal_contract_links(
                user_id=user.pk, now=now
            ).filter(device=OuterRef('pk'))
            personal_devices = Device.objects.filter(
                Q(Exists(active_access)) | Q(Exists(active_contract_link)),
                is_archived=False,
            )
            subscriptions = Subscription.objects.filter(user=user)
            active_sub = subscriptions.filter(
                status='active',
                start_date__lte=today,
                end_date__gte=today,
            ).order_by('-end_date').first()

            personal_device_list = list(personal_devices.only('id', 'imei'))
            gps_status = self.get_personal_gps_status(personal_device_list)

            return Response({
                'vehicles': Vehicle.objects.filter(owner_user=user, is_archived=False).count(),
                'devices': len(personal_device_list),
                'subscriptions_total': subscriptions.count(),
                'current_subscription': {
                    'id': active_sub.id,
                    'contract_number': active_sub.contract_number,
                    'end_date': active_sub.end_date,
                    'days_until_expiry': active_sub.days_until_expiry,
                    'is_expiring_soon': active_sub.is_expiring_soon,
                } if active_sub else None,
                'gps_status': gps_status,
                'vehicles_by_status': self.get_vehicles_by_status(owner=user),
            })

        return Response({
            'vehicles': 0,
            'devices': 0,
        })

    @staticmethod
    def get_traccar_snapshot():
        """Fetch Traccar's shared live snapshot once for a dashboard response."""
        try:
            return traccar_devices(), traccar_current_positions()
        except TraccarAPIError:
            return None

    @staticmethod
    def get_personal_gps_status(devices, traccar_snapshot=_TRACCAR_SNAPSHOT_UNSET):
        """Summarize live GPS connectivity for only the customer's authorized devices."""
        total = len(devices)
        unavailable = {
            'available': False,
            'total': total,
            'online': None,
            'offline': None,
            'moving': None,
            'stopped': None,
            'last_position_at': None,
            'last_position_age_seconds': None,
        }
        if not total:
            return {
                **unavailable,
                'available': True,
                'online': 0,
                'offline': 0,
                'moving': 0,
                'stopped': 0,
                'last_position_at': None,
                'last_position_age_seconds': None,
            }

        if traccar_snapshot is _TRACCAR_SNAPSHOT_UNSET:
            traccar_snapshot = DashboardStatsView.get_traccar_snapshot()
        if traccar_snapshot is None:
            return unavailable
        traccar_device_list, positions = traccar_snapshot

        authorized_by_imei = {str(device.imei).strip(): device for device in devices}
        traccar_by_id = {}
        for item in traccar_device_list:
            try:
                traccar_id = int(item['id'])
            except (KeyError, TypeError, ValueError):
                continue
            imei = str(item.get('uniqueId') or '').strip()
            if imei in authorized_by_imei:
                traccar_by_id[traccar_id] = item

        now = timezone.now()
        position_by_device = {}
        for position in positions:
            try:
                traccar_id = int(position['deviceId'])
            except (KeyError, TypeError, ValueError):
                continue
            if traccar_id not in traccar_by_id:
                continue
            received_at = parse_datetime(str(position.get('serverTime') or ''))
            if received_at is None:
                continue
            if timezone.is_naive(received_at):
                received_at = timezone.make_aware(received_at)
            if received_at > now:
                continue
            previous = position_by_device.get(traccar_id)
            if previous is None or received_at > previous[0]:
                position_by_device[traccar_id] = (received_at, position)

        online = moving = stopped = 0
        for traccar_id, traccar_device in traccar_by_id.items():
            current = position_by_device.get(traccar_id)
            if (
                str(traccar_device.get('status') or '').lower() != 'online'
                or current is None
                or not 0 <= (now - current[0]).total_seconds() <= 300
            ):
                continue

            online += 1
            position = current[1]
            attributes = position.get('attributes') if isinstance(position.get('attributes'), dict) else {}
            try:
                speed_kmh = float(position.get('speed') or 0) * 1.852
            except (TypeError, ValueError):
                speed_kmh = 0
            if attributes.get('motion') is True or speed_kmh >= 3:
                moving += 1
            else:
                stopped += 1

        last_position_at = max(
            (
                received_at
                for received_at, _position in position_by_device.values()
                if received_at <= now
            ),
            default=None,
        )
        last_position_age_seconds = (
            max(0.0, (now - last_position_at).total_seconds())
            if last_position_at is not None
            else None
        )
        return {
            'available': True,
            'total': total,
            'online': online,
            'offline': total - online,
            'moving': moving,
            'stopped': stopped,
            'last_position_at': last_position_at,
            'last_position_age_seconds': last_position_age_seconds,
        }

    def get_devices_by_status(self, org=None, branch=None, owner=None, access_user=None):
        qs = Device.objects.all()
        if org:
            qs = qs.filter(organization_id=org)
        if branch:
            qs = qs.filter(branch_id=branch, organization_id=branch.organization_id)
        if owner:
            qs = qs.filter(owner_user=owner)
        if org or branch or owner or access_user:
            qs = qs.filter(is_archived=False)
        if access_user:
            now = timezone.now()
            today = timezone.localdate()
            active_access = active_customer_access_periods(
                user_id=access_user.pk, now=now
            ).filter(device=OuterRef('pk'))
            active_contract_link = active_personal_contract_links(
                user_id=access_user.pk, now=now
            ).filter(device=OuterRef('pk'))
            qs = qs.filter(
                Q(Exists(active_access)) | Q(Exists(active_contract_link))
            )

        result = qs.values('management_status').annotate(count=Count('id'))
        return {item['management_status']: item['count'] for item in result}

    def get_vehicles_by_status(self, org=None, branch=None, owner=None):
        qs = Vehicle.objects.all()
        if org:
            qs = qs.filter(organization_id=org)
        if branch:
            qs = qs.filter(branch_id=branch.pk, organization_id=branch.organization_id)
        if owner:
            qs = qs.filter(owner_user=owner)

        if org or branch or owner:
            qs = qs.filter(is_archived=False)

        if org or branch:
            organization_id = org or branch.organization_id
            now = timezone.now()
            authorized_vehicle_devices = active_customer_access_periods(
                organization_id=organization_id,
                branch_id=branch.pk if branch else None,
                now=now,
            ).filter(device__vehicle_id=OuterRef('pk'), device__is_archived=False)
            qs = qs.annotate(
                has_authorized_device=Exists(authorized_vehicle_devices)
            )
            return {
                'with_device': qs.filter(has_authorized_device=True).count(),
                'without_device': qs.filter(has_authorized_device=False).count(),
            }

        if owner:
            now = timezone.now()
            authorized_vehicle_devices = active_personal_contract_links(
                user_id=owner.pk, now=now
            ).filter(device__vehicle_id=OuterRef('pk'), device__is_archived=False)
            qs = qs.annotate(
                has_authorized_device=Exists(authorized_vehicle_devices)
            )
            return {
                'with_device': qs.filter(has_authorized_device=True).count(),
                'without_device': qs.filter(has_authorized_device=False).count(),
            }

        result = {
            'with_device': qs.filter(devices__isnull=False).distinct().count(),
            'without_device': qs.filter(devices__isnull=True).count(),
        }
        return result


class SiteSettingsView(APIView):
    """خواندن تنظیمات برای کاربران واردشده؛ ویرایش فقط توسط ادمین کل سایت."""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        summary='دریافت تنظیمات سامانه',
        description='این مسیر برای همه کاربران واردشده قابل خواندن است.',
        responses={
            200: inline_serializer(
                name='SiteSettingsResponse',
                fields={
                    'map_provider': serializers.ChoiceField(
                        choices=SiteSettings.MAP_PROVIDER_CHOICES, read_only=True
                    ),
                    'map_refresh_interval_seconds': serializers.IntegerField(read_only=True),
                    'updated_at': serializers.DateTimeField(read_only=True),
                },
            ),
        },
    )
    def get(self, request):
        settings, _ = SiteSettings.objects.get_or_create(pk=1)
        return Response(self.serialize(settings))

    @extend_schema(
        summary='ویرایش تنظیمات سامانه',
        description=(
            'فقط مدیر سایت مجاز به ویرایش است. حداقل یکی از فیلدها باید ارسال شود؛ '
            'map_refresh_interval_seconds عدد صحیح بین ۵ تا ۳۰۰ است.'
        ),
        request=inline_serializer(
            name='SiteSettingsPatchRequest',
            fields={
                'map_provider': serializers.ChoiceField(
                    choices=SiteSettings.MAP_PROVIDER_CHOICES, required=False
                ),
                'map_refresh_interval_seconds': serializers.IntegerField(
                    min_value=5, max_value=300, required=False
                ),
            },
        ),
        responses={
            200: inline_serializer(
                name='SiteSettingsPatchResponse',
                fields={
                    'map_provider': serializers.ChoiceField(
                        choices=SiteSettings.MAP_PROVIDER_CHOICES, read_only=True
                    ),
                    'map_refresh_interval_seconds': serializers.IntegerField(read_only=True),
                    'updated_at': serializers.DateTimeField(read_only=True),
                },
            ),
            400: OpenApiTypes.OBJECT,
            403: OpenApiTypes.OBJECT,
        },
    )
    def patch(self, request):
        if not request.user.is_site_admin:
            return Response(
                {'detail': 'فقط ادمین کل سایت اجازه تغییر تنظیمات سامانه را دارد.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        data = request.data
        if not isinstance(data, Mapping):
            return Response(
                {'detail': 'بدنه درخواست باید یک شیء JSON باشد.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        allowed_fields = {'map_provider', 'map_refresh_interval_seconds'}
        unknown_fields = set(data.keys()) - allowed_fields
        if unknown_fields:
            return Response(
                {'detail': 'فیلدهای ارسال‌شده پشتیبانی نمی‌شوند.', 'fields': sorted(unknown_fields)},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not data:
            return Response(
                {'detail': 'حداقل یک تنظیم باید ارسال شود.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        updates = {}
        if 'map_provider' in data:
            provider = data['map_provider']
            valid_providers = {value for value, _ in SiteSettings.MAP_PROVIDER_CHOICES}
            if not isinstance(provider, str) or provider not in valid_providers:
                return Response(
                    {'map_provider': ['ارائه‌دهنده نقشه معتبر نیست.']},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            updates['map_provider'] = provider

        if 'map_refresh_interval_seconds' in data:
            interval = data['map_refresh_interval_seconds']
            if type(interval) is not int:
                return Response(
                    {'map_refresh_interval_seconds': ['مقدار باید عدد صحیح برحسب ثانیه باشد.']},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if not 5 <= interval <= 300:
                return Response(
                    {'map_refresh_interval_seconds': ['بازه مجاز بین ۵ تا ۳۰۰ ثانیه است.']},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            updates['map_refresh_interval_seconds'] = interval

        settings, _ = SiteSettings.objects.get_or_create(pk=1)
        for field, value in updates.items():
            setattr(settings, field, value)
        settings.save()
        return Response(self.serialize(settings))

    @staticmethod
    def serialize(settings):
        return {
            'map_provider': settings.map_provider,
            'map_refresh_interval_seconds': settings.map_refresh_interval_seconds,
            'updated_at': settings.updated_at,
        }
