from django.db import transaction
from django.db.models import Q
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .models import Device, Vehicle, DeviceOperation, DeviceReplacementRelation, DeviceLifecycleEvent, DeviceOwnershipHistory, DeviceCustomerAccessPeriod
from .lifecycle import record_device_lifecycle_event
from organizations.models import Branch, SubscriptionDevice


_CUSTOMER_UNSET = object()

# Keep customer transfers aligned with the statuses rejected by contract assignment.
_TRANSFER_BLOCKED_DEVICE_STATUSES = {
    'faulty', 'in_repair', 'ready', 'lost', 'stolen', 'unusable', 'disposed',
}

def _ensure_vehicle_available(
    vehicle,
    *,
    excluding_device_ids=(),
    field='target_vehicle',
    message='خودروی مقصد در حال حاضر دستگاه دیگری دارد.',
):
    """Reject an occupied vehicle; callers must hold its row lock first."""
    if vehicle is None:
        return
    if vehicle.is_archived:
        raise ValidationError({field: 'خودروی بایگانی‌شده قابل تخصیص دستگاه نیست.'})
    occupied = Device.objects.filter(vehicle_id=vehicle.pk)
    if excluding_device_ids:
        occupied = occupied.exclude(pk__in=excluding_device_ids)
    if occupied.exists():
        raise ValidationError({field: message})


def _customer_kwargs(device=None, organization=_CUSTOMER_UNSET, user=_CUSTOMER_UNSET):
    if organization is _CUSTOMER_UNSET:
        organization = device.organization if device else None
    if user is _CUSTOMER_UNSET:
        user = device.owner_user if device else None
    if organization:
        return {'organization': organization, 'user': None}
    if user:
        return {'organization': None, 'user': user}
    return {'organization': None, 'user': None}


def _validate_current_contract_for_reassignment(device, subscription, active_link):
    """Require the device's current, effective contract before branch/vehicle moves."""
    today = timezone.localdate()
    if (
        subscription is None
        or active_link is None
        or active_link.subscription_id != subscription.pk
        or active_link.unassigned_at is not None
        or active_link.start_date > today
        or active_link.end_date < today
        or subscription.status != 'active'
        or subscription.start_date > today
        or subscription.end_date < today
    ):
        raise ValidationError({
            'subscription': 'انتقال شعبه یا خودرو فقط با قرارداد فعال و معتبر فعلی دستگاه مجاز است.'
        })

    holder_organization_id = (
        device.current_holder_organization_id
        if device.current_holder_organization_id is not None
        else device.organization_id
    )
    holder_user_id = (
        device.current_holder_user_id
        if device.current_holder_user_id is not None
        else device.owner_user_id
    )
    if subscription.customer_type == 'organization':
        if (
            subscription.organization_id is None
            or subscription.user_id is not None
            or subscription.organization_id != holder_organization_id
            or holder_user_id is not None
        ):
            raise ValidationError({
                'subscription': 'قرارداد فعال دستگاه با مشتری سازمانی فعلی مطابقت ندارد.'
            })
    elif subscription.customer_type == 'personal':
        if (
            subscription.user_id is None
            or subscription.organization_id is not None
            or subscription.user_id != holder_user_id
            or holder_organization_id is not None
        ):
            raise ValidationError({
                'subscription': 'قرارداد فعال دستگاه با مشتری شخصی فعلی مطابقت ندارد.'
            })
    else:
        raise ValidationError({'subscription': 'نوع قرارداد فعلی دستگاه معتبر نیست.'})


def _current_customer(device, subscription=None):
    """Resolve the contract customer/current holder without confusing legal ownership."""
    if subscription is not None:
        if subscription.customer_type == 'organization':
            return {'organization': subscription.organization, 'user': None}
        if subscription.customer_type == 'personal':
            return {'organization': None, 'user': subscription.user}
    if device.current_holder_organization_id is not None or device.current_holder_user_id is not None:
        return {
            'organization': device.current_holder_organization,
            'user': device.current_holder_user,
        }
    return {'organization': device.organization, 'user': device.owner_user}


def _validate_transfer_target(*, organization, user, branch=None, vehicle=None, subscription=None):
    today = timezone.localdate()
    if subscription is None:
        raise ValidationError({'target_subscription': 'انتخاب قرارداد فعال مقصد برای انتقال دستگاه الزامی است.'})
    if (
        subscription.status != 'active'
        or subscription.start_date > today
        or subscription.end_date < today
    ):
        raise ValidationError({'target_subscription': 'قرارداد مقصد باید در حال حاضر فعال و در بازه اعتبار باشد.'})

    if bool(organization) == bool(user):
        raise ValidationError({
            'target_organization': 'باید دقیقاً یک مشتری سازمانی یا شخصی برای انتقال انتخاب شود.'
        })

    if organization:
        if organization.status != 'active':
            raise ValidationError({'target_organization': 'سازمان مقصد باید فعال باشد.'})
        if branch and (
            branch.organization_id != organization.id
            or branch.status != 'active'
        ):
            raise ValidationError({'target_branch': 'شعبه مقصد باید فعال و متعلق به سازمان مشتری مقصد باشد.'})
        if vehicle and (
            vehicle.organization_id != organization.id
            or vehicle.owner_user_id is not None
            or (vehicle.branch_id and vehicle.branch.status != 'active')
            or vehicle.branch_id != getattr(branch, 'pk', None)
        ):
            raise ValidationError({'target_vehicle': 'خودروی مقصد متعلق به سازمان یا شعبه انتخاب‌شده نیست.'})
        if subscription and (
            subscription.customer_type != 'organization'
            or subscription.organization_id != organization.id
            or subscription.user_id is not None
            or subscription.status != 'active'
            or subscription.end_date < timezone.localdate()
        ):
            raise ValidationError({'target_subscription': 'قرارداد مقصد باید فعال و متعلق به سازمان انتخاب‌شده باشد.'})
    else:
        if not user.is_active or not user.is_personal_user:
            raise ValidationError({
                'target_user': 'انتقال شخصی فقط به حساب دارای نقش مشتری شخصی فعال مجاز است.'
            })
        if branch:
            raise ValidationError({'target_branch': 'مشتری شخصی نمی‌تواند شعبه سازمانی داشته باشد.'})
        if vehicle and (
            vehicle.owner_user_id != user.id
            or vehicle.organization_id is not None
            or vehicle.branch_id is not None
        ):
            raise ValidationError({'target_vehicle': 'خودروی مقصد متعلق به کاربر شخصی انتخاب‌شده نیست.'})
        if subscription and (
            subscription.customer_type != 'personal'
            or subscription.user_id != user.id
            or subscription.organization_id is not None
            or subscription.status != 'active'
            or subscription.end_date < timezone.localdate()
        ):
            raise ValidationError({'target_subscription': 'قرارداد مقصد باید فعال و متعلق به کاربر شخصی انتخاب‌شده باشد.'})


