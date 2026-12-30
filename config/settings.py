"""Centralized application settings loaded from environment variables."""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, AnyHttpUrl, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["local", "development", "production"]
LogFormat = Literal["console", "json"]
AuthMode = Literal["none", "entra"]
DataAccessMode = Literal["delegated", "service"]
_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
# catalog.schema.name (table or view): interpolated into SQL, so nothing else is allowed.
_TABLE_NAME = re.compile(r"^[A-Za-z0-9_]+\.[A-Za-z0-9_]+\.[A-Za-z0-9_]+$")
_HOSTNAME = re.compile(r"^[A-Za-z0-9.-]+$")
# Settings that AUTH_MODE=entra cannot run without (field name -> environment variable).
_ENTRA_REQUIRED = {
    "entra_tenant_id": "ENTRA_TENANT_ID",
    "entra_client_id": "ENTRA_CLIENT_ID",
    "mcp_public_url": "MCP_PUBLIC_URL",
    "databricks_host": "DATABRICKS_HOST",
    "databricks_warehouse_id": "DATABRICKS_WAREHOUSE_ID",
}
# Extra settings per data access mode (ADR 0003).
_DELEGATED_REQUIRED = {"entra_client_secret": "ENTRA_CLIENT_SECRET"}
# What KNOWLEDGE_BASE_COLLECTION needs with AUTH_MODE=none (ADR 0005).
_KNOWLEDGE_BASE_REQUIRED = {
    "chroma_host": "CHROMA_HOST",
    "chroma_port": "CHROMA_PORT",
    "ollama_base_url": "OLLAMA_BASE_URL",
}


@dataclass(frozen=True, slots=True)
class ServiceIdentityOptions:
    """This server's own identity for Databricks in DATA_ACCESS_MODE=service (ADR 0003).

    Exactly one flow, in this order:
    - ``client_secret`` set: client credentials of the app ``client_id`` (local development);
    - ``federated_token_file`` set: workload identity (AKS), the Kubernetes token in that file is
      exchanged for an Entra token of ``client_id`` (azure-infra ADR 0005);
    - otherwise a managed identity: user-assigned when ``client_id`` is set, else system-assigned
      (Azure Container Apps, azure-infra ADR 0004).
    """

    client_id: str | None
    client_secret: SecretStr | None
    resource: str
    federated_token_file: Path | None = None


@dataclass(frozen=True, slots=True)
class AccountManagerOptions:
    """Everything AUTH_MODE=entra needs (ADR 0001, ADR 0003)."""

    data_access_mode: DataAccessMode
    tenant_id: str
    client_id: str
    # Only for DATA_ACCESS_MODE=delegated (the On-Behalf-Of exchange).
    client_secret: SecretStr | None
    required_scope: str
    authority: str
    issuer: str
    jwks_url: str
    public_url: str
    databricks_host: str
    databricks_warehouse_id: str
    databricks_scope: str
    customers_table: str
    statement_timeout_seconds: int
    service_relation: str
    service_identity: ServiceIdentityOptions
    token_timeout_seconds: int
    tool_timeout_seconds: int


@dataclass(frozen=True, slots=True)
class KnowledgeBaseOptions:
    """Where the index of rag-ingestion-service is (ADR 0005).

    The embedding model is not here on purpose: it comes from the collection.
    """

    collection: str
    chroma_host: str
    chroma_port: int
    chroma_ssl: bool
    ollama_base_url: str
    timeout_seconds: float


@dataclass(frozen=True, slots=True)
class _LoggingProfile:
    """Logging defaults of one environment. Explicit LOG_* variables override them."""

    level: str
    format: LogFormat
    file_enabled: bool


# One place that answers "how does logging behave in each environment?".
LOGGING_PROFILES: dict[Environment, _LoggingProfile] = {
    # Developer machine, run directly: readable terminal output plus a JSONL file.
    "local": _LoggingProfile(level="DEBUG", format="console", file_enabled=True),
    # Shared dev / docker compose: JSON on stdout only, ready for a log collector.
    "development": _LoggingProfile(level="DEBUG", format="json", file_enabled=False),
    # Production: JSON on stdout only, no debug noise.
    "production": _LoggingProfile(level="INFO", format="json", file_enabled=False),
}


