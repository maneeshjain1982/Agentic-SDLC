"""User Store (ARCH-USER-STORE): user records keyed by token subject."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class User:
    user_id: str
    active: bool = True


class UserStore:
    def __init__(self, users: dict[str, User] | None = None) -> None:
        self._users = users or {"alice": User("alice")}

    def lookup(self, subject: str) -> User | None:
        return self._users.get(subject)
