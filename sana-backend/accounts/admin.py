from django.contrib import admin
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from .models import User, UserSession
from .user_assignment import validate_branch_manager_slot, validate_user_assignment
from organizations.models import Branch, Organization, OrganizationAuditEvent


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ['username', 'full_name', 'role', 'account_type', 'organization', 'branch', 'is_active']
    list_filter = ['role', 'account_type', 'is_active', 'organization']
    search_fields = ['username', 'first_name', 'last_name', 'email', 'mobile']
    ordering = ['-date_joined']

    @transaction.atomic
    def save_model(self, request, obj, form, change):
        previous = (
            User.objects.select_related('organization', 'branch').get(pk=obj.pk)
            if change else None
        )
        previous_branch_org_id = (
            Branch.objects.filter(pk=previous.branch_id)
            .values_list('organization_id', flat=True).first()
            if previous and previous.branch_id else None
        )
        target_branch_org_id = (
            Branch.objects.filter(pk=obj.branch_id)
            .values_list('organization_id', flat=True).first()
            if obj.branch_id else None
        )
        old_organization_id = (
            previous.organization_id or previous_branch_org_id
            if previous else None
        )
        new_organization_id = obj.organization_id or target_branch_org_id

        organization_ids = sorted({
            value for value in (old_organization_id, new_organization_id)
            if value is not None
        })
        locked_organizations = {
            organization_id: Organization.objects.select_for_update().get(pk=organization_id)
            for organization_id in organization_ids
        }

        branch_ids = sorted({
            value for value in (
                previous.branch_id if previous else None,
                obj.branch_id,
            )
            if value is not None
        })
        locked_branches = {
            branch_id: Branch.objects.select_for_update().select_related('organization').get(
                pk=branch_id
            )
            for branch_id in branch_ids
        }

        if obj.branch_id:
            obj.branch = locked_branches[obj.branch_id]
        if obj.organization_id:
            obj.organization = locked_organizations[obj.organization_id]
        elif obj.branch_id:
            obj.organization = locked_organizations[obj.branch.organization_id]
        else:
            obj.organization = None

        assignment_changed = (
            not change
            or previous.role != obj.role
            or previous.account_type != obj.account_type
            or previous.organization_id != obj.organization_id
            or previous.branch_id != obj.branch_id
        )

        if obj.organization and obj.organization.status == 'archived':
            raise ValidationError({
                'organization': 'شرکت بایگانی‌شده فقط برای مشاهده سوابق در دسترس است.'
            })
        if obj.branch and obj.branch.status == 'archived':
            raise ValidationError({
                'branch': 'شعبه بایگانی‌شده فقط برای مشاهده سوابق در دسترس است.'
            })
        previous_branch = locked_branches.get(previous.branch_id) if previous and previous.branch_id else None

        if assignment_changed and previous:
            if old_organization_id and locked_organizations[old_organization_id].status == 'archived':
                raise ValidationError({
                    'organization': 'برای تغییر کاربران شرکت بایگانی‌شده، ابتدا شرکت را بازیابی کنید.'
                })
            if previous_branch and previous_branch.status == 'archived':
                raise ValidationError({
                    'branch': 'برای تغییر کاربران شعبه بایگانی‌شده، ابتدا شعبه را بازیابی کنید.'
                })

        try:
            obj.organization, obj.branch = validate_user_assignment(
                obj.role,
                obj.account_type,
                obj.organization,
                obj.branch,
                require_active=assignment_changed,
            )
        except ValidationError:
            raise

        if obj.role == 'branch_manager' and obj.archived_at is None:
            validate_branch_manager_slot(obj.branch, user_id=obj.pk if change else None)

        if obj.archived_at and obj.is_active:
            raise ValidationError({
                'is_active': 'برای فعال‌سازی حساب بایگانی‌شده ابتدا آن را بازیابی کنید.'
            })

        if request.user.pk == obj.pk and (
            obj.role != 'site_admin' or not obj.is_active
        ):
            raise ValidationError(
                'امکان تنزل نقش یا غیرفعال‌سازی حساب مدیر سایتِ واردشده وجود ندارد.'
            )

        previous_access_state = None
        credential_changed = bool(previous and previous.password != obj.password)
        if change:
            previous_access_state = (
                previous.role,
                previous.account_type,
                previous.organization_id,
                previous.branch_id,
                previous.is_active,
            )
            if previous.role == 'site_admin' and previous.is_active and (
                obj.role != 'site_admin' or not obj.is_active
            ):
                active_admin_ids = list(
                    User.objects.select_for_update().filter(
                        role='site_admin', is_active=True
                    ).order_by('pk').values_list('pk', flat=True)
                )
                if obj.pk in active_admin_ids and len(active_admin_ids) <= 1:
                    raise ValidationError(
                        'حداقل یک مدیر سایت فعال باید در سامانه باقی بماند.'
                    )

        def audit_snapshot(user, branch):
            if user is None:
                return None
            organization_id = user.organization_id or (
                branch.organization_id if branch else None
            )
            return {
                'id': user.pk,
                'username': user.username,
                'first_name': user.first_name,
                'last_name': user.last_name,
                'full_name': user.full_name,
                'email': user.email,
                'mobile': user.mobile,
                'national_id': user.national_id,
                'role': user.role,
                'account_type': user.account_type,
                'organization_id': organization_id,
                'branch_id': user.branch_id,
                'is_active': user.is_active,
                'archived_at': user.archived_at.isoformat() if user.archived_at else None,
            }

        old_state = audit_snapshot(previous, previous_branch)

        obj.is_staff = obj.role == 'site_admin'
        obj.is_superuser = obj.role == 'site_admin'
        super().save_model(request, obj, form, change)

        current_access_state = (
            obj.role,
            obj.account_type,
            obj.organization_id,
            obj.branch_id,
            obj.is_active,
        )
        if (
            credential_changed
            or (
                previous_access_state is not None
                and current_access_state != previous_access_state
            )
        ):
            UserSession.objects.filter(
                user=obj,
                revoked_at__isnull=True,
            ).update(revoked_at=timezone.now())

        new_branch = locked_branches.get(obj.branch_id) if obj.branch_id else None
        new_state = audit_snapshot(obj, new_branch)
        if old_state != new_state:
            contexts = set()
            if old_state and old_state['organization_id']:
                contexts.add((old_state['organization_id'], old_state['branch_id']))
            if new_state and new_state['organization_id']:
                contexts.add((new_state['organization_id'], new_state['branch_id']))

            event_type = 'assignment_changed' if assignment_changed else 'updated'
            for organization_id, branch_id in sorted(contexts):
                organization = locked_organizations.get(organization_id) or Organization.objects.get(
                    pk=organization_id
                )
                branch = locked_branches.get(branch_id) if branch_id else None
                OrganizationAuditEvent.objects.create(
                    organization=organization,
                    branch=branch,
                    entity_type='branch' if branch else 'organization',
                    entity_id=branch.pk if branch else organization.pk,
                    entity_label=branch.name if branch else organization.name,
                    event_type=event_type,
                    actor=request.user,
                    changes={
                        'user': {
                            'id': obj.pk,
                            'username': obj.username,
                            'old': old_state,
                            'new': new_state,
                        }
                    },
                )

    fieldsets = (
        (None, {'fields': ('username', 'password')}),
        ('اطلاعات شخصی', {'fields': ('first_name', 'last_name', 'email', 'mobile', 'national_id')}),
        ('نقش و دسترسی', {'fields': ('account_type', 'role', 'organization', 'branch', 'is_active', 'is_staff', 'is_superuser')}),
        ('تاریخ‌ها', {'fields': ('last_login', 'date_joined')}),
    )

    add_fieldsets = (
        (None, {
            'classes': ('wide',),
            'fields': ('username', 'password1', 'password2', 'role', 'account_type', 'organization', 'branch'),
        }),
    )

    def has_delete_permission(self, request, obj=None):
        # Account deletion must go through the archive lifecycle so historical
        # contracts, ownership, and audit references remain intact.
        return False

    def user_change_password(self, request, id, form_url=''):
        response = super().user_change_password(request, id, form_url)
        if request.method == 'POST' and response.status_code in {302, 303}:
            user = self.get_object(request, id)
            if user is not None:
                UserSession.objects.filter(
                    user=user,
                    revoked_at__isnull=True,
                ).update(revoked_at=timezone.now())
        return response

@admin.register(UserSession)
class UserSessionAdmin(admin.ModelAdmin):
    list_display = ['user', 'created_at', 'last_activity_at', 'expires_at', 'revoked_at', 'ip_address']
    list_filter = ['revoked_at', 'created_at']
    search_fields = ['user__username', 'user__first_name', 'user__last_name', 'ip_address']
    readonly_fields = [
        'id', 'user', 'created_at', 'last_activity_at', 'expires_at',
        'revoked_at', 'current_refresh_jti', 'ip_address', 'user_agent',
    ]
    ordering = ['-created_at']

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
