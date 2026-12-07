from importlib import import_module

from django.test import SimpleTestCase


class TraccarCatalogMigrationRetentionTests(SimpleTestCase):
    def test_reversing_catalog_seed_does_not_delete_reference_rows(self):
        migration = import_module('fleet.migrations.0003_current_state')

        # The reverse operation must be safe even without touching the database.
        self.assertIsNone(migration.unseed_catalog(None, None))
