from unittest.mock import AsyncMock

import pytest

from src.application.use_cases.get_my_customer import GetMyCustomer
from src.domain.entities.account_customer import AccountCustomer
from src.domain.errors import InvalidInputError, NotFoundError
from src.domain.value_objects.customer_id import CustomerId
from src.domain.value_objects.delegated_token import DelegatedToken

USER_TOKEN = DelegatedToken("t2")
DATA_TOKEN = DelegatedToken("t3")


@pytest.fixture
def tokens():
    exchanger = AsyncMock()
    exchanger.exchange.return_value = DATA_TOKEN
    return exchanger


async def test_returns_a_visible_customer(tokens):
    reader = AsyncMock()
    reader.get_owned.return_value = AccountCustomer("C-001", "Atlantica", None, "PT", None)

    result = await GetMyCustomer(tokens, reader).execute(USER_TOKEN, " c-001 ")

    reader.get_owned.assert_awaited_once_with(DATA_TOKEN, CustomerId("C-001"))
    assert result.name == "Atlantica"


async def test_another_managers_customer_is_simply_not_found(tokens):
    # The row filter returns no row: indistinguishable from a customer that does not exist.
    reader = AsyncMock()
    reader.get_owned.return_value = None

    with pytest.raises(NotFoundError, match="not found"):
        await GetMyCustomer(tokens, reader).execute(USER_TOKEN, "C-004")


async def test_invalid_id_is_rejected_before_any_token_exchange(tokens):
    reader = AsyncMock()

    with pytest.raises(InvalidInputError):
        await GetMyCustomer(tokens, reader).execute(USER_TOKEN, "' OR 1=1 --")

    tokens.exchange.assert_not_awaited()
    reader.get_owned.assert_not_awaited()
