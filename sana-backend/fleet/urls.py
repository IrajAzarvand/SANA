from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .views import (
    VehicleTypeViewSet,
    VehicleViewSet,
    DeviceModelViewSet,
    DeviceViewSet,
    DriverViewSet,
    DeviceLifecycleEventViewSet,
    DeviceReplacementRelationViewSet,
    DeviceOperationViewSet,\n    DeviceOwnershipHistoryViewSet,\n    DeviceCustomerAccessPeriodViewSet,
    DriverVehicleAssignmentViewSet,
)

router = DefaultRouter()
router.register(r'vehicle-types', VehicleTypeViewSet, basename='vehicle-type')
router.register(r'vehicles', VehicleViewSet, basename='vehicle')
router.register(r'device-models', DeviceModelViewSet, basename='device-model')
router.register(r'devices', DeviceViewSet, basename='device')
router.register(r'drivers', DriverViewSet, basename='driver')
router.register(r'device-lifecycle-events', DeviceLifecycleEventViewSet, basename='device-lifecycle-event')
router.register(r'device-replacement-relations', DeviceReplacementRelationViewSet, basename='device-replacement-relation')
router.register(r'device-operations', DeviceOperationViewSet, basename='device-operation')\nrouter.register(r'device-ownership-history', DeviceOwnershipHistoryViewSet, basename='device-ownership-history')\nrouter.register(r'device-customer-access-history', DeviceCustomerAccessPeriodViewSet, basename='device-customer-access-history')
router.register(r'driver-vehicle-assignments', DriverVehicleAssignmentViewSet, basename='driver-vehicle-assignment')

urlpatterns = router.urls