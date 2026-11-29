"""Test helpers: a local RSA key pair that plays Entra ID, and Entra-like v2 access tokens."""

import time
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

TENANT_ID = "11111111-1111-1111-1111-111111111111"
SERVER_APP_ID = "22222222-2222-2222-2222-222222222222"
CLIENT_APP_ID = "33333333-3333-3333-3333-333333333333"
USER_OID = "44444444-4444-4444-4444-444444444444"
AUTHORITY = f"https://login.microsoftonline.com/{TENANT_ID}"
ISSUER = f"{AUTHORITY}/v2.0"
JWKS_URL = f"{AUTHORITY}/discovery/v2.0/keys"

PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PUBLIC_KEY = PRIVATE_KEY.public_key()
OTHER_PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def entra_claims(**overrides: Any) -> dict[str, Any]:
    """Claims of a delegated v2 token for this server; override or set None to remove one."""
    now = int(time.time())
    claims: dict[str, Any] = {
        "aud": SERVER_APP_ID,
        "iss": ISSUER,
        "iat": now,
        "nbf": now,
        "exp": now + 3600,
        "tid": TENANT_ID,
        "oid": USER_OID,
        "azp": CLIENT_APP_ID,
        "scp": "Customers.Read",
        "preferred_username": "am1@contoso.example",
        "ver": "2.0",
    }
    claims.update(overrides)
    return {name: value for name, value in claims.items() if value is not None}


def make_token(key: Any = PRIVATE_KEY, algorithm: str = "RS256", **overrides: Any) -> str:
    return jwt.encode(entra_claims(**overrides), key, algorithm=algorithm, headers={"kid": "k1"})


def resolve_test_key(_token: str) -> Any:
    """Stands in for the JWKS lookup: always the public key of PRIVATE_KEY."""
    return PUBLIC_KEY
