"""Port: read the customers that the caller is allowed to see."""

from typing import Protocol

from src.domain.entities.account_customer import AccountCustomer
from src.domain.value_objects.caller import Caller
from src.domain.value_objects.customer_id import CustomerId


class AccountCustomerReader(Protocol):
    """Reads the customer records of the caller's portfolio.

    How the portfolio is enforced is the implementation's job, not the use cases':
    - delegated (ADR 0001, ADR 0002): the query runs as the caller and the data platform
      filters (a dynamic view on ``current_user()``);
    - service (ADR 0003): the query runs as this server's service identity and filters by
      ``caller.account_manager_id``.

    Either way, a customer outside the caller's portfolio is simply absent.

    Raises:
        AccessDeniedError: the identity provider or the data platform refused the identity.
        UpstreamError: the identity provider or the data platform failed or timed out.
    """

    async def list_owned(self, caller: Caller, limit: int) -> list[AccountCustomer]: ...

    async def get_owned(
        self, caller: Caller, customer_id: CustomerId
    ) -> AccountCustomer | None: ...
