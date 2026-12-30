from rest_framework import serializers
from drf_spectacular.utils import extend_schema_field
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.utils import timezone
from django.contrib.auth import get_user_model
from rest_framework.exceptions import AuthenticationFailed, ValidationError
from rest_framework_simplejwt.serializers import (
    TokenObtainPairSerializer,
    TokenRefreshSerializer,
    TokenVerifySerializer,
)
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.tokens import RefreshToken, UntypedToken
from .models import User, UserSession
from organizations.models import Branch, Organization
from .session_utils import (
    get_idle_timeout,
    get_session_for_token,
    get_session_lifetime,
    touch_session,
)
from .user_assignment import validate_branch_manager_slot, validate_user_assignment


class UserOrganizationDataSchemaSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    name = serializers.CharField(read_only=True)
    code = serializers.CharField(read_only=True)
    registration_number = serializers.CharField(read_only=True)
    economy_code = serializers.CharField(read_only=True)
    phone = serializers.CharField(read_only=True)
    email = serializers.CharField(read_only=True)
    address = serializers.CharField(read_only=True)
    website = serializers.CharField(read_only=True)
    status = serializers.CharField(read_only=True)


class UserSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(read_only=True)
    organization_name = serializers.SerializerMethodField()
    branch_name = serializers.CharField(source='branch.name', read_only=True)

    # اطلاعات کامل سازمان
    organization_data = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id', 'username', 'email', 'mobile',
            'first_name', 'last_name', 'full_name', 'national_id',
            'address',
            'account_type', 'role', 'default_landing_page', 'theme', 'map_matching_enabled',
            'organization', 'organization_name', 'organization_data',
            'branch', 'branch_name',
            'is_active', 'archived_at', 'archived_by', 'date_joined',
        ]
        read_only_fields = ['id', 'date_joined', 'archived_at', 'archived_by', 'map_matching_enabled']

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request')
        if not getattr(getattr(request, 'user', None), 'is_site_admin', False):
            data.pop('map_matching_enabled', None)
        if request and getattr(request.user, 'is_branch_manager', False):
            # A branch manager may see their own branch, but not parent-organization identifiers.
            data['organization'] = None
            data['organization_name'] = None
            data['organization_data'] = None
        return data

    @extend_schema_field(serializers.CharField(allow_null=True, read_only=True))
    def get_organization_name(self, obj):
        if obj.organization_id:
            return obj.organization.name
        if obj.branch_id and obj.branch.organization_id:
            return obj.branch.organization.name
        return None

    @extend_schema_field(UserOrganizationDataSchemaSerializer(allow_null=True))
    def get_organization_data(self, obj):
        """اطلاعات کامل سازمان را فقط به نقش‌های مجاز نمایش بده."""
        request = self.context.get('request')
        if request and getattr(request.user, 'is_branch_manager', False):
            return None
        if not obj.organization_id:
            return None
        org = obj.organization
        return {
            'id': org.id,
            'name': org.name,
            'code': org.code,
            'registration_number': org.registration_number,
            'economy_code': org.economy_code,
            'phone': org.phone,
            'email': org.email,
            'address': org.address,
            'website': org.website,
            'status': 'suspended' if org.status == 'inactive' else org.status,
        }

class UserCreateSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)

    class Meta:
        model = User
        fields = [
            'username', 'password', 'email', 'mobile',
            'first_name', 'last_name', 'national_id',
            'account_type', 'role', 'default_landing_page',
            'organization', 'branch', 'address',
        ]

    def validate(self, attrs):
        request = self.context.get('request')
        actor = getattr(request, 'user', None)

        # Apply the same configured password policy used by password changes.
        candidate = User(
            username=attrs.get('username', ''),
            first_name=attrs.get('first_name', ''),
            last_name=attrs.get('last_name', ''),
            email=attrs.get('email', ''),
        )
        try:
            validate_password(attrs.get('password', ''), user=candidate)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({'password': exc.messages})

        if actor and actor.is_main_user:
            branch = attrs.get('branch')
            if not actor.organization_id:
                raise serializers.ValidationError('مدیر شرکت فاقد سازمان معتبر است.')
            if attrs.get('role') != 'branch_manager' or attrs.get('account_type') != 'organization':
                raise serializers.ValidationError('مدیر شرکت فقط می‌تواند مدیر شعبه برای سازمان خودش ایجاد کند.')
            if not branch or branch.organization_id != actor.organization_id:
                raise serializers.ValidationError({'branch': 'شعبه باید متعلق به سازمان خودتان باشد.'})
            attrs['organization'] = actor.organization
        organization = attrs.get('organization')
        branch = attrs.get('branch')
        role = attrs.get('role')
        account_type = attrs.get('account_type')
        landing_page = attrs.get('default_landing_page', 'dashboard')
        if not User.is_landing_page_allowed(role, landing_page):
            raise serializers.ValidationError({
                'default_landing_page': 'صفحه انتخاب‌شده برای نقش این کاربر مجاز نیست.'
            })
        try:
            organization, branch = validate_user_assignment(
                role,
                account_type,
                organization,
                branch,
                require_active=True,
            )
        except DjangoValidationError as exc:
            detail = getattr(exc, 'message_dict', None) or exc.messages
            raise serializers.ValidationError(detail) from exc

        attrs['organization'] = organization
        attrs['branch'] = branch
        return attrs

    @transaction.atomic
    def create(self, validated_data):
        password = validated_data.pop('password')
        organization = validated_data.get('organization')
        branch = validated_data.get('branch')

        # Re-lock and re-check tenant rows so a concurrent archive/deactivation
        # cannot slip between serializer validation and account creation.
        if branch is not None:
            branch = Branch.objects.select_for_update().select_related('organization').get(pk=branch.pk)
        if organization is not None:
            organization = Organization.objects.select_for_update().get(pk=organization.pk)
        elif branch is not None:
            organization = Organization.objects.select_for_update().get(pk=branch.organization_id)
        try:
            organization, branch = validate_user_assignment(
                validated_data['role'],
                validated_data['account_type'],
                organization,
                branch,
                require_active=True,
            )
        except DjangoValidationError as exc:
            detail = getattr(exc, 'message_dict', None) or exc.messages
            raise serializers.ValidationError(detail) from exc

        try:
            if validated_data['role'] == 'branch_manager':
                validate_branch_manager_slot(branch)
        except DjangoValidationError as exc:
            detail = getattr(exc, 'message_dict', None) or exc.messages
            raise serializers.ValidationError(detail) from exc

        validated_data['organization'] = organization
        validated_data['branch'] = branch
        user = User(**validated_data)
        user.set_password(password)
        # Match the persisted creation time after password hashing so a slow
        # hasher cannot make a new account appear to have been edited.
        user.date_joined = timezone.now()
        # Keep Django admin access aligned when a site administrator is created.
        user.is_staff = user.role == 'site_admin'
        user.is_superuser = user.role == 'site_admin'
        user.save()
        return user


class UserUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = [
            'email', 'mobile', 'first_name', 'last_name', 'national_id',
            'address', 'branch', 'default_landing_page',
        ]

    def get_fields(self):
        fields = super().get_fields()
        request = self.context.get('request')
        actor = getattr(request, 'user', None)
        view = self.context.get('view')
        if getattr(view, 'swagger_fake_view', False):
            # Schema generation has no real role. Document the union of fields
            # that authorized main users and site admins may update.
            fields.update({
                'role': serializers.ChoiceField(choices=User.ROLE_CHOICES, required=False),
                'account_type': serializers.ChoiceField(choices=User.ACCOUNT_TYPE_CHOICES, required=False),
                'organization': serializers.PrimaryKeyRelatedField(
                    queryset=Organization.objects.all(),
                    required=False, allow_null=True,
                ),
                'is_active': serializers.BooleanField(required=False),
            })
        if getattr(actor, 'is_authenticated', False) and actor.is_main_user:
            fields['is_active'] = serializers.BooleanField(required=False)
        if getattr(actor, 'is_authenticated', False) and actor.is_site_admin:
            fields.update({
                'role': serializers.ChoiceField(choices=User.ROLE_CHOICES, required=False),
                'account_type': serializers.ChoiceField(choices=User.ACCOUNT_TYPE_CHOICES, required=False),
                'organization': serializers.PrimaryKeyRelatedField(
                    queryset=Organization.objects.all(),
                    required=False, allow_null=True,
                ),
                'is_active': serializers.BooleanField(required=False),
            })
        return fields

    def validate(self, attrs):
        request = self.context.get('request')
        actor = getattr(request, 'user', None)
        if getattr(actor, 'is_authenticated', False) and actor.is_main_user:
            if 'branch' in attrs:
                branch = attrs['branch']
                if branch and branch.organization_id != actor.organization_id:
                    raise serializers.ValidationError({'branch': 'شعبه باید متعلق به سازمان خودتان باشد.'})
                if branch is None:
                    raise serializers.ValidationError({'branch': 'مدیر شعبه باید به یک شعبه متصل باشد.'})
            if self.instance and self.instance.role != 'branch_manager':
                raise serializers.ValidationError('مدیر شرکت فقط می‌تواند حساب مدیران شعبه را مدیریت کند.')
        organization = attrs.get('organization', getattr(self.instance, 'organization', None))
        branch = attrs.get('branch', getattr(self.instance, 'branch', None))
        role = attrs.get('role', getattr(self.instance, 'role', None))
        account_type = attrs.get('account_type', getattr(self.instance, 'account_type', None))
        expected_type = {
            'site_admin': 'admin',
            'main_user': 'organization',
            'branch_manager': 'organization',
            'personal_user': 'personal',
        }.get(role)
        if expected_type and account_type != expected_type:
            raise serializers.ValidationError({'account_type': 'نوع حساب با نقش انتخاب‌شده سازگار نیست.'})
        if branch and organization and branch.organization_id != organization.id:
            raise serializers.ValidationError({'branch': 'شعبه انتخاب‌شده متعلق به سازمان انتخاب‌شده نیست.'})
        if branch and not organization:
            attrs['organization'] = branch.organization
            organization = branch.organization
        if role == 'branch_manager' and (not organization or not branch):
            raise serializers.ValidationError({'branch': 'برای مدیر شعبه، انتخاب شرکت و شعبه الزامی است.'})
        if role == 'main_user' and not organization:
            raise serializers.ValidationError({'organization': 'برای مدیر شرکت، انتخاب شرکت الزامی است.'})
        if role == 'main_user' and branch:
            raise serializers.ValidationError({'branch': 'مدیر شرکت نباید به یک شعبه خاص متصل باشد.'})
        if role in {'site_admin', 'personal_user'} and (organization or branch):
            raise serializers.ValidationError('ادمین سایت و کاربر شخصی نباید به شرکت یا شعبه سازمانی متصل باشند.')

        assignment_changed = bool(
            self.instance and (
                role != self.instance.role
                or account_type != self.instance.account_type
                or getattr(organization, 'pk', None) != self.instance.organization_id
                or getattr(branch, 'pk', None) != self.instance.branch_id
            )
        )
        try:
            organization, branch = validate_user_assignment(
                role,
                account_type,
                organization,
                branch,
                require_active=assignment_changed,
            )
        except DjangoValidationError as exc:
            detail = getattr(exc, 'message_dict', None) or exc.messages
            raise serializers.ValidationError(detail) from exc

        if 'organization' in attrs or ('branch' in attrs and branch is not None):
            attrs['organization'] = organization
        if 'branch' in attrs:
            attrs['branch'] = branch

        landing_page = attrs.get('default_landing_page', self.instance.default_landing_page if self.instance else 'dashboard')
        if not User.is_landing_page_allowed(role, landing_page):
            if self.instance and role != self.instance.role and 'default_landing_page' not in attrs:
                attrs['default_landing_page'] = 'dashboard'
            else:
                raise serializers.ValidationError({
                    'default_landing_page': 'صفحه انتخاب‌شده برای نقش این کاربر مجاز نیست.'
                })

        if self.instance and self.instance.archived_at and attrs.get('is_active') is True:
            raise serializers.ValidationError({
                'is_active': 'برای فعال‌سازی حساب بایگانی‌شده ابتدا آن را بازیابی کنید.'
            })

        if self.instance and actor:
            resulting_active = attrs.get('is_active', self.instance.is_active)
            if self.instance.pk == actor.pk and (
                role != 'site_admin' or not resulting_active
            ):
                raise serializers.ValidationError(
                    'امکان تنزل نقش یا غیرفعال‌سازی حساب مدیر سایتِ واردشده وجود ندارد.'
                )
        return attrs

    @transaction.atomic
    def update(self, instance, validated_data):
        resulting_role = validated_data.get('role', instance.role)
        resulting_account_type = validated_data.get('account_type', instance.account_type)
        resulting_organization = validated_data.get('organization', instance.organization)
        resulting_branch = validated_data.get('branch', instance.branch)
        resulting_active = validated_data.get('is_active', instance.is_active)

        assignment_changed = bool(
            resulting_role != instance.role
            or resulting_account_type != instance.account_type
            or getattr(resulting_organization, 'pk', None) != instance.organization_id
            or getattr(resulting_branch, 'pk', None) != instance.branch_id
        )
        if assignment_changed:
            # Re-lock tenant records and validate again so a concurrent
            # deactivation cannot race serializer validation and persistence.
            if resulting_branch is not None:
                resulting_branch = Branch.objects.select_for_update().select_related('organization').get(
                    pk=resulting_branch.pk
                )
            if resulting_organization is not None:
                resulting_organization = Organization.objects.select_for_update().get(
                    pk=resulting_organization.pk
                )
            elif resulting_branch is not None:
                resulting_organization = Organization.objects.select_for_update().get(
                    pk=resulting_branch.organization_id
                )
            try:
                resulting_organization, resulting_branch = validate_user_assignment(
                    resulting_role,
                    resulting_account_type,
                    resulting_organization,
                    resulting_branch,
                    require_active=True,
                )
            except DjangoValidationError as exc:
                detail = getattr(exc, 'message_dict', None) or exc.messages
                raise serializers.ValidationError(detail) from exc
            try:
                if resulting_role == 'branch_manager':
                    validate_branch_manager_slot(resulting_branch, user_id=instance.pk)
            except DjangoValidationError as exc:
                detail = getattr(exc, 'message_dict', None) or exc.messages
                raise serializers.ValidationError(detail) from exc

            validated_data['organization'] = resulting_organization
            validated_data['branch'] = resulting_branch

        if instance.role == 'site_admin' and (
            resulting_role != 'site_admin' or not resulting_active
        ):
            # Lock all active administrators to prevent concurrent changes from
            # removing the final active site-admin account.
            active_admin_ids = list(
                User.objects.select_for_update().filter(
                    role='site_admin', is_active=True
                ).order_by('pk').values_list('pk', flat=True)
            )
            if instance.pk in active_admin_ids and len(active_admin_ids) <= 1:
                raise serializers.ValidationError(
                    'حداقل یک مدیر سایت فعال باید در سامانه باقی بماند.'
                )

        # Application role is authoritative for Django admin permissions.
        validated_data['is_staff'] = resulting_role == 'site_admin'
        validated_data['is_superuser'] = resulting_role == 'site_admin'
        return super().update(instance, validated_data)


