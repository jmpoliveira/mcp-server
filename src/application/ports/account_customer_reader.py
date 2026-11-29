"""Port: read the customers that the token's user is allowed to see."""

from typing import Protocol

from src.domain.entities.account_customer import AccountCustomer
from src.domain.value_objects.customer_id import CustomerId
from src.domain.value_objects.delegated_token import DelegatedToken


class AccountCustomerReader(Protocol):
    """Reads customer records as the user the token belongs to.

    Implementations do NOT filter by owner: the data platform does, for the identity in the
    token (a row filter in Unity Catalog, ADR 0001). A customer the user may not see is
    simply absent.

    Raises:
        AccessDeniedError: the data platform rejected the token.
        UpstreamError: the data platform failed or timed out.
    """

    async def list_owned(self, token: DelegatedToken, limit: int) -> list[AccountCustomer]: ...

    async def get_owned(
        self, token: DelegatedToken, customer_id: CustomerId
    ) -> AccountCustomer | None: ...
