from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.models import User
from organizations.models import Branch, Organization, OrganizationAuditEvent


class OrganizationAuditHistoryAPITests(APITestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username='audit-site-admin',
            password='test-password-123',
            role='site_admin',
            account_type='admin',
            is_staff=True,
            is_superuser=True,
        )
        self.client.force_authenticate(self.admin)

    def test_company_create_suspend_archive_restore_are_recorded_in_order(self):
        created = self.client.post('/api/organizations/', {
            'name': 'شرکت تاریخچه',
            'code': 'AUDIT-ORG-001',
            'status': 'active',
        }, format='json')
        self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.data)
        organization_id = created.data['id']

        suspended = self.client.patch(
            f'/api/organizations/{organization_id}/',
            {'status': 'suspended', 'reason': 'توقف موقت فعالیت'},
            format='json',
        )
        self.assertEqual(suspended.status_code, status.HTTP_200_OK, suspended.data)

        archived = self.client.post(
            f'/api/organizations/{organization_id}/archive/',
            {'reason': 'پایان همکاری'},
            format='json',
        )
        self.assertEqual(archived.status_code, status.HTTP_200_OK, archived.data)

        restored = self.client.post(
            f'/api/organizations/{organization_id}/restore/',
            {'reason': 'رفع مانع همکاری'},
            format='json',
        )
        self.assertEqual(restored.status_code, status.HTTP_200_OK, restored.data)

        history = self.client.get(f'/api/organizations/{organization_id}/history/')
        self.assertEqual(history.status_code, status.HTTP_200_OK, history.data)
        self.assertEqual(
            [item['event_type'] for item in history.data],
            ['restored', 'archived', 'suspended', 'created'],
        )
        self.assertTrue(all(item['actor'] == self.admin.pk for item in history.data))
        self.assertEqual(history.data[0]['reason'], 'رفع مانع همکاری')
        self.assertEqual(
            history.data[2]['changes']['status'],
            {'old': 'active', 'new': 'suspended'},
        )

    def test_branch_create_update_archive_restore_are_in_company_history(self):
        organization = Organization.objects.create(
            name='شرکت دارای شعبه',
            code='AUDIT-BRANCH-ORG',
        )
        created = self.client.post('/api/branches/', {
            'organization': organization.pk,
            'name': 'شعبه تاریخچه',
            'code': 'AUDIT-BRANCH-001',
            'status': 'active',
        }, format='json')
        self.assertEqual(created.status_code, status.HTTP_201_CREATED, created.data)
        branch_id = created.data['id']

        updated = self.client.patch(
            f'/api/branches/{branch_id}/',
            {'name': 'شعبه ویرایش‌شده'},
            format='json',
        )
        self.assertEqual(updated.status_code, status.HTTP_200_OK, updated.data)

        archived = self.client.post(
            f'/api/branches/{branch_id}/archive/',
            {'reason': 'تعطیلی شعبه'},
            format='json',
        )
        self.assertEqual(archived.status_code, status.HTTP_200_OK, archived.data)

        restored = self.client.post(
            f'/api/branches/{branch_id}/restore/',
            {'reason': 'بازگشایی شعبه'},
            format='json',
        )
        self.assertEqual(restored.status_code, status.HTTP_200_OK, restored.data)

        history = self.client.get(f'/api/organizations/{organization.pk}/history/')
        self.assertEqual(history.status_code, status.HTTP_200_OK, history.data)
        branch_events = [item for item in history.data if item['entity_type'] == 'branch']
        self.assertEqual(
            [item['event_type'] for item in branch_events],
            ['restored', 'archived', 'updated', 'created'],
        )
        self.assertEqual(branch_events[2]['changes']['name'], {
            'old': 'شعبه تاریخچه',
            'new': 'شعبه ویرایش‌شده',
        })

        branch_history = self.client.get(f'/api/branches/{branch_id}/history/')
        self.assertEqual(branch_history.status_code, status.HTTP_200_OK, branch_history.data)
        self.assertEqual(len(branch_history.data), 4)

    def test_audit_events_cannot_be_updated_or_deleted(self):
        organization = Organization.objects.create(
            name='شرکت سوابق ثابت',
            code='AUDIT-IMMUTABLE-ORG',
        )
        event = OrganizationAuditEvent.objects.create(
            organization=organization,
            entity_type='organization',
            entity_id=organization.pk,
            entity_label=organization.name,
            event_type='created',
            actor=self.admin,
            changes={'name': {'old': None, 'new': organization.name}},
        )

        with self.assertRaises(DjangoValidationError):
            event.reason = 'تغییر غیرمجاز'
            event.save()

        with self.assertRaises(DjangoValidationError):
            OrganizationAuditEvent.objects.filter(pk=event.pk).update(reason='تغییر غیرمجاز')

        with self.assertRaises(DjangoValidationError):
            event.delete()
