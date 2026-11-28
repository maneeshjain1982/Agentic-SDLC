"""Authentication Service (ARCH-AUTH-SERVICE). Owns token validation (ADR-0001)."""

from __future__ import annotations

from dataclasses import dataclass

from app.users.store import UserStore

_STORE = UserStore()


class InvalidToken(Exception):
    """The token is malformed or does not identify an active user."""


class AuthTimeout(Exception):
    """Authentication could not complete within its latency budget."""


@dataclass(frozen=True)
class AuthResult:
    user_id: str
    authenticated: bool


def validate_token(token: str) -> AuthResult:
    if not token.startswith("tok-"):
        raise InvalidToken(token)
    user = _STORE.lookup(token.removeprefix("tok-"))
    if user is None or not user.active:
        raise InvalidToken(token)
    return AuthResult(user_id=user.user_id, authenticated=True)
