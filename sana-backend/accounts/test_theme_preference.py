from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase


User = get_user_model()


class UserThemePreferenceTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='theme-preference-user',
            password='test-password-123',
            role='personal_user',
            account_type='personal',
        )
        self.client.force_authenticate(self.user)

    def test_existing_users_default_to_dark_theme(self):
        self.assertEqual(self.user.theme, 'dark')
        response = self.client.get('/api/users/me/')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['theme'], 'dark')

    def test_user_can_update_own_theme_and_read_it_back(self):
        response = self.client.patch('/api/users/me/', {'theme': 'light'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['theme'], 'light')
        self.user.refresh_from_db()
        self.assertEqual(self.user.theme, 'light')

    def test_invalid_theme_is_rejected_without_changing_preference(self):
        response = self.client.patch('/api/users/me/', {'theme': 'system'}, format='json')
        self.assertEqual(response.status_code, 400)
        self.user.refresh_from_db()
        self.assertEqual(self.user.theme, 'dark')

    def test_theme_is_not_writable_through_another_users_admin_profile(self):
        target = User.objects.create_user(
            username='theme-preference-target',
            password='test-password-123',
            role='personal_user',
            account_type='personal',
        )
        response = self.client.patch(
            f'/api/users/{target.pk}/', {'theme': 'light'}, format='json'
        )
        self.assertEqual(response.status_code, 200, response.data)
        target.refresh_from_db()
        self.assertEqual(target.theme, 'dark')
