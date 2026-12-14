from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from organizations.financial import allocate_payment, create_installment_plan, revise_installment_plan
from organizations.models import (
    Branch,
    Organization,
    Subscription,
    SubscriptionOperation,
    SubscriptionOperationChange,
    SubscriptionPayment,
)


class CompanyManagerContractFinanceReadTests(TestCase):
    """Company managers can inspect complete finance history, but only in their tenant."""

    def setUp(self):
        today = timezone.localdate()
        self.organization = Organization.objects.create(
            name="Finance Visibility Organization",
            code="FIN-VIS-ORG-001",
        )
        self.other_organization = Organization.objects.create(
            name="Foreign Finance Visibility Organization",
            code="FIN-VIS-ORG-002",
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name="Finance Visibility Branch",
            code="FIN-VIS-BR-001",
        )
        self.manager = User.objects.create_user(
            username="finance_visibility_manager",
            password="test-password-123",
            account_type="organization",
            role="main_user",
            organization=self.organization,
        )
        self.foreign_manager = User.objects.create_user(
            username="finance_visibility_foreign_manager",
            password="test-password-123",
            account_type="organization",
            role="main_user",
            organization=self.other_organization,
        )
        self.branch_manager = User.objects.create_user(
            username="finance_visibility_branch_manager",
            password="test-password-123",
            account_type="organization",
            role="branch_manager",
            organization=self.organization,
            branch=self.branch,
        )
        self.contract = Subscription.objects.create(
            contract_number="FIN-VIS-001",
            customer_type="organization",
            organization=self.organization,
            start_date=today - timedelta(days=90),
            end_date=today + timedelta(days=275),
            status="active",
            price=1000,
        )
        self.foreign_contract = Subscription.objects.create(
            contract_number="FIN-VIS-002",
            customer_type="organization",
            organization=self.other_organization,
            start_date=today - timedelta(days=30),
            end_date=today + timedelta(days=335),
            status="active",
            price=500,
        )

        first_plan = create_installment_plan(
            self.contract,
            {
                "scheduled_amount": 1000,
                "installment_count": 2,
                "interval_months": 1,
                "calculation_mode": "equal",
                "first_due_date": today - timedelta(days=30),
            },
            created_by=self.manager,
        )
        payment_operation = SubscriptionOperation.objects.create(
            subscription=self.contract,
            operation_type="payment",
            performed_by=self.manager,
            notes="Finance history visibility fixture",
        )
        self.payment = SubscriptionPayment.objects.create(
            subscription=self.contract,
            amount=200,
            received_at=today,
            description="Tenant finance visibility receipt",
            operation=payment_operation,
        )
        allocate_payment(
            self.payment,
            mode="manual",
            allocations=[{
                "installment_id": first_plan.installments.get(number=1).pk,
                "amount": 100,
            }],
        )
        revise_installment_plan(
            self.contract,
            {
                "installment_count": 2,
                "interval_months": 1,
                "calculation_mode": "equal",
                "surplus_policy": "credit",
            },
            created_by=self.manager,
        )
        SubscriptionOperationChange.objects.create(
            operation=payment_operation,
            entity_type="SubscriptionPayment",
            field_name="amount",
            old_value="0",
            new_value="200",
        )

        self.client = APIClient()

    def test_company_manager_can_read_receipts_active_schedule_and_schedule_history(self):
        self.client.force_authenticate(user=self.manager)

        response = self.client.get(f"/api/subscriptions/{self.contract.pk}/")

        self.assertEqual(response.status_code, 200, response.data)
        payload = response.data
        self.assertEqual(payload["total_payment_amount"], "200")
        self.assertEqual(len(payload["payments"]), 1)
        self.assertEqual(Decimal(payload["payments"][0]["amount"]), Decimal("200"))
        self.assertEqual(len(payload["payments"][0]["allocations"]), 1)
        self.assertEqual(Decimal(payload["payments"][0]["allocations"][0]["amount"]), Decimal("100"))
        self.assertIsNotNone(payload["installment_plan"])
        self.assertEqual(payload["installment_plan"]["status"], "active")
        self.assertEqual(len(payload["installment_plan"]["installments"]), 2)
        self.assertEqual(len(payload["installment_plan_history"]), 2)
        self.assertEqual(
            {plan["status"] for plan in payload["installment_plan_history"]},
            {"active", "superseded"},
        )
        payment_history = next(
            item for item in payload["operations"]
            if item["notes"] == "Finance history visibility fixture"
        )
        self.assertEqual(len(payment_history["payments"]), 1)
        self.assertEqual(
            payment_history["changes"][0]["entity_type"],
            "SubscriptionPayment",
        )

    def test_company_manager_cannot_read_foreign_contract_by_direct_identifier(self):
        self.client.force_authenticate(user=self.manager)

        response = self.client.get(f"/api/subscriptions/{self.foreign_contract.pk}/")

        self.assertEqual(response.status_code, 404)

    def test_branch_manager_cannot_read_company_contract_finance(self):
        self.client.force_authenticate(user=self.branch_manager)

        response = self.client.get(f"/api/subscriptions/{self.contract.pk}/")

        self.assertEqual(response.status_code, 404)

    def test_foreign_company_manager_cannot_read_another_tenant_contract(self):
        self.client.force_authenticate(user=self.foreign_manager)

        response = self.client.get(f"/api/subscriptions/{self.contract.pk}/")

        self.assertEqual(response.status_code, 404)

    def test_company_manager_can_read_payments_but_cannot_mutate_finance(self):
        self.client.force_authenticate(user=self.manager)

        readable = self.client.get(
            f"/api/subscription-payments/{self.payment.pk}/"
        )
        self.assertEqual(readable.status_code, 200, readable.data)
        self.assertEqual(readable.data["id"], self.payment.pk)

        today = timezone.localdate().isoformat()
        attempts = (
            self.client.post(
                "/api/subscription-payments/",
                {
                    "subscription": self.foreign_contract.pk,
                    "amount": "25",
                    "payment_date": today,
                },
                format="json",
            ),
            self.client.post(
                f"/api/subscription-payments/{self.payment.pk}/allocate/",
                {"allocation_mode": "automatic"},
                format="json",
            ),
            self.client.post(
                f"/api/subscription-payments/{self.payment.pk}/reverse/",
                {"amount": "1", "reason": "نباید توسط مدیر شرکت ثبت شود"},
                format="json",
            ),
            self.client.patch(
                f"/api/subscription-payments/{self.payment.pk}/",
                {"amount": "1"},
                format="json",
            ),
            self.client.delete(
                f"/api/subscription-payments/{self.payment.pk}/"
            ),
        )
        self.assertEqual(
            [response.status_code for response in attempts],
            [403, 403, 403, 403, 403],
        )
        self.assertEqual(self.foreign_contract.payments.count(), 0)
        self.assertEqual(self.payment.reversals.count(), 0)

    def test_branch_manager_cannot_mutate_company_payment(self):
        self.client.force_authenticate(user=self.branch_manager)

        response = self.client.post(
            f"/api/subscription-payments/{self.payment.pk}/reverse/",
            {"amount": "1", "reason": "نباید توسط مدیر شعبه ثبت شود"},
            format="json",
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(self.payment.reversals.count(), 0)

    def test_legacy_inactive_organization_status_is_normalized_in_contract_details(self):
        Organization.objects.filter(pk=self.organization.pk).update(status="inactive")
        self.client.force_authenticate(user=self.manager)

        response = self.client.get(f"/api/subscriptions/{self.contract.pk}/")

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["organization_status"], "suspended")
        self.organization.refresh_from_db()
        self.assertEqual(self.organization.status, "inactive")
