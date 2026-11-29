"""Customer identifier value object."""

import re
from dataclasses import dataclass

from src.domain.errors import InvalidInputError

_PATTERN = re.compile(r"^C-\d{1,12}$")


@dataclass(frozen=True, slots=True)
class CustomerId:
    """A customer id: ``C-`` followed by digits. Invalid values cannot be constructed."""

    value: str

    def __post_init__(self) -> None:
        if not _PATTERN.match(self.value):
            raise InvalidInputError("customer_id must be 'C-' followed by digits")

    @classmethod
    def parse(cls, raw: str) -> "CustomerId":
        """Normalize free text (case and surrounding spaces) into a CustomerId."""
        return cls(raw.strip().upper())

    def __str__(self) -> str:
        return self.value
