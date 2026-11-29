from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from src.application.use_cases.list_my_customers import ListMyCustomers
from src.domain.entities.account_customer import AccountCustomer
from src.domain.errors import AccessDeniedError
from src.domain.value_objects.delegated_token import DelegatedToken

USER_TOKEN = DelegatedToken("t2")
DATA_TOKEN = DelegatedToken("t3")


@pytest.fixture
def tokens():
    exchanger = AsyncMock()
    exchanger.exchange.return_value = DATA_TOKEN
    return exchanger


async def test_reads_with_the_exchanged_token_never_the_callers(tokens):
    # Arrange
    reader = AsyncMock()
    reader.list_owned.return_value = [
        AccountCustomer("C-001", "Atlantica", "Enterprise", "PT", Decimal("12500000.00"))
    ]

    # Act
    result = await ListMyCustomers(tokens, reader).execute(USER_TOKEN, max_results=10)

    # Assert
    tokens.exchange.assert_awaited_once_with(USER_TOKEN)
    reader.list_owned.assert_awaited_once_with(DATA_TOKEN, 10)
    assert result[0].id == "C-001"
    assert result[0].annual_revenue_eur == "12500000.00"


@pytest.mark.parametrize(("requested", "sent"), [(0, 1), (-5, 1), (1000, 50)])
async def test_bounds_max_results(tokens, requested, sent):
    reader = AsyncMock()
    reader.list_owned.return_value = []

    await ListMyCustomers(tokens, reader).execute(USER_TOKEN, max_results=requested)

    reader.list_owned.assert_awaited_once_with(DATA_TOKEN, sent)


async def test_empty_portfolio_returns_an_empty_list(tokens):
    reader = AsyncMock()
    reader.list_owned.return_value = []

    assert await ListMyCustomers(tokens, reader).execute(USER_TOKEN) == []


async def test_a_refused_exchange_stops_before_reading():
    tokens = AsyncMock()
    tokens.exchange.side_effect = AccessDeniedError("refused")
    reader = AsyncMock()

    with pytest.raises(AccessDeniedError):
        await ListMyCustomers(tokens, reader).execute(USER_TOKEN)

    reader.list_owned.assert_not_awaited()
