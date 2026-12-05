from unittest.mock import AsyncMock

import pytest

from src.domain.entities.account_customer import AccountCustomer
from src.domain.errors import AccessDeniedError
from src.domain.value_objects.account_manager_id import AccountManagerId
from src.domain.value_objects.caller import Caller
from src.domain.value_objects.customer_id import CustomerId
from src.domain.value_objects.delegated_token import DelegatedToken
from src.infrastructure.databricks.delegated_customer_reader import (
    DelegatedDatabricksCustomerReader,
)

OID = "44444444-4444-4444-4444-444444444444"
CALLER = Caller(AccountManagerId(OID), DelegatedToken("t2-token"))
RELATION = "crm.am_serving.my_customers"


@pytest.fixture
def tokens():
    exchanger = AsyncMock()
    exchanger.exchange.return_value = DelegatedToken("t3-token")
    return exchanger


@pytest.fixture
def client():
    mock = AsyncMock()
    mock.query_customers.return_value = [AccountCustomer("C-001", "Atlantica", None, None, None)]
    return mock


def reader(tokens, client):
    return DelegatedDatabricksCustomerReader(tokens=tokens, client=client, relation=RELATION)


async def test_list_queries_with_the_exchanged_token_and_no_owner_filter(tokens, client):
    # Act
    found = await reader(tokens, client).list_owned(CALLER, 20)

    # Assert
    tokens.exchange.assert_awaited_once_with(DelegatedToken("t2-token"))
    bearer, statement = client.query_customers.await_args.args
    kwargs = client.query_customers.await_args.kwargs
    assert bearer == "t3-token"  # never the caller's own token (no passthrough)
    assert f"FROM {RELATION}" in statement
    # Databricks (the dynamic view) decides ownership: no owner condition in the SQL.
    assert "WHERE" not in statement
    assert (kwargs["parameters"], kwargs["row_limit"]) == ([], 20)
    assert kwargs["audit"] == {"am_oid": OID}
    assert found[0].id == "C-001"


async def test_get_binds_the_customer_id_as_a_parameter(tokens, client):
    await reader(tokens, client).get_owned(CALLER, CustomerId("C-004"))

    _, statement = client.query_customers.await_args.args
    kwargs = client.query_customers.await_args.kwargs
    assert "C-004" not in statement
    assert statement.endswith("WHERE customer_id = :customer_id")
    assert kwargs["parameters"] == [{"name": "customer_id", "value": "C-004", "type": "STRING"}]


async def test_get_without_rows_is_none(tokens, client):
    client.query_customers.return_value = []

    assert await reader(tokens, client).get_owned(CALLER, CustomerId("C-004")) is None


async def test_a_refused_exchange_stops_before_querying(client):
    tokens = AsyncMock()
    tokens.exchange.side_effect = AccessDeniedError("refused")

    with pytest.raises(AccessDeniedError):
        await reader(tokens, client).list_owned(CALLER, 5)

    client.query_customers.assert_not_awaited()
