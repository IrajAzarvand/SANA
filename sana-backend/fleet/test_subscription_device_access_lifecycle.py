from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from fleet.customer_access import active_customer_access_periods
from fleet.models import Device, DeviceCustomerAccessPeriod
from organizations.models import Branch, Organization, Subscription, SubscriptionDevice


class SubscriptionDeviceAccessLifecycleTests(TestCase):
    """Contract lifecycle changes must gate device access without corrupting history."""

    def setUp(self):
        self.now = timezone.now()
        today = timezone.localdate(self.now)

        self.organization = Organization.objects.create(
            name='Subscription Access Lifecycle Organization',
            code='SUB-ACCESS-LIFECYCLE-ORG',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='Subscription Access Lifecycle Branch',
            code='SUB-ACCESS-LIFECYCLE-BR',
        )
        self.device = Device.objects.create(
            imei='860000000009991',
            organization=self.organization,
            branch=self.branch,
            management_status='installed',
        )
        self.subscription = Subscription.objects.create(
            contract_number='SUB-ACCESS-LIFECYCLE-001',
            customer_type='organization',
            organization=self.organization,
            start_date=today - timedelta(days=3),
            end_date=today + timedelta(days=10),
            status='active',
        )
        self.link = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=self.device,
            start_date=self.subscription.start_date,
            end_date=self.subscription.end_date,
        )
        SubscriptionDevice.objects.filter(pk=self.link.pk).update(
            assigned_at=self.now - timedelta(hours=1),
        )
        self.period = DeviceCustomerAccessPeriod.objects.create(
            device=self.device,
            organization=self.organization,
            subscription=self.subscription,
            branch=self.branch,
            started_at=self.now - timedelta(minutes=30),
            reason='contract_assignment',
        )

        admin = User.objects.create_user(
            username='subscription_access_lifecycle_admin',
            password='test-password',
            role='site_admin',
            account_type='admin',
            is_staff=True,
            is_superuser=True,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=admin)

    def has_branch_access(self):
        return active_customer_access_periods(
            organization_id=self.organization.pk,
            branch_id=self.branch.pk,
            now=timezone.now(),
        ).filter(device=self.device).exists()

    def test_suspend_revokes_access_without_destroying_assignment_history(self):
        self.assertTrue(self.has_branch_access())

        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/suspend/',
            {'notes': 'تعلیق برای آزمون چرخه دسترسی'},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.subscription.refresh_from_db()
        self.link.refresh_from_db()
        self.period.refresh_from_db()
        self.device.refresh_from_db()

        self.assertEqual(self.subscription.status, 'suspended')
        self.assertFalse(self.has_branch_access())
        self.assertIsNone(self.link.unassigned_at)
        self.assertIsNone(self.period.ended_at)
        self.assertEqual(self.device.branch_id, self.branch.pk)
        self.assertEqual(
            self.subscription.operations.get(operation_type='suspend').old_status,
            'active',
        )

    def test_activation_restores_access_using_the_same_assignment_history(self):
        suspend_response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/suspend/',
            {'notes': 'تعلیق برای آزمون چرخه دسترسی'},
            format='json',
        )
        self.assertEqual(suspend_response.status_code, 200, suspend_response.data)
        self.assertFalse(self.has_branch_access())

        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/activate/',
            {},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.subscription.refresh_from_db()
        self.link.refresh_from_db()
        self.period.refresh_from_db()

        self.assertEqual(self.subscription.status, 'active')
        self.assertTrue(self.has_branch_access())
        self.assertIsNone(self.link.unassigned_at)
        self.assertIsNone(self.period.ended_at)
        self.assertEqual(
            self.subscription.operations.filter(
                operation_type__in=('suspend', 'activate')
            ).count(),
            2,
        )
        self.assertEqual(
            SubscriptionDevice.objects.filter(device=self.device).count(),
            1,
        )
        self.assertEqual(
            DeviceCustomerAccessPeriod.objects.filter(device=self.device).count(),
            1,
        )

    def test_natural_expiry_revokes_access_without_rewriting_history(self):
        self.subscription.end_date = timezone.localdate() - timedelta(days=1)
        self.subscription.save(update_fields=['end_date'])

        self.assertEqual(self.subscription.computed_status, 'expired')
        self.assertFalse(self.has_branch_access())

        self.link.refresh_from_db()
        self.period.refresh_from_db()
        self.assertIsNone(self.link.unassigned_at)
        self.assertIsNone(self.period.ended_at)
        self.assertTrue(
            SubscriptionDevice.objects.filter(
                pk=self.link.pk,
                unassigned_at__isnull=True,
            ).exists()
        )
        self.assertTrue(
            DeviceCustomerAccessPeriod.objects.filter(
                pk=self.period.pk,
                ended_at__isnull=True,
            ).exists()
        )

    def test_renewal_after_natural_expiry_preserves_expired_state_and_access_revoked(self):
        expired_end_date = timezone.localdate() - timedelta(days=1)
        self.subscription.end_date = expired_end_date
        self.subscription.save(update_fields=['end_date'])
        # Natural expiry must remain expired after renewal; extending the term
        # does not itself activate the contract or restore customer access.
        self.link.end_date = expired_end_date
        self.link.save(update_fields=['end_date'])
        self.assertFalse(self.has_branch_access())

        renewed_end_date = (timezone.localdate() + timedelta(days=30)).isoformat()
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/renew/',
            {'new_end_date': renewed_end_date},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.subscription.refresh_from_db()
        self.link.refresh_from_db()
        self.period.refresh_from_db()

        self.assertEqual(self.subscription.end_date.isoformat(), renewed_end_date)
        self.assertEqual(self.subscription.status, 'expired')
        self.assertEqual(self.subscription.computed_status, 'expired')
        self.assertFalse(self.has_branch_access())
        self.assertEqual(self.link.end_date.isoformat(), renewed_end_date)
        self.assertIsNone(self.link.unassigned_at)
        self.assertIsNone(self.period.ended_at)
        self.assertEqual(
            DeviceCustomerAccessPeriod.objects.filter(device=self.device).count(),
            1,
        )

    def test_renewal_keeps_suspended_contract_suspended_and_access_revoked(self):
        suspend_response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/suspend/',
            {'notes': 'تعلیق برای آزمون چرخه دسترسی'},
            format='json',
        )
        self.assertEqual(suspend_response.status_code, 200, suspend_response.data)
        self.assertFalse(self.has_branch_access())

        renewed_end_date = (timezone.localdate() + timedelta(days=30)).isoformat()
        response = self.client.post(
            f'/api/subscriptions/{self.subscription.pk}/renew/',
            {'new_end_date': renewed_end_date},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.subscription.refresh_from_db()
        self.link.refresh_from_db()
        self.period.refresh_from_db()

        self.assertEqual(self.subscription.status, 'suspended')
        self.assertEqual(self.subscription.computed_status, 'suspended')
        self.assertEqual(self.subscription.end_date.isoformat(), renewed_end_date)
        self.assertFalse(self.has_branch_access())
        self.assertEqual(self.link.end_date.isoformat(), renewed_end_date)
        self.assertIsNone(self.link.unassigned_at)
        self.assertIsNone(self.period.ended_at)
        renewal = self.subscription.operations.get(operation_type='renew')
        self.assertEqual(renewal.old_status, 'suspended')
        self.assertEqual(renewal.new_status, 'suspended')
