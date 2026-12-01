"""Shared validation for newly assigned user roles and organization links.

The user manager intentionally remains permissive for legacy fixtures and data
repair workflows. New application-facing creation paths should call this
validator before persisting an account.
"""
from django.core.exceptions import ValidationError


def validate_branch_manager_slot(branch, *, user_id=None):
    """Ensure a branch has at most one account assigned as its manager."""
    if branch is None:
        return

    from .models import User

    managers = User.objects.filter(
        role='branch_manager', branch_id=branch.pk, archived_at__isnull=True
    )
    if user_id is not None:
        managers = managers.exclude(pk=user_id)
    if managers.exists():
        raise ValidationError({
            'branch': 'این شعبه مدیر دارد؛ ابتدا مدیر فعلی را از سمت مدیریت این شعبه خارج کنید.'
        })


ROLE_ACCOUNT_TYPES = {
    'site_admin': 'admin',
    'main_user': 'organization',
    'branch_manager': 'organization',
    'personal_user': 'personal',
}


def validate_user_assignment(role, account_type, organization=None, branch=None, *, require_active=True):
    """Validate and normalize a user's organization/branch assignment.

    Returns the normalized (organization, branch) pair. A branch is sufficient
    to infer its parent organization, but conflicting tenant links are rejected.
    """
    expected_type = ROLE_ACCOUNT_TYPES.get(role)
    if expected_type is None:
        raise ValidationError({'role': 'نقش کاربر معتبر نیست.'})
    if account_type != expected_type:
        raise ValidationError({'account_type': 'نوع حساب با نقش انتخاب‌شده سازگار نیست.'})

    if branch is not None:
        if organization is None:
            organization = branch.organization
        elif branch.organization_id != organization.pk:
            raise ValidationError({'branch': 'شعبه انتخاب‌شده متعلق به سازمان انتخاب‌شده نیست.'})

    if role == 'branch_manager':
        if organization is None or branch is None:
            raise ValidationError({'branch': 'برای مدیر شعبه، انتخاب شرکت و شعبه الزامی است.'})
    elif role == 'main_user':
        if organization is None:
            raise ValidationError({'organization': 'برای مدیر شرکت، انتخاب شرکت الزامی است.'})
        if branch is not None:
            raise ValidationError({'branch': 'مدیر شرکت نباید به یک شعبه خاص متصل باشد.'})
    elif role in {'site_admin', 'personal_user'} and (organization is not None or branch is not None):
        raise ValidationError('ادمین سایت و کاربر شخصی نباید به شرکت یا شعبه سازمانی متصل باشند.')

    if require_active:
        if organization is not None and organization.status != 'active':
            raise ValidationError({'organization': 'ایجاد یا اتصال کاربر به شرکت غیرفعال یا بایگانی‌شده مجاز نیست.'})
        if branch is not None and branch.status != 'active':
            raise ValidationError({'branch': 'اتصال کاربر جدید به شعبه غیرفعال مجاز نیست.'})

    return organization, branch
