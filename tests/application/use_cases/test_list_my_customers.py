from decimal import Decimal
from unittest.mock import AsyncMock

import pytest

from src.application.use_cases.list_my_customers import ListMyCustomers
from src.domain.entities.account_customer import AccountCustomer
from src.domain.errors import AccessDeniedError
from src.domain.value_objects.account_manager_id import AccountManagerId
from src.domain.value_objects.caller import Caller
from src.domain.value_objects.delegated_token import DelegatedToken

CALLER = Caller(AccountManagerId("44444444-4444-4444-4444-444444444444"), DelegatedToken("t2"))


async def test_reads_the_callers_portfolio():
    # Arrange
    reader = AsyncMock()
    reader.list_owned.return_value = [
        AccountCustomer("C-001", "Atlantica", "Enterprise", "PT", Decimal("12500000.00"))
    ]

    # Act
    result = await ListMyCustomers(reader).execute(CALLER, max_results=10)

    # Assert
    reader.list_owned.assert_awaited_once_with(CALLER, 10)
    assert result[0].id == "C-001"
    assert result[0].annual_revenue_eur == "12500000.00"


@pytest.mark.parametrize(("requested", "sent"), [(0, 1), (-5, 1), (1000, 50)])
async def test_bounds_max_results(requested, sent):
    reader = AsyncMock()
    reader.list_owned.return_value = []

    await ListMyCustomers(reader).execute(CALLER, max_results=requested)

    reader.list_owned.assert_awaited_once_with(CALLER, sent)


async def test_empty_portfolio_returns_an_empty_list():
    reader = AsyncMock()
    reader.list_owned.return_value = []

    assert await ListMyCustomers(reader).execute(CALLER) == []


async def test_a_refused_identity_propagates():
    reader = AsyncMock()
    reader.list_owned.side_effect = AccessDeniedError("refused")

    with pytest.raises(AccessDeniedError):
        await ListMyCustomers(reader).execute(CALLER)
