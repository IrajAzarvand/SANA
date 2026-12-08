import json
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone
from rest_framework.renderers import JSONRenderer

from organizations.models import Organization, Subscription
from organizations.serializers import SubscriptionListSerializer, SubscriptionSerializer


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
