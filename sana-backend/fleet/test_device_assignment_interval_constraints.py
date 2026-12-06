from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from fleet.models import Device, DeviceCustomerAccessPeriod, DeviceOwnershipHistory
from organizations.models import Organization, Subscription, SubscriptionDevice


class DeviceAssignmentIntervalTests(TestCase):
    def setUp(self):
        self.organization = Organization.objects.create(
            name='Assignment Interval Organization',
            code='ASSIGNMENT-INTERVAL-ORG',
        )
        today = timezone.localdate()
        self.subscription = Subscription.objects.create(
            contract_number='ASSIGNMENT-INTERVAL-CONTRACT',
            customer_type='organization',
            organization=self.organization,
            start_date=today - timedelta(days=30),
            end_date=today + timedelta(days=30),
            status='active',
        )
        self.device = Device.objects.create(
            imei='860000000009801',
            organization=self.organization,
            management_status='installed',
        )
        self.base = timezone.now() - timedelta(days=5)

    def test_subscription_device_save_rejects_historical_overlap_and_allows_boundary(self):
        first = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=self.device,
            start_date=self.subscription.start_date,
            end_date=self.subscription.end_date,
        )
        first_end = self.base + timedelta(days=1)
        SubscriptionDevice.objects.filter(pk=first.pk).update(
            assigned_at=self.base,
            unassigned_at=first_end,
        )

        second = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=self.device,
            start_date=self.subscription.start_date,
            end_date=self.subscription.end_date,
        )
        second.assigned_at = self.base + timedelta(hours=12)
        second.unassigned_at = self.base + timedelta(days=2)
        with self.assertRaises(ValidationError):
            second.save(update_fields=['assigned_at', 'unassigned_at'])

        # Half-open intervals allow a new assignment to begin exactly when
        # the previous technical assignment ended.
        second.assigned_at = first_end
        second.save(update_fields=['assigned_at', 'unassigned_at'])

    def test_subscription_device_rejects_reversed_technical_assignment_times(self):
        link = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=self.device,
            start_date=self.subscription.start_date,
            end_date=self.subscription.end_date,
        )
        invalid_end = link.assigned_at - timedelta(seconds=1)
        link.unassigned_at = invalid_end
        with self.assertRaises(ValidationError):
            link.save(update_fields=['unassigned_at'])

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                SubscriptionDevice.objects.filter(pk=link.pk).update(
                    unassigned_at=invalid_end,
                )

    def test_customer_access_save_rejects_overlap_and_allows_boundary(self):
        first_end = self.base + timedelta(days=1)
        DeviceCustomerAccessPeriod.objects.create(
            device=self.device,
            organization=self.organization,
            subscription=self.subscription,
            started_at=self.base,
            ended_at=first_end,
        )
        second = DeviceCustomerAccessPeriod(
            device=self.device,
            organization=self.organization,
            subscription=self.subscription,
            started_at=self.base + timedelta(hours=12),
            ended_at=self.base + timedelta(days=2),
        )
        with self.assertRaises(ValidationError):
            second.save()

        second.started_at = first_end
        second.save()

    def test_ownership_save_rejects_overlap_and_allows_boundary(self):
        first_end = self.base + timedelta(days=1)
        DeviceOwnershipHistory.objects.create(
            device=self.device,
            organization=self.organization,
            started_at=self.base,
            ended_at=first_end,
        )
        second = DeviceOwnershipHistory(
            device=self.device,
            organization=self.organization,
            started_at=self.base + timedelta(hours=12),
            ended_at=self.base + timedelta(days=2),
        )
        with self.assertRaises(ValidationError):
            second.save()

        second.started_at = first_end
        second.save()

    def test_database_constraints_reject_overlaps_even_when_model_save_is_bypassed(self):
        # SubscriptionDevice: move the second interval back into the first
        # interval through QuerySet.update(), which bypasses model save hooks.
        first_link = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=self.device,
            start_date=self.subscription.start_date,
            end_date=self.subscription.end_date,
        )
        first_end = self.base + timedelta(days=1)
        SubscriptionDevice.objects.filter(pk=first_link.pk).update(
            assigned_at=self.base,
            unassigned_at=first_end,
        )
        second_link = SubscriptionDevice.objects.create(
            subscription=self.subscription,
            device=self.device,
            start_date=self.subscription.start_date,
            end_date=self.subscription.end_date,
        )
        second_end = self.base + timedelta(days=2)
        SubscriptionDevice.objects.filter(pk=second_link.pk).update(
            assigned_at=first_end,
            unassigned_at=second_end,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                SubscriptionDevice.objects.filter(pk=second_link.pk).update(
                    assigned_at=self.base + timedelta(hours=12),
                )

        # Customer access periods have the same database-level protection.
        first_access = DeviceCustomerAccessPeriod.objects.create(
            device=self.device,
            organization=self.organization,
            subscription=self.subscription,
            started_at=self.base,
            ended_at=first_end,
        )
        second_access = DeviceCustomerAccessPeriod.objects.create(
            device=self.device,
            organization=self.organization,
            subscription=self.subscription,
            started_at=first_end,
            ended_at=second_end,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                DeviceCustomerAccessPeriod.objects.filter(pk=second_access.pk).update(
                    started_at=self.base + timedelta(hours=12),
                )

        # Legal ownership history is protected independently as well.
        first_ownership = DeviceOwnershipHistory.objects.create(
            device=self.device,
            organization=self.organization,
            started_at=self.base,
            ended_at=first_end,
        )
        second_ownership = DeviceOwnershipHistory.objects.create(
            device=self.device,
            organization=self.organization,
            started_at=first_end,
            ended_at=second_end,
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                DeviceOwnershipHistory.objects.filter(pk=second_ownership.pk).update(
                    started_at=self.base + timedelta(hours=12),
                )
