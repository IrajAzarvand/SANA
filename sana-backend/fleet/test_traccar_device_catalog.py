from io import BytesIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import User
from fleet.models import Device, DeviceModel
from fleet.serializers import DeviceSerializer
from fleet.traccar_catalog import SUPPORTED_TRACCAR_VERSION
from fleet.views import DeviceModelViewSet


class DeviceModelVersionEligibilityTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username="catalog-version-admin",
            password="test-password",
            account_type="admin",
            role="site_admin",
            is_staff=True,
        )

    def test_device_model_api_exposes_only_verified_installed_version(self):
        approved = DeviceModel.objects.create(
            manufacturer="Catalog Test",
            name="Approved Model",
            code="CATALOG-APPROVED",
            protocol="teltonika",
            traccar_version=SUPPORTED_TRACCAR_VERSION,
            is_verified=True,
        )
        DeviceModel.objects.create(
            manufacturer="Catalog Test",
            name="Wrong Version",
            code="CATALOG-WRONG-VERSION",
            protocol="teltonika",
            traccar_version="official-current",
            is_verified=True,
        )
        DeviceModel.objects.create(
            manufacturer="Catalog Test",
            name="Unverified Model",
            code="CATALOG-UNVERIFIED",
            protocol="teltonika",
            traccar_version=SUPPORTED_TRACCAR_VERSION,
            is_verified=False,
        )

        request = APIRequestFactory().get("/api/device-models/")
        force_authenticate(request, user=self.admin)
        response = DeviceModelViewSet.as_view({"get": "list"})(request)

        self.assertEqual(response.status_code, 200)
        returned_ids = {item["id"] for item in response.data}
        self.assertIn(approved.pk, returned_ids)
        self.assertNotIn(
            DeviceModel.objects.get(code="CATALOG-WRONG-VERSION").pk,
            returned_ids,
        )
        self.assertNotIn(
            DeviceModel.objects.get(code="CATALOG-UNVERIFIED").pk,
            returned_ids,
        )
        self.assertTrue(all(
            item["is_verified"]
            and item["traccar_version"] == SUPPORTED_TRACCAR_VERSION
            for item in response.data
        ))

    def test_device_serializer_rejects_verified_model_from_another_version(self):
        device = Device.objects.create(imei="860000000006601")
        model = DeviceModel.objects.create(
            manufacturer="Catalog Test",
            name="Wrong Version Assignment",
            code="CATALOG-WRONG-ASSIGNMENT",
            protocol="teltonika",
            traccar_version="official-current",
            is_verified=True,
        )

        serializer = DeviceSerializer(
            instance=device,
            data={"device_model": model.pk},
            partial=True,
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("device_model", serializer.errors)

    def test_device_serializer_rejects_unverified_model_for_installed_version(self):
        device = Device.objects.create(imei="860000000006602")
        model = DeviceModel.objects.create(
            manufacturer="Catalog Test",
            name="Unverified Assignment",
            code="CATALOG-UNVERIFIED-ASSIGNMENT",
            protocol="teltonika",
            traccar_version=SUPPORTED_TRACCAR_VERSION,
            is_verified=False,
        )

        serializer = DeviceSerializer(
            instance=device,
            data={"device_model": model.pk},
            partial=True,
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("device_model", serializer.errors)

    def test_device_serializer_accepts_reviewed_installed_version_model(self):
        device = Device.objects.create(imei="860000000006603")
        model = DeviceModel.objects.create(
            manufacturer="Catalog Test",
            name="Verified Assignment",
            code="CATALOG-VERIFIED-ASSIGNMENT",
            protocol="teltonika",
            traccar_version=SUPPORTED_TRACCAR_VERSION,
            is_verified=True,
        )

        serializer = DeviceSerializer(
            instance=device,
            data={"device_model": model.pk},
            partial=True,
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)


class TraccarCatalogSyncTests(TestCase):
    def test_sync_keeps_only_reviewed_6_16_models_selectable(self):
        legacy = DeviceModel.objects.create(
            manufacturer="Legacy Catalog",
            name="Previously Selectable",
            code="LEGACY-SELECTABLE",
            protocol="newprotocol",
            traccar_version="official-current",
            is_verified=True,
        )

        rows = [
            "<tr><td>Teltonika FMB920</td><td>teltonika</td><td>5027</td></tr>",
            "<tr><td>Example X1</td><td>brandnew</td><td>5999</td></tr>",
        ]
        rows.extend(
            f"<tr><td>Vendor Model{index:03d}</td><td>brandnew</td><td>5999</td></tr>"
            for index in range(499)
        )
        html = (
            "<table><tr><th>Device</th><th>Protocol</th><th>Port</th></tr>"
            + "".join(rows)
            + "</table>"
        )

        with patch(
            "fleet.management.commands.sync_traccar_device_catalog.urlopen",
            return_value=BytesIO(html.encode("utf-8")),
        ):
            call_command("sync_traccar_device_catalog")

        approved = DeviceModel.objects.get(
            manufacturer="Teltonika",
            name="FMB920",
            traccar_version=SUPPORTED_TRACCAR_VERSION,
        )
        unsupported = DeviceModel.objects.get(
            manufacturer="Example",
            name="X1",
            traccar_version="official-current",
        )

        self.assertTrue(approved.is_verified)
        self.assertEqual(approved.protocol, "teltonika")
        self.assertFalse(unsupported.is_verified)
        legacy.refresh_from_db()
        self.assertFalse(legacy.is_verified)