class UserProfileUpdateSerializer(serializers.ModelSerializer):
    """Allow an authenticated user to update only their own profile fields and theme."""

    class Meta:
        model = User
        fields = ['email', 'mobile', 'first_name', 'last_name', 'theme']


class ChangePasswordSerializer(serializers.Serializer):
    old_password = serializers.CharField(required=True, write_only=True, trim_whitespace=False)
    new_password = serializers.CharField(required=True, write_only=True, min_length=8, trim_whitespace=False)

    def validate_old_password(self, value):
        user = self.context['request'].user
        if not user.check_password(value):
            raise serializers.ValidationError('رمز عبور فعلی اشتباه است')
        return value

    def validate_new_password(self, value):
        user = self.context['request'].user
        if user.check_password(value):
            raise serializers.ValidationError('رمز عبور جدید باید با رمز فعلی متفاوت باشد')
        validate_password(value, user=user)
        return value

    def save(self):
        user = self.context['request'].user
        user.set_password(self.validated_data['new_password'])
        user.save(update_fields=['password'])
        # Password changes invalidate every browser/device session, including this one.
        UserSession.objects.filter(
            user=user,
            revoked_at__isnull=True,
        ).update(revoked_at=timezone.now())
        return user


class ContractAwareTokenRefreshSerializer(TokenRefreshSerializer):
    """Rotate refresh tokens atomically against the server-side session."""

    def validate(self, attrs):
        refresh = RefreshToken(attrs['refresh'])
        user_id = refresh.payload.get(api_settings.USER_ID_CLAIM)
        user = get_user_model().objects.filter(
            **{api_settings.USER_ID_FIELD: user_id}
        ).first()

        if user is None or not user.can_login:
            raise ValidationError({
                'detail': 'قرارداد یا دسترسی حساب شما فعال نیست. لطفاً با پشتیبانی سانا تماس بگیرید.'
            })

        # Serialize concurrent refreshes for one session. Without the row lock,
        # two tabs could both accept the same JTI and invalidate each other's
        # newly rotated token.
        invalid_session = False
        with transaction.atomic():
            session = UserSession.objects.select_for_update().filter(
                pk=refresh.payload.get('sid'),
                user=user,
                revoked_at__isnull=True,
            ).first()
            now = timezone.now()
            if session is None:
                invalid_session = True
            elif session.expires_at <= now or session.last_activity_at <= now - get_idle_timeout(session):
                session.revoked_at = now
                session.save(update_fields=['revoked_at'])
                invalid_session = True
            elif session.current_refresh_jti != refresh['jti']:
                invalid_session = True
            else:
                touch_session(session)
                data = super().validate(attrs)

                # Only the newest refresh token remains usable for this session.
                rotated_refresh = data.get('refresh')
                if rotated_refresh:
                    rotated = RefreshToken(rotated_refresh)
                    # Never let a rotated refresh token outlive the fixed absolute session expiry.
                    rotated.set_exp(from_time=now, lifetime=session.expires_at - now)
                    data['refresh'] = str(rotated)
                    session.current_refresh_jti = rotated['jti']
                    session.save(update_fields=['current_refresh_jti'])

        if invalid_session:
            raise AuthenticationFailed(
                'نشست ورود شما منقضی یا باطل شده است. لطفاً دوباره وارد شوید.'
            )
        return data


