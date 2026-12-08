"""Normalize JSON error responses returned directly by API views."""

import json

from django.utils.deprecation import MiddlewareMixin

from sana_core.exceptions import normalize_api_error_payload


class APIErrorResponseMiddleware(MiddlewareMixin):
    """Apply the shared error contract to manual DRF and JsonResponse errors."""

    def process_response(self, request, response):
        if not request.path_info.startswith("/api/") or response.status_code < 400:
            return response

        content_type = response.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            return response

        try:
            original_data = json.loads(response.content.decode(response.charset or "utf-8"))
        except (AttributeError, UnicodeDecodeError, ValueError):
            return response

        normalized = normalize_api_error_payload(response.status_code, original_data)
        if normalized == original_data:
            return response

        response.content = json.dumps(
            normalized,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode(response.charset or "utf-8")
        if response.has_header("Content-Length"):
            response["Content-Length"] = str(len(response.content))
        return response
