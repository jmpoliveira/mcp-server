"""Entry point and composition root: the only place that knows every layer."""

import logging
import signal
from types import FrameType

from mcp.server.fastmcp import FastMCP

from config.settings import AccountManagerOptions, KnowledgeBaseOptions, Settings, get_settings
from src.application.ports.account_customer_reader import AccountCustomerReader
from src.application.use_cases.create_ticket import CreateTicket
from src.application.use_cases.get_my_customer import GetMyCustomer
from src.application.use_cases.get_ticket_info import GetTicketInfo
from src.application.use_cases.list_my_customers import ListMyCustomers
from src.application.use_cases.search_customers import SearchCustomers
from src.application.use_cases.search_knowledge_base import SearchKnowledgeBase
from src.application.use_cases.search_tickets import SearchTickets
from src.infrastructure.auth.entra_token_verifier import EntraTokenVerifier
from src.infrastructure.auth.msal_service_token_source import MsalServiceTokenSource
from src.infrastructure.auth.msal_token_exchanger import MsalOnBehalfOfExchanger
from src.infrastructure.databricks.delegated_customer_reader import (
    DelegatedDatabricksCustomerReader,
)
from src.infrastructure.databricks.service_principal_customer_reader import (
    ServicePrincipalDatabricksCustomerReader,
)
from src.infrastructure.databricks.statement_client import DatabricksStatementClient
from src.infrastructure.knowledge_base.chroma_knowledge_base import (
    ChromaKnowledgeBase,
    chroma_client_factory,
)
from src.infrastructure.knowledge_base.ollama_embedder import OllamaQueryEmbedder
from src.infrastructure.logging.setup import setup_logging, shutdown_logging
from src.infrastructure.persistence.in_memory_customer_repository import (
    InMemoryCustomerRepository,
)
from src.infrastructure.persistence.in_memory_ticket_repository import (
    InMemoryTicketRepository,
)
from src.infrastructure.persistence.mock_data import CUSTOMERS, TICKETS
from src.infrastructure.telemetry import setup_tracing, shutdown_tracing
from src.interface.mcp.runner import run_http
from src.interface.mcp.server import build_account_manager_server, build_server

logger = logging.getLogger(__name__)


def build_application(settings: Settings) -> FastMCP:
    """Wire adapters -> use cases -> server. Swap the repositories here."""
    if settings.auth_mode == "entra":
        if settings.knowledge_base_collection is not None:
            logger.warning(
                "KNOWLEDGE_BASE_COLLECTION is ignored: search_knowledge_base is only available "
                "with AUTH_MODE=none (ADR 0005)"
            )
        return build_account_manager_application(settings)

    knowledge_base = settings.knowledge_base_options
    customers = InMemoryCustomerRepository(CUSTOMERS)
    tickets = InMemoryTicketRepository(TICKETS)

    return build_server(
        settings,
        SearchCustomers(customers),
        GetTicketInfo(tickets),
        CreateTicket(tickets, customers),
        SearchTickets(tickets, customers),
        build_knowledge_base_search(knowledge_base) if knowledge_base is not None else None,
    )


def build_knowledge_base_search(options: KnowledgeBaseOptions) -> SearchKnowledgeBase:
    """Search over the index of rag-ingestion-service (ADR 0005). Connects on first use."""
    return SearchKnowledgeBase(
        ChromaKnowledgeBase(
            connect=chroma_client_factory(
                host=options.chroma_host, port=options.chroma_port, ssl=options.chroma_ssl
            ),
            collection=options.collection,
            embedder=OllamaQueryEmbedder(
                base_url=options.ollama_base_url, timeout_seconds=options.timeout_seconds
            ),
        )
    )


