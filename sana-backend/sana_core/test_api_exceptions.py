from django.conf import settings
from django.test import SimpleTestCase
from rest_framework.exceptions import (
    APIException,
    NotAuthenticated,
    PermissionDenied,
    Throttled,
    ValidationError,
)
from rest_framework.test import APIRequestFactory

from sana_core.exceptions import api_exception_handler


class ConflictAPIException(APIException):
    status_code = 409
    default_detail = "این عملیات با وضعیت فعلی سازگار نیست."
    default_code = "conflict"


class ServerAPIException(APIException):
    status_code = 503
    default_detail = "internal upstream credential details"
    default_code = "service_unavailable"


class APIExceptionResponseTests(SimpleTestCase):
    def setUp(self):
        self.request = APIRequestFactory().post("/api/example/")

    def handle(self, exception):
        return api_exception_handler(exception, {"request": self.request})

    def test_custom_handler_is_registered_for_drf(self):
        self.assertEqual(
            settings.REST_FRAMEWORK["EXCEPTION_HANDLER"],
            "sana_core.exceptions.api_exception_handler",
        )

    def test_validation_errors_have_stable_metadata_and_keep_legacy_field_keys(self):
        exception = ValidationError({
            "email": ["نشانی ایمیل معتبر نیست."],
            "non_field_errors": ["اطلاعات با یکدیگر سازگار نیستند."],
        })

        response = self.handle(exception)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["error_code"], "validation_error")
        self.assertEqual(response.data["error_message"], "داده‌های ارسال‌شده معتبر نیست.")
        self.assertEqual(response.data["error_message"], "داده‌های ارسال‌شده معتبر نیست.")
        self.assertIn("email", response.data)
        self.assertEqual(
            str(response.data["errors"]["email"][0]),
            "نشانی ایمیل معتبر نیست.",
        )
        self.assertEqual(
            str(response.data["non_field_errors"][0]),
            "اطلاعات با یکدیگر سازگار نیستند.",
        )

    def test_validation_metadata_does_not_overwrite_a_serializer_field_named_code(self):
        response = self.handle(ValidationError({"code": ["کد شرکت تکراری است."]}))

        self.assertEqual(response.data["code"][0], "کد شرکت تکراری است.")
        self.assertEqual(response.data["error_code"], "validation_error")
        self.assertEqual(response.data["errors"]["code"][0], "کد شرکت تکراری است.")

    def test_authentication_and_permission_errors_keep_their_existing_detail(self):
        unauthenticated = self.handle(NotAuthenticated("ابتدا وارد شوید."))
        forbidden = self.handle(PermissionDenied("دسترسی مجاز نیست."))

        self.assertEqual(unauthenticated.status_code, 401)
        self.assertEqual(unauthenticated.data["detail"], "ابتدا وارد شوید.")
        self.assertEqual(unauthenticated.data["error_code"], "not_authenticated")
        self.assertEqual(forbidden.status_code, 403)
        self.assertEqual(forbidden.data["detail"], "دسترسی مجاز نیست.")
        self.assertEqual(forbidden.data["error_code"], "permission_denied")

    def test_api_exception_exposes_machine_code_and_human_message(self):
        response = self.handle(ConflictAPIException())

        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["error_code"], "conflict")
        self.assertEqual(
            response.data["error_message"],
            "این عملیات با وضعیت فعلی سازگار نیست.",
        )

    def test_server_side_api_exceptions_never_expose_internal_details(self):
        response = self.handle(ServerAPIException())

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.data["error_code"], "server_error")
        self.assertEqual(
            response.data["detail"],
            "خطای داخلی سرور رخ داد؛ لطفاً کمی بعد دوباره تلاش کنید.",
        )
        self.assertNotIn("credential", response.data["detail"])

    def test_throttling_error_keeps_retry_headers_and_gets_a_stable_code(self):
        response = self.handle(Throttled(wait=30))

        self.assertEqual(response.status_code, 429)
        self.assertEqual(response.data["error_code"], "throttled")
        self.assertIn("Retry-After", response)
        self.assertEqual(response["Retry-After"], "30")

    def test_unexpected_api_exceptions_return_safe_json_and_log_the_traceback(self):
        exception = RuntimeError("sensitive internal details")

        with self.assertLogs("sana.api", level="ERROR") as captured:
            response = api_exception_handler(exception, {"request": self.request})

        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.data["error_code"], "server_error")
        self.assertEqual(
            response.data["detail"],
            "خطای داخلی سرور رخ داد؛ لطفاً کمی بعد دوباره تلاش کنید.",
        )
        self.assertNotIn("sensitive internal details", str(response.data))
        self.assertTrue(any("Unhandled API exception" in line for line in captured.output))
