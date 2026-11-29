"""Domain errors. Pure Python, no framework dependencies."""


class DomainError(Exception):
    """Base class for expected, business-level errors."""


class NotFoundError(DomainError):
    """A requested entity does not exist."""


class InvalidInputError(DomainError):
    """The caller supplied invalid input."""


class AccessDeniedError(DomainError):
    """The caller's identity is missing or was not accepted for the requested data."""


class UpstreamError(DomainError):
    """A dependency (identity provider, data platform) failed or did not answer in time."""
