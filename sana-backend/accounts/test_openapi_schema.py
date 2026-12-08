from rest_framework.test import APITestCase


class OpenAPISchemaTests(APITestCase):
    def test_schema_is_available_and_describes_core_api_groups(self):
        response = self.client.get(
            '/api/schema/',
            HTTP_ACCEPT='application/vnd.oai.openapi+json',
        )

        self.assertEqual(response.status_code, 200)
        schema = response.json()

        self.assertEqual(schema['info']['title'], 'SANA API')
        self.assertEqual(schema['info']['version'], '1.0.0')

        paths = schema['paths']
        self.assertIn('users', paths['/api/users/']['get']['tags'])
        self.assertIn('auth', paths['/api/auth/login/']['post']['tags'])
        expected_operations = {
            '/api/auth/login/': ('post',),
            '/api/users/': ('get', 'post'),
            '/api/organizations/': ('get', 'post'),
            '/api/branches/': ('get', 'post'),
            '/api/subscriptions/': ('get', 'post'),
            '/api/vehicles/': ('get', 'post'),
            '/api/devices/': ('get', 'post'),
            '/api/devices/alerts/': ('get', 'post'),
            '/api/devices/alert-preferences/': ('get', 'put'),
            '/api/devices/report-history/': ('get',),
            '/api/devices/map-positions/': ('get',),
            '/api/drivers/': ('get', 'post'),
            '/api/dashboard/stats/': ('get',),
            '/api/dashboard/admin-overview/': ('get',),
            '/api/site-settings/': ('get', 'patch'),
            '/api/gps-monitor/logs/': ('get',),
            '/api/gps-monitor/ports/': ('post',),
            '/api/gps-monitor/ports/capture/{port}/': ('get',),
        }
        for path, methods in expected_operations.items():
            with self.subTest(path=path):
                self.assertIn(path, paths)
                for method in methods:
                    self.assertIn(
                        method,
                        paths[path],
                        f'{method.upper()} {path} must have an OpenAPI operation.',
                    )

        http_methods = {'get', 'post', 'put', 'patch', 'delete', 'options', 'head'}
        for path, path_item in paths.items():
            with self.subTest(path=path):
                self.assertTrue(
                    http_methods.intersection(path_item),
                    f'{path} must not be emitted as an empty OpenAPI path item.',
                )

    def test_authenticated_api_groups_reference_jwt_security(self):
        response = self.client.get(
            '/api/schema/',
            HTTP_ACCEPT='application/vnd.oai.openapi+json',
        )

        self.assertEqual(response.status_code, 200)
        paths = response.json()['paths']
        protected_operations = (
            ('/api/organizations/', 'get'),
            ('/api/branches/', 'get'),
            ('/api/vehicles/', 'get'),
            ('/api/devices/', 'get'),
            ('/api/devices/alerts/', 'get'),
            ('/api/devices/alert-preferences/', 'get'),
            ('/api/devices/report-history/', 'get'),
            ('/api/devices/map-positions/', 'get'),
            ('/api/dashboard/stats/', 'get'),
            ('/api/site-settings/', 'get'),
            ('/api/gps-monitor/logs/', 'get'),
            ('/api/gps-monitor/ports/', 'post'),
            ('/api/gps-monitor/ports/capture/{port}/', 'get'),
        )
        for path, method in protected_operations:
            with self.subTest(path=path, method=method):
                operation = paths[path][method]
                self.assertTrue(
                    any('jwtAuth' in requirement for requirement in operation.get('security', [])),
                    f'{method.upper()} {path} must require the documented JWT Bearer scheme.',
                )

        stream_response = paths['/api/gps-monitor/logs/']['get']['responses']['200']
        self.assertIn('text/event-stream', stream_response.get('content', {}))

    def test_schema_documents_bearer_authentication(self):
        response = self.client.get(
            '/api/schema/',
            HTTP_ACCEPT='application/vnd.oai.openapi+json',
        )

        self.assertEqual(response.status_code, 200)
        schemes = response.json().get('components', {}).get('securitySchemes', {})
        bearer_schemes = [
            scheme for scheme in schemes.values()
            if scheme.get('type') == 'http' and scheme.get('scheme', '').lower() == 'bearer'
        ]
        self.assertTrue(bearer_schemes, 'OpenAPI must describe the JWT Bearer authentication scheme.')
        user_read_security = response.json()['paths']['/api/users/']['get'].get('security', [])
        self.assertTrue(
            any('jwtAuth' in requirement for requirement in user_read_security),
            'Authenticated user endpoints must reference the custom JWT security scheme.',
        )
