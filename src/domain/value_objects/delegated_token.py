"""Delegated access token value object."""

from dataclasses import dataclass, field

from src.domain.errors import AccessDeniedError


@dataclass(frozen=True, slots=True)
class DelegatedToken:
    """An opaque access token that acts for one signed-in user.

    The domain never reads it: it is only carried from the caller to the token exchange and
    from the exchange to the data platform. ``repr`` and ``str`` hide the value, so a token
    cannot end up in a log line or an error message by accident.
    """

    value: str = field(repr=False)

    def __post_init__(self) -> None:
        if not self.value or any(char.isspace() for char in self.value):
            raise AccessDeniedError("a delegated access token is required")

    def __str__(self) -> str:
        return "<redacted>"
