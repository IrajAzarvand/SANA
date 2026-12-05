from django.test import TestCase
from rest_framework.test import APIClient

from accounts.models import User
from django.utils import timezone

from fleet.models import Driver, DriverVehicleAssignment, Vehicle
from organizations.models import Branch, Organization


class DriverMutationTenantSecurityTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.organization_a = Organization.objects.create(
            name='سازمان رانندگان الف',
            code='DRV-ORG-A',
        )
        self.organization_b = Organization.objects.create(
            name='سازمان رانندگان ب',
            code='DRV-ORG-B',
        )
        self.branch_a = Branch.objects.create(
            organization=self.organization_a,
            name='شعبه الف',
            code='DRV-BR-A',
        )
        self.branch_a2 = Branch.objects.create(
            organization=self.organization_a,
            name='شعبه دوم الف',
            code='DRV-BR-A2',
        )
        self.branch_b = Branch.objects.create(
            organization=self.organization_b,
            name='شعبه ب',
            code='DRV-BR-B',
        )
        self.personal_user = User.objects.create_user(
            username='driver-security-personal',
            password='test-password',
            account_type='personal',
            role='personal_user',
        )
        self.main_user = User.objects.create_user(
            username='driver-security-main',
            password='test-password',
            account_type='organization',
            role='main_user',
            organization=self.organization_a,
        )
        self.branch_manager = User.objects.create_user(
            username='driver-security-branch',
            password='test-password',
            account_type='organization',
            role='branch_manager',
            organization=self.organization_a,
            branch=self.branch_a,
        )
        self.site_admin = User.objects.create_user(
            username='driver-security-admin',
            password='test-password',
            account_type='admin',
            role='site_admin',
        )
        self.own_driver = Driver.objects.create(
            organization=self.organization_a,
            branch=self.branch_a,
            first_name='راننده',
            last_name='خودمان',
            mobile='09120000001',
        )

    def payload(self, branch_id):
        return {
            'first_name': 'راننده',
            'last_name': 'جدید',
            'mobile': '09120000002',
            'branch': branch_id,
        }

    def test_personal_customer_cannot_create_a_driver(self):
        self.client.force_authenticate(user=self.personal_user)

        response = self.client.post(
            '/api/drivers/',
            self.payload(self.branch_a.id),
            format='json',
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(Driver.objects.filter(mobile='09120000002').exists())

    def test_main_user_cannot_assign_driver_to_another_organizations_branch(self):
        self.client.force_authenticate(user=self.main_user)

        response = self.client.post(
            '/api/drivers/',
            self.payload(self.branch_b.id),
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Driver.objects.filter(mobile='09120000002').exists())

    def test_branch_manager_cannot_create_driver_in_another_branch(self):
        self.client.force_authenticate(user=self.branch_manager)

        response = self.client.post(
            '/api/drivers/',
            self.payload(self.branch_a2.id),
            format='json',
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(Driver.objects.filter(mobile='09120000002').exists())

    def test_branch_manager_cannot_create_driver_in_own_branch(self):
        self.client.force_authenticate(user=self.branch_manager)

        response = self.client.post(
            '/api/drivers/',
            self.payload(self.branch_a.id),
            format='json',
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(Driver.objects.filter(mobile='09120000002').exists())

    def test_branch_manager_cannot_move_existing_driver_to_another_branch(self):
        self.client.force_authenticate(user=self.branch_manager)

        response = self.client.patch(
            f'/api/drivers/{self.own_driver.id}/',
            {'branch': self.branch_a2.id},
            format='json',
        )

        self.assertEqual(response.status_code, 403)
        self.own_driver.refresh_from_db()
        self.assertEqual(self.own_driver.branch_id, self.branch_a.id)


    def test_main_user_can_register_driver_for_own_organization(self):
        self.client.force_authenticate(user=self.main_user)

        response = self.client.post(
            '/api/drivers/',
            self.payload(self.branch_a.id),
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        driver = Driver.objects.get(mobile='09120000002')
        self.assertEqual(driver.organization_id, self.organization_a.id)
        self.assertEqual(driver.branch_id, self.branch_a.id)

    def test_site_admin_can_register_driver_for_selected_active_organization(self):
        self.client.force_authenticate(user=self.site_admin)

        response = self.client.post(
            '/api/drivers/',
            {
                **self.payload(self.branch_b.id),
                'organization': self.organization_b.id,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        driver = Driver.objects.get(mobile='09120000002')
        self.assertEqual(driver.organization_id, self.organization_b.id)
        self.assertEqual(driver.branch_id, self.branch_b.id)

    def test_site_admin_selected_organization_is_not_overridden_by_account_organization(self):
        self.site_admin.organization = self.organization_a
        self.site_admin.save(update_fields=['organization'])
        self.client.force_authenticate(user=self.site_admin)

        response = self.client.post(
            '/api/drivers/',
            {
                **self.payload(self.branch_b.id),
                'organization': self.organization_b.id,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 201, response.data)
        driver = Driver.objects.get(mobile='09120000002')
        self.assertEqual(driver.organization_id, self.organization_b.id)

    def test_site_admin_must_select_organization_to_register_driver(self):
        self.client.force_authenticate(user=self.site_admin)

        response = self.client.post(
            '/api/drivers/',
            self.payload(None),
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Driver.objects.filter(mobile='09120000002').exists())

    def test_site_admin_cannot_register_driver_in_inactive_organization(self):
        self.organization_b.status = 'inactive'
        self.organization_b.save(update_fields=['status'])
        self.client.force_authenticate(user=self.site_admin)

        response = self.client.post(
            '/api/drivers/',
            {
                **self.payload(None),
                'organization': self.organization_b.id,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Driver.objects.filter(mobile='09120000002').exists())

    def test_site_admin_cannot_select_branch_from_another_organization(self):
        self.client.force_authenticate(user=self.site_admin)

        response = self.client.post(
            '/api/drivers/',
            {
                **self.payload(self.branch_a.id),
                'organization': self.organization_b.id,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Driver.objects.filter(mobile='09120000002').exists())

    def test_main_user_cannot_register_driver_in_inactive_organization(self):
        self.organization_a.status = 'inactive'
        self.organization_a.save(update_fields=['status'])
        self.client.force_authenticate(user=self.main_user)

        response = self.client.post(
            '/api/drivers/',
            self.payload(self.branch_a.id),
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Driver.objects.filter(mobile='09120000002').exists())

    def test_main_user_cannot_register_driver_in_inactive_branch(self):
        self.branch_a.status = 'inactive'
        self.branch_a.save(update_fields=['status'])
        self.client.force_authenticate(user=self.main_user)

        response = self.client.post(
            '/api/drivers/',
            self.payload(self.branch_a.id),
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Driver.objects.filter(mobile='09120000002').exists())


    def test_site_admin_cannot_register_driver_in_inactive_branch(self):
        self.branch_b.status = 'inactive'
        self.branch_b.save(update_fields=['status'])
        self.client.force_authenticate(user=self.site_admin)

        response = self.client.post(
            '/api/drivers/',
            {
                **self.payload(self.branch_b.id),
                'organization': self.organization_b.id,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(Driver.objects.filter(mobile='09120000002').exists())


    def _edit_payload(self, **overrides):
        payload = {
            'first_name': 'نام ویرایش‌شده',
            'last_name': 'نام خانوادگی ویرایش‌شده',
            'national_id': '0012345678',
            'mobile': '09123334444',
            'personnel_code': 'EMP-EDIT-01',
            'position': 'senior',
            'license_number': 'LIC-EDIT-01',
            'license_type': 'base1',
            'license_expiry': '2028-10-12',
            'organization': self.organization_a.id,
            'branch': self.branch_a2.id,
        }
        payload.update(overrides)
        return payload

    def test_main_user_can_update_all_driver_profile_fields_and_move_within_own_company(self):
        self.client.force_authenticate(user=self.main_user)

        response = self.client.put(
            f'/api/drivers/{self.own_driver.id}/',
            self._edit_payload(),
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.own_driver.refresh_from_db()
        self.assertEqual(self.own_driver.first_name, 'نام ویرایش‌شده')
        self.assertEqual(self.own_driver.last_name, 'نام خانوادگی ویرایش‌شده')
        self.assertEqual(self.own_driver.national_id, '0012345678')
        self.assertEqual(self.own_driver.mobile, '09123334444')
        self.assertEqual(self.own_driver.personnel_code, 'EMP-EDIT-01')
        self.assertEqual(self.own_driver.position, 'senior')
        self.assertEqual(self.own_driver.license_number, 'LIC-EDIT-01')
        self.assertEqual(self.own_driver.license_type, 'base1')
        self.assertEqual(str(self.own_driver.license_expiry), '2028-10-12')
        self.assertEqual(self.own_driver.organization_id, self.organization_a.id)
        self.assertEqual(self.own_driver.branch_id, self.branch_a2.id)

    def test_site_admin_can_update_all_driver_profile_fields_without_changing_legal_company(self):
        self.client.force_authenticate(user=self.site_admin)

        response = self.client.put(
            f'/api/drivers/{self.own_driver.id}/',
            self._edit_payload(branch=self.branch_a2.id),
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.own_driver.refresh_from_db()
        self.assertEqual(self.own_driver.first_name, 'نام ویرایش‌شده')
        self.assertEqual(self.own_driver.last_name, 'نام خانوادگی ویرایش‌شده')
        self.assertEqual(self.own_driver.national_id, '0012345678')
        self.assertEqual(self.own_driver.mobile, '09123334444')
        self.assertEqual(self.own_driver.personnel_code, 'EMP-EDIT-01')
        self.assertEqual(self.own_driver.position, 'senior')
        self.assertEqual(self.own_driver.license_number, 'LIC-EDIT-01')
        self.assertEqual(self.own_driver.license_type, 'base1')
        self.assertEqual(str(self.own_driver.license_expiry), '2028-10-12')
        self.assertEqual(self.own_driver.organization_id, self.organization_a.id)
        self.assertEqual(self.own_driver.branch_id, self.branch_a2.id)

    def test_partial_update_preserves_every_unsupplied_profile_field_and_relationship(self):
        self.client.force_authenticate(user=self.main_user)

        response = self.client.patch(
            f'/api/drivers/{self.own_driver.id}/',
            {'mobile': '09129998877'},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.own_driver.refresh_from_db()
        self.assertEqual(self.own_driver.mobile, '09129998877')
        self.assertEqual(self.own_driver.first_name, 'راننده')
        self.assertEqual(self.own_driver.last_name, 'خودمان')
        self.assertEqual(self.own_driver.organization_id, self.organization_a.id)
        self.assertEqual(self.own_driver.branch_id, self.branch_a.id)

    def test_main_user_cannot_move_driver_to_another_company_branch(self):
        self.client.force_authenticate(user=self.main_user)

        response = self.client.patch(
            f'/api/drivers/{self.own_driver.id}/',
            {'branch': self.branch_b.id},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.own_driver.refresh_from_db()
        self.assertEqual(self.own_driver.branch_id, self.branch_a.id)

    def test_main_user_cannot_change_driver_legal_company(self):
        self.client.force_authenticate(user=self.main_user)

        response = self.client.patch(
            f'/api/drivers/{self.own_driver.id}/',
            {'organization': self.organization_b.id},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.own_driver.refresh_from_db()
        self.assertEqual(self.own_driver.organization_id, self.organization_a.id)

    def test_site_admin_cannot_change_driver_legal_company(self):
        self.client.force_authenticate(user=self.site_admin)

        response = self.client.patch(
            f'/api/drivers/{self.own_driver.id}/',
            {'organization': self.organization_b.id},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.own_driver.refresh_from_db()
        self.assertEqual(self.own_driver.organization_id, self.organization_a.id)

    def test_site_admin_cannot_move_driver_to_another_company_branch(self):
        self.client.force_authenticate(user=self.site_admin)

        response = self.client.patch(
            f'/api/drivers/{self.own_driver.id}/',
            {'branch': self.branch_b.id},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.own_driver.refresh_from_db()
        self.assertEqual(self.own_driver.branch_id, self.branch_a.id)

    def test_personal_customer_cannot_edit_driver(self):
        self.client.force_authenticate(user=self.personal_user)

        response = self.client.patch(
            f'/api/drivers/{self.own_driver.id}/',
            {'first_name': 'غیرمجاز'},
            format='json',
        )

        self.assertEqual(response.status_code, 403)
        self.own_driver.refresh_from_db()
        self.assertEqual(self.own_driver.first_name, 'راننده')

    def test_branch_manager_cannot_edit_driver(self):
        self.client.force_authenticate(user=self.branch_manager)

        response = self.client.patch(
            f'/api/drivers/{self.own_driver.id}/',
            {'first_name': 'غیرمجاز'},
            format='json',
        )

        self.assertEqual(response.status_code, 403)
        self.own_driver.refresh_from_db()
        self.assertEqual(self.own_driver.first_name, 'راننده')

    def test_main_user_cannot_edit_foreign_company_driver_by_id(self):
        foreign_driver = Driver.objects.create(
            organization=self.organization_b,
            branch=self.branch_b,
            first_name='راننده',
            last_name='شرکت دیگر',
            mobile='09125556666',
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.client.patch(
            f'/api/drivers/{foreign_driver.id}/',
            {'first_name': 'تغییر غیرمجاز'},
            format='json',
        )

        self.assertEqual(response.status_code, 404)
        foreign_driver.refresh_from_db()
        self.assertEqual(foreign_driver.first_name, 'راننده')

    def test_unrelated_edit_is_allowed_when_existing_branch_is_inactive(self):
        self.branch_a.status = 'inactive'
        self.branch_a.save(update_fields=['status'])
        self.client.force_authenticate(user=self.main_user)

        response = self.client.patch(
            f'/api/drivers/{self.own_driver.id}/',
            {'last_name': 'ویرایش با حفظ شعبه قدیمی'},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.own_driver.refresh_from_db()
        self.assertEqual(self.own_driver.last_name, 'ویرایش با حفظ شعبه قدیمی')
        self.assertEqual(self.own_driver.branch_id, self.branch_a.id)

    def test_site_admin_can_edit_driver_while_preserving_inactive_company_and_branch(self):
        self.organization_a.status = 'inactive'
        self.organization_a.save(update_fields=['status'])
        self.branch_a.status = 'inactive'
        self.branch_a.save(update_fields=['status'])
        self.client.force_authenticate(user=self.site_admin)

        response = self.client.patch(
            f'/api/drivers/{self.own_driver.id}/',
            {'mobile': '09127776655'},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.own_driver.refresh_from_db()
        self.assertEqual(self.own_driver.mobile, '09127776655')
        self.assertEqual(self.own_driver.organization_id, self.organization_a.id)
        self.assertEqual(self.own_driver.branch_id, self.branch_a.id)

    def test_editing_driver_does_not_modify_existing_vehicle_assignment_history(self):
        vehicle = Vehicle.objects.create(
            organization=self.organization_a,
            branch=self.branch_a,
            plate='12الف345',
        )
        assignment = DriverVehicleAssignment.objects.create(
            driver=self.own_driver,
            vehicle=vehicle,
            started_at=timezone.now(),
        )
        self.client.force_authenticate(user=self.main_user)

        response = self.client.patch(
            f'/api/drivers/{self.own_driver.id}/',
            {'mobile': '09128887766'},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        assignment.refresh_from_db()
        self.assertEqual(assignment.driver_id, self.own_driver.id)
        self.assertEqual(assignment.vehicle_id, vehicle.id)
        self.assertIsNone(assignment.ended_at)

    def test_invalid_position_is_rejected_without_partial_mutation(self):
        self.client.force_authenticate(user=self.main_user)

        response = self.client.patch(
            f'/api/drivers/{self.own_driver.id}/',
            {'first_name': 'نباید ذخیره شود', 'position': 'not-a-position'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.own_driver.refresh_from_db()
        self.assertEqual(self.own_driver.first_name, 'راننده')


    def test_site_admin_can_edit_driver_of_another_company_without_reassigning_ownership(self):
        foreign_driver = Driver.objects.create(
            organization=self.organization_b,
            branch=self.branch_b,
            first_name='راننده',
            last_name='شرکت ب',
            mobile='09125557777',
        )
        self.client.force_authenticate(user=self.site_admin)

        response = self.client.patch(
            f'/api/drivers/{foreign_driver.id}/',
            {'first_name': 'ویرایش توسط ادمین'},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        foreign_driver.refresh_from_db()
        self.assertEqual(foreign_driver.first_name, 'ویرایش توسط ادمین')
        self.assertEqual(foreign_driver.organization_id, self.organization_b.id)
        self.assertEqual(foreign_driver.branch_id, self.branch_b.id)

    def test_nullable_driver_fields_can_be_cleared_without_losing_relationships(self):
        self.own_driver.national_id = '0012345678'
        self.own_driver.personnel_code = 'EMP-OLD'
        self.own_driver.license_number = 'LIC-OLD'
        self.own_driver.license_type = 'base2'
        self.own_driver.license_expiry = '2027-01-15'
        self.own_driver.save()
        self.client.force_authenticate(user=self.main_user)

        response = self.client.patch(
            f'/api/drivers/{self.own_driver.id}/',
            {
                'national_id': '',
                'personnel_code': '',
                'license_number': '',
                'license_type': '',
                'license_expiry': None,
                'branch': None,
            },
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.own_driver.refresh_from_db()
        self.assertEqual(self.own_driver.national_id, '')
        self.assertEqual(self.own_driver.personnel_code, '')
        self.assertEqual(self.own_driver.license_number, '')
        self.assertEqual(self.own_driver.license_type, '')
        self.assertIsNone(self.own_driver.license_expiry)
        self.assertIsNone(self.own_driver.branch_id)
        self.assertEqual(self.own_driver.organization_id, self.organization_a.id)


    def test_all_supported_driver_license_types_are_accepted(self):
        self.client.force_authenticate(user=self.main_user)

        for value, label in Driver.LICENSE_TYPE_CHOICES:
            with self.subTest(license_type=value, label=label):
                response = self.client.patch(
                    f'/api/drivers/{self.own_driver.id}/',
                    {'license_type': value},
                    format='json',
                )
                self.assertEqual(response.status_code, 200, response.data)
                self.own_driver.refresh_from_db()
                self.assertEqual(self.own_driver.license_type, value)

    def test_invalid_driver_license_type_is_rejected_without_partial_mutation(self):
        self.client.force_authenticate(user=self.main_user)

        response = self.client.patch(
            f'/api/drivers/{self.own_driver.id}/',
            {'first_name': 'نباید ذخیره شود', 'license_type': 'heavy'},
            format='json',
        )

        self.assertEqual(response.status_code, 400)
        self.own_driver.refresh_from_db()
        self.assertEqual(self.own_driver.first_name, 'راننده')
        self.assertEqual(self.own_driver.license_type, '')

    def test_existing_legacy_license_type_can_be_preserved_but_not_changed_to_it(self):
        self.own_driver.license_type = 'heavy'
        self.own_driver.save(update_fields=['license_type'])
        self.client.force_authenticate(user=self.main_user)

        response = self.client.patch(
            f'/api/drivers/{self.own_driver.id}/',
            {'mobile': '09129998877', 'license_type': 'heavy'},
            format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.own_driver.refresh_from_db()
        self.assertEqual(self.own_driver.license_type, 'heavy')
        self.assertEqual(self.own_driver.mobile, '09129998877')

    def test_driver_license_type_remains_optional_and_can_be_cleared(self):
        self.client.force_authenticate(user=self.main_user)
        response = self.client.patch(
            f'/api/drivers/{self.own_driver.id}/',
            {'license_type': ''},
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.own_driver.refresh_from_db()
        self.assertEqual(self.own_driver.license_type, '')
