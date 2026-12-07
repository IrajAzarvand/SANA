from datetime import timedelta

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from accounts.models import User, UserSession


class SessionLifecycleTests(TestCase):
    def setUp(self):
        # Authentication throttles are tested independently; reset their cache
        # so repeated logins across lifecycle tests cannot leak into each other.
        cache.clear()
        self.user = User.objects.create_user(
            username='session-admin',
            password='Session-Password-123!',
            account_type='admin',
            role='site_admin',
            is_staff=True,
            is_superuser=True,
        )
        self.client = APIClient()
        response = self.client.post(
            '/api/auth/login/',
            {'username': 'session-admin', 'password': 'Session-Password-123!'},
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.access = response.data['access']
        self.refresh = response.data['refresh']
        self.session = UserSession.objects.get(user=self.user)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.access}')

    def tearDown(self):
        cache.clear()
        super().tearDown()

    def test_login_creates_session_with_twelve_hour_absolute_expiry(self):
        self.assertIsNotNone(AccessToken(self.access).payload.get('sid'))
        self.assertEqual(
            self.session.expires_at - self.session.created_at,
            timedelta(hours=12),
        )

    def verify_token(self, token):
        return self.client.post(
            '/api/auth/verify/',
            {'token': token},
            format='json',
        )

    def test_verify_accepts_active_access_token(self):
        response = self.verify_token(self.access)
        self.assertEqual(response.status_code, 200, response.data)

    def test_verify_rejects_token_after_logout(self):
        logout = self.client.post('/api/auth/logout/')
        self.assertEqual(logout.status_code, 200, logout.data)

        response = self.verify_token(self.access)
        self.assertEqual(response.status_code, 401)

    def test_verify_rejects_token_after_password_change(self):
        changed = self.client.post(
            '/api/users/change_password/',
            {
                'old_password': 'Session-Password-123!',
                'new_password': 'Changed-Password-456!',
            },
            format='json',
        )
        self.assertEqual(changed.status_code, 200, changed.data)

        response = self.verify_token(self.access)
        self.assertEqual(response.status_code, 401)

    def test_verify_rejects_inactive_account(self):
        self.user.is_active = False
        self.user.save(update_fields=['is_active'])

        response = self.verify_token(self.access)
        self.assertEqual(response.status_code, 401)

    def test_verify_rejects_token_without_server_side_session(self):
        token_without_session = str(AccessToken.for_user(self.user))

        response = self.verify_token(token_without_session)

        self.assertEqual(response.status_code, 401)

    def test_verify_rejects_absolute_session_expiry_and_revokes_it(self):
        self.session.expires_at = timezone.now() - timedelta(seconds=1)
        self.session.save(update_fields=['expires_at'])

        response = self.verify_token(self.access)

        self.assertEqual(response.status_code, 401)
        self.session.refresh_from_db()
        self.assertIsNotNone(self.session.revoked_at)

    def test_verify_rejects_idle_session_and_revokes_it(self):
        self.session.last_activity_at = timezone.now() - timedelta(minutes=31)
        self.session.save(update_fields=['last_activity_at'])

        response = self.verify_token(self.access)

        self.assertEqual(response.status_code, 401)
        self.session.refresh_from_db()
        self.assertIsNotNone(self.session.revoked_at)

    def test_verify_rejects_stale_refresh_token_after_rotation(self):
        rotated = self.client.post(
            '/api/auth/refresh/',
            {'refresh': self.refresh},
            format='json',
        )
        self.assertEqual(rotated.status_code, 200, rotated.data)

        response = self.verify_token(self.refresh)
        self.assertEqual(response.status_code, 401)

        current_refresh = self.verify_token(rotated.data['refresh'])
        self.assertEqual(current_refresh.status_code, 200, current_refresh.data)

    def test_idle_session_is_rejected_and_revoked(self):
        self.session.last_activity_at = timezone.now() - timedelta(minutes=31)
        self.session.save(update_fields=['last_activity_at'])

        response = self.client.get('/api/users/me/')

        self.assertEqual(response.status_code, 401)
        self.session.refresh_from_db()
        self.assertIsNotNone(self.session.revoked_at)

    def test_absolute_expiry_is_enforced(self):
        self.session.expires_at = timezone.now() - timedelta(seconds=1)
        self.session.save(update_fields=['expires_at'])

        response = self.client.get('/api/users/me/')

        self.assertEqual(response.status_code, 401)
        self.session.refresh_from_db()
        self.assertIsNotNone(self.session.revoked_at)

    def test_refresh_rotation_invalidates_previous_refresh_token(self):
        first = self.client.post(
            '/api/auth/refresh/',
            {'refresh': self.refresh},
            format='json',
        )
        self.assertEqual(first.status_code, 200, first.data)
        self.assertIn('refresh', first.data)

        replay = self.client.post(
            '/api/auth/refresh/',
            {'refresh': self.refresh},
            format='json',
        )
        self.assertEqual(replay.status_code, 401)

        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {first.data['access']}")
        self.assertEqual(self.client.get('/api/users/me/').status_code, 200)

    def test_password_change_revokes_all_sessions_including_current(self):
        other_session = UserSession.objects.create(
            user=self.user,
            expires_at=timezone.now() + timedelta(hours=12),
            current_refresh_jti='another-device-refresh-jti',
        )
        response = self.client.post(
            '/api/users/change_password/',
            {
                'old_password': 'Session-Password-123!',
                'new_password': 'Changed-Password-456!',
            },
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)

        self.session.refresh_from_db()
        other_session.refresh_from_db()
        self.assertIsNotNone(self.session.revoked_at)
        self.assertIsNotNone(other_session.revoked_at)
        self.assertEqual(self.client.get('/api/users/me/').status_code, 401)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('Changed-Password-456!'))

    def test_logout_revokes_only_current_session(self):
        other_session = UserSession.objects.create(
            user=self.user,
            expires_at=timezone.now() + timedelta(hours=12),
            current_refresh_jti='another-device-refresh-jti',
        )
        response = self.client.post('/api/auth/logout/')
        self.assertEqual(response.status_code, 200, response.data)

        self.session.refresh_from_db()
        other_session.refresh_from_db()
        self.assertIsNotNone(self.session.revoked_at)
        self.assertIsNone(other_session.revoked_at)
        self.assertEqual(self.client.get('/api/users/me/').status_code, 401)
    def test_expired_refresh_token_revokes_its_server_session(self):
        self.session.expires_at = timezone.now() - timedelta(seconds=1)
        self.session.save(update_fields=['expires_at'])

        response = self.client.post(
            '/api/auth/refresh/',
            {'refresh': self.refresh},
            format='json',
        )

        self.assertEqual(response.status_code, 401)
        self.session.refresh_from_db()
        self.assertIsNotNone(self.session.revoked_at)

    def test_remember_me_login_uses_thirty_day_absolute_lifetime(self):
        client = APIClient()
        response = client.post(
            '/api/auth/login/',
            {
                'username': 'session-admin',
                'password': 'Session-Password-123!',
                'remember_me': True,
            },
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        session = UserSession.objects.get(user=self.user, remember_me=True)
        self.assertEqual(
            session.expires_at - session.created_at,
            timedelta(days=30),
        )
        refresh = __import__(
            'rest_framework_simplejwt.tokens',
            fromlist=['RefreshToken'],
        ).RefreshToken(response.data['refresh'])
        self.assertEqual(refresh['exp'] - refresh['iat'], 30 * 24 * 60 * 60)

    def test_remember_me_session_uses_seven_day_idle_timeout(self):
        client = APIClient()
        response = client.post(
            '/api/auth/login/',
            {
                'username': 'session-admin',
                'password': 'Session-Password-123!',
                'remember_me': True,
            },
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        session = UserSession.objects.get(user=self.user, remember_me=True)
        session.last_activity_at = timezone.now() - timedelta(days=7, seconds=1)
        session.save(update_fields=['last_activity_at'])
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.data['access']}")
        rejected = client.get('/api/users/me/')
        self.assertEqual(rejected.status_code, 401)
        session.refresh_from_db()
        self.assertIsNotNone(session.revoked_at)

    def test_remember_me_refresh_rotation_never_exceeds_absolute_expiry(self):
        client = APIClient()
        response = client.post(
            '/api/auth/login/',
            {
                'username': 'session-admin',
                'password': 'Session-Password-123!',
                'remember_me': True,
            },
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        session = UserSession.objects.get(user=self.user, remember_me=True)
        session.created_at = timezone.now() - timedelta(days=20)
        session.expires_at = session.created_at + timedelta(days=30)
        session.save(update_fields=['created_at', 'expires_at'])

        rotated = client.post(
            '/api/auth/refresh/',
            {'refresh': response.data['refresh']},
            format='json',
        )
        self.assertEqual(rotated.status_code, 200, rotated.data)
        token = __import__(
            'rest_framework_simplejwt.tokens',
            fromlist=['RefreshToken'],
        ).RefreshToken(rotated.data['refresh'])
        self.assertLessEqual(
            token['exp'],
            int(session.expires_at.timestamp()),
        )
