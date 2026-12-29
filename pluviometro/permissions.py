import secrets

from django.conf import settings
from rest_framework.permissions import BasePermission


class HasValidAPIKey(BasePermission):
    """Valida a chave de API enviada pelo dispositivo (X-API-Key ou Bearer)."""

    message = "Chave de API ausente ou inválida."

    def has_permission(self, request, view):
        expected_key = getattr(settings, "PLUVIOMETRO_API_KEY", "")
        if not expected_key:
            return False

        provided_key = request.headers.get("X-API-Key", "").strip()
        if not provided_key:
            auth_header = request.headers.get("Authorization", "").strip()
            if auth_header.startswith(("Bearer ", "Api-Key ")):
                provided_key = auth_header.split(" ", 1)[1].strip()

        if not provided_key:
            return False

        return secrets.compare_digest(provided_key, expected_key)
