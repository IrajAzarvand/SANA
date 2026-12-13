from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import close_old_connections
from django.db.models import Sum
from django.test import TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from organizations.financial import create_installment_plan
from organizations.models import (
    Organization,
    Subscription,
    SubscriptionInstallmentPlan,
    SubscriptionPayment,
    SubscriptionDevice,
)
from fleet.models import Device


class ContractFinanceConcurrencyTests(TransactionTestCase):
    """PostgreSQL-backed API races; every worker uses an independent DB connection."""

    reset_sequences = True

    def setUp(self):
        today = timezone.localdate()
        self.admin = User.objects.create_user(
            username="finance_race_site_admin",
            password="test-password-123",
            account_type="admin",
            role="site_admin",
            is_staff=True,
            is_superuser=True,
        )
        self.organization = Organization.objects.create(
            name="Finance Race Organization",
            code="FIN-RACE-ORG-001",
        )
        self.contract = Subscription.objects.create(
            contract_number="FIN-RACE-001",
            customer_type="organization",
            organization=self.organization,
            start_date=today - timedelta(days=30),
            end_date=today + timedelta(days=335),
            status="active",
            price=1000,
        )
        self.plan = create_installment_plan(
            self.contract,
            {
                "scheduled_amount": 1000,
                "installment_count": 2,
                "interval_months": 1,
                "calculation_mode": "equal",
                "first_due_date": today - timedelta(days=1),
            },
            created_by=self.admin,
        )

    def _concurrently(self, *requests):
        barrier = Barrier(len(requests))

        def run_request(request):
            close_old_connections()
            try:
                user = User.objects.get(pk=self.admin.pk)
                client = APIClient()
                client.force_authenticate(user=user)
                barrier.wait(timeout=15)
                method, url, payload = request
                response = getattr(client, method)(url, payload, format="json")
                return response.status_code, response.data
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=len(requests)) as executor:
            futures = [executor.submit(run_request, request) for request in requests]
            return [future.result(timeout=45) for future in futures]

    def _revision_request(self):
        return (
            "post",
            f"/api/subscriptions/{self.contract.pk}/revise_installment_plan/",
            {
                "installment_count": 2,
                "interval_months": 1,
                "calculation_mode": "equal",
                "surplus_policy": "credit",
            },
        )

    def _payment_request(self, amount=200):
        return (
            "post",
            "/api/subscription-payments/",
            {
                "subscription": self.contract.pk,
                "amount": amount,
                "payment_date": timezone.localdate().isoformat(),
                "description": "Concurrent finance test receipt",
                "allocation_mode": "credit",
            },
        )

    def test_payment_creation_racing_with_plan_revision_preserves_single_active_plan(self):
        results = self._concurrently(
            self._payment_request(),
            self._revision_request(),
        )

        self.assertEqual({status for status, _ in results}, {200, 201}, results)
        self.assertEqual(SubscriptionPayment.objects.filter(subscription=self.contract).count(), 1)
        self.assertEqual(
            SubscriptionInstallmentPlan.objects.filter(
                subscription=self.contract,
                status="active",
            ).count(),
            1,
        )
        self.assertEqual(self.contract.operations.count(), 2)

    def test_payment_allocation_racing_with_plan_revision_never_overallocates_receipt(self):
        payment = SubscriptionPayment.objects.create(
            subscription=self.contract,
            amount=300,
            received_at=timezone.localdate(),
            description="Receipt for allocation race",
        )
        first_installment = self.plan.installments.get(number=1)
        allocation_request = (
            "post",
            f"/api/subscription-payments/{payment.pk}/allocate/",
            {
                "allocation_mode": "manual",
                "allocations": [{
                    "installment_id": first_installment.pk,
                    "amount": 100,
                }],
            },
        )

        results = self._concurrently(allocation_request, self._revision_request())

        statuses = {status for status, _ in results}
        self.assertIn(200, statuses, results)
        self.assertTrue(statuses.issubset({200, 400}), results)
        payment.refresh_from_db()
        allocated = payment.allocations.aggregate(total=Sum("amount"))["total"] or Decimal("0")
        self.assertLessEqual(allocated, Decimal(payment.amount))
        self.assertEqual(
            SubscriptionInstallmentPlan.objects.filter(
                subscription=self.contract,
                status="active",
            ).count(),
            1,
        )

    def test_renewal_racing_with_payment_creation_preserves_both_operations(self):
        renewal_request = (
            "post",
            f"/api/subscriptions/{self.contract.pk}/renew/",
            {
                "new_end_date": (self.contract.end_date + timedelta(days=30)).isoformat(),
                "payments": [],
                "notes": "Concurrent renewal/payment test",
            },
        )

        results = self._concurrently(
            renewal_request,
            self._payment_request(amount=100),
        )

        self.assertEqual({status for status, _ in results}, {200, 201}, results)
        self.assertEqual(SubscriptionPayment.objects.filter(subscription=self.contract).count(), 1)
        self.assertTrue(self.contract.operations.filter(operation_type="renew").exists())
        self.assertTrue(self.contract.operations.filter(operation_type="payment").exists())
        self.assertEqual(
            SubscriptionInstallmentPlan.objects.filter(
                subscription=self.contract,
                status="active",
            ).count(),
            1,
        )

    def test_concurrent_assignment_cannot_link_one_device_to_two_contracts(self):
        second_contract = Subscription.objects.create(
            contract_number="FIN-RACE-002",
            customer_type="organization",
            organization=self.organization,
            start_date=self.contract.start_date,
            end_date=self.contract.end_date,
            status="active",
            price=500,
        )
        device = Device.objects.create(
            imei="860000000009990",
            organization=self.organization,
            current_holder_organization=self.organization,
            management_status="installed",
        )
        barrier = Barrier(2)

        def create_link(subscription_id):
            close_old_connections()
            try:
                barrier.wait(timeout=15)
                try:
                    SubscriptionDevice.objects.create(
                        subscription_id=subscription_id,
                        device_id=device.pk,
                        start_date=self.contract.start_date,
                        end_date=self.contract.end_date,
                    )
                    return "created"
                except DjangoValidationError:
                    return "rejected"
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(create_link, self.contract.pk),
                executor.submit(create_link, second_contract.pk),
            ]
            outcomes = [future.result(timeout=45) for future in futures]

        self.assertCountEqual(outcomes, ["created", "rejected"])
        links = SubscriptionDevice.objects.filter(device=device)
        self.assertEqual(links.count(), 1)
        self.assertIsNone(links.get().unassigned_at)