@dataclass(frozen=True, slots=True)
class LoggingOptions:
    """Fully resolved logging configuration (profile defaults + overrides)."""

    level: str
    format: LogFormat
    file_enabled: bool
    file_path: Path
    access_log: bool
    max_message_chars: int
    max_stacktrace_chars: int
    queue_size: int
    service: str
    environment: str
    version: str


class Settings(BaseSettings):
    """Application settings. Values come from the environment or a .env file.

    ``mcp_host`` and ``mcp_port`` have no defaults on purpose: the service
    fails fast at startup if they are not configured.
    """

    # env_ignore_empty: "LOG_LEVEL=" in a .env file means "not set", not an empty string.
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", env_ignore_empty=True, populate_by_name=True
    )

    mcp_server_name: str = "mcp-server"
    mcp_host: str
    mcp_port: int

    # Deployment environment. Defaults to the safest profile, so a forgotten
    # APP_ENV in a real deployment never produces debug logs or log files.
    app_env: Environment = "production"
    service_version: str = "0.1.0"

    # Logging. None means "use the default of the APP_ENV profile".
    log_level: str | None = None
    log_format: LogFormat | None = None
    log_file_enabled: bool | None = None
    log_file: Path = Path("logs/mcp-server.log.jsonl")
    log_access: bool = False  # uvicorn access log (one line per HTTP request)
    log_max_message_chars: int = Field(default=4000, ge=200, le=12000)
    log_max_stacktrace_chars: int = Field(default=6000, ge=200, le=12000)
    log_queue_size: int = Field(default=10000, ge=100)

    # OpenTelemetry (OTLP over HTTP). The endpoint is the base URL, for example
    # http://jaeger:4318; the traces path is appended by the telemetry module.
    otel_enabled: bool = False
    otel_service_name: str = "mcp-server"
    otel_exporter_otlp_endpoint: str | None = None

    # Knowledge base (ADR 0005, AUTH_MODE=none only). The collection is the switch: unset means
    # no search_knowledge_base tool, whatever the other values are.
    knowledge_base_collection: str | None = Field(
        default=None,
        min_length=3,
        max_length=512,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*[A-Za-z0-9]$",
    )
    chroma_host: str | None = None
    chroma_port: int | None = Field(default=None, ge=1, le=65535)
    chroma_ssl: bool = False
    ollama_base_url: AnyHttpUrl | None = None
    # Whole tool call: connection, embedding (a cold model has to load) and search. Keep it
    # under the tool timeout of the clients, or they give up before this server answers.
    knowledge_base_timeout_seconds: float = Field(default=20, ge=1, le=300)

    # Authentication (ADR 0001). "none": the mock support tools, no token (demo, agent evals).
    # "entra": Microsoft Entra ID bearer tokens and the account-manager tools over Databricks.
    auth_mode: AuthMode = "none"
    # AUTH_MODE=entra only. "delegated": queries run as the account manager (On-Behalf-Of,
    # ADR 0001/0002). "service": account managers are not Databricks users; queries run as this
    # server's service identity and this server filters by the caller's object id (ADR 0003).
    data_access_mode: DataAccessMode = "delegated"
    entra_authority_host: str = "https://login.microsoftonline.com"
    entra_tenant_id: str | None = None
    # This server's app registration: the audience of the tokens it accepts and the OBO client.
    entra_client_id: str | None = None
    # Only DATA_ACCESS_MODE=delegated needs it (On-Behalf-Of).
    entra_client_secret: SecretStr | None = None
    # Short form, as it appears in the token's scp claim.
    entra_required_scope: str = "Customers.Read"
    # Public URL of the MCP endpoint (for example http://localhost:3000/mcp): the resource
    # identifier published in the protected resource metadata.
    mcp_public_url: str | None = None

    # Azure Databricks (AUTH_MODE=entra). Host without scheme, e.g. adb-123.4.azuredatabricks.net
    databricks_host: str | None = None
    databricks_warehouse_id: str | None = None
    # Azure Databricks first-party application, delegated permission.
    databricks_scope: str = "2ff814a6-3304-4ab8-85cb-cd0e6f879c1d/user_impersonation"
    # Relation the tools read (table or view): the account-manager dynamic view (ADR 0002).
    databricks_customers_table: str = "crm.am_serving.my_customers"
    # Statement Execution API wait_timeout: 5 to 50 seconds.
    databricks_statement_timeout_seconds: int = Field(default=30, ge=5, le=50)
    # Every token request (On-Behalf-Of, managed identity, client credentials): a stuck identity
    # endpoint becomes an error after this many seconds instead of a hanging tool call.
    entra_token_timeout_seconds: int = Field(default=10, ge=1, le=60)
    # Whole tool call, token and query included. Must leave room for both (validated below).
    mcp_tool_timeout_seconds: int = Field(default=60, ge=5, le=300)

    # DATA_ACCESS_MODE=service (ADR 0003). The serving view with an am_oid column.
    databricks_service_relation: str = "crm.am_serving.customers_by_am"
    # This server's Databricks identity. Client id + secret: an app registration (local only).
    # Client id alone: a user-assigned managed identity. Neither: system-assigned managed identity.
    databricks_service_client_id: str | None = None
    databricks_service_client_secret: SecretStr | None = None
    # Workload identity (AKS): the projected Kubernetes token. The AKS webhook sets
    # AZURE_FEDERATED_TOKEN_FILE in the pod, so that name is accepted too.
    databricks_service_federated_token_file: Path | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "DATABRICKS_SERVICE_FEDERATED_TOKEN_FILE", "AZURE_FEDERATED_TOKEN_FILE"
        ),
    )
    # Azure Databricks first-party application (resource of the service token).
    databricks_resource: str = "2ff814a6-3304-4ab8-85cb-cd0e6f879c1d"

    @field_validator("databricks_customers_table", "databricks_service_relation")
    @classmethod
    def _validate_table(cls, value: str) -> str:
        if not _TABLE_NAME.fullmatch(value):
            raise ValueError("Databricks relations must be catalog.schema.name")
        return value

    @field_validator("databricks_host")
    @classmethod
    def _validate_host(cls, value: str | None) -> str | None:
        if value is not None and not _HOSTNAME.fullmatch(value):
            raise ValueError("DATABRICKS_HOST must be a host name without scheme or path")
        return value

    @model_validator(mode="after")
    def _require_entra_settings(self) -> "Settings":
        if self.auth_mode != "entra":
            return self
        required = dict(_ENTRA_REQUIRED)
        if self.data_access_mode == "delegated":
            required.update(_DELEGATED_REQUIRED)
        missing = [env for field, env in required.items() if not getattr(self, field)]
        if missing:
            raise ValueError(
                f"AUTH_MODE=entra (DATA_ACCESS_MODE={self.data_access_mode}) requires "
                f"{', '.join(missing)}"
            )
        # Databricks HTTP calls wait up to the statement timeout plus a 10 s margin.
        needed = self.databricks_statement_timeout_seconds + 10 + self.entra_token_timeout_seconds
        if self.mcp_tool_timeout_seconds < needed:
            raise ValueError(
                f"MCP_TOOL_TIMEOUT_SECONDS must be at least {needed} (statement timeout + 10 + "
                "ENTRA_TOKEN_TIMEOUT_SECONDS), or tools would give up before their own steps"
            )
        if self.databricks_service_client_secret and not self.databricks_service_client_id:
            raise ValueError(
                "DATABRICKS_SERVICE_CLIENT_SECRET requires DATABRICKS_SERVICE_CLIENT_ID"
            )
        if self.data_access_mode == "service" and self.databricks_service_federated_token_file:
            if not self.databricks_service_client_id:
                raise ValueError(
                    "Workload identity (a federated token file) requires "
                    "DATABRICKS_SERVICE_CLIENT_ID"
                )
            if self.databricks_service_client_secret:
                raise ValueError(
                    "Set either DATABRICKS_SERVICE_CLIENT_SECRET or a federated token file, "
                    "not both"
                )
        return self

    @model_validator(mode="after")
    def _require_knowledge_base_settings(self) -> "Settings":
        # With AUTH_MODE=entra the tool is not registered, so nothing is required.
        if self.knowledge_base_collection is None or self.auth_mode != "none":
            return self
        missing = [
            env for field, env in _KNOWLEDGE_BASE_REQUIRED.items() if getattr(self, field) is None
        ]
        if missing:
            raise ValueError(f"KNOWLEDGE_BASE_COLLECTION requires {', '.join(missing)}")
        return self

    @field_validator("log_level")
    @classmethod
    def _validate_log_level(cls, value: str | None) -> str | None:
        if value is None:
            return None
        level = value.strip().upper()
        if level not in _LOG_LEVELS:
            raise ValueError(f"LOG_LEVEL must be one of {', '.join(_LOG_LEVELS)}")
        return level

    @model_validator(mode="after")
    def _require_endpoint_when_tracing(self) -> "Settings":
        if self.otel_enabled and not self.otel_exporter_otlp_endpoint:
            raise ValueError("OTEL_EXPORTER_OTLP_ENDPOINT is required when OTEL_ENABLED is true")
        return self

    @property
    def logging_options(self) -> LoggingOptions:
        """Resolve logging options: explicit LOG_* value > APP_ENV profile default."""
        profile = LOGGING_PROFILES[self.app_env]
        return LoggingOptions(
            level=self.log_level or profile.level,
            format=self.log_format or profile.format,
            file_enabled=(
                profile.file_enabled if self.log_file_enabled is None else self.log_file_enabled
            ),
            file_path=self.log_file,
            access_log=self.log_access,
            max_message_chars=self.log_max_message_chars,
            max_stacktrace_chars=self.log_max_stacktrace_chars,
            queue_size=self.log_queue_size,
            # Same identity as the traces, so logs and traces line up in Grafana.
            service=self.otel_service_name,
            environment=self.app_env,
            version=self.service_version,
        )

    @property
    def knowledge_base_options(self) -> KnowledgeBaseOptions | None:
        """Resolved knowledge-base options, or None when it is not (fully) configured."""
        if (
            self.knowledge_base_collection is None
            or self.chroma_host is None
            or self.chroma_port is None
            or self.ollama_base_url is None
        ):
            return None
        return KnowledgeBaseOptions(
            collection=self.knowledge_base_collection,
            chroma_host=self.chroma_host,
            chroma_port=self.chroma_port,
            chroma_ssl=self.chroma_ssl,
            ollama_base_url=str(self.ollama_base_url),
            timeout_seconds=self.knowledge_base_timeout_seconds,
        )

    @property
    def account_manager_options(self) -> AccountManagerOptions:
        """Resolved AUTH_MODE=entra options. Only valid when auth_mode is "entra"."""
        if (
            self.auth_mode != "entra"
            or self.entra_tenant_id is None
            or self.entra_client_id is None
            or self.mcp_public_url is None
            or self.databricks_host is None
            or self.databricks_warehouse_id is None
        ):
            raise ValueError("account_manager_options needs AUTH_MODE=entra and its settings")
        tenant_base = f"{self.entra_authority_host.rstrip('/')}/{self.entra_tenant_id}"
        return AccountManagerOptions(
            data_access_mode=self.data_access_mode,
            tenant_id=self.entra_tenant_id,
            client_id=self.entra_client_id,
            client_secret=self.entra_client_secret,
            required_scope=self.entra_required_scope,
            authority=tenant_base,
            issuer=f"{tenant_base}/v2.0",
            jwks_url=f"{tenant_base}/discovery/v2.0/keys",
            public_url=self.mcp_public_url,
            databricks_host=self.databricks_host,
            databricks_warehouse_id=self.databricks_warehouse_id,
            databricks_scope=self.databricks_scope,
            customers_table=self.databricks_customers_table,
            statement_timeout_seconds=self.databricks_statement_timeout_seconds,
            service_relation=self.databricks_service_relation,
            service_identity=ServiceIdentityOptions(
                client_id=self.databricks_service_client_id,
                client_secret=self.databricks_service_client_secret,
                resource=self.databricks_resource,
                federated_token_file=self.databricks_service_federated_token_file,
            ),
            token_timeout_seconds=self.entra_token_timeout_seconds,
            tool_timeout_seconds=self.mcp_tool_timeout_seconds,
        )


def get_settings() -> Settings:
    """Build settings from the current environment."""
    return Settings()  # pyright: ignore[reportCallIssue]  # values come from the environment
