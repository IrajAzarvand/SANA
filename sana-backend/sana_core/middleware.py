"""Normalize API error responses returned directly by Django and DRF views."""

import json

from django.http import JsonResponse
from django.utils.deprecation import MiddlewareMixin

from sana_core.exceptions import normalize_api_error_payload


class APIErrorResponseMiddleware(MiddlewareMixin):
    """Apply one JSON error contract to every non-streaming /api/ error."""

    def process_response(self, request, response):
        if not request.path_info.startswith("/api/") or response.status_code < 400:
            return response
        if getattr(response, "streaming", False):
            return response

        content_type = response.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            # Django-level 404/500 pages and other non-JSON API errors should
            # not return HTML to API clients or expose debug page content.
            normalized = normalize_api_error_payload(response.status_code, {})
            json_response = JsonResponse(normalized, status=response.status_code)
            for header in ("Allow", "Retry-After", "WWW-Authenticate", "Vary"):
                if response.has_header(header):
                    json_response[header] = response[header]
            return json_response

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
