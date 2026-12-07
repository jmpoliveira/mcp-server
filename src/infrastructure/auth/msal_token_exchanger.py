"""On-Behalf-Of token exchange with MSAL (implements the ``TokenExchanger`` port)."""

import asyncio
import logging
import threading
from collections.abc import Callable
from typing import Any, Protocol

import msal

from src.domain.errors import AccessDeniedError, UpstreamError
from src.domain.value_objects.delegated_token import DelegatedToken

logger = logging.getLogger(__name__)

# Errors that mean "this user cannot get this token" (consent, expired or revoked assertion,
# Conditional Access) rather than "the identity provider is broken".
_USER_ERRORS = {"invalid_grant", "interaction_required", "consent_required", "invalid_scope"}


class OboClient(Protocol):
    """The part of ``msal.ConfidentialClientApplication`` this adapter uses."""

    def acquire_token_on_behalf_of(
        self, user_assertion: str, scopes: list[str], **kwargs: Any
    ) -> dict[str, Any]: ...


class MsalOnBehalfOfExchanger:
    """Exchanges the caller's token (audience: this server) for one with ``scope``.

    One MSAL application is created lazily and reused, so its in-memory token cache serves
    repeated calls of the same user (keyed by the incoming assertion) and no network call
    happens at start-up. MSAL is synchronous: calls run in a worker thread, with an HTTP
    timeout on every request and the whole exchange awaited with the same limit.
    """

    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        authority: str,
        scope: str,
        timeout_seconds: float,
        client_factory: Callable[[], OboClient] | None = None,
    ) -> None:
        self._scope = scope
        self._timeout_seconds = timeout_seconds
        self._factory: Callable[[], OboClient] = client_factory or (
            lambda: msal.ConfidentialClientApplication(
                client_id,
                client_credential=client_secret,
                authority=authority,
                timeout=timeout_seconds,
            )
        )
        self._client: OboClient | None = None
        self._lock = threading.Lock()

    def _get_client(self) -> OboClient:
        with self._lock:
            if self._client is None:
                self._client = self._factory()
            return self._client

    def _acquire(self, assertion: str) -> dict[str, Any]:
        return self._get_client().acquire_token_on_behalf_of(
            user_assertion=assertion, scopes=[self._scope]
        )

    async def exchange(self, user_token: DelegatedToken) -> DelegatedToken:
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(self._acquire, user_token.value), timeout=self._timeout_seconds
            )
        except TimeoutError as err:
            logger.error("On-Behalf-Of exchange not answered within %s s", self._timeout_seconds)
            raise UpstreamError("the identity provider did not answer in time") from err
        except (OSError, ValueError) as err:
            # requests (used by MSAL) raises OSError subclasses for network failures;
            # ValueError covers authority discovery problems.
            logger.error("On-Behalf-Of exchange failed to reach Entra ID", exc_info=True)
            raise UpstreamError("the identity provider is unavailable") from err

        token = result.get("access_token")
        if isinstance(token, str) and token:
            logger.info("On-Behalf-Of token acquired", extra={"scope": self._scope})
            return DelegatedToken(token)

        error = str(result.get("error", "unknown_error"))
        # error_description holds the AADSTS code and a correlation id: useful, and no secret.
        logger.warning(
            "On-Behalf-Of exchange refused: %s",
            error,
            extra={
                "error_codes": result.get("error_codes"),
                "correlation_id": result.get("correlation_id"),
                "error_description": str(result.get("error_description", ""))[:500],
            },
        )
        if error in _USER_ERRORS:
            raise AccessDeniedError("the data platform cannot be accessed for this user")
        raise UpstreamError("the identity provider refused the token exchange")
