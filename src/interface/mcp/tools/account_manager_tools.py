"""MCP tools for account managers (AUTH_MODE=entra). Thin adapter over the use cases.

No tool takes a user, owner or account-manager argument: the identity comes only from the
bearer token the SDK middleware already validated (ADR 0001).
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Annotated, Any

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.fastmcp import Context, FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from src.application.use_cases.get_my_customer import GetMyCustomer
from src.application.use_cases.list_my_customers import ListMyCustomers
from src.domain.errors import AccessDeniedError, UpstreamError
from src.domain.value_objects.account_manager_id import AccountManagerId
from src.domain.value_objects.caller import Caller
from src.domain.value_objects.delegated_token import DelegatedToken
from src.interface.mcp.tracing import server_span

logger = logging.getLogger(__name__)

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)


def current_caller() -> Caller:
    """The caller of the current request, from the token the middleware already validated.

    The middleware rejects requests without a valid token before any tool runs, so a missing
    token here means the server was wired without authentication: fail closed. ``subject`` is
    the token's ``oid``, which the verifier requires.
    """
    access = get_access_token()
    if access is None or not access.subject:
        raise AccessDeniedError("authentication required")
    return Caller(
        account_manager_id=AccountManagerId.parse(access.subject),
        token=DelegatedToken(access.token),
    )


@asynccontextmanager
async def time_limit(tool_name: str, seconds: float) -> AsyncIterator[None]:
    """Bound a whole tool call: the client gets an error instead of waiting forever.

    Cancellation stops the pending awaits (HTTP calls, token waits); each step also has its
    own, shorter timeout, so this is the last line of defence.
    """
    try:
        async with asyncio.timeout(seconds):
            yield
    except TimeoutError as err:
        logger.error("Tool %s did not finish within %s s", tool_name, seconds)
        raise UpstreamError("the request timed out, please try again") from err


def register_account_manager_tools(
    server: FastMCP,
    list_my_customers: ListMyCustomers,
    get_my_customer: GetMyCustomer,
    *,
    timeout_seconds: float,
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
            async with time_limit("list_my_customers", timeout_seconds):
                found = await list_my_customers.execute(current_caller(), max_results)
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
            async with time_limit("get_customer_details", timeout_seconds):
                found = await get_my_customer.execute(current_caller(), customer_id)
            return asdict(found)
