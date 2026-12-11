"""Databricks tokens for this server's own identity (ADR 0003), with MSAL.

Implements ``ServiceTokenSource``. Two flows, both for a non-human identity:

- **managed identity** (in Azure): system-assigned, or user-assigned with its client id;
  no secret exists anywhere;
- **client credentials** (local development): an app registration with a client secret;
- **workload identity** (AKS): the Kubernetes service account token projected into the pod is
  the client assertion of a federated identity; no secret exists anywhere.

There is deliberately no Azure CLI fallback: a developer's own account must never become the
identity that reads every portfolio. MSAL keeps the token in its in-memory cache and renews it
before it expires; the client is created lazily, so wiring touches no network. MSAL is
synchronous: calls run in a worker thread, bounded twice: every HTTP request has a timeout (so
the thread ends) and the whole acquisition is awaited with the same limit (so the caller never
waits longer, even if MSAL makes several requests).

Each call is an ``entra.service_token`` span (credential kind, cache or identity provider,
error code), so an expired secret or a missing managed identity shows up in the trace next to
the tool call it broke. The token itself is never recorded.
"""

import asyncio
import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

import msal
from opentelemetry import trace
from opentelemetry.trace import SpanKind

from src.domain.errors import UpstreamError
from src.infrastructure.auth.http_session import TimeoutSession

logger = logging.getLogger(__name__)
_tracer = trace.get_tracer("mcp-server.infrastructure")


class _TokenClient(Protocol):
    def acquire(self) -> dict[str, Any]: ...


class _ManagedIdentity:
    def __init__(self, resource: str, client_id: str | None, timeout_seconds: float) -> None:
        identity: msal.SystemAssignedManagedIdentity | msal.UserAssignedManagedIdentity = (
            msal.UserAssignedManagedIdentity(client_id=client_id)
            if client_id
            else msal.SystemAssignedManagedIdentity()
        )
        self._client = msal.ManagedIdentityClient(
            identity, http_client=TimeoutSession(timeout_seconds)
        )
        self._resource = resource

    def acquire(self) -> dict[str, Any]:
        return self._client.acquire_token_for_client(resource=self._resource)


class _ClientCredentials:
    def __init__(
        self,
        resource: str,
        client_id: str,
        client_secret: str,
        authority: str,
        timeout_seconds: float,
    ) -> None:
        self._app = msal.ConfidentialClientApplication(
            client_id,
            client_credential=client_secret,
            authority=authority,
            timeout=timeout_seconds,
        )
        self._scopes = [f"{resource}/.default"]

    def acquire(self) -> dict[str, Any]:
        # MSAL's type hints allow None; treat it as an error result.
        return self._app.acquire_token_for_client(scopes=self._scopes) or {}


class _WorkloadIdentity:
    def __init__(
        self,
        resource: str,
        client_id: str,
        token_file: Path,
        authority: str,
        timeout_seconds: float,
    ) -> None:
        # A callable, not the token: MSAL reads the file again whenever it needs a new Entra
        # token, so the Kubernetes token (rotated by the kubelet) is never stale.
        self._app = msal.ConfidentialClientApplication(
            client_id,
            client_credential={"client_assertion": lambda: _read_assertion(token_file)},
            authority=authority,
            timeout=timeout_seconds,
        )
        self._scopes = [f"{resource}/.default"]

    def acquire(self) -> dict[str, Any]:
        return self._app.acquire_token_for_client(scopes=self._scopes) or {}


def _read_assertion(token_file: Path) -> str:
    """The projected service account token. OSError (missing file) becomes UpstreamError."""
    return token_file.read_text(encoding="utf-8").strip()


class MsalServiceTokenSource:
    def __init__(
        self, *, kind: str, client_factory: Callable[[], _TokenClient], timeout_seconds: float
    ) -> None:
        self._kind = kind  # for logs: "managed identity" or "client credentials"
        self._factory = client_factory
        self._timeout_seconds = timeout_seconds
        self._client: _TokenClient | None = None
        self._lock = threading.Lock()

    @classmethod
    def managed_identity(
        cls, *, resource: str, client_id: str | None, timeout_seconds: float
    ) -> "MsalServiceTokenSource":
        """System-assigned when ``client_id`` is None, user-assigned otherwise."""
        return cls(
            kind="managed identity",
            client_factory=lambda: _ManagedIdentity(resource, client_id, timeout_seconds),
            timeout_seconds=timeout_seconds,
        )

    @classmethod
    def client_credentials(
        cls,
        *,
        resource: str,
        client_id: str,
        client_secret: str,
        authority: str,
        timeout_seconds: float,
    ) -> "MsalServiceTokenSource":
        return cls(
            kind="client credentials",
            client_factory=lambda: _ClientCredentials(
                resource, client_id, client_secret, authority, timeout_seconds
            ),
            timeout_seconds=timeout_seconds,
        )

    @classmethod
    def workload_identity(
        cls,
        *,
        resource: str,
        client_id: str,
        token_file: Path,
        authority: str,
        timeout_seconds: float,
    ) -> "MsalServiceTokenSource":
        return cls(
            kind="workload identity",
            client_factory=lambda: _WorkloadIdentity(
                resource, client_id, token_file, authority, timeout_seconds
            ),
            timeout_seconds=timeout_seconds,
        )

    def _acquire(self) -> dict[str, Any]:
        with self._lock:
            if self._client is None:
                self._client = self._factory()
            client = self._client
        return client.acquire()

    async def token(self) -> str:
        with _tracer.start_as_current_span("entra.service_token", kind=SpanKind.CLIENT) as span:
            span.set_attribute("entra.credential.kind", self._kind)
            try:
                result = await asyncio.wait_for(
                    asyncio.to_thread(self._acquire), timeout=self._timeout_seconds
                )
            except TimeoutError as err:
                span.set_attribute("error.type", "TimeoutError")
                logger.error(
                    "Service token (%s) not acquired within %s s",
                    self._kind,
                    self._timeout_seconds,
                )
                raise UpstreamError("the data platform identity did not answer in time") from err
            except (OSError, ValueError) as err:
                # Network failures (requests raises OSError subclasses), authority discovery
                # problems, and msal.ManagedIdentityError (a ValueError: no managed identity here).
                span.set_attribute("error.type", type(err).__name__)
                logger.error("Service token (%s) could not be acquired", self._kind, exc_info=True)
                raise UpstreamError("the data platform identity is unavailable") from err

            token = result.get("access_token")
            if isinstance(token, str) and token:
                # "cache" or "identity_provider": MSAL renews the token only when needed.
                span.set_attribute("entra.token.source", str(result.get("token_source", "unknown")))
                return token

            # A misconfigured service identity is a server problem, not the caller's.
            error = str(result.get("error", "unknown_error"))
            span.set_attribute("error.type", error)
            span.set_attribute("entra.correlation_id", str(result.get("correlation_id", "")))
            logger.error(
                "Service token (%s) refused: %s",
                self._kind,
                error,
                extra={
                    "error_codes": result.get("error_codes"),
                    "correlation_id": result.get("correlation_id"),
                    "error_description": str(result.get("error_description", ""))[:500],
                },
            )
            raise UpstreamError("the data platform identity was refused")
