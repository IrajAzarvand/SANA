from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models.deletion import PROTECT
from django.test import TestCase

from accounts.models import User
from fleet.models import (
    ArchiveOnlyModel,
    Device,
    DeviceCustomerAccessPeriod,
    DeviceLifecycleEvent,
    DeviceModel,
    DeviceOperation,
    DeviceOwnershipHistory,
    DeviceReplacementRelation,
    DeviceAlertState,
    Driver,
    DriverVehicleAssignment,
    PersonalAlertPreference,
    Vehicle,
    VehicleType,
)
from organizations.models import Branch, Organization


FLEET_MODELS = (
    VehicleType,
    Vehicle,
    DeviceModel,
    Device,
    DeviceOwnershipHistory,
    DeviceCustomerAccessPeriod,
    DeviceOperation,
    DeviceReplacementRelation,
    Driver,
    DriverVehicleAssignment,
    DeviceLifecycleEvent,
    DeviceAlertState,
    PersonalAlertPreference,
)


class ArchiveOnlyFleetModelTests(TestCase):
    def test_all_fleet_models_use_archive_only_instance_and_queryset_policy(self):
        for model in FLEET_MODELS:
            with self.subTest(model=model.__name__):
                self.assertTrue(issubclass(model, ArchiveOnlyModel))

    def test_all_fleet_foreign_key_relationships_protect_historical_references(self):
        for model in FLEET_MODELS:
            for field in model._meta.fields:
                if field.is_relation and field.remote_field is not None:
                    with self.subTest(model=model.__name__, field=field.name):
                        self.assertIs(field.remote_field.on_delete, PROTECT)

    def test_vehicle_device_driver_and_device_model_hard_deletes_are_blocked(self):
        organization = Organization.objects.create(
            name='Fleet Archive Only Organization',
            code='FLEET-ARCHIVE-ONLY',
        )
        user = User.objects.create_user(
            username='fleet-archive-only-user',
            password='test-password-123',
            role='main_user',
            account_type='organization',
            organization=organization,
        )
        vehicle_type = VehicleType.objects.create(
            name='Archive Only Type',
            organization=organization,
        )
        vehicle = Vehicle.objects.create(
            organization=organization,
            vehicle_type=vehicle_type,
            plate='FLEETARCHIVE01',
        )
        device = Device.objects.create(imei='987654321099902')
        driver = Driver.objects.create(
            organization=organization,
            first_name='Archive',
            last_name='Only',
            mobile='09120000991',
        )
        device_model = DeviceModel.objects.create(
            manufacturer='Archive Only',
            name='Protected Catalog Model',
            code='ARCHIVE-ONLY-MODEL',
            protocol='gt06',
        )

        for record in (vehicle_type, vehicle, device, driver, device_model):
            with self.subTest(model=record.__class__.__name__, method='instance'):
                with self.assertRaises(DjangoValidationError):
                    record.delete()
            with self.subTest(model=record.__class__.__name__, method='queryset'):
                with self.assertRaises(DjangoValidationError):
                    record.__class__.objects.filter(pk=record.pk).delete()

        self.assertTrue(VehicleType.objects.filter(pk=vehicle_type.pk).exists())
        self.assertTrue(Vehicle.objects.filter(pk=vehicle.pk).exists())
        self.assertTrue(Device.objects.filter(pk=device.pk).exists())
        self.assertTrue(Driver.objects.filter(pk=driver.pk).exists())
        self.assertTrue(DeviceModel.objects.filter(pk=device_model.pk).exists())
