from django.test import SimpleTestCase

from fleet.models import Device, DeviceOperation, DeviceLifecycleEvent


class DeviceManagementStatusSemanticsTests(SimpleTestCase):
    def test_management_status_choices_match_the_panel_statuses(self):
        self.assertEqual(
            [value for value, _label in Device.MANAGEMENT_STATUS_CHOICES],
            [
                'warehouse',
                'installed',
                'active',
                'ready',
                'in_repair',
                'faulty',
                'lost',
                'stolen',
                'disconnected',
                'unusable',
                'disposed',
            ],
        )

    def test_management_status_choices_exclude_sale_and_retirement(self):
        choices = dict(Device.MANAGEMENT_STATUS_CHOICES)

        self.assertNotIn('sold', choices)
        self.assertNotIn('retired', choices)
        self.assertIn('in_repair', choices)
        self.assertIn('unusable', choices)

    def test_sale_is_retained_only_as_a_historical_lifecycle_event(self):
        lifecycle_events = dict(DeviceLifecycleEvent.EVENT_TYPE_CHOICES)

        self.assertIn('sold', lifecycle_events)
        self.assertNotIn('sold', dict(Device.MANAGEMENT_STATUS_CHOICES))
        self.assertNotIn('replacement_method', {field.name for field in DeviceOperation._meta.get_fields()})
        self.assertNotIn('outcome_action', {field.name for field in DeviceOperation._meta.get_fields()})

    def test_admin_operation_choices_exclude_removed_actions(self):
        choices = dict(DeviceOperation.OPERATION_TYPE_CHOICES)

        for removed in (
            'repaired',
            'retire',
            'stolen',
            'found',
            'disposition',
        ):
            self.assertNotIn(removed, choices)

        for retained in (
            'return_for_repair',
            'return_to_warehouse',
            'return_replacement',
            'temporary_replacement',
            'permanent_replacement',
            'lost',
            'transfer_customer',
            'transfer_branch',
            'transfer_vehicle',
            'dispose',
        ):
            self.assertIn(retained, choices)
