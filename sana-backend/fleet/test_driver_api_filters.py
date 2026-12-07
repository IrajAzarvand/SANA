from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from fleet.models import Driver, DriverVehicleAssignment, Vehicle
from organizations.models import Branch, Organization


class DriverApiFilterValidationTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.organization = Organization.objects.create(
            name='سازمان فیلتر رانندگان',
            code='DRIVER-FILTER-ORG',
        )
        self.other_organization = Organization.objects.create(
            name='سازمان دیگر فیلتر رانندگان',
            code='DRIVER-FILTER-OTHER',
        )
        self.branch = Branch.objects.create(
            organization=self.organization,
            name='شعبه اول',
            code='DRIVER-FILTER-BR-1',
        )
        self.other_branch = Branch.objects.create(
            organization=self.organization,
            name='شعبه دوم',
            code='DRIVER-FILTER-BR-2',
        )
        self.foreign_branch = Branch.objects.create(
            organization=self.other_organization,
            name='شعبه خارجی',
            code='DRIVER-FILTER-BR-3',
        )
        self.main_user = User.objects.create_user(
            username='driver-filter-main',
            password='test-password',
            account_type='organization',
            role='main_user',
            organization=self.organization,
        )
        self.site_admin = User.objects.create_user(
            username='driver-filter-admin',
            password='test-password',
            account_type='admin',
            role='site_admin',
        )
        self.branch_manager = User.objects.create_user(
            username='driver-filter-branch-manager',
            password='test-password',
            account_type='organization',
            role='branch_manager',
            organization=self.organization,
            branch=self.branch,
        )
        self.driver_a = Driver.objects.create(
            organization=self.organization,
            branch=self.branch,
            first_name='راننده',
            last_name='اول',
            mobile='09120000101',
        )
        self.driver_b = Driver.objects.create(
            organization=self.organization,
            branch=self.other_branch,
            first_name='راننده',
            last_name='دوم',
            mobile='09120000102',
        )
        self.foreign_driver = Driver.objects.create(
            organization=self.other_organization,
            branch=self.foreign_branch,
            first_name='راننده',
            last_name='خارجی',
            mobile='09120000103',
        )
        self.vehicle = Vehicle.objects.create(
            organization=self.organization,
            branch=self.branch,
            plate='۳۱الف۳۳۱',
        )
        self.assignment = DriverVehicleAssignment.objects.create(
            driver=self.driver_a,
            vehicle=self.vehicle,
            started_at=timezone.now(),
        )

    def _results(self, response):
        return response.data.get('results', response.data)

    def test_invalid_branch_filters_return_400_instead_of_server_error(self):
        self.client.force_authenticate(user=self.main_user)
        for value in ('abc', '1.5', '-1', '0', '1abc', ' 1 ', '9223372036854775808'):
            with self.subTest(value=value):
                response = self.client.get('/api/drivers/', {'branch': value})
                self.assertEqual(response.status_code, 400, response.data)
                self.assertIn('branch', response.data)

    def test_valid_branch_filter_returns_only_matching_organization_drivers(self):
        self.client.force_authenticate(user=self.main_user)
        response = self.client.get('/api/drivers/', {'branch': self.branch.pk})

        self.assertEqual(response.status_code, 200, response.data)
        ids = {item['id'] for item in self._results(response)}
        self.assertEqual(ids, {self.driver_a.pk})

    def test_site_admin_can_filter_by_a_foreign_branch(self):
        self.client.force_authenticate(user=self.site_admin)
        response = self.client.get('/api/drivers/', {'branch': self.foreign_branch.pk})

        self.assertEqual(response.status_code, 200, response.data)
        ids = {item['id'] for item in self._results(response)}
        self.assertEqual(ids, {self.foreign_driver.pk})

    def test_branch_manager_cannot_escape_own_branch_using_filter(self):
        self.client.force_authenticate(user=self.branch_manager)
        response = self.client.get('/api/drivers/', {'branch': self.other_branch.pk})

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self._results(response), [])

    def test_invalid_assignment_driver_and_vehicle_filters_return_400(self):
        self.client.force_authenticate(user=self.main_user)
        for parameter in ('driver', 'vehicle'):
            for value in ('abc', '1.5', '-1', '0', '1abc', ' 1 ', '9223372036854775808'):
                with self.subTest(parameter=parameter, value=value):
                    response = self.client.get(
                        '/api/driver-vehicle-assignments/',
                        {parameter: value},
                    )
                    self.assertEqual(response.status_code, 400, response.data)
                    self.assertIn(parameter, response.data)

    def test_valid_assignment_filters_return_only_matching_history(self):
        self.client.force_authenticate(user=self.main_user)
        for parameter, value in (
            ('driver', self.driver_a.pk),
            ('vehicle', self.vehicle.pk),
        ):
            with self.subTest(parameter=parameter):
                response = self.client.get(
                    '/api/driver-vehicle-assignments/',
                    {parameter: value},
                )
                self.assertEqual(response.status_code, 200, response.data)
                ids = {item['id'] for item in self._results(response)}
                self.assertEqual(ids, {self.assignment.pk})