def build_account_manager_application(settings: Settings) -> FastMCP:
    """AUTH_MODE=entra (ADR 0001): Entra tokens in, then the account manager's portfolio from
    Databricks, either as the user (delegated, ADR 0002) or as this server (service, ADR 0003).

    Nothing here touches the network: JWKS keys and MSAL clients are created on first use.
    """
    options = settings.account_manager_options
    verifier = EntraTokenVerifier(
        tenant_id=options.tenant_id,
        audience=options.client_id,
        issuer=options.issuer,
        jwks_url=options.jwks_url,
    )
    reader = build_customer_reader(options)
    return build_account_manager_server(
        settings, options, verifier, ListMyCustomers(reader), GetMyCustomer(reader)
    )


def build_service_token_source(options: AccountManagerOptions) -> MsalServiceTokenSource:
    """This server's own Databricks identity, one flow per host (ADR 0003; azure-infra 0004/5)."""
    identity = options.service_identity
    timeout = options.token_timeout_seconds
    if identity.client_id and identity.client_secret:  # local development
        return MsalServiceTokenSource.client_credentials(
            resource=identity.resource,
            client_id=identity.client_id,
            client_secret=identity.client_secret.get_secret_value(),
            authority=options.authority,
            timeout_seconds=timeout,
        )
    if identity.client_id and identity.federated_token_file:  # AKS workload identity
        return MsalServiceTokenSource.workload_identity(
            resource=identity.resource,
            client_id=identity.client_id,
            token_file=identity.federated_token_file,
            authority=options.authority,
            timeout_seconds=timeout,
        )
    return MsalServiceTokenSource.managed_identity(  # Azure Container Apps
        resource=identity.resource, client_id=identity.client_id, timeout_seconds=timeout
    )


def build_customer_reader(options: AccountManagerOptions) -> AccountCustomerReader:
    """The data access mode decides who Databricks sees and who enforces the portfolio."""
    client = DatabricksStatementClient(
        host=options.databricks_host,
        warehouse_id=options.databricks_warehouse_id,
        statement_timeout_seconds=options.statement_timeout_seconds,
    )
    if options.data_access_mode == "service":
        return ServicePrincipalDatabricksCustomerReader(
            tokens=build_service_token_source(options),
            client=client,
            relation=options.service_relation,
        )

    if options.client_secret is None:  # guaranteed by the settings validation
        raise ValueError("DATA_ACCESS_MODE=delegated requires ENTRA_CLIENT_SECRET")
    exchanger = MsalOnBehalfOfExchanger(
        client_id=options.client_id,
        client_secret=options.client_secret.get_secret_value(),
        authority=options.authority,
        scope=options.databricks_scope,
        timeout_seconds=options.token_timeout_seconds,
    )
    return DelegatedDatabricksCustomerReader(
        tokens=exchanger, client=client, relation=options.customers_table
    )


def exit_on_sigterm(signum: int, frame: FrameType | None) -> None:
    """Turn SIGTERM (sent by ``docker stop``) into a normal interpreter exit.

    uvicorn restores the previous handler and re-raises SIGTERM after a graceful
    stop. With the default action the process would die before the ``finally``
    block below could flush pending spans and logs.
    """
    logger.warning("Received %s, shutting down", signal.Signals(signum).name)
    raise SystemExit(0)


def main() -> None:
    signal.signal(signal.SIGTERM, exit_on_sigterm)
    settings = get_settings()
    setup_logging(settings)  # before FastMCP is created
    tracing = setup_tracing(settings)
    try:
        server = build_application(settings)
        logger.info(
            "Starting MCP server on %s:%d (endpoint /mcp, auth mode %s, data access %s)",
            settings.mcp_host,
            settings.mcp_port,
            settings.auth_mode,
            settings.data_access_mode if settings.auth_mode == "entra" else "mock",
        )
        run_http(server, settings)
    except KeyboardInterrupt:
        # Ctrl+C: uvicorn already stopped gracefully and re-raised the signal.
        logger.info("Interrupted by user (Ctrl+C), server stopped")
    finally:
        shutdown_tracing(tracing)
        shutdown_logging()  # last, so the shutdown messages above are flushed


if __name__ == "__main__":
    main()