class ContractAwareTokenVerifySerializer(TokenVerifySerializer):
    """Verify JWT integrity and SANA's server-side account/session state."""

    def validate(self, attrs):
        data = super().validate(attrs)
        token = UntypedToken(attrs['token'])
        user_id = token.payload.get(api_settings.USER_ID_CLAIM)
        user = get_user_model().objects.filter(
            **{api_settings.USER_ID_FIELD: user_id}
        ).first()

        if user is None or not user.can_login:
            raise AuthenticationFailed(
                'قرارداد یا دسترسی حساب شما فعال نیست. لطفاً با پشتیبانی سانا تماس بگیرید.'
            )

        session = get_session_for_token(token, user=user)
        if session is None:
            raise AuthenticationFailed(
                'نشست ورود شما منقضی یا باطل شده است. لطفاً دوباره وارد شوید.'
            )

        # A rotated refresh token must not pass verification after its JTI
        # has been replaced, even though its JWT signature and expiry remain valid.
        if (
            token.payload.get('token_type') == 'refresh'
            and session.current_refresh_jti != token.payload.get('jti')
        ):
            raise AuthenticationFailed(
                'نشست ورود شما منقضی یا باطل شده است. لطفاً دوباره وارد شوید.'
            )

        touch_session(session)
        return data


class CustomTokenObtainPairSerializer(TokenObtainPairSerializer):
    """افزودن اطلاعات کاربر به پاسخ لاگین"""

    remember_me = serializers.BooleanField(write_only=True, required=False, default=False)

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)

        # افزودن claimهای اضافی
        token['role'] = user.role
        token['account_type'] = user.account_type
        token['full_name'] = user.full_name
        if user.organization_id and not user.is_branch_manager:
            token['organization_id'] = user.organization_id
            token['organization_name'] = user.organization.name
        if user.branch_id:
            token['branch_id'] = user.branch_id
            token['branch_name'] = user.branch.name

        return token


    def validate(self, attrs):
        data = super().validate(attrs)

        user = self.user

        # چک کردن دسترسی کاربر
        if not user.is_site_admin:
            # چک ۱: سازمان غیرفعال
            if not user.is_organization_active:
                raise serializers.ValidationError({
                    'detail': 'حساب سازمانی شما غیرفعال شده است. لطفاً با پشتیبانی سانا تماس بگیرید.'
                })

            # چک ۲: قرارداد فعال
            if not user.has_active_subscription:
                raise serializers.ValidationError({
                    'detail': 'اشتراک شما فعال نیست. لطفاً با پشتیبانی سانا تماس بگیرید.'
                })

        # Create a server-side session only after all login checks succeed.
        request = self.context.get('request')
        remember_me = bool(attrs.get('remember_me', False))
        now = timezone.now()
        session = UserSession.objects.create(
            user=user,
            created_at=now,
            last_activity_at=now,
            expires_at=now + get_session_lifetime(remember_me),
            remember_me=remember_me,
            ip_address=(request.META.get('REMOTE_ADDR') if request else None),
            user_agent=(request.META.get('HTTP_USER_AGENT', '')[:512] if request else ''),
        )
        refresh = RefreshToken(data['refresh'])
        refresh.set_exp(from_time=now, lifetime=get_session_lifetime(remember_me))
        refresh['sid'] = str(session.pk)
        session.current_refresh_jti = refresh['jti']
        session.save(update_fields=['current_refresh_jti'])
        data['refresh'] = str(refresh)
        data['access'] = str(refresh.access_token)

        # افزودن اطلاعات کامل کاربر به پاسخ
        data['user'] = UserSerializer(user, context={'request': request}).data

        # افزودن اطلاعات اشتراک
        subscription = user.active_subscription
        # Branch managers inherit contract eligibility for login, but contract
        # identifiers and financial dates are not part of their account data.
        if subscription and not user.is_branch_manager:
            data['subscription'] = {
                'contract_number': subscription.contract_number,
                'start_date': subscription.start_date,
                'end_date': subscription.end_date,
                'days_until_expiry': subscription.days_until_expiry,
                'is_expiring_soon': subscription.is_expiring_soon,
            }

        return data

    