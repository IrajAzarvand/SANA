from calendar import monthrange
from collections.abc import Mapping
from datetime import date
from decimal import Decimal

from rest_framework.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum

from .models import (
    SubscriptionInstallment,
    SubscriptionInstallmentPlan,
    SubscriptionPaymentAllocation,
    SubscriptionPayment,
    SubscriptionPaymentReversal,
    SubscriptionPaymentReversalAllocation,
)


def add_months(value: date, months: int) -> date:
    """Add calendar months while clamping month-end dates safely."""
    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, monthrange(year, month)[1])
    return date(year, month, day)



def payment_reversed_amount(payment):
    return SubscriptionPaymentReversal.objects.filter(
        payment_id=payment.pk,
    ).aggregate(total=Sum('amount'))['total'] or Decimal('0')


def payment_allocated_amount(payment):
    gross_allocated = payment.allocations.aggregate(
        total=Sum('amount')
    )['total'] or Decimal('0')
    reversed_allocated = SubscriptionPaymentReversalAllocation.objects.filter(
        allocation__payment_id=payment.pk,
    ).aggregate(total=Sum('amount'))['total'] or Decimal('0')
    return max(Decimal(gross_allocated) - Decimal(reversed_allocated), Decimal('0'))


def payment_unallocated_amount(payment):
    return max(
        Decimal(payment.amount)
        - payment_reversed_amount(payment)
        - payment_allocated_amount(payment),
        Decimal('0'),
    )


def subscription_received_total(subscription):
    received = SubscriptionPayment.objects.filter(
        subscription=subscription,
    ).aggregate(total=Sum('amount'))['total'] or Decimal('0')
    reversed_total = SubscriptionPaymentReversal.objects.filter(
        payment__subscription=subscription,
    ).aggregate(total=Sum('amount'))['total'] or Decimal('0')
    return max(Decimal(received) - Decimal(reversed_total), Decimal('0'))


