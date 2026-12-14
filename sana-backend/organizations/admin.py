from django.contrib import admin
from django.db.models import Q
from django.utils import timezone
from .models import (
    Organization,
    Branch,
    Subscription,
    SubscriptionDevice,
    SubscriptionPayment,
    OrganizationAuditEvent,
    SubscriptionPaymentReversal,
    SubscriptionPaymentReversalAllocation,
)


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ['name', 'code', 'status', 'phone', 'created_at']
    list_filter = ['status', 'created_at']
    search_fields = ['name', 'code', 'registration_number']
    ordering = ['name']

    def get_readonly_fields(self, request, obj=None):
        # Lifecycle and profile mutations must pass through the audited API.
        return [field.name for field in self.model._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Branch)
class BranchAdmin(admin.ModelAdmin):
    list_display = ['name', 'code', 'organization', 'status', 'phone']
    list_filter = ['status', 'organization']
    search_fields = ['name', 'code']
    ordering = ['organization', 'name']

    def get_readonly_fields(self, request, obj=None):
        # Existing branch ownership is immutable; creation still needs a tenant selector.
        fields = [field.name for field in self.model._meta.fields]
        if obj is None:
            return [field for field in fields if field != 'organization']
        return fields

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class SubscriptionDeviceInline(admin.TabularInline):
    model = SubscriptionDevice
    extra = 0
    can_delete = False
    raw_id_fields = ['device']
    fields = ['device', 'start_date', 'end_date', 'assigned_at', 'unassigned_at']
    readonly_fields = [field.name for field in SubscriptionDevice._meta.fields]

    def has_add_permission(self, request, obj=None):
        return False


class SubscriptionPaymentInline(admin.TabularInline):
    model = SubscriptionPayment
    extra = 0
    can_delete = False
    fields = ['amount', 'received_at', 'description']
    readonly_fields = [field.name for field in SubscriptionPayment._meta.fields]

    def has_add_permission(self, request, obj=None):
        return False


class SubscriptionPaymentReversalInline(admin.TabularInline):
    model = SubscriptionPaymentReversal
    extra = 0
    can_delete = False
    fields = ['amount', 'reason', 'performed_by', 'created_at']
    readonly_fields = [field.name for field in SubscriptionPaymentReversal._meta.fields]

    def has_add_permission(self, request, obj=None):
        return False


class EffectiveSubscriptionStatusFilter(admin.SimpleListFilter):
    title = 'وضعیت مؤثر قرارداد'
    parameter_name = 'effective_status'

    def lookups(self, request, model_admin):
        return (
            ('active', 'فعال'),
            ('pending', 'در انتظار شروع'),
            ('suspended', 'تعلیق‌شده'),
            ('expired', 'منقضی‌شده'),
            ('cancelled', 'لغوشده'),
        )

    def queryset(self, request, queryset):
        value = self.value()
        today = timezone.localdate()
        if value == 'expired':
            return queryset.filter(
                Q(status='expired')
                | Q(status='active', end_date__lt=today)
            )
        if value == 'pending':
            return queryset.filter(
                status='active', start_date__gt=today, end_date__gte=today
            )
        if value == 'active':
            return queryset.filter(
                status='active', start_date__lte=today, end_date__gte=today
            )
        if value in {'suspended', 'cancelled'}:
            return queryset.filter(status=value)
        return queryset


@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display = [
        'contract_number',
        'get_customer_name',
        'customer_type',
        'start_date',
        'end_date',
        'effective_status_display',
        'price',
        'days_until_expiry_display',
    ]
    list_filter = [EffectiveSubscriptionStatusFilter, 'customer_type', 'start_date', 'end_date']
    search_fields = ['contract_number', 'organization__name', 'user__username']
    ordering = ['-created_at']
    inlines = [SubscriptionDeviceInline, SubscriptionPaymentInline]
    raw_id_fields = ['organization', 'user']
    # Contract identity, dates and state change only through audited API actions.
    readonly_fields = [field.name for field in Subscription._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description='وضعیت مؤثر')
    def effective_status_display(self, obj):
        return obj.computed_status

    def days_until_expiry_display(self, obj):
        d = obj.days_until_expiry
        if d < 0:
            return f'منقضی ({abs(d)} روز پیش)'
        if d <= 30:
            return f'{d} روز (نزدیک)'
        return f'{d} روز'
    days_until_expiry_display.short_description = 'روز تا پایان'


@admin.register(SubscriptionDevice)
class SubscriptionDeviceAdmin(admin.ModelAdmin):
    list_display = [
        'subscription', 'device', 'start_date', 'end_date',
        'is_active', 'assigned_at', 'unassigned_at',
    ]
    list_filter = ['start_date', 'end_date', 'unassigned_at']
    search_fields = ['device__imei', 'subscription__contract_number']
    raw_id_fields = ['device', 'subscription']
    readonly_fields = [field.name for field in SubscriptionDevice._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SubscriptionPayment)
class SubscriptionPaymentAdmin(admin.ModelAdmin):
    list_display = ['subscription', 'amount', 'received_at', 'created_at']
    list_filter = ['received_at']
    search_fields = ['subscription__contract_number', 'description']
    raw_id_fields = ['subscription']
    readonly_fields = [field.name for field in SubscriptionPayment._meta.fields]
    inlines = [SubscriptionPaymentReversalInline]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(OrganizationAuditEvent)
class OrganizationAuditEventAdmin(admin.ModelAdmin):
    list_display = ['created_at', 'entity_type', 'entity_label', 'event_type', 'actor']
    list_filter = ['entity_type', 'event_type', 'created_at']
    search_fields = ['entity_label', 'organization__name', 'reason']
    readonly_fields = [field.name for field in OrganizationAuditEvent._meta.fields]
    ordering = ['-created_at', '-pk']

    def has_add_permission(self, request):
        return False

    def has_view_permission(self, request, obj=None):
        return bool(request.user.is_active and request.user.is_staff)

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False



@admin.register(SubscriptionPaymentReversal)
class SubscriptionPaymentReversalAdmin(admin.ModelAdmin):
    list_display = ['created_at', 'payment', 'amount', 'performed_by']
    list_filter = ['created_at']
    search_fields = ['payment__subscription__contract_number', 'reason']
    readonly_fields = [field.name for field in SubscriptionPaymentReversal._meta.fields]
    ordering = ['-created_at', '-pk']

    def has_add_permission(self, request):
        return False

    def has_view_permission(self, request, obj=None):
        return bool(request.user.is_active and request.user.is_staff)

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SubscriptionPaymentReversalAllocation)
class SubscriptionPaymentReversalAllocationAdmin(admin.ModelAdmin):
    list_display = ['created_at', 'reversal', 'allocation', 'amount']
    readonly_fields = [field.name for field in SubscriptionPaymentReversalAllocation._meta.fields]
    ordering = ['-created_at', '-pk']

    def has_add_permission(self, request):
        return False

    def has_view_permission(self, request, obj=None):
        return bool(request.user.is_active and request.user.is_staff)

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
