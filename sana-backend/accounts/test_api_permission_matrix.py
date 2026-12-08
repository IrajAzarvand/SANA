from types import SimpleNamespace

from django.test import SimpleTestCase
from rest_framework.permissions import IsAuthenticated

from accounts.permissions import IsMainUserOrSiteAdmin, IsSiteAdmin
from accounts.views import UserViewSet, LogoutView
from dashboard.views import DashboardStatsView, SiteSettingsView
from dashboard.admin_overview import AdminDashboardOverviewView
from ops_monitoring.views import LiveLogStreamView, TraccarPortOperationView, TraccarCaptureLogView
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


    def assert_action_access(self, view_class, action, method, role, expected):
        user = role_user(role)
        request = SimpleNamespace(user=user, method=method)
        view = view_class()
        view.action = action
        view.request = request
        decisions = [
            permission.has_permission(request, view)
            for permission in view.get_permissions()
        ]
        self.assertTrue(
            decisions and all(decisions) is expected,
            msg=(
                f'{view_class.__name__}.{action} must be '
                f'{"allowed" if expected else "denied"} for {role}; '
                f'permission decisions={decisions}'
            ),
        )

    def test_api_action_permission_matrix_enforces_actual_role_decisions(self):
        # These are permission-class decisions only. Tenant/object visibility
        # remains independently enforced by each viewset's queryset.
        matrix = [
            (OrganizationViewSet, 'create', 'POST', {'site_admin'}),
            (OrganizationViewSet, 'destroy', 'DELETE', {'site_admin'}),
            (OrganizationViewSet, 'archive', 'POST', {'site_admin'}),
            (OrganizationViewSet, 'restore', 'POST', {'site_admin'}),
            (OrganizationViewSet, 'update', 'PATCH', {'site_admin', 'main_user'}),
            (BranchViewSet, 'create', 'POST', {'site_admin', 'main_user'}),
            (BranchViewSet, 'update', 'PATCH', {'site_admin', 'main_user'}),
            (BranchViewSet, 'archive', 'POST', {'site_admin'}),
            (BranchViewSet, 'restore', 'POST', {'site_admin'}),
            (SubscriptionViewSet, 'create', 'POST', {'site_admin'}),
            (SubscriptionViewSet, 'update', 'PUT', {'site_admin'}),
            (SubscriptionViewSet, 'partial_update', 'PATCH', {'site_admin'}),
            (SubscriptionViewSet, 'destroy', 'DELETE', {'site_admin'}),
            (SubscriptionViewSet, 'renew', 'POST', {'site_admin'}),
            (SubscriptionViewSet, 'modify', 'POST', {'site_admin'}),
            (SubscriptionViewSet, 'revise_installment_plan', 'POST', {'site_admin'}),
            (SubscriptionViewSet, 'suspend', 'POST', {'site_admin'}),
            (SubscriptionViewSet, 'activate', 'POST', {'site_admin'}),
            (SubscriptionViewSet, 'cancel', 'POST', {'site_admin'}),
            (SubscriptionViewSet, 'next_number', 'GET', {'site_admin', 'main_user'}),
            (SubscriptionDeviceViewSet, 'create', 'POST', {'site_admin'}),
            (SubscriptionDeviceViewSet, 'update', 'PUT', {'site_admin'}),
            (SubscriptionDeviceViewSet, 'partial_update', 'PATCH', {'site_admin'}),
            (SubscriptionDeviceViewSet, 'destroy', 'DELETE', {'site_admin'}),
            (SubscriptionDeviceViewSet, 'allocate', 'POST', {'site_admin'}),
            (SubscriptionDeviceViewSet, 'release', 'POST', {'site_admin'}),
            (SubscriptionPaymentViewSet, 'create', 'POST', {'site_admin'}),
            (SubscriptionPaymentViewSet, 'update', 'PUT', {'site_admin'}),
            (SubscriptionPaymentViewSet, 'partial_update', 'PATCH', {'site_admin'}),
            (SubscriptionPaymentViewSet, 'destroy', 'DELETE', {'site_admin'}),
            (SubscriptionPaymentViewSet, 'allocate', 'POST', {'site_admin'}),
            (VehicleTypeViewSet, 'create', 'POST', {'site_admin', 'main_user'}),
            (VehicleTypeViewSet, 'update', 'PUT', {'site_admin', 'main_user'}),
            (VehicleTypeViewSet, 'partial_update', 'PATCH', {'site_admin', 'main_user'}),
            (VehicleTypeViewSet, 'archive', 'POST', {'site_admin', 'main_user'}),
            (VehicleTypeViewSet, 'restore', 'POST', {'site_admin'}),
            (VehicleViewSet, 'create', 'POST', {'site_admin', 'main_user', 'personal_user'}),
            (VehicleViewSet, 'update', 'PATCH', {'site_admin', 'main_user', 'personal_user'}),
            (VehicleViewSet, 'archive', 'POST', {'site_admin', 'main_user'}),
            (VehicleViewSet, 'destroy', 'DELETE', {'site_admin', 'main_user'}),
            (VehicleViewSet, 'restore', 'POST', {'site_admin'}),
            (DeviceViewSet, 'create', 'POST', {'site_admin'}),
            (DeviceViewSet, 'update', 'PUT', {'site_admin'}),
            (DeviceViewSet, 'partial_update', 'PATCH', {'site_admin'}),
            (DeviceViewSet, 'archive', 'POST', {'site_admin'}),
            (DeviceViewSet, 'restore', 'POST', {'site_admin'}),
            (DriverViewSet, 'create', 'POST', {'site_admin', 'main_user'}),
            (DriverViewSet, 'update', 'PUT', {'site_admin', 'main_user'}),
            (DriverViewSet, 'partial_update', 'PATCH', {'site_admin', 'main_user'}),
            (DriverViewSet, 'archive', 'POST', {'site_admin', 'main_user'}),
            (DriverViewSet, 'restore', 'POST', {'site_admin'}),
            (DriverVehicleAssignmentViewSet, 'create', 'POST', {'site_admin', 'main_user'}),
            (DriverVehicleAssignmentViewSet, 'update', 'PUT', {'site_admin', 'main_user'}),
            (DriverVehicleAssignmentViewSet, 'partial_update', 'PATCH', {'site_admin', 'main_user'}),
            (DeviceOperationViewSet, 'list', 'GET', {'site_admin'}),
            (DeviceLifecycleEventViewSet, 'list', 'GET', {'site_admin'}),
            (DeviceOwnershipHistoryViewSet, 'list', 'GET', {'site_admin'}),
            (DeviceCustomerAccessPeriodViewSet, 'list', 'GET', {'site_admin'}),
            (DeviceReplacementRelationViewSet, 'list', 'GET', {
                'site_admin', 'main_user', 'branch_manager', 'personal_user'
            }),
            (UserViewSet, 'create', 'POST', {'site_admin', 'main_user'}),
            (UserViewSet, 'update', 'PUT', {'site_admin', 'main_user'}),
            (UserViewSet, 'partial_update', 'PATCH', {'site_admin', 'main_user'}),
            (UserViewSet, 'destroy', 'DELETE', {'site_admin', 'main_user'}),
            (UserViewSet, 'restore', 'POST', {'site_admin', 'main_user'}),
            (UserViewSet, 'archive', 'POST', {'site_admin', 'main_user'}),
            (UserViewSet, 'me', 'GET', {
                'site_admin', 'main_user', 'branch_manager', 'personal_user'
            }),
            (UserViewSet, 'change_password', 'POST', {
                'site_admin', 'main_user', 'branch_manager', 'personal_user'
            }),
            (UserViewSet, 'notifications', 'GET', {
                'site_admin', 'main_user', 'branch_manager', 'personal_user'
            }),
        ]

        roles = ('site_admin', 'main_user', 'branch_manager', 'personal_user')
        for view_class, action, method, allowed_roles in matrix:
            for role in roles:
                with self.subTest(
                    view=view_class.__name__, action=action, role=role
                ):
                    self.assert_action_access(
                        view_class, action, method, role, role in allowed_roles
                    )

    def test_shared_permission_classes_cover_all_role_types(self):
        for role in ('site_admin', 'main_user', 'branch_manager', 'personal_user'):
            request = SimpleNamespace(user=role_user(role), method='GET')
            with self.subTest(permission='IsOrganizationMember', role=role):
                from accounts.permissions import IsOrganizationMember
                self.assertEqual(
                    bool(IsOrganizationMember().has_permission(request, None)),
                    role in {'site_admin', 'main_user', 'branch_manager'},
                )
            with self.subTest(permission='IsSiteAdminOrReadOnly', role=role):
                from accounts.permissions import IsSiteAdminOrReadOnly
                self.assertTrue(
                    IsSiteAdminOrReadOnly().has_permission(request, None)
                )
            request.method = 'POST'
            with self.subTest(permission='IsSiteAdminOrReadOnly write', role=role):
                from accounts.permissions import IsSiteAdminOrReadOnly
                self.assertEqual(
                    bool(IsSiteAdminOrReadOnly().has_permission(request, None)),
                    role == 'site_admin',
                )


    def test_api_view_role_boundaries_cover_dashboard_site_settings_and_monitoring(self):
        protected_site_admin_views = (
            AdminDashboardOverviewView,
            LiveLogStreamView,
            TraccarPortOperationView,
            TraccarCaptureLogView,
        )
        for view_class in protected_site_admin_views:
            for role in ('site_admin', 'main_user', 'branch_manager', 'personal_user'):
                with self.subTest(view=view_class.__name__, role=role):
                    request = SimpleNamespace(
                        user=role_user(role), method='GET'
                    )
                    view = view_class()
                    allowed = all(
                        permission.has_permission(request, view)
                        for permission in view.get_permissions()
                    )
                    self.assertEqual(allowed, role == 'site_admin')

        for role in ('site_admin', 'main_user', 'branch_manager', 'personal_user'):
            with self.subTest(view='DashboardStatsView', role=role):
                request = SimpleNamespace(user=role_user(role), method='GET')
                view = DashboardStatsView()
                self.assertTrue(all(
                    permission.has_permission(request, view)
                    for permission in view.get_permissions()
                ))

            with self.subTest(view='SiteSettingsView GET', role=role):
                request = SimpleNamespace(user=role_user(role), method='GET')
                view = SiteSettingsView()
                self.assertTrue(all(
                    permission.has_permission(request, view)
                    for permission in view.get_permissions()
                ))

            with self.subTest(view='SiteSettingsView PATCH', role=role):
                response = SiteSettingsView().patch(
                    SimpleNamespace(user=role_user(role), data={})
                )
                self.assertEqual(
                    response.status_code,
                    400 if role == 'site_admin' else 403,
                )

            with self.subTest(view='LogoutView', role=role):
                request = SimpleNamespace(user=role_user(role), method='POST')
                view = LogoutView()
                self.assertTrue(all(
                    permission.has_permission(request, view)
                    for permission in view.get_permissions()
                ))