def create_installment_plan(subscription, data, created_by=None):
    """Create a new schedule version; never overwrite a previous version."""
    mode = data.get('calculation_mode', 'equal')
    try:
        count = int(data.get('installment_count') or 0)
        interval = int(data.get('interval_months') or 0)
        scheduled_amount = Decimal(str(data.get('scheduled_amount', 0)))
    except (TypeError, ValueError, ArithmeticError):
        raise ValidationError({'installment_plan': 'مقادیر برنامه اقساط نامعتبر هستند'})

    if count < 1 or count > 120:
        raise ValidationError({'installment_count': 'تعداد اقساط باید بین ۱ تا ۱۲۰ باشد'})
    if interval < 1 or interval > 120:
        raise ValidationError({'interval_months': 'فاصله اقساط باید بین ۱ تا ۱۲۰ ماه باشد'})
    if not scheduled_amount.is_finite() or scheduled_amount <= 0:
        raise ValidationError({'scheduled_amount': 'مبلغ اقساط باید عدد معتبر و بیشتر از صفر باشد'})
    if int(scheduled_amount) < count and mode == 'equal':
        raise ValidationError({'installment_count': 'تعداد اقساط نمی‌تواند از کوچک‌ترین واحد مبلغ قابل تقسیط بیشتر باشد'})
    if data.get('surplus_policy', 'credit') not in ('credit', 'future'):
        raise ValidationError({'surplus_policy': 'نحوه مدیریت مازاد دریافتی نامعتبر است'})

    custom_amounts = data.get('custom_amounts') or []
    if mode == 'equal':
        base, remainder = divmod(int(scheduled_amount), count)
        amounts = [Decimal(base) for _ in range(count)]
        amounts[-1] += Decimal(remainder)
    elif mode == 'custom':
        if len(custom_amounts) != count:
            raise ValidationError({'custom_amounts': 'تعداد مبالغ باید با تعداد اقساط برابر باشد'})
        try:
            amounts = [Decimal(str(value)) for value in custom_amounts]
        except (TypeError, ValueError, ArithmeticError):
            raise ValidationError({'custom_amounts': 'مبالغ دلخواه اقساط نامعتبر هستند'})
        if any(
            not value.is_finite()
            or value <= 0
            or value != value.to_integral_value()
            for value in amounts
        ):
            raise ValidationError({'custom_amounts': 'مبلغ هر قسط باید عدد صحیح و بیشتر از صفر باشد'})
        if sum(amounts) != scheduled_amount:
            raise ValidationError({'custom_amounts': 'مجموع مبالغ اقساط باید دقیقاً برابر مبلغ قابل تقسیط باشد'})
    else:
        raise ValidationError({'calculation_mode': 'روش محاسبه اقساط نامعتبر است'})

    start_date = subscription.start_date
    if isinstance(start_date, str):
        start_date = date.fromisoformat(start_date)
    first_due_date = data.get('first_due_date')
    if isinstance(first_due_date, str):
        try:
            first_due_date = date.fromisoformat(first_due_date)
        except ValueError:
            raise ValidationError({'first_due_date': 'فرمت سررسید اولین قسط نامعتبر است'})

    with transaction.atomic():
        subscription.__class__.objects.select_for_update().get(pk=subscription.pk)
        previous = SubscriptionInstallmentPlan.objects.filter(
            subscription=subscription, status='active',
        ).first()
        version = (
            SubscriptionInstallmentPlan.objects.filter(subscription=subscription)
            .order_by('-version').values_list('version', flat=True).first() or 0
        ) + 1
        if previous:
            previous.status = 'superseded'
            previous.save(update_fields=['status'])
            previous.installments.filter(status='active').update(status='superseded')

        plan = SubscriptionInstallmentPlan.objects.create(
            subscription=subscription,
            version=version,
            scheduled_amount=scheduled_amount,
            installment_count=count,
            interval_months=interval,
            calculation_mode=mode,
            surplus_policy=data.get('surplus_policy', 'credit'),
            created_by=created_by,
        )
        SubscriptionInstallment.objects.bulk_create([
            SubscriptionInstallment(
                plan=plan,
                number=index,
                amount=amount,
                due_date=(
                    add_months(first_due_date, interval * (index - 1))
                    if first_due_date else add_months(start_date, interval * index)
                ),
            )
            for index, amount in enumerate(amounts, start=1)
        ])
    return plan


def installment_allocated_amount(installment):
    # Receipts that existed before this schedule was created were already
    # deducted from its scheduled_amount; applying them to an installment
    # must not reduce the same contract balance a second time. Reversed
    # allocation portions reopen the corresponding installment balance.
    allocations = installment.allocations.filter(
        payment__created_at__gt=installment.plan.created_at,
    )
    gross = allocations.aggregate(total=Sum('amount'))['total'] or Decimal('0')
    reversed_amount = SubscriptionPaymentReversalAllocation.objects.filter(
        allocation__in=allocations,
    ).aggregate(total=Sum('amount'))['total'] or Decimal('0')
    return max(Decimal(gross) - Decimal(reversed_amount), Decimal('0'))


def installment_remaining_amount(installment):
    return max(Decimal(installment.amount) - installment_allocated_amount(installment), Decimal('0'))


def _validated_positive_integer(value):
    """Normalize an installment identifier without accepting booleans or fractions."""
    if isinstance(value, bool):
        raise ValidationError({'allocations': 'شناسه یکی از اقساط نامعتبر است'})
    try:
        normalized = int(value)
    except (TypeError, ValueError, OverflowError):
        raise ValidationError({'allocations': 'شناسه یکی از اقساط نامعتبر است'})
    if normalized <= 0 or str(value).strip() not in (str(normalized), f'+{normalized}'):
        raise ValidationError({'allocations': 'شناسه یکی از اقساط نامعتبر است'})
    return normalized


