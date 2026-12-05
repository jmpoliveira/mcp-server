"""Validates Microsoft Entra ID access tokens for the MCP SDK (``TokenVerifier``).

The SDK's bearer middleware calls ``verify_token`` for every request to ``/mcp``. Returning
``None`` makes it answer 401; the required scope is then checked by the SDK (403 when missing).
"""

import asyncio
import logging
from collections.abc import Callable
from typing import Any, cast

import jwt
from mcp.server.auth.provider import AccessToken

logger = logging.getLogger(__name__)

# Entra signs access tokens with RS256; accepting only that rules out "alg: none" and HMAC tricks.
_ALGORITHMS = ["RS256"]
# oid: the caller's identity (ADR 0003); always present in delegated user tokens.
_REQUIRED_CLAIMS = ["exp", "iat", "iss", "aud", "tid", "oid"]
_LEEWAY_SECONDS = 60
# Copied into AccessToken.claims for logging and auditing; never the raw token.
_AUDIT_CLAIMS = ("oid", "tid", "azp", "preferred_username")

KeyResolver = Callable[[str], Any]


class EntraTokenVerifier:
    """Accepts only delegated (user) v2 tokens of one tenant, issued for this server.

    Checks: RS256 signature against the tenant's JWKS, ``iss`` (v2 endpoint of the tenant),
    ``aud`` (this server's app id), ``exp``/``nbf``/``iat``, ``tid``, and the presence of ``oid``
    and ``scp``.
    Application-only tokens (``roles`` without ``scp``) are refused: there is no user, so the
    data platform would have no user to filter for.
    """

    def __init__(
        self,
        *,
        tenant_id: str,
        audience: str,
        issuer: str,
        jwks_url: str,
        key_resolver: KeyResolver | None = None,
    ) -> None:
        self._tenant_id = tenant_id
        self._audience = audience
        self._issuer = issuer
        if key_resolver is None:
            # Caches the key set and the keys; fetches again when a token names an unknown key.
            jwks = jwt.PyJWKClient(jwks_url, cache_keys=True, lifespan=3600, timeout=10)

            def resolve(token: str) -> Any:
                return jwks.get_signing_key_from_jwt(token).key

            key_resolver = resolve
        self._resolve_key = key_resolver

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            # PyJWKClient uses blocking urllib: keep it off the event loop.
            key = await asyncio.to_thread(self._resolve_key, token)
            claims = cast(
                dict[str, Any],
                jwt.decode(
                    token,
                    key,
                    algorithms=_ALGORITHMS,
                    audience=self._audience,
                    issuer=self._issuer,
                    leeway=_LEEWAY_SECONDS,
                    options={"require": _REQUIRED_CLAIMS},
                ),
            )
        except (jwt.PyJWKClientError, jwt.InvalidTokenError) as err:
            # The reason (expired, wrong audience...) helps operators; the token is never logged.
            logger.warning("Rejected bearer token: %s", type(err).__name__)
            return None

        if claims.get("tid") != self._tenant_id:
            logger.warning("Rejected bearer token: issued for another tenant")
            return None
        scopes = str(claims.get("scp", "")).split()
        if not scopes:
            logger.warning("Rejected bearer token: no delegated scopes (application-only token)")
            return None

        audit = {name: claims[name] for name in _AUDIT_CLAIMS if name in claims}
        logger.info(
            "Accepted bearer token",
            extra={"oid": audit.get("oid"), "azp": audit.get("azp"), "scopes": scopes},
        )
        return AccessToken(
            token=token,
            client_id=str(claims.get("azp", "")),
            scopes=scopes,
            expires_at=int(claims["exp"]),
            subject=str(claims["oid"]),
            claims=audit,
        )
