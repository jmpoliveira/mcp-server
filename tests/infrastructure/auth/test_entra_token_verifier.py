import time

import jwt
import pytest

from src.infrastructure.auth.entra_token_verifier import EntraTokenVerifier
from tests.auth_helpers import (
    CLIENT_APP_ID,
    ISSUER,
    JWKS_URL,
    OTHER_PRIVATE_KEY,
    SERVER_APP_ID,
    TENANT_ID,
    USER_OID,
    make_token,
    resolve_test_key,
)


@pytest.fixture
def verifier():
    return EntraTokenVerifier(
        tenant_id=TENANT_ID,
        audience=SERVER_APP_ID,
        issuer=ISSUER,
        jwks_url=JWKS_URL,
        key_resolver=resolve_test_key,
    )


async def test_accepts_a_delegated_token_for_this_server(verifier):
    # Arrange
    token = make_token()

    # Act
    access = await verifier.verify_token(token)

    # Assert
    assert access is not None
    assert access.token == token
    assert access.client_id == CLIENT_APP_ID
    assert access.scopes == ["Customers.Read"]
    assert access.subject == USER_OID
    assert access.claims["oid"] == USER_OID


async def test_splits_several_scopes(verifier):
    access = await verifier.verify_token(make_token(scp="Customers.Read Other.Read"))

    assert access.scopes == ["Customers.Read", "Other.Read"]


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"aud": "api://someone-else"}, id="audience of another api"),
        pytest.param({"iss": "https://login.microsoftonline.com/other/v2.0"}, id="other issuer"),
        pytest.param({"exp": int(time.time()) - 3600}, id="expired"),
        pytest.param({"nbf": int(time.time()) + 3600}, id="not yet valid"),
        pytest.param({"tid": "99999999-9999-9999-9999-999999999999"}, id="other tenant"),
        pytest.param({"tid": None}, id="no tenant"),
        pytest.param({"oid": None}, id="no object id"),
        pytest.param({"scp": None, "roles": ["Customers.Read.All"]}, id="application-only token"),
        pytest.param({"scp": "  "}, id="empty scope"),
    ],
)
async def test_rejects_invalid_claims(verifier, overrides):
    assert await verifier.verify_token(make_token(**overrides)) is None


async def test_rejects_a_token_signed_with_another_key(verifier):
    assert await verifier.verify_token(make_token(key=OTHER_PRIVATE_KEY)) is None


async def test_rejects_an_hmac_token_even_with_a_valid_payload(verifier):
    # "alg confusion": an HS256 token must never be accepted by an RS256 verifier.
    token = jwt.encode({"aud": SERVER_APP_ID}, "shared-secret-of-at-least-32-bytes!!", "HS256")

    assert await verifier.verify_token(token) is None


@pytest.mark.parametrize("garbage", ["", "not-a-jwt", "a.b.c"])
async def test_rejects_malformed_tokens(garbage):
    verifier = EntraTokenVerifier(
        tenant_id=TENANT_ID,
        audience=SERVER_APP_ID,
        issuer=ISSUER,
        jwks_url=JWKS_URL,
        key_resolver=lambda token: jwt.PyJWKClient(JWKS_URL).get_signing_key_from_jwt(token).key,
    )

    assert await verifier.verify_token(garbage) is None


async def test_rejects_when_the_key_set_cannot_be_fetched():
    def unreachable(_token):
        raise jwt.PyJWKClientConnectionError("network down")

    verifier = EntraTokenVerifier(
        tenant_id=TENANT_ID,
        audience=SERVER_APP_ID,
        issuer=ISSUER,
        jwks_url=JWKS_URL,
        key_resolver=unreachable,
    )

    assert await verifier.verify_token(make_token()) is None


async def test_never_logs_the_token(verifier, caplog):
    token = make_token(aud="wrong")

    await verifier.verify_token(token)

    assert token not in caplog.text
    assert "InvalidAudienceError" in caplog.text
