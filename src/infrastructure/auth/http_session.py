"""HTTP session for MSAL with a default timeout on every request."""

from typing import Any

import requests


class TimeoutSession(requests.Session):
    """``requests`` has no default timeout: without one a silent endpoint blocks forever.

    MSAL's managed identity client accepts an HTTP client but no timeout setting, so the
    timeout is applied here to every request that does not set its own.
    """

    def __init__(self, timeout_seconds: float) -> None:
        super().__init__()
        self._timeout_seconds = timeout_seconds

    def request(self, *args: Any, **kwargs: Any) -> Any:  # pyright: ignore[reportIncompatibleMethodOverride]
        kwargs.setdefault("timeout", self._timeout_seconds)
        return super().request(*args, **kwargs)
