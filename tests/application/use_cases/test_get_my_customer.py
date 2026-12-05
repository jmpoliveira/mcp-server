from unittest.mock import AsyncMock

import pytest

from src.application.use_cases.get_my_customer import GetMyCustomer
from src.domain.entities.account_customer import AccountCustomer
from src.domain.errors import InvalidInputError, NotFoundError
from src.domain.value_objects.account_manager_id import AccountManagerId
from src.domain.value_objects.caller import Caller
from src.domain.value_objects.customer_id import CustomerId
from src.domain.value_objects.delegated_token import DelegatedToken

CALLER = Caller(AccountManagerId("44444444-4444-4444-4444-444444444444"), DelegatedToken("t2"))


async def test_returns_a_visible_customer():
    reader = AsyncMock()
    reader.get_owned.return_value = AccountCustomer("C-001", "Atlantica", None, "PT", None)

    result = await GetMyCustomer(reader).execute(CALLER, " c-001 ")

    reader.get_owned.assert_awaited_once_with(CALLER, CustomerId("C-001"))
    assert result.name == "Atlantica"


async def test_another_managers_customer_is_simply_not_found():
    # No row: indistinguishable from a customer that does not exist.
    reader = AsyncMock()
    reader.get_owned.return_value = None

    with pytest.raises(NotFoundError, match="not found"):
        await GetMyCustomer(reader).execute(CALLER, "C-004")


async def test_invalid_id_is_rejected_before_any_read():
    reader = AsyncMock()

    with pytest.raises(InvalidInputError):
        await GetMyCustomer(reader).execute(CALLER, "' OR 1=1 --")

    reader.get_owned.assert_not_awaited()
