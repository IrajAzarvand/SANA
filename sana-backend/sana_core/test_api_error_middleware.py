import json

from django.test import RequestFactory, SimpleTestCase
from django.http import HttpResponse, JsonResponse
from rest_framework.response import Response
from rest_framework.renderers import JSONRenderer

from sana_core.middleware import APIErrorResponseMiddleware


class APIErrorResponseMiddlewareTests(SimpleTestCase):
    def setUp(self):
        self.middleware = APIErrorResponseMiddleware(lambda request: None)
        self.factory = RequestFactory()

    def payload(self, response):
        return json.loads(response.content.decode(response.charset or "utf-8"))

    def test_normalizes_manual_json_validation_responses_and_keeps_field_keys(self):
        request = self.factory.post("/api/organizations/")
        response = JsonResponse({"code": ["کد شرکت تکراری است."]}, status=400)

        result = self.middleware.process_response(request, response)
        data = self.payload(result)

        self.assertEqual(data["code"], ["کد شرکت تکراری است."])
        self.assertEqual(data["error_code"], "validation_error")
        self.assertEqual(data["error_message"], "داده‌های ارسال‌شده معتبر نیست.")

    def test_normalizes_manual_drf_error_responses(self):
        request = self.factory.post("/api/subscriptions/")
        response = Response({"detail": "بازه تاریخ نامعتبر است."}, status=400)
        response.accepted_renderer = JSONRenderer()
        response.accepted_media_type = "application/json"
        response.renderer_context = {}
        response.render()

        result = self.middleware.process_response(request, response)
        data = self.payload(result)

        self.assertEqual(data["detail"], "بازه تاریخ نامعتبر است.")
        self.assertEqual(data["error_code"], "bad_request")
        self.assertEqual(data["error_message"], "بازه تاریخ نامعتبر است.")

    def test_sanitizes_json_server_errors(self):
        request = self.factory.post("/api/example/")
        response = JsonResponse({"detail": "database password leaked", "debug": "private traceback", "traceback": "internal stack"}, status=500)

        result = self.middleware.process_response(request, response)
        data = self.payload(result)

        self.assertEqual(data["error_code"], "server_error")
        self.assertNotIn("database password", result.content.decode())
        self.assertNotIn("private traceback", result.content.decode())
        self.assertNotIn("internal stack", result.content.decode())
        self.assertEqual(
            data["error_message"],
            "خطای داخلی سرور رخ داد؛ لطفاً کمی بعد دوباره تلاش کنید.",
        )

    def test_middleware_call_chain_applies_response_normalization(self):
        request = self.factory.post("/api/example/")
        response = JsonResponse({"name": ["نام الزامی است."]}, status=400)
        middleware = APIErrorResponseMiddleware(lambda incoming_request: response)

        result = middleware(request)

        data = self.payload(result)
        self.assertEqual(data["error_code"], "validation_error")
        self.assertEqual(data["name"], ["نام الزامی است."])

    def test_converts_django_html_api_errors_to_safe_json(self):
        request = self.factory.get("/api/missing-route/")
        response = HttpResponse("<html>private debug details</html>", status=404)

        middleware = APIErrorResponseMiddleware(lambda incoming_request: response)
        result = middleware(request)

        data = self.payload(result)
        self.assertEqual(result.status_code, 404)
        self.assertEqual(result["Content-Type"].split(";")[0], "application/json")
        self.assertEqual(data["error_code"], "not_found")
        self.assertNotIn("private debug details", result.content.decode())

    def test_converts_django_html_server_errors_without_leaking_debug_details(self):
        request = self.factory.post("/api/example/")
        response = HttpResponse("<html>private traceback and credentials</html>", status=500)
        middleware = APIErrorResponseMiddleware(lambda incoming_request: response)

        result = middleware(request)

        data = self.payload(result)
        self.assertEqual(result.status_code, 500)
        self.assertEqual(data["error_code"], "server_error")
        self.assertNotIn("private traceback", result.content.decode())
        self.assertNotIn("credentials", result.content.decode())

    def test_does_not_change_success_or_non_api_responses(self):
        success_request = self.factory.get("/api/example/")
        success = JsonResponse({"ok": True}, status=200)
        non_api_request = self.factory.post("/login/")
        non_api_error = JsonResponse({"detail": "invalid"}, status=400)

        self.assertIs(self.middleware.process_response(success_request, success), success)
        self.assertIs(self.middleware.process_response(non_api_request, non_api_error), non_api_error)
        self.assertEqual(self.payload(non_api_error), {"detail": "invalid"})