def _validated_allocation_amount(value, field='allocations'):
    try:
        amount = Decimal(str(value))
    except (TypeError, ValueError, ArithmeticError):
        raise ValidationError({field: 'مبلغ تخصیص نامعتبر است'})
    if not amount.is_finite() or amount != amount.to_integral_value():
        raise ValidationError({field: 'مبلغ تخصیص باید عدد صحیح و معتبر باشد'})
    return amount


def allocate_payment(payment, mode='automatic', allocations=None, allocation_type='installment', allocation_amount=None):
    """Allocate a receipt to installments or leave its remainder as customer credit."""
    from .models import SubscriptionPayment

    normalized_allocations = None
    if allocation_type == 'contract_advance':
        if mode != 'automatic' or allocations:
            raise ValidationError('پیش‌پرداخت قرارداد به‌صورت مستقیم ثبت می‌شود')
        if allocation_amount is not None:
            advance_amount = _validated_allocation_amount(allocation_amount, 'allocation_amount')
            if advance_amount < 0:
                raise ValidationError({'allocation_amount': 'مبلغ پیش‌پرداخت نمی‌تواند منفی باشد'})
    elif mode == 'manual':
        if not isinstance(allocations, list) or not allocations:
            raise ValidationError({'allocations': 'برای تخصیص دستی باید فهرست معتبری از اقساط ارسال کنید'})
        normalized_allocations = []
        seen_installment_ids = set()
        for item in allocations:
            if not isinstance(item, Mapping):
                raise ValidationError({'allocations': 'هر تخصیص باید شامل شناسه قسط و مبلغ باشد'})
            installment_id = _validated_positive_integer(item.get('installment_id'))
            if installment_id in seen_installment_ids:
                raise ValidationError({'allocations': 'یک قسط را بیش از یک بار انتخاب کرده‌اید'})
            seen_installment_ids.add(installment_id)
            if 'amount' not in item:
                raise ValidationError({'allocations': 'مبلغ هر تخصیص الزامی است'})
            amount = _validated_allocation_amount(item['amount'])
            if amount <= 0:
                raise ValidationError({'allocations': 'مبلغ هر تخصیص باید بیشتر از صفر باشد'})
            normalized_allocations.append({
                'installment_id': installment_id,
                'amount': amount,
            })
        normalized_allocations.sort(key=lambda item: item['installment_id'])

    with transaction.atomic():
        locked_payment = SubscriptionPayment.objects.select_for_update().get(pk=payment.pk)
        available = payment_unallocated_amount(locked_payment)
        if available < 0:
            raise ValidationError('مجموع تخصیص‌ها از مبلغ دریافتی بیشتر است')

        if allocation_type == 'contract_advance':
            advance_amount = available if allocation_amount is None else advance_amount
            if advance_amount > available:
                raise ValidationError('مبلغ پیش‌پرداخت از مبلغ آزاد دریافتی بیشتر است')
            if advance_amount:
                SubscriptionPaymentAllocation.objects.create(
                    payment=locked_payment,
                    installment=None,
                    allocation_type='contract_advance',
                    amount=advance_amount,
                )
            return

        if mode == 'manual':
            requested_total = Decimal('0')
            for item in normalized_allocations:
                installment = SubscriptionInstallment.objects.select_for_update().select_related(
                    'plan__subscription'
                ).filter(
                    pk=item['installment_id'],
                    plan__subscription_id=locked_payment.subscription_id,
                    plan__status='active',
                    status='active',
                ).first()
                if not installment:
                    raise ValidationError({'allocations': 'یکی از اقساط انتخاب‌شده معتبر یا فعال نیست'})
                if locked_payment.created_at <= installment.plan.created_at:
                    raise ValidationError({
                        'allocations': 'این دریافتی پیش از ایجاد برنامه اقساط ثبت شده و قبلاً از بدهی قرارداد کسر شده است؛ تخصیص دوباره آن به قسط مجاز نیست'
                    })
                amount = item['amount']
                remaining = installment_remaining_amount(installment)
                if amount > remaining:
                    raise ValidationError({'allocations': f'مبلغ تخصیص قسط {installment.number} نامعتبر است'})
                requested_total += amount
                if requested_total > available:
                    raise ValidationError({'allocations': 'مجموع تخصیص‌ها از مبلغ آزاد دریافتی بیشتر است'})
                SubscriptionPaymentAllocation.objects.create(
                    payment=locked_payment,
                    installment=installment,
                    allocation_type='installment',
                    amount=amount,
                )
            return

        if mode != 'automatic':
            raise ValidationError({'allocation_mode': 'روش تخصیص نامعتبر است'})

        if available <= 0:
            return
        active_plan = SubscriptionInstallmentPlan.objects.filter(
            subscription_id=locked_payment.subscription_id,
            status='active',
        ).first()
        if not active_plan:
            return
        if locked_payment.created_at <= active_plan.created_at:
            raise ValidationError({
                'allocation_mode': 'این دریافتی پیش از ایجاد برنامه اقساط ثبت شده و قبلاً از بدهی قرارداد کسر شده است؛ تخصیص دوباره آن به قسط مجاز نیست'
            })

        installments = SubscriptionInstallment.objects.select_for_update().filter(
            plan=active_plan,
            status='active',
        ).order_by('due_date', 'number')
        due_installments = installments.filter(due_date__lte=locked_payment.received_at)
        for installment in due_installments:
            remaining = installment_remaining_amount(installment)
            if remaining <= 0:
                continue
            amount = min(available, remaining)
            SubscriptionPaymentAllocation.objects.create(
                payment=locked_payment,
                installment=installment,
                allocation_type='installment',
                amount=amount,
            )
            available -= amount
            if available <= 0:
                break

        # Future installments are touched only when the plan explicitly allows it.
        if available > 0 and active_plan.surplus_policy == 'future':
            for installment in installments.filter(due_date__gt=locked_payment.received_at):
                remaining = installment_remaining_amount(installment)
                if remaining <= 0:
                    continue
                amount = min(available, remaining)
                SubscriptionPaymentAllocation.objects.create(
                    payment=locked_payment,
                    installment=installment,
                    allocation_type='installment',
                    amount=amount,
                )
                available -= amount
                if available <= 0:
                    break
        # Any remaining amount is intentionally left unallocated as customer credit.



