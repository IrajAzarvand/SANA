import threading
from concurrent.futures import ThreadPoolExecutor

from django.db import close_old_connections, connection
from django.test import TransactionTestCase
from rest_framework.test import APIClient

from accounts.models import User


class UserArchiveConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.first_admin = User.objects.create_user(
            username='archive-race-admin-a',
            password='test-password-123',
            role='site_admin',
            account_type='admin',
        )
        self.second_admin = User.objects.create_user(
            username='archive-race-admin-b',
            password='test-password-123',
            role='site_admin',
            account_type='admin',
        )

    def test_two_admins_cannot_archive_each_other_and_remove_all_active_admins(self):
        if not connection.features.has_select_for_update:
            self.skipTest('The database backend does not support SELECT FOR UPDATE.')

        barrier = threading.Barrier(2)

        def archive_other_admin(actor_id, target_id):
            close_old_connections()
            try:
                actor = User.objects.get(pk=actor_id)
                client = APIClient()
                client.force_authenticate(actor)
                barrier.wait(timeout=10)
                response = client.post(
                    f'/api/users/{target_id}/archive/', {}, format='json'
                )
                return response.status_code
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2, thread_name_prefix='user-archive-race') as pool:
            first = pool.submit(
                archive_other_admin,
                self.first_admin.pk,
                self.second_admin.pk,
            )
            second = pool.submit(
                archive_other_admin,
                self.second_admin.pk,
                self.first_admin.pk,
            )
            statuses = [first.result(timeout=20), second.result(timeout=20)]

        self.assertEqual(statuses.count(200), 1, statuses)
        self.assertEqual(statuses.count(400), 1, statuses)
        self.assertEqual(
            User.objects.filter(
                role='site_admin',
                is_active=True,
                archived_at__isnull=True,
            ).count(),
            1,
        )
        self.assertEqual(
            User.objects.filter(
                role='site_admin',
                archived_at__isnull=False,
            ).count(),
            1,
        )
