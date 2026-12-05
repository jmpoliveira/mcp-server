"""The AUTH_MODE=entra server: tools in memory, and the real HTTP auth layer of the SDK."""

from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from mcp.server.auth.middleware.auth_context import auth_context_var
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken
from mcp.shared.memory import create_connected_server_and_client_session
from starlette.testclient import TestClient

from config.settings import Settings
from src.application.use_cases.get_my_customer import GetMyCustomer
from src.application.use_cases.list_my_customers import ListMyCustomers
from src.domain.entities.account_customer import AccountCustomer
from src.domain.value_objects.account_manager_id import AccountManagerId
from src.domain.value_objects.caller import Caller
from src.domain.value_objects.delegated_token import DelegatedToken
from src.infrastructure.auth.entra_token_verifier import EntraTokenVerifier
from src.interface.mcp.server import build_account_manager_server
from tests.auth_helpers import (
    ISSUER,
    JWKS_URL,
    SERVER_APP_ID,
    TENANT_ID,
    USER_OID,
    make_token,
    resolve_test_key,
)

ATLANTICA = AccountCustomer("C-001", "Atlantica", "Enterprise", "PT", Decimal("12500000.00"))


@pytest.fixture
def settings():
    return Settings(
        _env_file=None,
        mcp_host="127.0.0.1",
        mcp_port=8000,
        auth_mode="entra",
        entra_tenant_id=TENANT_ID,
        entra_client_id=SERVER_APP_ID,
        entra_client_secret="secret",
        mcp_public_url="http://localhost:8000/mcp",
        databricks_host="adb-1.2.azuredatabricks.net",
        databricks_warehouse_id="wh",
    )


@pytest.fixture
def reader():
    mock = AsyncMock()
    mock.list_owned.return_value = [ATLANTICA]
    mock.get_owned.return_value = None
    return mock


@pytest.fixture
def server(settings, reader):
    verifier = EntraTokenVerifier(
        tenant_id=TENANT_ID,
        audience=SERVER_APP_ID,
        issuer=ISSUER,
        jwks_url=JWKS_URL,
        key_resolver=resolve_test_key,
    )
    return build_account_manager_server(
        settings,
        settings.account_manager_options,
        verifier,
        ListMyCustomers(reader),
        GetMyCustomer(reader),
    )


@pytest.fixture
def signed_in():
    """Plays the SDK middleware: an authenticated user in the request context."""
    access = AccessToken(
        token="t2-token", client_id="agent", scopes=["Customers.Read"], subject=USER_OID
    )
    reset = auth_context_var.set(AuthenticatedUser(access))
    yield
    auth_context_var.reset(reset)


async def call(server, name, arguments):
    async with create_connected_server_and_client_session(server._mcp_server) as client:
        return await client.call_tool(name, arguments)


async def test_exposes_only_the_account_manager_tools(server):
    async with create_connected_server_and_client_session(server._mcp_server) as client:
        listed = await client.list_tools()

    assert {tool.name for tool in listed.tools} == {"list_my_customers", "get_customer_details"}
    for tool in listed.tools:
        assert tool.annotations.readOnlyHint is True
        # No identity argument the model could fill in.
        assert not {"owner", "user", "account_manager", "upn"} & set(tool.inputSchema["properties"])


async def test_the_caller_comes_from_the_validated_token(server, signed_in, reader):
    result = await call(server, "list_my_customers", {})

    assert result.isError is False
    assert result.structuredContent["customers"][0]["id"] == "C-001"
    reader.list_owned.assert_awaited_once_with(
        Caller(AccountManagerId(USER_OID), DelegatedToken("t2-token")), 20
    )


async def test_another_managers_customer_is_reported_as_not_found(server, signed_in):
    result = await call(server, "get_customer_details", {"customer_id": "C-004"})

    assert result.isError is True
    assert "not found" in result.content[0].text


async def test_without_an_authenticated_user_the_tools_fail_closed(server, reader):
    result = await call(server, "list_my_customers", {})

    assert result.isError is True
    reader.list_owned.assert_not_awaited()


async def test_a_token_without_an_object_id_fails_closed(server, reader):
    access = AccessToken(token="t2-token", client_id="agent", scopes=["Customers.Read"])
    reset = auth_context_var.set(AuthenticatedUser(access))
    try:
        result = await call(server, "list_my_customers", {})
    finally:
        auth_context_var.reset(reset)

    assert result.isError is True
    reader.list_owned.assert_not_awaited()


# --- HTTP: the SDK's bearer middleware with our verifier -------------------------------------


@pytest.fixture
def http(server):
    with TestClient(server.streamable_http_app(), base_url="http://localhost:8000") as client:
        yield client


INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    },
}
MCP_HEADERS = {"Accept": "application/json, text/event-stream"}


def test_request_without_token_gets_401_pointing_to_the_resource_metadata(http):
    response = http.post("/mcp", json=INITIALIZE, headers=MCP_HEADERS)

    assert response.status_code == 401
    challenge = response.headers["www-authenticate"]
    assert challenge.startswith("Bearer")
    assert "resource_metadata=" in challenge


def test_invalid_token_gets_401(http):
    headers = {**MCP_HEADERS, "Authorization": f"Bearer {make_token(aud='someone-else')}"}

    assert http.post("/mcp", json=INITIALIZE, headers=headers).status_code == 401


def test_token_without_the_required_scope_gets_403(http):
    headers = {**MCP_HEADERS, "Authorization": f"Bearer {make_token(scp='Other.Read')}"}

    assert http.post("/mcp", json=INITIALIZE, headers=headers).status_code == 403


def test_valid_token_reaches_the_mcp_endpoint(http):
    headers = {**MCP_HEADERS, "Authorization": f"Bearer {make_token()}"}

    assert http.post("/mcp", json=INITIALIZE, headers=headers).status_code == 200


def test_protected_resource_metadata_names_entra_as_authorization_server(http):
    response = http.get("/.well-known/oauth-protected-resource/mcp")

    assert response.status_code == 200
    metadata = response.json()
    assert metadata["resource"] == "http://localhost:8000/mcp"
    assert metadata["authorization_servers"] == [ISSUER]


def test_health_needs_no_token(http):
    assert http.get("/health").json() == {"status": "ok"}