def revise_installment_plan(subscription, data, created_by=None):
    """Create a new schedule from the real remaining contract balance.

    Every receipt reduces this contract's debt, regardless of whether it has
    already been allocated to an installment. Allocation rows remain immutable
    and historical schedule versions are never rewritten.
    """
    from django.db.models import Sum
    from .models import SubscriptionPayment

    with transaction.atomic():
        locked_subscription = subscription.__class__.objects.select_for_update().get(pk=subscription.pk)
        current_plan = SubscriptionInstallmentPlan.objects.filter(
            subscription=locked_subscription,
            status='active',
        ).first()

        received_total = subscription_received_total(locked_subscription)
        gross_allocated_total = SubscriptionPaymentAllocation.objects.filter(
            payment__subscription=locked_subscription,
        ).aggregate(total=Sum('amount'))['total'] or Decimal('0')
        reversed_allocated_total = SubscriptionPaymentReversalAllocation.objects.filter(
            allocation__payment__subscription=locked_subscription,
        ).aggregate(total=Sum('amount'))['total'] or Decimal('0')
        allocated_total = max(
            Decimal(gross_allocated_total) - Decimal(reversed_allocated_total),
            Decimal('0'),
        )

        requested_price = data.get('contract_price')
        price_changed = requested_price not in (None, '')
        if price_changed:
            try:
                new_price = Decimal(str(requested_price))
            except (TypeError, ValueError, ArithmeticError):
                raise ValidationError({'contract_price': 'مبلغ جدید قرارداد نامعتبر است'})
            if (
                not new_price.is_finite()
                or new_price <= 0
                or new_price != new_price.to_integral_value()
            ):
                raise ValidationError({'contract_price': 'مبلغ قرارداد باید عدد صحیح و بیشتر از صفر باشد'})
            if new_price < allocated_total:
                raise ValidationError({
                    'contract_price': 'مبلغ قرارداد نمی‌تواند از مبالغی که قبلاً تخصیص یافته کمتر باشد'
                })
            locked_subscription.price = new_price
            locked_subscription.save(update_fields=['price'])

        # This is deliberately based on all receipts, not only allocations:
        # unallocated receipts are credit against this contract's debt too.
        outstanding = max(Decimal(locked_subscription.price) - received_total, Decimal('0'))

        unpaid_installments = []
        if current_plan:
            unpaid_installments = [
                item for item in current_plan.installments.filter(status='active').order_by('due_date', 'number')
                if installment_remaining_amount(item) > 0
            ]
        default_first_due = unpaid_installments[0].due_date if unpaid_installments else None

        if outstanding <= 0:
            if current_plan:
                current_plan.status = 'superseded'
                current_plan.save(update_fields=['status'])
                current_plan.installments.filter(status='active').update(status='superseded')
            return None

        first_due_date = data.get('first_due_date') or default_first_due
        if first_due_date is None:
            try:
                interval = int(data.get('interval_months') or 1)
            except (TypeError, ValueError):
                raise ValidationError({'interval_months': 'فاصله اقساط باید عدد صحیح باشد'})
            first_due_date = add_months(locked_subscription.start_date, interval)
        if isinstance(first_due_date, str):
            try:
                first_due_date = date.fromisoformat(first_due_date)
            except ValueError:
                raise ValidationError({'first_due_date': 'فرمت سررسید اولین قسط نامعتبر است'})

        revised_data = {
            **data,
            'scheduled_amount': outstanding,
            'first_due_date': first_due_date,
        }
        return create_installment_plan(
            locked_subscription,
            revised_data,
            created_by=created_by,
        )


