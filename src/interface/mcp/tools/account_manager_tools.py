"""MCP tools for account managers (AUTH_MODE=entra). Thin adapter over the use cases.

No tool takes a user, owner or account-manager argument: the identity comes only from the
bearer token the SDK middleware already validated (ADR 0001).
"""

import logging
from dataclasses import asdict
from typing import Annotated, Any

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.fastmcp import Context, FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from src.application.use_cases.get_my_customer import GetMyCustomer
from src.application.use_cases.list_my_customers import ListMyCustomers
from src.domain.errors import AccessDeniedError
from src.domain.value_objects.delegated_token import DelegatedToken
from src.interface.mcp.tracing import server_span

logger = logging.getLogger(__name__)

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)


def current_user_token() -> DelegatedToken:
    """The validated bearer token of the current request.

    The middleware rejects requests without a valid token before any tool runs, so a missing
    token here means the server was wired without authentication: fail closed.
    """
    access = get_access_token()
    if access is None:
        raise AccessDeniedError("authentication required")
    return DelegatedToken(access.token)


def register_account_manager_tools(
    server: FastMCP, list_my_customers: ListMyCustomers, get_my_customer: GetMyCustomer
) -> None:
    @server.tool(name="list_my_customers", annotations=READ_ONLY)
    async def list_my_customers_tool(
        max_results: Annotated[
            int, Field(description="Maximum number of customers to return (1-50).")
        ] = 20,
        *,
        ctx: Context,
    ) -> dict[str, Any]:
        """List the customers of the signed-in account manager, with id, name, segment, country
        and annual revenue in EUR (a decimal string). Only the caller's own customers are
        returned; there is no way to list another account manager's customers."""
        with server_span(ctx, "list_my_customers"):
            logger.info("Tool list_my_customers called")
            found = await list_my_customers.execute(current_user_token(), max_results)
            return {"count": len(found), "customers": [asdict(item) for item in found]}

    @server.tool(name="get_customer_details", annotations=READ_ONLY)
    async def get_customer_details_tool(
        customer_id: Annotated[str, Field(description="Customer id: 'C-' followed by digits.")],
        *,
        ctx: Context,
    ) -> dict[str, Any]:
        """Get one customer of the signed-in account manager by customer id. A customer that
        does not exist and a customer of another account manager both return 'not found'."""
        with server_span(ctx, "get_customer_details"):
            logger.info("Tool get_customer_details called")
            found = await get_my_customer.execute(current_user_token(), customer_id)
            return asdict(found)
