"""Service data access (ADR 0003): this server is the trusted subsystem.

Implements the ``AccountCustomerReader`` port for account managers who are not Databricks
users. Every query runs as this server's service identity, which can read every portfolio,
so THIS adapter enforces the portfolio: each statement filters by the caller's object id,
bound as a named parameter. The value comes only from ``Caller``, which the interface builds
from a validated token; no tool argument reaches it.
"""

from typing import Protocol

from src.domain.entities.account_customer import AccountCustomer
from src.domain.value_objects.caller import Caller
from src.domain.value_objects.customer_id import CustomerId
from src.infrastructure.databricks.statement_client import (
    DatabricksStatementClient,
    select_customers,
    string_parameter,
)

# Column of the serving view that holds the account manager's Entra object id.
OWNER_COLUMN = "am_oid"


class ServiceTokenSource(Protocol):
    """Gives a Databricks access token for this server's own (non-human) identity."""

    async def token(self) -> str: ...


class ServicePrincipalDatabricksCustomerReader:
    def __init__(
        self, *, tokens: ServiceTokenSource, client: DatabricksStatementClient, relation: str
    ) -> None:
        self._tokens = tokens
        self._client = client
        # The owner filter is part of every statement: there is no query without it.
        self._select = f"{select_customers(relation)} WHERE {OWNER_COLUMN} = :am_oid"

    async def list_owned(self, caller: Caller, limit: int) -> list[AccountCustomer]:
        return await self._client.query_customers(
            await self._tokens.token(),
            f"{self._select} ORDER BY customer_id",
            parameters=[_owner(caller)],
            row_limit=limit,
            audit={"am_oid": caller.account_manager_id.value},
        )

    async def get_owned(self, caller: Caller, customer_id: CustomerId) -> AccountCustomer | None:
        rows = await self._client.query_customers(
            await self._tokens.token(),
            f"{self._select} AND customer_id = :customer_id",
            parameters=[_owner(caller), string_parameter("customer_id", customer_id.value)],
            row_limit=1,
            audit={"am_oid": caller.account_manager_id.value},
        )
        return rows[0] if rows else None


def _owner(caller: Caller) -> dict[str, str]:
    return string_parameter("am_oid", caller.account_manager_id.value)