def record_payment_allocation_changes(operation, payment, previously_recorded_ids=None):
    """Persist immutable receipt-allocation details, including any remaining credit."""
    import json
    from .models import SubscriptionOperationChange

    allocations = payment.allocations.select_related('installment').order_by('created_at', 'pk')
    if previously_recorded_ids is not None:
        allocations = allocations.exclude(pk__in=previously_recorded_ids)

    new_allocations = list(allocations)
    new_allocation_total = sum(
        (Decimal(item.amount) for item in new_allocations),
        start=Decimal('0'),
    )
    unallocated_after = payment_unallocated_amount(payment) + new_allocation_total
    for allocation in new_allocations:
        unallocated_after = max(unallocated_after - Decimal(allocation.amount), Decimal('0'))
        payload = {
            'payment_id': payment.pk,
            'allocation_id': allocation.pk,
            'allocation_type': allocation.allocation_type,
            'installment_id': allocation.installment_id,
            'installment_number': allocation.installment.number if allocation.installment else None,
            'amount': str(allocation.amount),
            'created_at': allocation.created_at.isoformat(),
            'unallocated_after': str(unallocated_after),
        }
        SubscriptionOperationChange.objects.create(
            operation=operation,
            entity_type='SubscriptionPaymentAllocation',
            field_name=f'allocation:{allocation.pk}',
            old_value='',
            new_value=json.dumps(payload, ensure_ascii=False),
        )

    # A newly recorded receipt may remain entirely as customer credit (for
    # example, renewal receipts when no active installment plan exists).
    # Preserve that financial outcome in the same operation history.
    if not new_allocations and previously_recorded_ids is None and unallocated_after > 0:
        payload = {
            'payment_id': payment.pk,
            'allocation_id': None,
            'allocation_type': 'credit',
            'installment_id': None,
            'installment_number': None,
            'amount': '0',
            'created_at': payment.created_at.isoformat(),
            'unallocated_after': str(unallocated_after),
        }
        SubscriptionOperationChange.objects.create(
            operation=operation,
            entity_type='SubscriptionPaymentAllocation',
            field_name=f'allocation:credit:{payment.pk}',
            old_value='',
            new_value=json.dumps(payload, ensure_ascii=False),
        )
