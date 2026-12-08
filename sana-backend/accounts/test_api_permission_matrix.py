from types import SimpleNamespace

from django.test import SimpleTestCase
from rest_framework.permissions import IsAuthenticated

from accounts.permissions import IsMainUserOrSiteAdmin, IsSiteAdmin
from accounts.views import UserViewSet
from organizations.views import (
    CanManageOrganizationSettings,
    OrganizationViewSet,
    BranchViewSet,
    SubscriptionViewSet,
    SubscriptionDeviceViewSet,
    SubscriptionPaymentViewSet,
)
from fleet.views import (
    VehicleTypeViewSet,
    VehicleViewSet,
    DeviceViewSet,
    DriverViewSet,
    DriverVehicleAssignmentViewSet,
    DeviceOperationViewSet,
    DeviceLifecycleEventViewSet,
    DeviceOwnershipHistoryViewSet,
    DeviceCustomerAccessPeriodViewSet,
    DeviceReplacementRelationViewSet,
)


def role_user(role):
    return SimpleNamespace(
        is_authenticated=True,
        is_site_admin=role == 'site_admin',
        is_main_user=role == 'main_user',
        is_branch_manager=role == 'branch_manager',
        is_personal_user=role == 'personal_user',
        account_type={
            'site_admin': 'admin',
            'main_user': 'organization',
            'branch_manager': 'organization',
            'personal_user': 'personal',
        }[role],
    )


class BackendPermissionMatrixTests(SimpleTestCase):
    """Regression coverage for role/action permission policy at the API boundary."""

    def assert_permission(self, view_class, action, expected_permission, user=None):
        view = view_class()
        view.action = action
        if user is not None:
            view.request = SimpleNamespace(user=user)
        permissions = view.get_permissions()
        self.assertTrue(
            any(isinstance(permission, expected_permission) for permission in permissions),
            msg=f'{view_class.__name__}.{action} must include {expected_permission.__name__}',
        )

    def test_role_permissions_reject_anonymous_and_non_privileged_roles(self):
        anonymous = SimpleNamespace(is_authenticated=False)
        for permission_class in (IsSiteAdmin, IsMainUserOrSiteAdmin):
            with self.subTest(permission=permission_class.__name__, role='anonymous'):
                self.assertFalse(
                    permission_class().has_permission(
                        SimpleNamespace(user=anonymous, method='POST'), None
                    )
                )

        for role in ('branch_manager', 'personal_user'):
            with self.subTest(permission='IsSiteAdmin', role=role):
                self.assertFalse(
                    IsSiteAdmin().has_permission(
                        SimpleNamespace(user=role_user(role), method='POST'), None
                    )
                )
            with self.subTest(permission='IsMainUserOrSiteAdmin', role=role):
                self.assertFalse(
                    IsMainUserOrSiteAdmin().has_permission(
                        SimpleNamespace(user=role_user(role), method='POST'), None
                    )
                )

        for role in ('site_admin', 'main_user'):
            with self.subTest(permission='IsMainUserOrSiteAdmin', role=role):
                self.assertTrue(
                    IsMainUserOrSiteAdmin().has_permission(
                        SimpleNamespace(user=role_user(role), method='POST'), None
                    )
                )

    def test_organization_and_branch_mutations_have_explicit_role_boundaries(self):
        self.assert_permission(OrganizationViewSet, 'create', IsSiteAdmin)
        self.assert_permission(OrganizationViewSet, 'archive', IsSiteAdmin)
        self.assert_permission(OrganizationViewSet, 'restore', IsSiteAdmin)
        self.assert_permission(
            OrganizationViewSet, 'update', CanManageOrganizationSettings
        )
        self.assert_permission(BranchViewSet, 'create', IsMainUserOrSiteAdmin)
        self.assert_permission(BranchViewSet, 'update', IsMainUserOrSiteAdmin)
        self.assert_permission(BranchViewSet, 'archive', IsSiteAdmin)
        self.assert_permission(BranchViewSet, 'restore', IsSiteAdmin)

    def test_contract_and_financial_mutations_are_site_admin_only(self):
        for action in (
            'create', 'renew', 'modify', 'revise_installment_plan',
            'suspend', 'activate', 'cancel',
        ):
            with self.subTest(action=action):
                self.assert_permission(SubscriptionViewSet, action, IsSiteAdmin)

        self.assert_permission(SubscriptionViewSet, 'next_number', IsMainUserOrSiteAdmin)
        for view_class, actions in (
            (SubscriptionDeviceViewSet, ('create', 'allocate', 'release')),
            (SubscriptionPaymentViewSet, ('create', 'allocate')),
        ):
            for action in actions:
                with self.subTest(view=view_class.__name__, action=action):
                    self.assert_permission(view_class, action, IsSiteAdmin)

    def test_fleet_mutation_policy_is_explicit_for_each_role(self):
        for view_class in (VehicleTypeViewSet, DriverViewSet, DriverVehicleAssignmentViewSet):
            for action in ('create', 'update', 'partial_update'):
                with self.subTest(view=view_class.__name__, action=action):
                    self.assert_permission(view_class, action, IsMainUserOrSiteAdmin)

        for view_class in (VehicleTypeViewSet, VehicleViewSet, DriverViewSet):
            self.assert_permission(view_class, 'restore', IsSiteAdmin)

        for action in ('create', 'update', 'partial_update', 'archive', 'restore'):
            with self.subTest(view='DeviceViewSet', action=action):
                self.assert_permission(DeviceViewSet, action, IsSiteAdmin)

        self.assert_permission(
            VehicleViewSet, 'create', IsAuthenticated, user=role_user('personal_user')
        )
        self.assert_permission(
            VehicleViewSet, 'create', IsMainUserOrSiteAdmin, user=role_user('main_user')
        )

    def test_internal_device_history_and_operations_are_not_customer_writable(self):
        for view_class in (
            DeviceOperationViewSet,
            DeviceLifecycleEventViewSet,
            DeviceOwnershipHistoryViewSet,
            DeviceCustomerAccessPeriodViewSet,
        ):
            with self.subTest(view=view_class.__name__):
                self.assert_permission(view_class, 'list', IsSiteAdmin)

        self.assert_permission(
            DeviceReplacementRelationViewSet, 'list', IsAuthenticated
        )

    def test_user_management_mutations_are_not_available_to_branch_or_personal_users(self):
        for action in ('create', 'update', 'partial_update', 'archive', 'restore'):
            with self.subTest(action=action):
                self.assert_permission(UserViewSet, action, IsMainUserOrSiteAdmin)

        self.assert_permission(UserViewSet, 'me', IsAuthenticated)