def _validate_device_customer_assignment(device, subscription):
    """Validate a warehouse device against the exact contract customer and its current holder."""
    if device.is_archived:
        raise ValidationError({'device': 'دستگاه بایگانی‌شده قابل تخصیص نیست؛ ابتدا آن را بازگردانی کنید.'})
    if device.management_status in _TRANSFER_BLOCKED_DEVICE_STATUSES:
        raise ValidationError({
            'device': 'دستگاه در وضعیت فعلی قابل اتصال به قرارداد نیست؛ ابتدا وضعیت عملیاتی آن را تعیین تکلیف کنید.'
        })

    # A future-dated active contract may receive its device assignment now.
    # The access-period query still blocks customer visibility until the legal
    # contract and device start dates are reached.
    if subscription.status != 'active' or subscription.end_date < timezone.localdate():
        raise ValidationError({'subscription': 'اتصال دستگاه به قرارداد غیرفعال یا منقضی مجاز نیست.'})

    if subscription.customer_type == 'organization':
        if (
            not subscription.organization_id
            or subscription.user_id is not None
            or subscription.organization.status != 'active'
        ):
            raise ValidationError({
                'subscription': 'قرارداد سازمانی باید به سازمان فعال و معتبر تعلق داشته باشد.'
            })
        target_organization_id = subscription.organization_id
        target_user_id = None
    elif subscription.customer_type == 'personal':
        if (
            not subscription.user_id
            or not subscription.user.is_active
            or not subscription.user.is_personal_user
            or subscription.organization_id is not None
        ):
            raise ValidationError({
                'subscription': 'مشتری قرارداد شخصی باید حساب فعال با نقش مشتری شخصی باشد.'
            })
        target_organization_id = None
        target_user_id = subscription.user_id
    else:
        raise ValidationError({'subscription': 'نوع مشتری قرارداد نامعتبر است.'})

    if target_organization_id is not None:
        if device.branch_id and (
            device.branch.organization_id != target_organization_id
            or device.branch.status != 'active'
        ):
            raise ValidationError({
                'device': 'شعبه فعلی دستگاه باید فعال و متعلق به سازمان قرارداد باشد.'
            })
        if device.vehicle_id and (
            device.vehicle.organization_id != target_organization_id
            or device.vehicle.owner_user_id is not None
            or (
                device.branch_id is not None
                and device.vehicle.branch_id != device.branch_id
            )
            or (
                device.vehicle.branch_id is not None
                and device.vehicle.branch.organization_id != target_organization_id
            )
        ):
            raise ValidationError({
                'device': 'خودروی متصل به دستگاه باید متعلق به سازمان قرارداد باشد و در صورت تخصیص شعبه، با شعبه دستگاه سازگار باشد.'
            })
    else:
        if device.branch_id:
            raise ValidationError({
                'device': 'دستگاه مشتری شخصی نمی‌تواند به شعبه سازمانی متصل باشد.'
            })
        if device.vehicle_id and (
            device.vehicle.owner_user_id != target_user_id
            or device.vehicle.organization_id is not None
            or device.vehicle.branch_id is not None
        ):
            raise ValidationError({
                'device': 'خودروی متصل به دستگاه باید متعلق به همان مشتری شخصی باشد.'
            })

    current_organization_id = device.current_holder_organization_id
    current_user_id = device.current_holder_user_id
    if (
        (current_organization_id is not None or current_user_id is not None)
        and (
            current_organization_id != target_organization_id
            or current_user_id != target_user_id
        )
    ):
        raise ValidationError({
            'device': 'دستگاه در حال حاضر به مشتری دیگری تحویل شده است؛ ابتدا انتقال رسمی مشتری را انجام دهید.'
        })


def _close_customer_access(device, when=None):
    when = when or timezone.now()
    latest_open_start = DeviceCustomerAccessPeriod.objects.filter(
        device=device,
        ended_at__isnull=True,
    ).order_by('-started_at', '-id').values_list('started_at', flat=True).first()
    if latest_open_start and when < latest_open_start:
        # Clock adjustments or legacy future-dated rows must never create
        # a negative access interval.
        when = latest_open_start
    DeviceCustomerAccessPeriod.objects.filter(device=device, ended_at__isnull=True).update(ended_at=when)


def _open_customer_access(device, subscription=None, branch=None, organization=_CUSTOMER_UNSET, user=_CUSTOMER_UNSET, started_at=None, reason=''):
    # A contract is the authority for customer identity. Legal ownership must
    # never be substituted for the customer who receives the service.
    if subscription is not None:
        if organization is _CUSTOMER_UNSET:
            organization = subscription.organization
        if user is _CUSTOMER_UNSET:
            user = subscription.user
    else:
        if organization is _CUSTOMER_UNSET:
            organization = device.current_holder_organization or device.organization
        if user is _CUSTOMER_UNSET:
            user = device.current_holder_user or device.owner_user
    customer = _customer_kwargs(device, organization, user)
    if not customer['organization'] and not customer['user']:
        _close_customer_access(device, started_at or timezone.now())
        return None

    close_time = started_at or timezone.now()
    if subscription is None:
        # A customer relationship without a contract must never open an access
        # period. Close any previous period so stale rows cannot linger.
        _close_customer_access(device, close_time)
        return None

    current_link = subscription.subscription_devices.filter(
        device=device,
        unassigned_at__isnull=True,
    ).order_by('-assigned_at', '-id').first()
    today = timezone.localdate()
    if (
        current_link is None
        or current_link.unassigned_at is not None
        or current_link.end_date < today
        or subscription.status != 'active'
        or subscription.end_date < today
    ):
        _close_customer_access(device, close_time)
        return None
    close_time = max(close_time, current_link.assigned_at)

    if customer['organization']:
        if (
            subscription.customer_type != 'organization'
            or subscription.organization_id != customer['organization'].pk
        ):
            raise ValidationError({
                'target_subscription': 'قرارداد باید متعلق به همان سازمان مقصد باشد.'
            })
        if branch and branch.organization_id != customer['organization'].pk:
            raise ValidationError({
                'target_branch': 'شعبه انتخاب‌شده متعلق به سازمان قرارداد نیست.'
            })
    elif customer['user']:
        if (
            subscription.customer_type != 'personal'
            or subscription.user_id != customer['user'].pk
        ):
            raise ValidationError({
                'target_subscription': 'قرارداد باید متعلق به همان مشتری شخصی باشد.'
            })

    open_periods = list(
        DeviceCustomerAccessPeriod.objects.filter(
            device=device, ended_at__isnull=True
        ).order_by('-started_at', '-id')
    )
    current = open_periods[0] if open_periods else None
    if current:
        same_customer = (
            current.organization_id == getattr(customer['organization'], 'id', None)
            and current.user_id == getattr(customer['user'], 'id', None)
        )
        same_subscription = current.subscription_id == subscription.pk
        same_branch = current.branch_id == getattr(branch, 'pk', None)
        same_assignment = current_link.assigned_at <= current.started_at

        # A new contract, assignment, or branch starts a new access period,
        # even when the legal customer remains unchanged. Never rewrite history.
        if same_customer and same_subscription and same_branch and same_assignment:
            # Collapse duplicate open rows from legacy data while retaining
            # the newest valid period for the same customer/contract/branch.
            stale_period_ids = [period.pk for period in open_periods[1:]]
            if stale_period_ids:
                for stale_period in open_periods[1:]:
                    DeviceCustomerAccessPeriod.objects.filter(
                        pk=stale_period.pk,
                        ended_at__isnull=True,
                    ).update(ended_at=max(close_time, stale_period.started_at))
            return current

        close_time = max(close_time, current.started_at)
        _close_customer_access(device, close_time)

    return DeviceCustomerAccessPeriod.objects.create(
        device=device,
        subscription=subscription,
        branch=branch,
        started_at=close_time,
        reason=reason,
        **customer,
    )


def _close_ownership(device, when=None):
    when = when or timezone.now()
    latest_open_start = DeviceOwnershipHistory.objects.filter(
        device=device,
        ended_at__isnull=True,
    ).order_by('-started_at', '-id').values_list('started_at', flat=True).first()
    if latest_open_start and when < latest_open_start:
        when = latest_open_start
    DeviceOwnershipHistory.objects.filter(device=device, ended_at__isnull=True).update(ended_at=when)


def _open_ownership(device, organization=_CUSTOMER_UNSET, user=_CUSTOMER_UNSET, started_at=None, reason=''):
    # Ownership history records legal ownership only, never the contract customer.
    if organization is _CUSTOMER_UNSET and user is _CUSTOMER_UNSET:
        organization = device.organization
        user = device.owner_user
    customer = _customer_kwargs(device, organization, user)
    if not customer['organization'] and not customer['user']:
        return None
    current = DeviceOwnershipHistory.objects.filter(device=device, ended_at__isnull=True).order_by('-started_at', '-id').first()
    same_customer = current and current.organization_id == getattr(customer['organization'], 'id', None) and current.owner_user_id == getattr(customer['user'], 'id', None)
    if same_customer:
        return current
    ownership_started_at = started_at or timezone.now()
    if current:
        ownership_started_at = max(ownership_started_at, current.started_at)
        _close_ownership(device, ownership_started_at)
    ownership_customer = {
        'organization': customer['organization'],
        'owner_user': customer['user'],
    }
    return DeviceOwnershipHistory.objects.create(
        device=device,
        started_at=ownership_started_at,
        reason=reason,
        **ownership_customer,
    )


