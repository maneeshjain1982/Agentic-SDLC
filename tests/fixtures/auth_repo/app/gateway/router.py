"""API Gateway (ARCH-API-GATEWAY): delegates authentication to API-AUTH-TOKEN."""

from __future__ import annotations

from app.auth.service import InvalidToken, validate_token


def handle(headers: dict[str, str]) -> int:
    try:
        validate_token(headers.get("Authorization", ""))
    except InvalidToken:
        return 401
    return 200
