from django.db.models import Exists, F, OuterRef, Q, Subquery
from django.utils import timezone

from .models import DeviceCustomerAccessPeriod


def branch_manager_organization_id(user):
    """Return the branch tenant only when it agrees with the user's direct tenant.

    Legacy branch managers may have no organization_id; their active branch
    remains authoritative in that case. A conflicting non-null organization
    is an invalid account binding and must never be overridden by the branch FK.
    Deactivating a branch immediately revokes the manager's tenant access across
    every API that relies on this shared resolver.
    """
    if not user or not getattr(user, 'is_branch_manager', False) or not user.branch_id:
        return None
    branch = user.branch
    branch_organization_id = branch.organization_id
    if branch.status != 'active':
        return None
    if user.organization_id and user.organization_id != branch_organization_id:
        return None
    return branch_organization_id


def active_subscription_links(*, now=None):
    """Return each device's latest started assignment when its contract is valid."""
    from organizations.models import SubscriptionDevice

    now = now or timezone.now()
    today = timezone.localdate(now)
    latest_link_id = SubscriptionDevice.objects.filter(
        device_id=OuterRef('device_id'),
        assigned_at__lte=now,
    ).order_by('-assigned_at', '-id').values('pk')[:1]

    return SubscriptionDevice.objects.filter(
        pk=Subquery(latest_link_id),
        subscription__status='active',
        subscription__start_date__lte=today,
        subscription__end_date__gte=today,
        assigned_at__lte=now,
        unassigned_at__isnull=True,
        start_date__lte=today,
        end_date__gte=today,
    ).select_related('subscription')


def active_personal_contract_links(*, user_id, now=None):
    """Return the latest started assignment when it is valid for this user.

    A newer started assignment supersedes older rows even when its contract
    is suspended, expired, or belongs to another customer. Future assignments
    do not supersede the current assignment before assigned_at.
    """
    return active_subscription_links(now=now).filter(
        subscription__user_id=user_id,
        subscription__customer_type='personal',
    )


def active_customer_access_periods(*, organization_id=None, user_id=None, branch_id=None, now=None):
    """Return access periods backed by a currently valid contract-device assignment.

    A customer access row is not sufficient by itself: its contract must belong
    to the same customer, be active today, and still contain an active link to
    the same device. The access period itself must also be open and in range.
    """
    if bool(organization_id) == bool(user_id):
        return DeviceCustomerAccessPeriod.objects.none()

    now = now or timezone.now()
    today = timezone.localdate(now)

    # A device can have only one current customer/branch assignment.
    # If legacy data contains overlapping open periods, only the latest
    # started period may authorize access; an invalid newer period must not
    # reactivate an older customer's stale access row.
    latest_period_id = DeviceCustomerAccessPeriod.objects.filter(
        device_id=OuterRef('device_id'),
        started_at__lte=now,
    ).order_by('-started_at', '-id').values('pk')[:1]

    from organizations.models import SubscriptionDevice

    latest_link_id = SubscriptionDevice.objects.filter(
        device_id=OuterRef('device_id'),
        assigned_at__lte=now,
    ).order_by('-assigned_at', '-id').values('pk')[:1]

    # Keep every link predicate on one exact SubscriptionDevice row.
    # Filtering the reverse relation in separate queryset.filter() calls can
    # create independent joins, allowing a closed latest link and an older
    # open link on the same contract to satisfy different parts of the query.
    valid_latest_link = SubscriptionDevice.objects.filter(
        device_id=OuterRef('device_id'),
        subscription_id=OuterRef('subscription_id'),
        pk=Subquery(latest_link_id),
        assigned_at__lte=now,
        unassigned_at__isnull=True,
        start_date__lte=today,
        end_date__gte=today,
    )

    periods = DeviceCustomerAccessPeriod.objects.filter(
        pk=Subquery(latest_period_id),
        started_at__lte=now,
    ).filter(
        Q(ended_at__isnull=True) | Q(ended_at__gte=now),
        subscription__status='active',
        subscription__start_date__lte=today,
        subscription__end_date__gte=today,
    ).filter(
        Exists(valid_latest_link)
    )

    if organization_id:
        periods = periods.filter(
            organization_id=organization_id,
            subscription__organization_id=organization_id,
            subscription__organization__status='active',
            subscription__customer_type='organization',
        )
    else:
        periods = periods.filter(
            user_id=user_id,
            subscription__user_id=user_id,
            subscription__customer_type='personal',
        )

    if branch_id is not None:
        # A branch manager's authority ends immediately when their branch is
        # deactivated, even if legacy access-period rows remain open.
        periods = periods.filter(branch_id=branch_id, branch__status='active')

    return periods


def authorized_devices_for_user(user, *, now=None):
    """Return the device queryset currently authorized for a customer account."""
    from .models import Device

    if not user or not getattr(user, 'is_authenticated', False):
        return Device.objects.none()
    if getattr(user, 'is_site_admin', False):
        return Device.objects.all()

    now = now or timezone.now()
    if getattr(user, 'is_personal_user', False):
        device_ids = active_personal_contract_links(
            user_id=user.pk, now=now
        ).values_list('device_id', flat=True)
    elif getattr(user, 'is_main_user', False) and user.organization_id:
        device_ids = active_customer_access_periods(
            organization_id=user.organization_id, now=now
        ).values_list('device_id', flat=True)
    elif getattr(user, 'is_branch_manager', False) and user.branch_id:
        organization_id = branch_manager_organization_id(user)
        if organization_id is None:
            return Device.objects.none()
        device_ids = active_customer_access_periods(
            organization_id=organization_id,
            branch_id=user.branch_id,
            now=now,
        ).values_list('device_id', flat=True)
    else:
        return Device.objects.none()


    return Device.objects.filter(pk__in=device_ids)


def map_matching_authorized_devices_for_user(user, *, now=None):
    """Return only devices whose current customer has explicitly enabled matching.

    Site admins may view all devices, but matching still follows each device's
    current customer permission. Organization permissions are inherited by
    every eligible user in that organization, including branch managers.
    """
    from organizations.models import Organization
    from .models import Device

    if not user or not getattr(user, 'is_authenticated', False):
        return Device.objects.none()

    now = now or timezone.now()
    authorized = authorized_devices_for_user(user, now=now)

    if getattr(user, 'is_site_admin', False):
        eligible_links = active_subscription_links(now=now).filter(
            Q(
                subscription__customer_type='organization',
                subscription__organization__status='active',
                subscription__organization__map_matching_enabled=True,
            )
            | Q(
                subscription__customer_type='personal',
                subscription__user__map_matching_enabled=True,
                subscription__user__is_active=True,
                subscription__user__archived_at__isnull=True,
            )
        )
        return authorized.filter(pk__in=eligible_links.values('device_id'))

    if getattr(user, 'is_personal_user', False):
        return authorized if user.map_matching_enabled else Device.objects.none()

    organization_id = None
    if getattr(user, 'is_main_user', False):
        organization_id = user.organization_id
    elif getattr(user, 'is_branch_manager', False):
        organization_id = branch_manager_organization_id(user)

    if not organization_id or not Organization.objects.filter(
        pk=organization_id,
        status='active',
        map_matching_enabled=True,
    ).exists():
        return Device.objects.none()

    return authorized
