"""Account manager identifier value object."""

import re
from dataclasses import dataclass

from src.domain.errors import AccessDeniedError

_GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


@dataclass(frozen=True, slots=True)
class AccountManagerId:
    """The account manager's Microsoft Entra object id (``oid``), a GUID, in lower case.

    It comes only from a validated token. The object id never changes for a user, unlike the
    UPN, so it is the key of the account-manager-to-customer mapping (ADR 0003).
    """

    value: str

    def __post_init__(self) -> None:
        if not _GUID.match(self.value):
            raise AccessDeniedError("the caller's identity is not a valid object id")

    @classmethod
    def parse(cls, raw: str) -> "AccountManagerId":
        return cls(raw.strip().lower())

    def __str__(self) -> str:
        return self.value