def _close_active_link(device, operation, when=None):
    when = when or timezone.now()
    links = device.subscription_links.filter(
        unassigned_at__isnull=True
    ).select_related('subscription').order_by('-assigned_at', '-id')
    link = links.first()
    if link:
        # Legacy data may contain more than one open contract link for the
        # same device. A customer transfer/removal must close every one of
        # them, otherwise an old customer could retain device access.
        SubscriptionDevice.objects.filter(
            device=device,
            unassigned_at__isnull=True,
        ).update(unassigned_at=when)
    return link


def _replacement_assignment_window(source_device, subscription, replacement_date):
    """Use the replaced device's contract window for its replacement link."""
    source_link = source_device.subscription_links.filter(
        subscription=subscription,
        unassigned_at__isnull=True,
    ).order_by('-assigned_at', '-id').first()
    if source_link is None:
        raise ValidationError({
            'subscription': 'برای جایگزینی قراردادی، اتصال فعال دستگاه اصلی به همین قرارداد الزامی است.'
        })

    replacement_start_date = timezone.localdate(replacement_date)
    if replacement_start_date < source_link.start_date or replacement_start_date > source_link.end_date:
        raise ValidationError({
            'replacement_device': 'تاریخ جایگزینی باید داخل بازه اتصال دستگاه اصلی باشد.'
        })
    return source_link, replacement_start_date, source_link.end_date


def _add_to_subscription(device, subscription, operation, start_date=None, end_date=None):
    if not subscription:
        raise ValidationError({'target_subscription': 'انتخاب قرارداد مقصد الزامی است'})

    # Re-read and lock the contract while the enclosing device operation is
    # atomic. This prevents a concurrent suspend/cancel from racing assignment.
    subscription = subscription.__class__.objects.select_for_update(
        of=('self',)
    ).get(pk=subscription.pk)
    if subscription.status != 'active' or subscription.end_date < timezone.localdate():
        raise ValidationError({'target_subscription': 'افزودن دستگاه به قرارداد غیرفعال یا منقضی مجاز نیست.'})

    start_date = start_date or subscription.start_date
    end_date = end_date or subscription.end_date
    if start_date < subscription.start_date or end_date > subscription.end_date or start_date > end_date:
        raise ValidationError({'target_subscription': 'بازه اتصال دستگاه باید کاملاً داخل بازه قرارداد باشد.'})

    try:
        _validate_device_customer_assignment(device, subscription)
        return SubscriptionDevice.objects.create(
            subscription=subscription,
            device=device,
            start_date=start_date,
            end_date=end_date,
        )
    except DjangoValidationError as exc:
        raise ValidationError({'device': exc.messages}) from exc


