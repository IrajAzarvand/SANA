"""Large-dataset regression coverage for bounded device-list pagination."""

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient
from unittest.mock import patch

from accounts.models import User
from fleet.models import Device


class DeviceListDataVolumeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(
            username="device-volume-admin",
            password="test-password",
            account_type="admin",
            role="site_admin",
            is_staff=True,
        )
        Device.objects.bulk_create(
            [
                Device(imei=f"860000009900{index:06d}")
                for index in range(2500)
            ],
            batch_size=500,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    @patch("fleet.views.traccar_devices", return_value=[])
    def test_large_device_inventory_uses_bounded_pages_and_queries(self, _traccar_devices):
        # A caller cannot force an unbounded response by requesting a huge page.
        with CaptureQueriesContext(connection) as captured:
            first_page = self.client.get(
                "/api/devices/",
                {"page": 1, "page_size": 9999, "ordering": "imei"},
            )

        self.assertEqual(first_page.status_code, 200, first_page.data)
        self.assertEqual(first_page.data["count"], 2500)
        self.assertEqual(len(first_page.data["results"]), 200)
        self.assertIsNotNone(first_page.data["next"])
        self.assertLessEqual(
            len(captured),
            35,
            f"Device-list query count grew unexpectedly: {len(captured)}",
        )

        second_page = self.client.get(
            "/api/devices/",
            {"page": 2, "page_size": 9999, "ordering": "imei"},
        )
        self.assertEqual(second_page.status_code, 200, second_page.data)
        self.assertEqual(len(second_page.data["results"]), 200)

        first_ids = {row["id"] for row in first_page.data["results"]}
        second_ids = {row["id"] for row in second_page.data["results"]}
        self.assertTrue(first_ids.isdisjoint(second_ids))
