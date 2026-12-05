"""Delegated data access (ADR 0001, ADR 0002): the query runs as the account manager.

Implements the ``AccountCustomerReader`` port. The caller's token is exchanged On-Behalf-Of
for a Databricks token of the same user, so the dynamic view (``current_user()``) returns
only their customers. This adapter never filters by owner itself.
"""

from src.application.ports.token_exchanger import TokenExchanger
from src.domain.entities.account_customer import AccountCustomer
from src.domain.value_objects.caller import Caller
from src.domain.value_objects.customer_id import CustomerId
from src.infrastructure.databricks.statement_client import (
    DatabricksStatementClient,
    select_customers,
    string_parameter,
)


class DelegatedDatabricksCustomerReader:
    def __init__(
        self, *, tokens: TokenExchanger, client: DatabricksStatementClient, relation: str
    ) -> None:
        self._tokens = tokens
        self._client = client
        self._select = select_customers(relation)

    async def list_owned(self, caller: Caller, limit: int) -> list[AccountCustomer]:
        # On-Behalf-Of: a new token for Databricks, for the same user (never passthrough).
        data_token = await self._tokens.exchange(caller.token)
        return await self._client.query_customers(
            data_token.value,
            f"{self._select} ORDER BY customer_id",
            parameters=[],
            row_limit=limit,
            audit={"am_oid": caller.account_manager_id.value},
        )

    async def get_owned(self, caller: Caller, customer_id: CustomerId) -> AccountCustomer | None:
        data_token = await self._tokens.exchange(caller.token)
        rows = await self._client.query_customers(
            data_token.value,
            f"{self._select} WHERE customer_id = :customer_id",
            parameters=[string_parameter("customer_id", customer_id.value)],
            row_limit=1,
            audit={"am_oid": caller.account_manager_id.value},
        )
        return rows[0] if rows else None
