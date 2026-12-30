from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate
from types import SimpleNamespace

from accounts.models import User
from accounts.serializers import UserSerializer
from fleet.customer_access import map_matching_authorized_devices_for_user
from fleet.models import Device
from fleet.views import DeviceViewSet
from organizations.models import Branch, Organization, Subscription, SubscriptionDevice
from organizations.views import OrganizationViewSet
from organizations.serializers import OrganizationListSerializer
from accounts.views import UserViewSet


def _cursor_connection():
    cursor = MagicMock()
    cursor_context = MagicMock()
    cursor_context.__enter__.return_value = cursor
    cursor_context.__exit__.return_value = False
    return cursor, MagicMock(cursor=MagicMock(return_value=cursor_context))


class MapMatchingCustomerPermissionEndpointTests(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.site_admin = User.objects.create_user(
            username='map-permission-site-admin',
            password='test-password',
            account_type='admin',
            role='site_admin',
        )
        self.organization = Organization.objects.create(
            name='Map Permission Organization',
            code='MAP-PERM-ORG',
        )
        self.personal_user = User.objects.create_user(
            username='map-permission-personal',
            password='test-password',
            account_type='personal',
            role='personal_user',
        )

    def test_new_customer_permissions_default_to_disabled(self):
        self.assertFalse(self.organization.map_matching_enabled)
        self.assertFalse(self.personal_user.map_matching_enabled)

    def test_site_admin_can_enable_organization_permission_and_it_is_audited(self):
        request = self.factory.post(
            '/api/organizations/1/map-matching-permission/',
            {'enabled': True},
            format='json',
        )
        force_authenticate(request, user=self.site_admin)

        response = OrganizationViewSet.as_view(
            {'post': 'map_matching_permission'}
        )(request, pk=self.organization.pk)

        self.assertEqual(response.status_code, 200)
        self.organization.refresh_from_db()
        self.assertTrue(self.organization.map_matching_enabled)
        event = self.organization.audit_events.order_by('-pk').first()
        self.assertIsNotNone(event)
        self.assertEqual(event.event_type, 'updated')
        self.assertTrue(event.changes['map_matching_enabled']['new'])

    def test_disabling_organization_permission_immediately_deletes_tenant_watchers(self):
        self.organization.map_matching_enabled = True
        self.organization.save(update_fields=['map_matching_enabled'])
        request = self.factory.post(
            '/api/organizations/1/map-matching-permission/',
            {'enabled': False},
            format='json',
        )
        force_authenticate(request, user=self.site_admin)
        cursor, connection_mock = _cursor_connection()

        with patch('organizations.views.connection', connection_mock):
            response = OrganizationViewSet.as_view(
                {'post': 'map_matching_permission'}
            )(request, pk=self.organization.pk)

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data['map_matching_enabled'])
        sql, params = cursor.execute.call_args.args
        self.assertIn('DELETE FROM gps.map_matching_watchers', sql)
        self.assertIn('organizations_branch', sql)
        self.assertEqual(params, [self.organization.pk, self.organization.pk])

    def test_site_admin_can_toggle_personal_customer_and_revoke_its_watcher(self):
        request = self.factory.post(
            '/api/users/1/map-matching-permission/',
            {'enabled': True},
            format='json',
        )
        force_authenticate(request, user=self.site_admin)
        response = UserViewSet.as_view(
            {'post': 'map_matching_permission'}
        )(request, pk=self.personal_user.pk)

        self.assertEqual(response.status_code, 200)
        self.personal_user.refresh_from_db()
        self.assertTrue(self.personal_user.map_matching_enabled)

        request = self.factory.post(
            '/api/users/1/map-matching-permission/',
            {'enabled': False},
            format='json',
        )
        force_authenticate(request, user=self.site_admin)
        cursor, connection_mock = _cursor_connection()
        with patch('accounts.views.connection', connection_mock):
            response = UserViewSet.as_view(
                {'post': 'map_matching_permission'}
            )(request, pk=self.personal_user.pk)

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data['map_matching_enabled'])
        self.assertEqual(
            cursor.execute.call_args.args,
            ('DELETE FROM gps.map_matching_watchers WHERE user_id = %s', [self.personal_user.pk]),
        )

    def test_non_site_admin_cannot_change_customer_permission(self):
        main_user = User.objects.create_user(
            username='map-permission-main-user',
            password='test-password',
            account_type='organization',
            role='main_user',
            organization=self.organization,
        )
        request = self.factory.post(
            '/api/organizations/1/map-matching-permission/',
            {'enabled': True},
            format='json',
        )
        force_authenticate(request, user=main_user)
        response = OrganizationViewSet.as_view(
            {'post': 'map_matching_permission'}
        )(request, pk=self.organization.pk)
        self.assertEqual(response.status_code, 403)

        request = self.factory.post(
            '/api/users/1/map-matching-permission/',
            {'enabled': True},
            format='json',
        )
        force_authenticate(request, user=main_user)
        response = UserViewSet.as_view(
            {'post': 'map_matching_permission'}
        )(request, pk=self.personal_user.pk)
        self.assertEqual(response.status_code, 403)

    def test_permission_flags_are_visible_only_to_site_admins(self):
        main_user = User.objects.create_user(
            username='map-permission-visibility-main',
            password='test-password',
            account_type='organization',
            role='main_user',
            organization=self.organization,
        )
        admin_request = SimpleNamespace(user=self.site_admin)
        customer_request = SimpleNamespace(user=main_user)

        self.assertIn(
            'map_matching_enabled',
            UserSerializer(self.personal_user, context={'request': admin_request}).data,
        )
        self.assertNotIn(
            'map_matching_enabled',
            UserSerializer(self.personal_user, context={'request': customer_request}).data,
        )
        self.assertIn(
            'map_matching_enabled',
            OrganizationListSerializer(self.organization, context={'request': admin_request}).data,
        )
        self.assertNotIn(
            'map_matching_enabled',
            OrganizationListSerializer(self.organization, context={'request': customer_request}).data,
        )

    def test_permission_value_must_be_boolean(self):
        request = self.factory.post(
            '/api/users/1/map-matching-permission/',
            {'enabled': 'true'},
            format='json',
        )
        force_authenticate(request, user=self.site_admin)
        response = UserViewSet.as_view(
            {'post': 'map_matching_permission'}
        )(request, pk=self.personal_user.pk)
        self.assertEqual(response.status_code, 400)


class MapMatchingCustomerInheritanceTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name='Map Inheritance Organization',
            code='MAP-INHERIT-ORG',
            map_matching_enabled=True,
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Map Inheritance Branch',
            code='MAP-INHERIT-BR',
        )
        self.main_user = User.objects.create_user(
            username='map-inherit-main',
            password='test-password',
            account_type='organization',
            role='main_user',
            organization=self.organization,
        )
        self.branch_manager = User.objects.create_user(
            username='map-inherit-branch',
            password='test-password',
            account_type='organization',
            role='branch_manager',
            organization=self.organization,
            branch=self.branch,
        )
        self.device = Device.objects.create(imei='860000000009983')

    def test_organization_permission_is_inherited_by_main_and_branch_managers(self):
        with patch(
            'fleet.customer_access.authorized_devices_for_user',
            return_value=Device.objects.filter(pk=self.device.pk),
        ):
            self.assertTrue(
                map_matching_authorized_devices_for_user(self.main_user).filter(
                    pk=self.device.pk
                ).exists()
            )
            self.assertTrue(
                map_matching_authorized_devices_for_user(self.branch_manager).filter(
                    pk=self.device.pk
                ).exists()
            )

            self.organization.map_matching_enabled = False
            self.organization.save(update_fields=['map_matching_enabled'])

            self.assertFalse(
                map_matching_authorized_devices_for_user(self.main_user).exists()
            )
            self.assertFalse(
                map_matching_authorized_devices_for_user(self.branch_manager).exists()
            )

    def test_personal_permission_is_independent(self):
        personal = User.objects.create_user(
            username='map-inherit-personal',
            password='test-password',
            account_type='personal',
            role='personal_user',
        )
        with patch(
            'fleet.customer_access.authorized_devices_for_user',
            return_value=Device.objects.filter(pk=self.device.pk),
        ):
            self.assertFalse(map_matching_authorized_devices_for_user(personal).exists())
            personal.map_matching_enabled = True
            personal.save(update_fields=['map_matching_enabled'])
            self.assertTrue(
                map_matching_authorized_devices_for_user(personal).filter(
                    pk=self.device.pk
                ).exists()
            )
