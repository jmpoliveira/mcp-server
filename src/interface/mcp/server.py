"""MCP server assembly (HTTP only)."""

from mcp.server.auth.provider import TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from pydantic import AnyHttpUrl
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from config.settings import AccountManagerOptions, Settings
from src.application.use_cases.create_ticket import CreateTicket
from src.application.use_cases.get_my_customer import GetMyCustomer
from src.application.use_cases.get_ticket_info import GetTicketInfo
from src.application.use_cases.list_my_customers import ListMyCustomers
from src.application.use_cases.search_customers import SearchCustomers
from src.application.use_cases.search_knowledge_base import SearchKnowledgeBase
from src.application.use_cases.search_tickets import SearchTickets
from src.interface.mcp.tools.account_manager_tools import register_account_manager_tools
from src.interface.mcp.tools.customer_tools import register_customer_tools
from src.interface.mcp.tools.knowledge_base_tools import register_knowledge_base_tools
from src.interface.mcp.tools.ticket_tools import register_ticket_tools
from src.interface.mcp.traced_server import TracedFastMCP


def _new_server(
    settings: Settings,
    *,
    token_verifier: TokenVerifier | None = None,
    auth: AuthSettings | None = None,
) -> FastMCP:
    """Create the server with a health endpoint.

    ``stateless_http=True`` keeps no session between requests, so any container replica can
    answer any request. ``/health`` is a custom route: it never requires a token.
    """
    server = TracedFastMCP(
        settings.mcp_server_name,
        host=settings.mcp_host,
        port=settings.mcp_port,
        stateless_http=True,
        token_verifier=token_verifier,
        auth=auth,
    )

    @server.custom_route("/health", methods=["GET"])
    async def health(_: Request) -> Response:
        return JSONResponse({"status": "ok"})

    return server


def build_server(
    settings: Settings,
    search_customers: SearchCustomers,
    get_ticket_info: GetTicketInfo,
    create_ticket: CreateTicket,
    search_tickets: SearchTickets,
    search_knowledge_base: SearchKnowledgeBase | None = None,
) -> FastMCP:
    """AUTH_MODE=none: the mock support tools, without authentication.

    The knowledge-base tool exists only when a collection is configured (ADR 0005).
    """
    server = _new_server(settings)
    register_customer_tools(server, search_customers)
    register_ticket_tools(server, get_ticket_info, create_ticket, search_tickets)
    if search_knowledge_base is not None:
        register_knowledge_base_tools(
            server,
            search_knowledge_base,
            timeout_seconds=settings.knowledge_base_timeout_seconds,
        )
    return server


def build_account_manager_server(
    settings: Settings,
    options: AccountManagerOptions,
    token_verifier: TokenVerifier,
    list_my_customers: ListMyCustomers,
    get_my_customer: GetMyCustomer,
) -> FastMCP:
    """AUTH_MODE=entra: an OAuth resource server with the account-manager tools (ADR 0001).

    The SDK adds the bearer middleware on ``/mcp`` (401 without a valid token, 403 without
    the required scope, with ``WWW-Authenticate``) and the protected resource metadata at
    ``/.well-known/oauth-protected-resource/...``. ``validate_token_resource`` is off because
    the token verifier checks the audience itself.
    """
    auth = AuthSettings(
        issuer_url=AnyHttpUrl(options.issuer),
        resource_server_url=AnyHttpUrl(options.public_url),
        required_scopes=[options.required_scope],
        validate_token_resource=False,
    )
    server = _new_server(settings, token_verifier=token_verifier, auth=auth)
    register_account_manager_tools(
        server, list_my_customers, get_my_customer, timeout_seconds=options.tool_timeout_seconds
    )
    return server