@transaction.atomic
@transaction.atomic
def execute_device_operation(
    *,
    device,
    operation_type,
    performed_by,
    replacement_device=None,
    replaced_vehicle_device=None,
    vehicle_assignment=False,
    strict_vehicle_branch=False,
    subscription=None,
    target_subscription=None,
    target_organization=None,
    target_user=None,
    target_branch=None,
    target_vehicle=None,
    replacement_type='',
    reason='',
    description='',
):
    # Every operation that needs more than one device row must acquire
    # locks in ascending primary-key order. Otherwise opposing source/replacement
    # requests can deadlock before their business validation rejects one side.
    requested_device_ids = {device.pk}
    if replacement_device:
        requested_device_ids.add(replacement_device.pk)
    if replaced_vehicle_device:
        requested_device_ids.add(replaced_vehicle_device.pk)
    locked_devices = {
        locked.pk: locked
        for locked in Device.objects.select_for_update()
        .filter(pk__in=requested_device_ids)
        .order_by('pk')
    }
    device = locked_devices[device.pk]
    if device.is_archived:
        raise ValidationError({'device': 'برای اجرای عملیات، ابتدا دستگاه را از بایگانی خارج کنید.'})
    if replacement_device:
        replacement_device = locked_devices[replacement_device.pk]
        if replacement_device.is_archived:
            raise ValidationError({'replacement_device': 'دستگاه جایگزین بایگانی شده و قابل استفاده نیست.'})
    if replaced_vehicle_device:
        replaced_vehicle_device = locked_devices.get(replaced_vehicle_device.pk)
        if replaced_vehicle_device is None:
            raise ValidationError({'replaced_device_id': 'دستگاه فعلی خودرو دیگر در دسترس نیست؛ فهرست را تازه‌سازی کنید.'})
        if replaced_vehicle_device.is_archived:
            raise ValidationError({'replaced_device_id': 'دستگاه فعلی خودرو بایگانی شده و قابل جایگزینی نیست.'})
        if replaced_vehicle_device.pk == device.pk:
            raise ValidationError({'device_id': 'دستگاه جدید نمی‌تواند همان دستگاه فعلی باشد.'})

    # Serialize every installation against other operations targeting the same
    # vehicle. Device-row locks alone cannot prevent two different devices
    # from concurrently claiming one vehicle.
    previous_event_vehicle_id = None
    pending_replacement_relation = None
    if operation_type == 'return_replacement':
        if replacement_device is None:
            raise ValidationError({'replacement_device': 'دستگاه جایگزین موقت را مشخص کنید.'})
        pending_relations = list(DeviceReplacementRelation.objects.select_for_update().filter(
            source_device_id=device.pk,
            replacement_type='temporary_repair',
            returned_at__isnull=True,
        ).order_by('-replacement_date', '-id'))
        if len(pending_relations) != 1:
            raise ValidationError({
                'replacement_device': 'برای دستگاه اصلی باید دقیقاً یک جایگزینی موقتِ باز وجود داشته باشد؛ سوابق نیازمند بررسی دستی است.'
            })
        pending_replacement_relation = pending_relations[0]
        if pending_replacement_relation.replacement_device_id != replacement_device.pk:
            raise ValidationError({
                'replacement_device': 'دستگاه انتخاب‌شده با جایگزینی موقتِ باز دستگاه اصلی مطابقت ندارد.'
            })
        previous_event_vehicle_id = DeviceLifecycleEvent.objects.filter(
            device_id=device.pk,
            event_type='sent_to_repair',
        ).order_by('-event_date', '-id').values_list('vehicle_id', flat=True).first()
    elif operation_type in {'temporary_replacement', 'permanent_replacement'}:
        previous_event_vehicle_id = DeviceLifecycleEvent.objects.filter(
            device_id=device.pk,
            event_type__in=['sent_to_repair', 'lost', 'stolen'],
        ).order_by('-event_date', '-id').values_list('vehicle_id', flat=True).first()

    vehicle_ids_to_lock = {
        vehicle_id for vehicle_id in (
            device.vehicle_id,
            replacement_device.vehicle_id if replacement_device else None,
            replaced_vehicle_device.vehicle_id if replaced_vehicle_device else None,
            target_vehicle.pk if target_vehicle else None,
            previous_event_vehicle_id,
        ) if vehicle_id is not None
    }
    locked_vehicles = {
        vehicle.pk: vehicle
        for vehicle in Vehicle.objects.select_for_update()
        .filter(pk__in=vehicle_ids_to_lock)
        .order_by('pk')
    }
    if target_vehicle is not None:
        target_vehicle = locked_vehicles.get(target_vehicle.pk)
        if target_vehicle is None:
            raise ValidationError({'target_vehicle': 'خودروی مقصد دیگر در دسترس نیست؛ دوباره تلاش کنید.'})

    if target_branch is not None:
        target_branch = Branch.objects.select_for_update().filter(pk=target_branch.pk).first()
        if target_branch is None:
            raise ValidationError({'target_branch': 'شعبه مقصد دیگر در دسترس نیست؛ دوباره تلاش کنید.'})

    active_link = device.subscription_links.filter(
        unassigned_at__isnull=True
    ).select_related('subscription').order_by('-assigned_at', '-id').first()
    subscription = subscription or (active_link.subscription if active_link else None)

    if replacement_device and replacement_device.pk == device.pk:
        raise ValidationError({'replacement_device': 'دستگاه جایگزین نمی‌تواند همان دستگاه قبلی باشد.'})

    old_status = device.management_status
    if operation_type != 'return_replacement' and (
        DeviceReplacementRelation.objects.filter(
            source_device=device,
            replacement_type='temporary_repair',
            returned_at__isnull=True,
        ).exists()
        or DeviceReplacementRelation.objects.filter(
            replacement_device=device,
            replacement_type='temporary_repair',
            returned_at__isnull=True,
        ).exists()
    ):
        raise ValidationError({
            'device': 'تا زمان تکمیل چرخه جایگزینی موقت، عملیات دیگری روی دستگاه‌های این رابطه مجاز نیست.'
        })
    if operation_type == 'transfer_customer' and old_status in _TRANSFER_BLOCKED_DEVICE_STATUSES:
        raise ValidationError({
            'device': 'دستگاه با وضعیت عملیاتی فعلی قابل انتقال به مشتری دیگر نیست؛ ابتدا وضعیت آن را تعیین تکلیف کنید.'
        })

    if device.organization_id or device.owner_user_id:
        _open_ownership(device, reason='customer_assignment')
        if active_link and operation_type != 'return_replacement':
            _open_customer_access(device, subscription=active_link.subscription, branch=device.branch, reason='existing_relationship')

    operation = DeviceOperation.objects.create(
        operation_type=operation_type,
        device=device,
        replacement_device=replacement_device,
        subscription=subscription,
        target_subscription=target_subscription,
        target_organization=target_organization,
        target_user=target_user,
        target_branch=target_branch,
        target_vehicle=target_vehicle,
        replacement_type=replacement_type,
        reason=reason,
        description=description,
        old_status=old_status,
        performed_by=performed_by,
    )

    if operation_type == 'return_for_repair':
        if replacement_device:
            if replacement_type not in {'temporary_repair', 'permanent_replacement'}:
                raise ValidationError({'replacement_type': 'نوع جایگزینی را مشخص کنید'})
            if replacement_device.active_subscription_link:
                raise ValidationError({'replacement_device': 'دستگاه جایگزین در قرارداد دیگری فعال است.'})
            if replacement_device.management_status != 'warehouse' or not replacement_device.is_in_warehouse:
                raise ValidationError({'replacement_device': 'دستگاه جایگزین باید در انبار آزاد سانا باشد.'})

            old_vehicle = device.vehicle
            _ensure_vehicle_available(old_vehicle, excluding_device_ids=(device.pk, replacement_device.pk))
            old_branch = device.branch
            customer = _current_customer(device, subscription)
            old_org = customer['organization']
            old_user = customer['user']
            legal_owner_org = device.organization
            legal_owner_user = device.owner_user

            replacement_date = timezone.now()
            source_link = None
            replacement_start_date = replacement_end_date = None
            if subscription:
                source_link, replacement_start_date, replacement_end_date = (
                    _replacement_assignment_window(device, subscription, replacement_date)
                )

            if replacement_type == 'permanent_replacement':
                _close_active_link(device, operation)
                _close_ownership(device, replacement_date)
                device.organization = None
                device.owner_user = None

            DeviceReplacementRelation.objects.create(
                source_device=device,
                replacement_device=replacement_device,
                replacement_type=replacement_type,
                replacement_date=replacement_date,
                description=description,
            )

            # Close customer access for both replacement types. A temporary
            # loan keeps legal ownership on the source; a permanent swap moves it.
            _close_customer_access(device, replacement_date)
            device.vehicle = None
            device.branch = None
            device.current_holder_organization = None
            device.current_holder_user = None
            device.management_status = 'in_repair'
            device.save()

            replacement_device.management_status = 'installed'
            replacement_device.vehicle = old_vehicle
            replacement_device.branch = old_branch
            replacement_device.current_holder_organization = old_org
            replacement_device.current_holder_user = old_user
            if replacement_type == 'permanent_replacement':
                replacement_device.organization = legal_owner_org
                replacement_device.owner_user = legal_owner_user
            replacement_device.save()

            if replacement_type == 'permanent_replacement':
                _open_ownership(
                    replacement_device,
                    organization=legal_owner_org,
                    user=legal_owner_user,
                    started_at=replacement_date,
                    reason='permanent_replacement',
                )
            if subscription:
                _add_to_subscription(
                    replacement_device,
                    subscription,
                    operation,
                    start_date=replacement_start_date,
                    end_date=replacement_end_date,
                )
                _open_customer_access(replacement_device, subscription=subscription, branch=old_branch, organization=old_org, user=old_user, reason='replacement')

            record_device_lifecycle_event(
                device_operation=operation,
                device=device,
                event_type='sent_to_repair',
                performed_by=performed_by,
                subscription=subscription,
                organization=old_org,
                user=old_user,
                vehicle=old_vehicle,
                branch=old_branch,
                reason=reason or 'repair',
                description=description or 'دستگاه برای تعمیر به سانا بازگردانده شد.',
            )
            record_device_lifecycle_event(
                device_operation=operation,
                device=replacement_device,
                event_type='assigned_to_contract',
                performed_by=performed_by,
                subscription=subscription,
                organization=old_org,
                user=old_user,
                vehicle=replacement_device.vehicle,
                branch=replacement_device.branch,
                reason='replacement',
                description=f'به عنوان جایگزین دستگاه {device.imei} به قرارداد متصل شد.',
            )
        else:
            customer = _current_customer(device, subscription)
            old_org = customer['organization']
            old_user = customer['user']
            old_vehicle = device.vehicle
            old_branch = device.branch

            _close_customer_access(device)
            device.vehicle = None
            device.branch = None
            device.current_holder_organization = None
            device.current_holder_user = None
            device.management_status = 'in_repair'
            device.save()

            record_device_lifecycle_event(
                device_operation=operation,
                device=device,
                event_type='sent_to_repair',
                performed_by=performed_by,
                subscription=subscription,
                organization=old_org,
                user=old_user,
                vehicle=old_vehicle,
                branch=old_branch,
                reason=reason or 'repair',
                description=description or 'دستگاه برای تعمیر به سانا بازگردانده شد.',
            )

    elif operation_type in {'temporary_replacement', 'permanent_replacement'}:
        if device.management_status not in {'faulty', 'in_repair', 'lost', 'stolen'}:
            raise ValidationError({
                'device': 'فقط دستگاه خراب، گمشده یا سرقت‌شده می‌تواند بعداً جایگزین دریافت کند.'
            })
        if not replacement_device:
            raise ValidationError({'replacement_device': 'دستگاه جایگزین را انتخاب کنید.'})
        if replacement_type not in {'temporary_repair', 'permanent_replacement'}:
            raise ValidationError({'replacement_type': 'نوع جایگزینی را مشخص کنید.'})
        expected_type = 'temporary_repair' if operation_type == 'temporary_replacement' else 'permanent_replacement'
        if replacement_type != expected_type:
            raise ValidationError({'replacement_type': 'نوع جایگزینی با عملیات انتخاب‌شده هماهنگ نیست.'})
        if replacement_device.active_subscription_link or not replacement_device.is_in_warehouse:
            raise ValidationError({'replacement_device': 'دستگاه جایگزین باید در انبار آزاد سانا باشد.'})

        previous_event = DeviceLifecycleEvent.objects.filter(
            device=device,
            event_type__in=['sent_to_repair', 'lost', 'stolen'],
        ).order_by('-event_date', '-id').first()
        # A faulty device may not have a prior lifecycle event. In that case,
        # its current vehicle/branch are the source for the replacement. When an
        # event exists, its historical snapshot remains authoritative.
        previous_vehicle = previous_event.vehicle if previous_event else device.vehicle
        previous_branch = previous_event.branch if previous_event else device.branch
        _ensure_vehicle_available(previous_vehicle, excluding_device_ids=(device.pk, replacement_device.pk))
        customer = _current_customer(device, subscription)
        customer_org = customer['organization']
        customer_user = customer['user']
        legal_owner_org = device.organization
        legal_owner_user = device.owner_user

        replacement_date = timezone.now()
        source_event_type = (
            'sent_to_repair'
            if device.management_status in {'faulty', 'in_repair'}
            else 'replaced'
        )
        source_link = None
        replacement_start_date = replacement_end_date = None
        if subscription:
            source_link, replacement_start_date, replacement_end_date = (
                _replacement_assignment_window(device, subscription, replacement_date)
            )

        _close_customer_access(device, replacement_date)
        # The source unit leaves the customer's active installation. Keep legal
        # ownership for a temporary loan, but transfer it on a permanent swap.
        device.vehicle = None
        device.branch = None
        device.current_holder_organization = None
        device.current_holder_user = None
        if source_event_type == 'sent_to_repair':
            device.management_status = 'in_repair'
        if replacement_type == 'permanent_replacement':
            # Compute the replacement window before closing the original link.
            _close_active_link(device, operation)
            _close_ownership(device, replacement_date)
            device.organization = None
            device.owner_user = None
        device.save(update_fields=[
            'vehicle', 'branch', 'current_holder_organization', 'current_holder_user',
            'management_status', 'organization', 'owner_user', 'updated_at',
        ])

        DeviceReplacementRelation.objects.create(
            source_device=device,
            replacement_device=replacement_device,
            replacement_type=replacement_type,
            replacement_date=replacement_date,
            description=description or 'جایگزینی دستگاه در ادامه عملیات قبلی.',
        )

        replacement_device.management_status = 'installed'
        replacement_device.vehicle = previous_vehicle
        replacement_device.branch = previous_branch
        replacement_device.current_holder_organization = customer_org
        replacement_device.current_holder_user = customer_user
        if replacement_type == 'permanent_replacement':
            replacement_device.organization = legal_owner_org
            replacement_device.owner_user = legal_owner_user
        replacement_device.save()

        if replacement_type == 'permanent_replacement':
            _open_ownership(
                replacement_device,
                organization=legal_owner_org,
                user=legal_owner_user,
                started_at=replacement_date,
                reason='permanent_replacement',
            )

        if subscription:
            _add_to_subscription(
                replacement_device,
                subscription,
                operation,
                start_date=replacement_start_date,
                end_date=replacement_end_date,
            )
            _open_customer_access(
                replacement_device,
                subscription=subscription,
                branch=previous_branch,
                organization=customer_org,
                user=customer_user,
                reason='replacement',
            )

        record_device_lifecycle_event(
            device_operation=operation,
            device=device,
            event_type=source_event_type,
            performed_by=performed_by,
            subscription=subscription,
            organization=customer_org,
            user=customer_user,
            vehicle=previous_vehicle,
            branch=previous_branch,
            reason='replacement',
            description=f'دستگاه {device.imei} در جریان جایگزینی از خودرو و دسترسی مشتری خارج شد.',
        )
        record_device_lifecycle_event(
            device_operation=operation,
            device=replacement_device,
            event_type='assigned_to_contract',
            performed_by=performed_by,
            subscription=subscription,
            organization=customer_org,
            user=customer_user,
            vehicle=previous_vehicle,
            branch=previous_branch,
            reason='replacement',
            description=f'به عنوان جایگزین دستگاه {device.imei} به قرارداد متصل شد.',
        )

    elif operation_type == 'lost':
        if replacement_device:
            if replacement_type not in {'temporary_repair', 'permanent_replacement'}:
                raise ValidationError({'replacement_type': 'نوع جایگزینی را مشخص کنید'})
            if replacement_device.active_subscription_link or not replacement_device.is_in_warehouse:
                raise ValidationError({'replacement_device': 'دستگاه جایگزین باید در انبار آزاد سانا باشد.'})

        old_vehicle = device.vehicle
        if replacement_device:
            _ensure_vehicle_available(old_vehicle, excluding_device_ids=(device.pk, replacement_device.pk))
        old_branch = device.branch
        customer = _current_customer(device, subscription)
        replacement_date = timezone.now() if replacement_device else None
        source_link = None
        replacement_start_date = replacement_end_date = None
        if replacement_device and subscription:
            source_link, replacement_start_date, replacement_end_date = (
                _replacement_assignment_window(device, subscription, replacement_date)
            )
        _close_customer_access(device)
        old_org = customer['organization']
        old_user = customer['user']
        legal_owner_org = device.organization
        legal_owner_user = device.owner_user

        # مفقودی/سرقت مالکیت را به‌تنهایی لغو نمی‌کند؛ اما در جایگزینی دائمی
        # مالکیت قانونی نیز مانند سایر مسیرهای جایگزینی به دستگاه جدید منتقل می‌شود.
        device.vehicle = None
        device.current_holder_organization = old_org
        device.current_holder_user = old_user
        device.management_status = operation_type
        device.save()

        record_device_lifecycle_event(
            device_operation=operation,
            device=device,
            event_type=operation_type,
            performed_by=performed_by,
            subscription=subscription,
            organization=old_org,
            user=old_user,
            vehicle=old_vehicle,
            branch=old_branch,
            reason=reason,
            description=description or (
                'دستگاه مفقود شد.'
            ),
        )

        if replacement_device:
            replacement_device.vehicle = old_vehicle
            replacement_device.branch = old_branch
            replacement_device.current_holder_organization = old_org
            replacement_device.current_holder_user = old_user
            replacement_device.management_status = (
                'installed'
            )
            if replacement_type == 'permanent_replacement':
                _close_active_link(device, operation)
                _close_ownership(device, replacement_date)
                device.organization = None
                device.owner_user = None
                device.save(update_fields=['organization', 'owner_user', 'updated_at'])
                replacement_device.organization = legal_owner_org
                replacement_device.owner_user = legal_owner_user
            replacement_device.save()

            if replacement_type == 'permanent_replacement' and (
                replacement_device.organization_id or replacement_device.owner_user_id
            ):
                _open_ownership(
                    replacement_device,
                    organization=replacement_device.organization,
                    user=replacement_device.owner_user,
                    reason='permanent_replacement',
                )

            if subscription:
                _add_to_subscription(
                    replacement_device,
                    subscription,
                    operation,
                    start_date=replacement_start_date,
                    end_date=replacement_end_date,
                )
                _open_customer_access(
                    replacement_device,
                    subscription=subscription,
                    branch=old_branch,
                    organization=old_org,
                    user=old_user,
                    reason='replacement',
                )

            DeviceReplacementRelation.objects.create(
                source_device=device,
                replacement_device=replacement_device,
                replacement_type=replacement_type,
                replacement_date=replacement_date,
                description=description or 'جایگزینی دستگاه مفقود/سرقت‌شده.',
            )
            record_device_lifecycle_event(
                device_operation=operation,
                device=replacement_device,
                event_type='assigned_to_contract',
                performed_by=performed_by,
                subscription=subscription,
                organization=old_org,
                user=old_user,
                vehicle=replacement_device.vehicle,
                branch=replacement_device.branch,
                reason='replacement',
                description=f'به عنوان جایگزین دستگاه {device.imei} به قرارداد متصل شد.',
            )

    elif operation_type == 'transfer_customer':
        if target_branch is not None:
            raise ValidationError({
                'target_branch': 'دستگاه پس از انتقال مشتری ابتدا بدون شعبه ثبت می‌شود؛ تخصیص شعبه باید جداگانه انجام شود.'
            })
        # Lock and re-read the destination contract before validating it.
        # The same row lock prevents a concurrent suspension, cancellation,
        # or date change from racing this transfer.
        target_subscription = target_subscription.__class__.objects.select_for_update().get(
            pk=target_subscription.pk
        ) if target_subscription is not None else None
        _validate_transfer_target(
            organization=target_organization,
            user=target_user,
            branch=None,
            vehicle=target_vehicle,
            subscription=target_subscription,
        )
        _ensure_vehicle_available(target_vehicle, excluding_device_ids=(device.pk,))
        _close_active_link(device, operation)
        _close_customer_access(device)
        _close_ownership(device)
        # A customer transfer always starts with no branch. The new
        # organization manager may assign one after the transfer is complete.
        resolved_branch = None
        device.organization = target_organization
        device.owner_user = target_user
        device.current_holder_organization = target_organization
        device.current_holder_user = target_user
        device.branch = resolved_branch
        device.vehicle = target_vehicle
        device.management_status = 'installed'
        device.save()
        if target_subscription:
            _add_to_subscription(device, target_subscription, operation)
        _open_ownership(device, organization=target_organization, user=target_user, reason='transfer_customer')
        _open_customer_access(device, subscription=target_subscription, branch=resolved_branch, organization=target_organization, user=target_user, reason='transfer_customer')
        record_device_lifecycle_event(
            device_operation=operation,
            device=device,
            event_type='transferred',
            performed_by=performed_by,
            subscription=target_subscription,
            organization=target_organization,
            user=target_user,
            reason=reason,
            description=description,
        )

    elif operation_type == 'transfer_branch':
        if not target_branch:
            raise ValidationError({'target_branch': 'شعبه مقصد را مشخص کنید'})
        _validate_current_contract_for_reassignment(device, subscription, active_link)
        customer = _current_customer(device, subscription)
        if customer['organization'] is None or target_branch.organization_id != customer['organization'].pk:
            raise ValidationError({'target_branch': 'شعبه مقصد باید متعلق به سازمان مشتری فعلی باشد.'})
        if customer['organization'].status != 'active':
            raise ValidationError({'target_branch': 'سازمان مشتری غیرفعال است و انتقال شعبه مجاز نیست.'})
        if target_branch.status != 'active':
            raise ValidationError({'target_branch': 'شعبه مقصد باید فعال باشد.'})
        if device.branch_id is None:
            raise ValidationError({'device': 'دستگاه فعلی در شعبه‌ای قرار ندارد؛ از مسیر تخصیص شعبه استفاده کنید.'})
        if target_branch.pk == device.branch_id:
            raise ValidationError({'target_branch': 'شعبه مقصد با شعبه فعلی یکسان است.'})
        vehicle = locked_vehicles.get(device.vehicle_id) if device.vehicle_id else None
        if device.vehicle_id and vehicle is None:
            raise ValidationError({'target_branch': 'خودروی متصل دیگر در دسترس نیست؛ دوباره تلاش کنید.'})
        if vehicle and (
            vehicle.organization_id != customer['organization'].pk
            or vehicle.owner_user_id is not None
        ):
            raise ValidationError({
                'target_branch': 'خودروی متصل باید متعلق به سازمان مشتری فعلی دستگاه باشد.'
            })
        if vehicle and vehicle.branch_id != target_branch.pk:
            vehicle.branch = target_branch
            vehicle.save(update_fields=['branch', 'updated_at'])
        device.branch = target_branch
        device.save(update_fields=['branch', 'updated_at'])
        _open_customer_access(device, subscription=subscription, branch=target_branch)
        record_device_lifecycle_event(
            device_operation=operation,
            device=device,
            event_type='transferred',
            performed_by=performed_by,
            subscription=subscription,
            organization=customer['organization'],
            user=customer['user'],
            vehicle=vehicle,
            branch=target_branch,
            reason=reason,
            description=description,
        )

    elif operation_type == 'transfer_vehicle':
        if not target_vehicle:
            raise ValidationError({'target_vehicle': 'خودرو مقصد را مشخص کنید'})
        if target_vehicle.is_archived:
            raise ValidationError({'target_vehicle': 'خودروی بایگانی‌شده قابل تخصیص یا انتقال دستگاه نیست.'})
        _validate_current_contract_for_reassignment(device, subscription, active_link)
        customer = _current_customer(device, subscription)
        if customer['organization'] and customer['organization'].status != 'active':
            raise ValidationError({'target_vehicle': 'اتصال دستگاه به خودروی سازمان غیرفعال مجاز نیست.'})
        if device.vehicle_id == target_vehicle.pk:
            raise ValidationError({'target_vehicle': 'این دستگاه هم‌اکنون به همین خودرو متصل است.'})
        if customer['organization']:
            if (
                target_vehicle.organization_id != customer['organization'].pk
                or target_vehicle.owner_user_id is not None
            ):
                raise ValidationError({'target_vehicle': 'خودرو مقصد باید متعلق به همان سازمان مشتری باشد.'})
        elif customer['user']:
            if (
                target_vehicle.owner_user_id != customer['user'].pk
                or target_vehicle.organization_id is not None
                or target_vehicle.branch_id is not None
            ):
                raise ValidationError({'target_vehicle': 'خودرو مقصد باید متعلق به همان مشتری شخصی باشد.'})
        else:
            raise ValidationError({'device': 'مشتری فعلی دستگاه مشخص نیست.'})
        if vehicle_assignment or strict_vehicle_branch:
            if device.branch_id != target_vehicle.branch_id:
                raise ValidationError({
                    'target_vehicle': 'خودروی مقصد باید دقیقاً متعلق به همان شعبه دستگاه باشد؛ انتقال شعبه را جداگانه انجام دهید.'
                })
            if device.management_status in _TRANSFER_BLOCKED_DEVICE_STATUSES:
                raise ValidationError({'device': 'وضعیت فعلی دستگاه برای اتصال یا انتقال به خودرو مجاز نیست.'})
        if target_vehicle.branch_id:
            if target_vehicle.branch.status != 'active':
                raise ValidationError({'target_vehicle': 'شعبه خودروی مقصد باید فعال باشد.'})
            if customer['organization'] and target_vehicle.branch.organization_id != customer['organization'].pk:
                raise ValidationError({'target_vehicle': 'شعبه خودروی مقصد باید متعلق به سازمان مشتری فعلی باشد.'})
            if customer['user']:
                raise ValidationError({'target_vehicle': 'خودروی مشتری شخصی نمی‌تواند به شعبه سازمانی متصل باشد.'})

        if vehicle_assignment:
            if device.vehicle_id is not None:
                raise ValidationError({'device_id': 'فقط دستگاهی که هنوز به خودرویی متصل نیست قابل انتخاب است.'})
            attached_devices = list(
                Device.objects.filter(vehicle_id=target_vehicle.pk).order_by('pk')
            )
            if len(attached_devices) > 1:
                raise ValidationError({
                    'target_vehicle': 'بیش از یک دستگاه به این خودرو متصل است؛ ابتدا سوابق دستگاه‌های خودرو باید بررسی و اصلاح شود.'
                })
            if attached_devices:
                if replaced_vehicle_device is None or attached_devices[0].pk != replaced_vehicle_device.pk:
                    raise ValidationError({
                        'replaced_device_id': 'خودرو دستگاه دیگری دارد؛ برای جایگزینی، دستگاه فعلی را صریحاً تأیید کنید.'
                    })
            elif replaced_vehicle_device is not None:
                raise ValidationError({
                    'replaced_device_id': 'دستگاه فعلی خودرو تغییر کرده است؛ فهرست را تازه‌سازی و دوباره تلاش کنید.'
                })

            replaced_subscription = None
            replaced_customer = None
            if replaced_vehicle_device is not None:
                if replaced_vehicle_device.vehicle_id != target_vehicle.pk:
                    raise ValidationError({'replaced_device_id': 'دستگاه انتخاب‌شده دیگر روی این خودرو نصب نیست.'})
                replaced_active_link = replaced_vehicle_device.subscription_links.filter(
                    unassigned_at__isnull=True
                ).select_related('subscription').order_by('-assigned_at', '-id').first()
                replaced_subscription = (
                    replaced_active_link.subscription if replaced_active_link else None
                )
                _validate_current_contract_for_reassignment(
                    replaced_vehicle_device,
                    replaced_subscription,
                    replaced_active_link,
                )
                replaced_customer = _current_customer(
                    replaced_vehicle_device, replaced_subscription
                )
                if (
                    getattr(replaced_customer['organization'], 'pk', None)
                    != getattr(customer['organization'], 'pk', None)
                    or getattr(replaced_customer['user'], 'pk', None)
                    != getattr(customer['user'], 'pk', None)
                ):
                    raise ValidationError({
                        'replaced_device_id': 'دستگاه فعلی خودرو به مشتری دیگری تعلق دارد و قابل جایگزینی با این دستگاه نیست.'
                    })
                if DeviceReplacementRelation.objects.filter(
                    Q(source_device=replaced_vehicle_device)
                    | Q(replacement_device=replaced_vehicle_device),
                    replacement_type='temporary_repair',
                    returned_at__isnull=True,
                ).exists():
                    raise ValidationError({
                        'replaced_device_id': 'دستگاه فعلی در چرخه جایگزینی موقت قرار دارد و قابل جداشدن نیست.'
                    })

                # Detach only the vehicle relation. Keep the customer's active
                # contract/access, legal ownership, holder, branch and status.
                old_vehicle_branch = replaced_vehicle_device.branch
                old_status = replaced_vehicle_device.management_status
                replaced_vehicle_device.vehicle = None
                replaced_vehicle_device.save(update_fields=['vehicle', 'updated_at'])

                replaced_operation = DeviceOperation.objects.create(
                    operation_type='transfer_vehicle',
                    device=replaced_vehicle_device,
                    subscription=replaced_subscription,
                    target_vehicle=target_vehicle,
                    reason='replacement',
                    description=(
                        f'دستگاه با IMEI {replaced_vehicle_device.imei} از خودرو '
                        f'{target_vehicle.plate} جدا و با دستگاه {device.imei} جایگزین شد.'
                    ),
                    old_status=old_status,
                    new_status=old_status,
                    performed_by=performed_by,
                )
                record_device_lifecycle_event(
                    device_operation=replaced_operation,
                    device=replaced_vehicle_device,
                    event_type='transferred',
                    performed_by=performed_by,
                    subscription=replaced_subscription,
                    organization=replaced_customer['organization'],
                    user=replaced_customer['user'],
                    vehicle=target_vehicle,
                    branch=old_vehicle_branch,
                    reason='replacement',
                    description=(
                        f'از خودرو {target_vehicle.plate} جدا شد؛ وضعیت دستگاه و ارتباط آن '
                        'با مشتری و شعبه بدون تغییر باقی ماند.'
                    ),
                )
        else:
            if replaced_vehicle_device is not None:
                raise ValidationError({'replaced_device_id': 'پارامتر جایگزینی فقط در تخصیص دستگاه از فهرست خودروها مجاز است.'})
            _ensure_vehicle_available(target_vehicle, excluding_device_ids=(device.pk,))

        old_vehicle = device.vehicle
        device.vehicle = target_vehicle
        device.branch = target_vehicle.branch
        device.save(update_fields=['vehicle', 'branch', 'updated_at'])
        _open_customer_access(device, subscription=subscription, branch=target_vehicle.branch)
        record_device_lifecycle_event(
            device_operation=operation,
            device=device,
            event_type='transferred',
            performed_by=performed_by,
            subscription=subscription,
            organization=customer['organization'],
            user=customer['user'],
            vehicle=target_vehicle,
            branch=target_vehicle.branch,
            reason=reason,
            description=description or (
                f'انتقال از خودرو {old_vehicle.plate if old_vehicle else "بدون خودرو"} انجام شد.'
            ),
        )

    elif operation_type == 'return_to_warehouse':
        allowed_source_statuses = {'installed', 'active', 'ready', 'disconnected'}
        if device.management_status not in allowed_source_statuses:
            raise ValidationError({
                'device': 'فقط دستگاه تحویل‌شده یا نصب‌شده با وضعیت عملیاتی معتبر قابل بازگشت به انبار است.'
            })
        if active_link is None:
            raise ValidationError({
                'subscription': 'برای بازگشت دستگاه به انبار، اتصال باز آن به قرارداد باید وجود داشته باشد.'
            })
        if subscription and subscription.pk != active_link.subscription_id:
            raise ValidationError({
                'subscription': 'قرارداد انتخاب‌شده با قرارداد فعلی دستگاه مطابقت ندارد.'
            })

        # The contract is authoritative for the customer identity. Preserve
        # legal ownership; only end the customer's assignment and access.
        subscription = active_link.subscription
        customer = _current_customer(device, subscription)
        if customer['organization'] is None and customer['user'] is None:
            raise ValidationError({
                'subscription': 'مشتری قرارداد فعلی دستگاه مشخص نیست؛ بازگشت به انبار مجاز نیست.'
            })

        if (
            device.current_holder_organization_id is not None
            or device.current_holder_user_id is not None
        ):
            if (
                device.current_holder_organization_id != getattr(customer['organization'], 'pk', None)
                or device.current_holder_user_id != getattr(customer['user'], 'pk', None)
            ):
                raise ValidationError({
                    'device': 'تحویل‌گیرنده فعلی با مشتری قرارداد دستگاه مطابقت ندارد.'
                })

        if device.branch_id and (
            customer['organization'] is None
            or device.branch.organization_id != customer['organization'].pk
        ):
            raise ValidationError({
                'device': 'شعبه فعلی با سازمان مشتری قرارداد مطابقت ندارد.'
            })
        if device.vehicle_id:
            vehicle = locked_vehicles.get(device.vehicle_id)
            if vehicle is None:
                raise ValidationError({
                    'device': 'خودروی متصل دیگر در دسترس نیست؛ دوباره تلاش کنید.'
                })
            if customer['organization'] is not None:
                if vehicle.organization_id != customer['organization'].pk or vehicle.owner_user_id is not None:
                    raise ValidationError({
                        'device': 'خودروی متصل متعلق به سازمان مشتری قرارداد نیست.'
                    })
            elif (
                vehicle.owner_user_id != customer['user'].pk
                or vehicle.organization_id is not None
                or vehicle.branch_id is not None
            ):
                raise ValidationError({
                    'device': 'خودروی متصل متعلق به مشتری شخصی قرارداد نیست.'
                })

        returned_at = timezone.now()
        latest_open_assignment = SubscriptionDevice.objects.filter(
            device=device,
            unassigned_at__isnull=True,
        ).order_by('-assigned_at', '-id').values_list('assigned_at', flat=True).first()
        latest_open_access = DeviceCustomerAccessPeriod.objects.filter(
            device=device,
            ended_at__isnull=True,
        ).order_by('-started_at', '-id').values_list('started_at', flat=True).first()
        returned_at = max(
            value for value in (returned_at, latest_open_assignment, latest_open_access)
            if value is not None
        )
        old_vehicle = device.vehicle
        old_branch = device.branch
        _close_active_link(device, operation, when=returned_at)
        _close_customer_access(device, returned_at)
        record_device_lifecycle_event(
            device_operation=operation,
            device=device,
            event_type='returned',
            performed_by=performed_by,
            event_date=returned_at,
            subscription=subscription,
            organization=customer['organization'],
            user=customer['user'],
            vehicle=old_vehicle,
            branch=old_branch,
            reason=reason or 'other',
            description=description or 'دستگاه از مشتری تحویل گرفته و به انبار سانا بازگردانده شد.',
        )

    elif operation_type == 'return_replacement':
        if replacement_type != 'temporary_repair':
            raise ValidationError({
                'replacement_type': 'بازگشت فقط برای جایگزینی موقتِ مرتبط با تعمیر مجاز است.'
            })
        if pending_replacement_relation is None or replacement_device is None:
            raise ValidationError({'replacement_device': 'جایگزینی موقتِ باز برای بازگشت پیدا نشد.'})
        if device.management_status != 'in_repair':
            raise ValidationError({'device': 'فقط دستگاهی که در وضعیت تعمیر است قابل بازگشت به سرویس است.'})

        relation = pending_replacement_relation
        repair_event = DeviceLifecycleEvent.objects.filter(
            device=device,
            event_type='sent_to_repair',
        ).select_related('subscription', 'organization', 'user', 'vehicle', 'branch').order_by(
            '-event_date', '-id'
        ).first()
        if repair_event is None:
            raise ValidationError({'device': 'رویداد ارسال دستگاه اصلی برای تعمیر پیدا نشد.'})

        subscription = repair_event.subscription
        if active_link is not None and active_link.subscription_id != getattr(subscription, 'pk', None):
            raise ValidationError({
                'subscription': 'دستگاه اصلی پس از شروع تعمیر به قرارداد دیگری متصل شده است؛ بازگشت خودکار مجاز نیست.'
            })
        if subscription is not None:
            subscription = subscription.__class__.objects.select_for_update().get(pk=subscription.pk)
            operation.subscription = subscription
            operation.save(update_fields=['subscription'])

        source_link = device.subscription_links.filter(
            unassigned_at__isnull=True,
            subscription_id=subscription.pk if subscription else None,
        ).select_related('subscription').order_by('-assigned_at', '-id').first()
        replacement_current_link = replacement_device.subscription_links.filter(
            unassigned_at__isnull=True,
        ).select_related('subscription').order_by('-assigned_at', '-id').first()
        if (
            replacement_current_link is not None
            and replacement_current_link.subscription_id != getattr(subscription, 'pk', None)
        ):
            raise ValidationError({
                'replacement_device': 'دستگاه جایگزین اکنون به قرارداد دیگری متصل است؛ ابتدا وضعیت آن را بررسی کنید.'
            })
        replacement_link = replacement_current_link

        customer_org = repair_event.organization
        customer_user = repair_event.user
        customer_identity_valid = False
        if subscription and subscription.customer_type == 'organization':
            customer_identity_valid = bool(
                customer_org is not None
                and customer_org.pk == subscription.organization_id
                and customer_user is None
                and customer_org.status == 'active'
            )
        elif subscription and subscription.customer_type == 'personal':
            customer_identity_valid = bool(
                customer_user is not None
                and customer_user.pk == subscription.user_id
                and customer_org is None
                and customer_user.is_active
                and customer_user.is_personal_user
            )

        if replacement_device.management_status not in {'installed', 'active', 'disconnected'}:
            raise ValidationError({
                'replacement_device': 'دستگاه جایگزین دیگر در وضعیت نصب‌شده و قابل بازگشت نیست.'
            })
        if (
            replacement_device.vehicle_id != getattr(repair_event.vehicle, 'pk', None)
            or replacement_device.branch_id != getattr(repair_event.branch, 'pk', None)
            or replacement_device.current_holder_organization_id != getattr(customer_org, 'pk', None)
            or replacement_device.current_holder_user_id != getattr(customer_user, 'pk', None)
        ):
            raise ValidationError({
                'replacement_device': 'دستگاه جایگزین از وضعیت یا محل اولیه خود خارج شده است؛ ابتدا وضعیت فعلی آن را بررسی کنید.'
            })

        today = timezone.localdate()
        contract_valid = bool(
            subscription is not None
            and subscription.status == 'active'
            and subscription.start_date <= today <= subscription.end_date
            and customer_identity_valid
            and source_link is not None
            and source_link.start_date <= today <= source_link.end_date
            and replacement_link is not None
            and replacement_link.start_date <= today <= replacement_link.end_date
        )
        replacement_access = DeviceCustomerAccessPeriod.objects.filter(
            device=replacement_device,
            subscription=subscription,
            ended_at__isnull=True,
        ).order_by('-started_at', '-id').first() if subscription else None
        access_valid = bool(
            replacement_access is not None
            and replacement_access.organization_id == getattr(customer_org, 'pk', None)
            and replacement_access.user_id == getattr(customer_user, 'pk', None)
            and replacement_access.branch_id == getattr(repair_event.branch, 'pk', None)
        )

        previous_vehicle = repair_event.vehicle
        previous_branch = repair_event.branch
        branch_valid = previous_branch is None or bool(
            customer_org is not None
            and previous_branch.status == 'active'
            and previous_branch.organization_id == customer_org.pk
        )
        vehicle_valid = True
        if previous_vehicle is not None:
            locked_vehicle = locked_vehicles.get(previous_vehicle.pk)
            vehicle_valid = locked_vehicle is not None and not locked_vehicle.is_archived
            if locked_vehicle is not None and customer_org is not None:
                vehicle_valid = (
                    not locked_vehicle.is_archived
                    and locked_vehicle.organization_id == customer_org.pk
                    and locked_vehicle.owner_user_id is None
                    and locked_vehicle.branch_id == getattr(previous_branch, 'pk', None)
                )
            elif locked_vehicle is not None and customer_user is not None:
                vehicle_valid = (
                    not locked_vehicle.is_archived
                    and locked_vehicle.owner_user_id == customer_user.pk
                    and locked_vehicle.organization_id is None
                    and locked_vehicle.branch_id is None
                )
            if locked_vehicle is not None:
                occupied = Device.objects.filter(vehicle_id=locked_vehicle.pk).exclude(
                    pk__in=(device.pk, replacement_device.pk)
                )
                if occupied.exists():
                    vehicle_valid = False

        restore_to_customer = bool(
            contract_valid and access_valid and branch_valid and vehicle_valid
        )

        returned_at = timezone.now()
        assignment_times = list(
            SubscriptionDevice.objects.filter(
                device_id__in=(device.pk, replacement_device.pk),
                unassigned_at__isnull=True,
            ).values_list('assigned_at', flat=True)
        )
        access_times = list(
            DeviceCustomerAccessPeriod.objects.filter(
                device_id__in=(device.pk, replacement_device.pk),
                ended_at__isnull=True,
            ).values_list('started_at', flat=True)
        )
        returned_at = max([returned_at, *assignment_times, *access_times])
        operation.performed_at = returned_at
        operation.save(update_fields=['performed_at'])

        old_replacement_vehicle = replacement_device.vehicle
        old_replacement_branch = replacement_device.branch
        _close_active_link(replacement_device, operation, when=returned_at)
        _close_customer_access(replacement_device, returned_at)

        if restore_to_customer:
            device.vehicle = previous_vehicle
            device.branch = previous_branch
            device.current_holder_organization = customer_org
            device.current_holder_user = customer_user
            device.save(update_fields=[
                'vehicle', 'branch', 'current_holder_organization', 'current_holder_user', 'updated_at',
            ])
            _open_customer_access(
                device,
                subscription=subscription,
                branch=previous_branch,
                organization=customer_org,
                user=customer_user,
                started_at=returned_at,
                reason='repair_completed',
            )
            source_new_status = 'installed' if previous_vehicle else 'ready'
            source_description = description or 'تعمیر دستگاه اصلی تکمیل شد و دستگاه به محل قبلی خود بازگشت.'
        else:
            _close_active_link(device, operation, when=returned_at)
            _close_customer_access(device, returned_at)
            device.vehicle = None
            device.branch = None
            device.current_holder_organization = None
            device.current_holder_user = None
            device.save(update_fields=[
                'vehicle', 'branch', 'current_holder_organization', 'current_holder_user', 'updated_at',
            ])
            source_new_status = 'warehouse'
            fallback_note = 'به دلیل نامعتبر بودن قرارداد یا مقصد قبلی، هر دو دستگاه به انبار سانا بازگردانده شدند.'
            source_description = f'{(description or '').strip()} {fallback_note}' if (description or '').strip() else (
                f'تعمیر دستگاه اصلی تکمیل شد؛ {fallback_note}'
            )

        record_device_lifecycle_event(
            device_operation=operation,
            device=device,
            event_type='repaired',
            performed_by=performed_by,
            event_date=returned_at,
            subscription=subscription,
            organization=customer_org,
            user=customer_user,
            vehicle=previous_vehicle,
            branch=previous_branch,
            reason='repair',
            description=source_description,
            new_status=source_new_status,
        )
        record_device_lifecycle_event(
            device_operation=operation,
            device=replacement_device,
            event_type='returned',
            performed_by=performed_by,
            event_date=returned_at,
            subscription=subscription,
            organization=customer_org,
            user=customer_user,
            vehicle=old_replacement_vehicle,
            branch=old_replacement_branch,
            reason='replacement',
            description=f'دستگاه جایگزین پس از تعمیر دستگاه اصلی {device.imei} به انبار سانا بازگردانده شد.',
        )

        relation.returned_at = returned_at
        relation.returned_by = performed_by
        relation.return_operation = operation
        relation.save(update_fields=['returned_at', 'returned_by', 'return_operation'])

    elif operation_type == 'dispose':
        if device.management_status != 'unusable':
            raise ValidationError({'device': 'برای امحاء ابتدا دستگاه باید از چرخه استفاده خارج شده باشد.'})
        customer = _current_customer(device, subscription)
        _close_active_link(device, operation)
        _close_customer_access(device)
        device.management_status = 'disposed'
        device.vehicle = None
        device.branch = None
        device.save(update_fields=['management_status', 'vehicle', 'branch', 'updated_at'])
        record_device_lifecycle_event(
            device_operation=operation,
            device=device,
            event_type='disposed',
            performed_by=performed_by,
            subscription=subscription,
            organization=customer['organization'],
            user=customer['user'],
            reason=reason,
            description=description,
        )
    else:
        raise ValidationError({'operation_type': 'نوع عملیات پشتیبانی نمی‌شود'})

    operation.new_status = device.management_status
    operation.save(update_fields=['new_status'])
    return operation
