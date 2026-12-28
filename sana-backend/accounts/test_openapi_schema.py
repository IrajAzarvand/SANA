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

    def _resolve_schema(self, schema, node):
        while True:
            if '$ref' in node:
                reference = node['$ref'].split('/')
                node = schema['components']['schemas'][reference[-1]]
                continue
            all_of = node.get('allOf', [])
            if len(all_of) == 1:
                resolved = self._resolve_schema(schema, all_of[0])
                node = {
                    **resolved,
                    **{key: value for key, value in node.items() if key != 'allOf'},
                }
                continue
            return node

    def _list_item_schema(self, schema, path):
        operation = schema['paths'][path]['get']
        response = operation['responses']['200']['content']['application/json']['schema']
        response = self._resolve_schema(schema, response)
        results = response.get('properties', {}).get('results')
        if results is not None:
            results = self._resolve_schema(schema, results)
            if results.get('type') == 'array':
                return self._resolve_schema(schema, results['items'])
        if response.get('type') == 'array':
            return self._resolve_schema(schema, response['items'])
        return response

    def test_serializer_method_fields_have_accurate_openapi_types(self):
        response = self.client.get(
            '/api/schema/',
            HTTP_ACCEPT='application/vnd.oai.openapi+json',
        )

        self.assertEqual(response.status_code, 200)
        schema = response.json()
        expected_fields = (
            ('/api/users/', 'organization_data', 'object'),
            ('/api/branches/', 'manager_name', 'string'),
            ('/api/vehicles/', 'device_status', 'string'),
            ('/api/devices/', 'data_active', 'boolean'),
            ('/api/devices/', 'subscription_id', 'integer'),
            ('/api/devices/', 'subscription_start_date', 'string'),
            ('/api/subscriptions/', 'device_count', 'integer'),
            ('/api/subscriptions/', 'total_payment_amount', 'string'),
            ('/api/subscription-devices/', 'replacement_relation', 'object'),
        )
        item_schemas = {}
        for path, field, expected_type in expected_fields:
            with self.subTest(path=path, field=field):
                item = item_schemas.setdefault(
                    path, self._list_item_schema(schema, path)
                )
                property_schema = self._resolve_schema(
                    schema, item['properties'][field]
                )
                self.assertEqual(property_schema['type'], expected_type)

        subscription_device_item = self._list_item_schema(
            schema, '/api/subscription-devices/'
        )
        replacement_relation = self._resolve_schema(
            schema, subscription_device_item['properties']['replacement_relation']
        )
        self.assertEqual(
            set(replacement_relation['properties']),
            {
                'direction', 'label', 'replacement_type', 'replacement_type_display',
                'replacement_date', 'replacement_start_date', 'replacement_end_date',
                'related_device_id', 'related_device_imei', 'related_device_model',
                'related_device_sim', 'related_device_status',
                'related_device_status_display',
            },
        )

        device_schema = item_schemas['/api/devices/']
        self.assertEqual(
            self._resolve_schema(
                schema, device_schema['properties']['subscription_start_date']
            ).get('format'),
            'date',
        )

        subscription_detail_path = next(
            path for path in schema['paths']
            if path.startswith('/api/subscriptions/')
            and path != '/api/subscriptions/'
            and '{' in path
        )
        subscription_detail = self._list_item_schema(schema, subscription_detail_path)
        self.assertEqual(
            self._resolve_schema(
                schema, subscription_detail['properties']['installment_plan']
            )['type'],
            'object',
        )
        self.assertTrue(
            self._resolve_schema(
                schema, subscription_detail['properties']['installment_plan']
            ).get('nullable', False)
        )
        self.assertEqual(
            self._resolve_schema(
                schema, subscription_detail['properties']['installment_plan_history']
            )['type'],
            'array',
        )

    def test_role_dependent_update_schemas_include_authorized_admin_fields(self):
        response = self.client.get(
            '/api/schema/',
            HTTP_ACCEPT='application/vnd.oai.openapi+json',
        )

        self.assertEqual(response.status_code, 200)
        schema = response.json()

        user_detail_path = next(
            path for path in schema['paths']
            if path.startswith('/api/users/') and '{' in path
        )
        user_request = self._resolve_schema(
            schema,
            schema['paths'][user_detail_path]['patch']
            ['requestBody']['content']['application/json']['schema'],
        )
        self.assertTrue(
            {'role', 'account_type', 'organization', 'is_active', 'branch'}.issubset(
                user_request['properties']
            )
        )

        organization_detail_path = next(
            path for path in schema['paths']
            if path.startswith('/api/organizations/') and '{' in path
        )
        organization_request = self._resolve_schema(
            schema,
            schema['paths'][organization_detail_path]['patch']
            ['requestBody']['content']['application/json']['schema'],
        )
        self.assertTrue(
            {'code', 'status', 'name'}.issubset(
                organization_request['properties']
            )
        )

    def test_nested_serializer_method_fields_document_their_response_properties(self):
        response = self.client.get(
            '/api/schema/',
            HTTP_ACCEPT='application/vnd.oai.openapi+json',
        )

        self.assertEqual(response.status_code, 200)
        schema = response.json()

        user_item = self._list_item_schema(schema, '/api/users/')
        organization_data = self._resolve_schema(
            schema, user_item['properties']['organization_data']
        )
        self.assertEqual(
            set(organization_data['properties']),
            {
                'id', 'name', 'code', 'registration_number', 'economy_code',
                'phone', 'email', 'address', 'website', 'status',
            },
        )

        subscription_detail_path = next(
            path for path in schema['paths']
            if path.startswith('/api/subscriptions/')
            and path != '/api/subscriptions/'
            and '{' in path
        )
        subscription_item = self._list_item_schema(schema, subscription_detail_path)
        installment_plan = self._resolve_schema(
            schema, subscription_item['properties']['installment_plan']
        )
        self.assertEqual(
            set(installment_plan['properties']),
            {
                'id', 'version', 'scheduled_amount', 'installment_count',
                'interval_months', 'calculation_mode', 'surplus_policy',
                'status', 'created_at', 'created_by', 'installments',
            },
        )
        installments = self._resolve_schema(
            schema, installment_plan['properties']['installments']
        )
        installment_item = self._resolve_schema(schema, installments['items'])
        self.assertTrue(
            {'paid_amount', 'remaining_amount', 'is_overdue'}.issubset(
                installment_item['properties']
            )
        )

        operations = self._resolve_schema(
            schema, subscription_item['properties']['operations']
        )
        operation_item = self._resolve_schema(schema, operations['items'])
        snapshot = self._resolve_schema(
            schema, operation_item['properties']['association_snapshot']
        )
        snapshot_item = self._resolve_schema(schema, snapshot['items'])
        self.assertEqual(
            set(snapshot_item['properties']),
            {
                'device_id', 'device_imei', 'device_model', 'device_start_date',
                'device_end_date', 'branch_id', 'branch_name', 'vehicle_id',
                'vehicle_plate', 'as_of',
            },
        )
        # Snapshot device identity is deliberately redacted to null for users
        # without the contract's device-detail visibility.
        for field in (
            'device_id', 'device_imei', 'device_model', 'branch_id',
            'branch_name', 'vehicle_id', 'vehicle_plate',
        ):
            with self.subTest(snapshot_nullable_field=field):
                property_schema = self._resolve_schema(
                    schema, snapshot_item['properties'][field]
                )
                self.assertTrue(property_schema.get('nullable', False))

        for field in ('added_devices', 'removed_devices'):
            links = self._resolve_schema(
                schema, operation_item['properties'][field]
            )
            link_item = self._resolve_schema(schema, links['items'])
            self.assertEqual(
                set(link_item['properties']),
                {
                    'id', 'device_id', 'device_imei', 'device_model',
                    'device_sim', 'vehicle_plate', 'start_date', 'end_date',
                    'assigned_at', 'unassigned_at',
                },
            )

    def test_traccar_port_operation_documents_conditional_request_fields(self):
        response = self.client.get(
            '/api/schema/',
            HTTP_ACCEPT='application/vnd.oai.openapi+json',
        )

        self.assertEqual(response.status_code, 200)
        schema = response.json()
        request_schema = self._resolve_schema(
            schema,
            schema['paths']['/api/gps-monitor/ports/']['post']
            ['requestBody']['content']['application/json']['schema'],
        )
        self.assertEqual(
            set(request_schema['properties']),
            {'action', 'port', 'device_model_id'},
        )
        action_schema = self._resolve_schema(
            schema, request_schema['properties']['action']
        )
        self.assertEqual(action_schema['type'], 'string')
        self.assertEqual(
            action_schema['enum'],
            [
                'api-test', 'apply', 'test', 'status', 'diagnostics',
                'restore', 'repair-permissions', 'capture-toggle',
                'capture-start', 'capture-stop', 'capture-status',
            ],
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
    def test_site_settings_schema_documents_request_response_and_role_boundary(self):
        response = self.client.get(
            '/api/schema/',
            HTTP_ACCEPT='application/vnd.oai.openapi+json',
        )

        self.assertEqual(response.status_code, 200)
        schema = response.json()
        path = schema['paths']['/api/site-settings/']

        patch = path['patch']
        self.assertIn('مدیر سایت', patch.get('description', ''))
        request_schema = self._resolve_schema(
            schema,
            patch['requestBody']['content']['application/json']['schema'],
        )
        self.assertEqual(
            set(request_schema['properties']),
            {'map_provider', 'map_refresh_interval_seconds'},
        )
        self.assertEqual(
            self._resolve_schema(
                schema, request_schema['properties']['map_provider']
            )['enum'],
            ['leaflet-osm', 'neshan-leaflet', 'openfreemap-leaflet'],
        )
        interval_schema = self._resolve_schema(
            schema, request_schema['properties']['map_refresh_interval_seconds']
        )
        self.assertEqual(interval_schema['type'], 'integer')
        self.assertEqual(interval_schema['minimum'], 5)
        self.assertEqual(interval_schema['maximum'], 300)

        get_response = self._resolve_schema(
            schema,
            path['get']['responses']['200']['content']['application/json']['schema'],
        )
        self.assertEqual(
            set(get_response['properties']),
            {'map_provider', 'map_refresh_interval_seconds', 'updated_at'},
        )
        self.assertEqual(
            self._resolve_schema(
                schema, get_response['properties']['updated_at']
            )['format'],
            'date-time',
        )


    def test_swagger_ui_is_available_to_render_the_api_reference(self):
        response = self.client.get('/api/docs/')

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'].split(';')[0], 'text/html')
        html = response.content.decode(response.charset or 'utf-8')
        self.assertIn('swagger-ui', html)
        self.assertIn('/api/schema/', html)

    def test_swagger_ui_supports_try_it_out_without_persisting_authorization(self):
        response = self.client.get('/api/docs/')

        self.assertEqual(response.status_code, 200)
        html = response.content.decode(response.charset or 'utf-8')
        # drf-spectacular serializes SWAGGER_UI_SETTINGS as JSON in the
        # initialization script. Assert the actual values, not just key names.
        self.assertIn('"tryItOutEnabled": true', html)
        self.assertIn('"persistAuthorization": false', html)
        self.assertIn('"deepLinking": true', html)
        self.assertIn('"displayRequestDuration": true', html)
        self.assertIn('"filter": true', html)
        self.assertIn('"docExpansion": "list"', html)
