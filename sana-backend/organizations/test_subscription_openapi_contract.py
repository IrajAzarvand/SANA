import json
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.renderers import JSONRenderer

from organizations.models import (
    Organization,
    Subscription,
    SubscriptionInstallment,
    SubscriptionInstallmentPlan,
    SubscriptionPayment,
    SubscriptionPaymentAllocation,
)
from organizations.serializers import (
    SubscriptionInstallmentPlanSerializer,
    SubscriptionListSerializer,
    SubscriptionPaymentSerializer,
    SubscriptionSerializer,
)


class SubscriptionPaymentAmountRepresentationTests(TestCase):
    def test_empty_payment_totals_match_the_documented_decimal_string_contract(self):
        today = timezone.localdate()
        organization = Organization.objects.create(
            name='OpenAPI Amount Test Organization',
            code='OPENAPI-AMOUNT-TEST',
        )
        subscription = Subscription.objects.create(
            contract_number='OPENAPI-AMOUNT-001',
            customer_type='organization',
            organization=organization,
            start_date=today,
            end_date=today + timedelta(days=30),
            price=Decimal('1000.00'),
        )

        for serializer_class in (SubscriptionListSerializer, SubscriptionSerializer):
            with self.subTest(serializer=serializer_class.__name__):
                rendered = JSONRenderer().render(serializer_class(subscription).data)
                payload = json.loads(rendered)
                monetary_fields = (
                    'total_payment_amount',
                    'paid_payment_amount',
                    'future_payment_amount',
                    'outstanding_payment_amount',
                    'overdue_balance',
                    'future_due_balance',
                    'unallocated_credit',
                )
                for field in monetary_fields:
                    with self.subTest(serializer=serializer_class.__name__, field=field):
                        self.assertIsInstance(payload[field], str)
                self.assertEqual(payload['total_payment_amount'], '0')
                self.assertEqual(payload['paid_payment_amount'], '0')
    def test_nested_payment_and_installment_amounts_are_decimal_strings(self):
        today = timezone.localdate()
        organization = Organization.objects.create(
            name='OpenAPI Nested Amount Test Organization',
            code='OPENAPI-NESTED-AMOUNT',
        )
        subscription = Subscription.objects.create(
            contract_number='OPENAPI-NESTED-001',
            customer_type='organization',
            organization=organization,
            start_date=today,
            end_date=today + timedelta(days=90),
            price=Decimal('1000'),
        )
        plan = SubscriptionInstallmentPlan.objects.create(
            subscription=subscription,
            version=1,
            scheduled_amount=Decimal('1000'),
            installment_count=1,
            interval_months=1,
            calculation_mode='equal',
            surplus_policy='credit',
        )
        installment = SubscriptionInstallment.objects.create(
            plan=plan,
            number=1,
            amount=Decimal('1000'),
            due_date=today - timedelta(days=1),
        )
        payment = SubscriptionPayment.objects.create(
            subscription=subscription,
            amount=Decimal('300'),
            received_at=today,
        )
        SubscriptionPaymentAllocation.objects.create(
            payment=payment,
            installment=installment,
            allocation_type='installment',
            amount=Decimal('125'),
        )

        payment_payload = json.loads(
            JSONRenderer().render(SubscriptionPaymentSerializer(payment).data)
        )
        installment_payload = json.loads(
            JSONRenderer().render(SubscriptionInstallmentPlanSerializer(plan).data)
        )['installments'][0]

        self.assertEqual(payment_payload['unallocated_amount'], '175')
        self.assertEqual(installment_payload['paid_amount'], '125')
        self.assertEqual(installment_payload['remaining_amount'], '875')
        self.assertTrue(installment_payload['is_overdue'])
        self.assertIsInstance(payment_payload['unallocated_amount'], str)
        self.assertIsInstance(installment_payload['paid_amount'], str)
        self.assertIsInstance(installment_payload['remaining_amount'], str)

