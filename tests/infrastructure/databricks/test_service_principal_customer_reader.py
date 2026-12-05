"""ADR 0003: in service mode THIS adapter is the isolation boundary, so it is tested hardest."""

from unittest.mock import AsyncMock

import pytest

from src.domain.entities.account_customer import AccountCustomer
from src.domain.errors import UpstreamError
from src.domain.value_objects.account_manager_id import AccountManagerId
from src.domain.value_objects.caller import Caller
from src.domain.value_objects.customer_id import CustomerId
from src.domain.value_objects.delegated_token import DelegatedToken
from src.infrastructure.databricks.service_principal_customer_reader import (
    ServicePrincipalDatabricksCustomerReader,
)

AM1 = "44444444-4444-4444-4444-444444444444"
AM2 = "55555555-5555-5555-5555-555555555555"
RELATION = "crm.am_serving.customers_by_am"


def caller(oid: str) -> Caller:
    return Caller(AccountManagerId(oid), DelegatedToken("t2-token"))


@pytest.fixture
def tokens():
    source = AsyncMock()
    source.token.return_value = "service-token"
    return source


@pytest.fixture
def client():
    mock = AsyncMock()
    mock.query_customers.return_value = [AccountCustomer("C-001", "Atlantica", None, None, None)]
    return mock


def reader(tokens, client):
    return ServicePrincipalDatabricksCustomerReader(tokens=tokens, client=client, relation=RELATION)


def owner_parameter(client) -> dict:
    parameters = client.query_customers.await_args.kwargs["parameters"]
    return next(p for p in parameters if p["name"] == "am_oid")


async def test_list_uses_the_service_token_and_filters_by_the_callers_oid(tokens, client):
    # Act
    found = await reader(tokens, client).list_owned(caller(AM1), 20)

    # Assert
    bearer, statement = client.query_customers.await_args.args
    assert bearer == "service-token"  # the caller's token never leaves the server
    assert f"FROM {RELATION} WHERE am_oid = :am_oid" in statement
    assert AM1 not in statement  # a parameter, never SQL text
    assert owner_parameter(client) == {"name": "am_oid", "value": AM1, "type": "STRING"}
    assert client.query_customers.await_args.kwargs["row_limit"] == 20
    assert client.query_customers.await_args.kwargs["audit"] == {"am_oid": AM1}
    assert found[0].id == "C-001"


async def test_get_filters_by_owner_and_customer_id(tokens, client):
    await reader(tokens, client).get_owned(caller(AM1), CustomerId("C-004"))

    _, statement = client.query_customers.await_args.args
    parameters = client.query_customers.await_args.kwargs["parameters"]
    assert statement.endswith("WHERE am_oid = :am_oid AND customer_id = :customer_id")
    assert "C-004" not in statement
    assert {p["name"]: p["value"] for p in parameters} == {"am_oid": AM1, "customer_id": "C-004"}


@pytest.mark.parametrize("oid", [AM1, AM2])
async def test_each_caller_gets_their_own_filter(tokens, client, oid):
    await reader(tokens, client).list_owned(caller(oid), 5)

    assert owner_parameter(client)["value"] == oid


async def test_every_statement_carries_the_owner_filter(tokens, client):
    service = reader(tokens, client)

    await service.list_owned(caller(AM1), 5)
    await service.get_owned(caller(AM1), CustomerId("C-001"))

    for call in client.query_customers.await_args_list:
        assert "WHERE am_oid = :am_oid" in call.args[1]
        assert any(p["name"] == "am_oid" for p in call.kwargs["parameters"])


async def test_get_without_rows_is_none(tokens, client):
    client.query_customers.return_value = []

    assert await reader(tokens, client).get_owned(caller(AM1), CustomerId("C-004")) is None


async def test_no_service_token_means_no_query(client):
    tokens = AsyncMock()
    tokens.token.side_effect = UpstreamError("no identity")

    with pytest.raises(UpstreamError):
        await reader(tokens, client).list_owned(caller(AM1), 5)

    client.query_customers.assert_not_awaited()
