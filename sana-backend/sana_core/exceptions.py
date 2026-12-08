"""Consistent, backward-compatible error responses for the SANA REST API."""

from collections.abc import Mapping
import logging

from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import (
    exception_handler as drf_exception_handler,
    set_rollback,
)


logger = logging.getLogger("sana.api")
VALIDATION_MESSAGE = "داده‌های ارسال‌شده معتبر نیست."

STATUS_MESSAGES = {
    400: "درخواست ارسال‌شده معتبر نیست.",
    401: "برای انجام این درخواست باید وارد سامانه شوید.",
    403: "شما به این بخش دسترسی ندارید.",
    404: "اطلاعات یا مسیر مورد نظر یافت نشد.",
    405: "این روش درخواست برای مسیر مورد نظر پشتیبانی نمی‌شود.",
    406: "قالب پاسخ درخواستی پشتیبانی نمی‌شود.",
    409: "درخواست با وضعیت فعلی اطلاعات سازگار نیست.",
    415: "قالب محتوای ارسالی پشتیبانی نمی‌شود.",
    422: "اطلاعات ارسالی قابل پردازش نیست.",
    429: "تعداد درخواست‌ها بیش از حد مجاز است؛ کمی بعد دوباره تلاش کنید.",
}


def _fallback_message(status_code):
    if status_code >= 500:
        return "خطای داخلی سرور رخ داد؛ لطفاً کمی بعد دوباره تلاش کنید."
    return STATUS_MESSAGES.get(status_code, "انجام درخواست با خطا مواجه شد.")


def _exception_code(exc, status_code):
    """Return one stable machine-readable code, never a nested field-code map."""
    try:
        code = exc.get_codes()
    except (AttributeError, TypeError):
        code = None

    if isinstance(code, str) and code:
        return code

    return {
        400: "bad_request",
        401: "not_authenticated",
        403: "permission_denied",
        404: "not_found",
        405: "method_not_allowed",
        409: "conflict",
        422: "unprocessable_entity",
        429: "throttled",
    }.get(status_code, "server_error" if status_code >= 500 else "api_error")


def normalize_api_error_payload(status_code, original_data, exc=None):
    """Normalize a JSON API error without removing any legacy field keys."""
    payload = dict(original_data) if isinstance(original_data, Mapping) else {
        "detail": original_data,
    }

    if status_code >= 500:
        # Never expose server-side exception details or arbitrary debug fields.
        message = _fallback_message(status_code)
        payload = {"detail": message}
        code = "server_error"
    elif isinstance(exc, ValidationError) or (
        status_code == 400 and "detail" not in payload
    ):
        message = VALIDATION_MESSAGE
        # Preserve the original field keys and expose the complete structure
        # under errors for newer clients.
        payload["errors"] = original_data
        code = "validation_error"
    elif "error_code" in payload and "error_message" in payload:
        return payload
    else:
        detail = payload.get("detail")
        message = detail if isinstance(detail, str) and detail.strip() else _fallback_message(
            status_code
        )
        code = _exception_code(exc, status_code) if exc is not None else _exception_code(
            None, status_code
        )

    # Namespaced metadata avoids collisions with common serializer fields
    # such as "code", "message", or "detail".
    payload["error_code"] = code
    payload["error_message"] = message
    return payload


def api_exception_handler(exc, context):
    """Add consistent metadata to DRF exceptions and safely handle unknown ones."""
    response = drf_exception_handler(exc, context)
    if response is None:
        # Keep the traceback in server logs, but never send exception internals
        # to an API consumer. Roll back any request transaction before returning.
        request = context.get("request") if context else None
        logger.exception(
            "Unhandled API exception",
            extra={
                "api_path": getattr(request, "path", ""),
                "api_method": getattr(request, "method", ""),
                "exception_type": type(exc).__name__,
            },
        )
        set_rollback()
        message = _fallback_message(500)
        return Response(
            {
                "detail": message,
                "error_code": "server_error",
                "error_message": message,
            },
            status=500,
        )

    response.data = normalize_api_error_payload(
        response.status_code,
        response.data,
        exc=exc,
    )
    return response
