import pytest
from pydantic import ValidationError

from config.settings import Settings

_ENV_VARS = (
    "MCP_HOST",
    "MCP_PORT",
    "APP_ENV",
    "SERVICE_VERSION",
    "OTEL_ENABLED",
    "OTEL_SERVICE_NAME",
    "OTEL_EXPORTER_OTLP_ENDPOINT",
    "LOG_LEVEL",
    "LOG_FORMAT",
    "LOG_FILE_ENABLED",
    "LOG_FILE",
    "LOG_ACCESS",
    "LOG_MAX_MESSAGE_CHARS",
    "LOG_MAX_STACKTRACE_CHARS",
    "LOG_QUEUE_SIZE",
    "AUTH_MODE",
    "ENTRA_AUTHORITY_HOST",
    "ENTRA_TENANT_ID",
    "ENTRA_CLIENT_ID",
    "ENTRA_CLIENT_SECRET",
    "ENTRA_REQUIRED_SCOPE",
    "MCP_PUBLIC_URL",
    "DATABRICKS_HOST",
    "DATABRICKS_WAREHOUSE_ID",
    "DATABRICKS_SCOPE",
    "DATABRICKS_CUSTOMERS_TABLE",
    "DATABRICKS_STATEMENT_TIMEOUT_SECONDS",
    "DATA_ACCESS_MODE",
    "DATABRICKS_SERVICE_RELATION",
    "DATABRICKS_SERVICE_CLIENT_ID",
    "DATABRICKS_SERVICE_CLIENT_SECRET",
    "DATABRICKS_RESOURCE",
    "ENTRA_TOKEN_TIMEOUT_SECONDS",
    "MCP_TOOL_TIMEOUT_SECONDS",
    "DATABRICKS_SERVICE_FEDERATED_TOKEN_FILE",
    "AZURE_FEDERATED_TOKEN_FILE",
    "KNOWLEDGE_BASE_COLLECTION",
    "KNOWLEDGE_BASE_TIMEOUT_SECONDS",
    "CHROMA_HOST",
    "CHROMA_PORT",
    "CHROMA_SSL",
    "OLLAMA_BASE_URL",
)


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in _ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def make(**overrides):
    values = {"mcp_host": "127.0.0.1", "mcp_port": 9000, **overrides}
    return Settings(_env_file=None, **values)


def test_loads_values_from_environment(monkeypatch):
    monkeypatch.setenv("MCP_HOST", "127.0.0.1")
    monkeypatch.setenv("MCP_PORT", "9000")

    settings = Settings(_env_file=None)

    assert (settings.mcp_host, settings.mcp_port) == ("127.0.0.1", 9000)


def test_fails_fast_when_host_and_port_are_missing():
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


# ---------------------------------------------------------------- tracing
def test_tracing_is_disabled_by_default():
    assert make().otel_enabled is False


def test_enabled_tracing_requires_an_endpoint():
    with pytest.raises(ValidationError, match="OTEL_EXPORTER_OTLP_ENDPOINT"):
        make(otel_enabled=True)


def test_enabled_tracing_accepts_an_endpoint():
    settings = make(otel_enabled=True, otel_exporter_otlp_endpoint="http://jaeger:4318")

    assert settings.otel_exporter_otlp_endpoint == "http://jaeger:4318"


# ---------------------------------------------------------------- logging profiles
def test_default_environment_is_production():
    assert make().app_env == "production"


@pytest.mark.parametrize(
    ("env", "level", "fmt", "file_enabled"),
    [
        ("local", "DEBUG", "console", True),
        ("development", "DEBUG", "json", False),
        ("production", "INFO", "json", False),
    ],
)
def test_each_environment_has_its_logging_defaults(env, level, fmt, file_enabled):
    options = make(app_env=env).logging_options

    assert (options.level, options.format, options.file_enabled) == (level, fmt, file_enabled)


def test_explicit_values_override_the_environment_profile():
    options = make(
        app_env="production",
        log_level="debug",
        log_format="console",
        log_file_enabled=True,
    ).logging_options

    assert (options.level, options.format, options.file_enabled) == ("DEBUG", "console", True)


def test_explicit_false_disables_the_file_even_in_local():
    assert make(app_env="local", log_file_enabled=False).logging_options.file_enabled is False


def test_log_settings_are_read_from_environment_variables(monkeypatch):
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("LOG_LEVEL", "warning")
    monkeypatch.setenv("LOG_FORMAT", "json")

    options = make().logging_options

    assert (options.level, options.format) == ("WARNING", "json")


def test_service_identity_matches_the_trace_identity():
    options = make(
        otel_service_name="orders", app_env="development", service_version="2.3.4"
    ).logging_options

    assert (options.service, options.environment, options.version) == (
        "orders",
        "development",
        "2.3.4",
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"log_level": "verbose"},
        {"log_format": "xml"},
        {"app_env": "staging"},
        {"log_max_message_chars": 10},
        {"log_max_stacktrace_chars": 99999},
        {"log_queue_size": 1},
    ],
)
def test_invalid_logging_settings_are_rejected(overrides):
    with pytest.raises(ValidationError):
        make(**overrides)


def test_empty_variables_are_treated_as_not_set(monkeypatch):
    monkeypatch.setenv("LOG_LEVEL", "")
    monkeypatch.setenv("LOG_FORMAT", "")
    monkeypatch.setenv("LOG_FILE_ENABLED", "")

    options = make(app_env="production").logging_options

    assert (options.level, options.format, options.file_enabled) == ("INFO", "json", False)


def test_an_empty_required_variable_is_still_an_error(monkeypatch):
    monkeypatch.setenv("MCP_HOST", "")
    monkeypatch.setenv("MCP_PORT", "9000")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


# --- AUTH_MODE (ADR 0001) ---------------------------------------------------------------------

_ENTRA = {
    "auth_mode": "entra",
    "entra_tenant_id": "tenant",
    "entra_client_id": "server-app",
    "entra_client_secret": "s3cr3t-value",
    "mcp_public_url": "http://localhost:3000/mcp",
    "databricks_host": "adb-1.2.azuredatabricks.net",
    "databricks_warehouse_id": "wh",
}


def _settings(**values):
    return Settings(_env_file=None, mcp_host="127.0.0.1", mcp_port=8000, **values)


def test_auth_mode_defaults_to_none_without_entra_settings():
    assert _settings().auth_mode == "none"


def test_entra_mode_lists_every_missing_setting():
    with pytest.raises(ValidationError) as error:
        _settings(auth_mode="entra", entra_tenant_id="tenant")

    message = str(error.value)
    for env in ("ENTRA_CLIENT_ID", "ENTRA_CLIENT_SECRET", "MCP_PUBLIC_URL", "DATABRICKS_HOST"):
        assert env in message
    assert "ENTRA_TENANT_ID" not in message


def test_account_manager_options_derive_the_entra_urls():
    options = _settings(**_ENTRA).account_manager_options

    assert options.authority == "https://login.microsoftonline.com/tenant"
    assert options.issuer == "https://login.microsoftonline.com/tenant/v2.0"
    assert options.jwks_url == "https://login.microsoftonline.com/tenant/discovery/v2.0/keys"
    assert options.client_secret is not None
    assert options.client_secret.get_secret_value() == "s3cr3t-value"
    assert "s3cr3t-value" not in repr(options)


def test_delegated_mode_is_the_default():
    options = _settings(**_ENTRA).account_manager_options

    assert options.data_access_mode == "delegated"


def test_service_mode_needs_no_client_secret():
    values = {**_ENTRA, "data_access_mode": "service"}
    del values["entra_client_secret"]

    options = _settings(**values).account_manager_options

    assert options.client_secret is None
    assert options.service_relation == "crm.am_serving.customers_by_am"
    assert options.service_identity.resource == "2ff814a6-3304-4ab8-85cb-cd0e6f879c1d"
    assert options.service_identity.client_id is None  # system-assigned managed identity


def test_delegated_mode_still_requires_the_client_secret():
    values = dict(_ENTRA)
    del values["entra_client_secret"]

    with pytest.raises(ValidationError, match="ENTRA_CLIENT_SECRET"):
        _settings(**values)


def test_service_client_secret_requires_its_client_id():
    with pytest.raises(ValidationError, match="DATABRICKS_SERVICE_CLIENT_ID"):
        _settings(**_ENTRA, data_access_mode="service", databricks_service_client_secret="x")


def test_service_identity_secret_is_hidden():
    options = _settings(
        **_ENTRA,
        data_access_mode="service",
        databricks_service_client_id="svc-app",
        databricks_service_client_secret="svc-s3cr3t",
    ).account_manager_options

    assert options.service_identity.client_id == "svc-app"
    assert "svc-s3cr3t" not in repr(options)


@pytest.mark.parametrize("relation", ["customers_by_am", "crm.am_serving.x; DROP TABLE y"])
def test_service_relation_must_be_a_plain_three_part_name(relation):
    with pytest.raises(ValidationError):
        _settings(databricks_service_relation=relation)


def _service(**values):
    base = {**_ENTRA, "data_access_mode": "service"}
    del base["entra_client_secret"]
    return _settings(**base, **values)


def test_the_aks_webhook_variable_selects_workload_identity(monkeypatch):
    # The workload identity webhook injects AZURE_FEDERATED_TOKEN_FILE into the pod.
    monkeypatch.setenv(
        "AZURE_FEDERATED_TOKEN_FILE", "/var/run/secrets/azure/tokens/azure-identity-token"
    )

    identity = _service(
        databricks_service_client_id="mi-client"
    ).account_manager_options.service_identity

    assert (
        str(identity.federated_token_file) == "/var/run/secrets/azure/tokens/azure-identity-token"
    )


def test_workload_identity_requires_the_client_id():
    with pytest.raises(ValidationError, match="requires DATABRICKS_SERVICE_CLIENT_ID"):
        _service(databricks_service_federated_token_file="/tmp/token")


def test_a_secret_and_a_federated_token_file_are_exclusive():
    with pytest.raises(ValidationError, match="not both"):
        _service(
            databricks_service_client_id="app",
            databricks_service_client_secret="s3cr3t-value",
            databricks_service_federated_token_file="/tmp/token",
        )


def test_timeouts_have_safe_defaults():
    options = _settings(**_ENTRA).account_manager_options

    assert (options.token_timeout_seconds, options.tool_timeout_seconds) == (10, 60)


def test_the_tool_timeout_must_leave_room_for_its_steps():
    # 30 s statement + 10 s HTTP margin + 10 s token = 50 s needed
    with pytest.raises(ValidationError, match="MCP_TOOL_TIMEOUT_SECONDS must be at least 50"):
        _settings(**_ENTRA, mcp_tool_timeout_seconds=45)


@pytest.mark.parametrize("seconds", [0, 61])
def test_token_timeout_is_bounded(seconds):
    with pytest.raises(ValidationError):
        _settings(entra_token_timeout_seconds=seconds)


def test_account_manager_options_are_refused_in_none_mode():
    with pytest.raises(ValueError):
        _ = _settings().account_manager_options


@pytest.mark.parametrize(
    "table", ["customers", "crm.customers", "crm.gold.customers; DROP TABLE x", "crm.gold.`x`"]
)
def test_customers_table_must_be_a_plain_three_part_name(table):
    with pytest.raises(ValidationError):
        _settings(databricks_customers_table=table)


@pytest.mark.parametrize("host", ["https://adb-1.azuredatabricks.net", "adb-1.net/path"])
def test_databricks_host_has_no_scheme_or_path(host):
    with pytest.raises(ValidationError):
        _settings(databricks_host=host)


@pytest.mark.parametrize("seconds", [4, 51])
def test_statement_timeout_stays_in_the_api_range(seconds):
    with pytest.raises(ValidationError):
        _settings(databricks_statement_timeout_seconds=seconds)


# ---------------------------------------------------------------- knowledge base (ADR 0005)
KNOWLEDGE_BASE = {
    "knowledge_base_collection": "test-kb",
    "chroma_host": "chroma.test",
    "chroma_port": 8000,
    "ollama_base_url": "http://ollama.test:11434",
}


def test_knowledge_base_is_off_by_default():
    assert make().knowledge_base_options is None


def test_the_collection_is_the_switch():
    # docker-compose.docker-env.yml always sets the hosts: they must not enable the tool.
    values = {k: v for k, v in KNOWLEDGE_BASE.items() if k != "knowledge_base_collection"}

    assert make(**values).knowledge_base_options is None


def test_knowledge_base_options_are_resolved():
    options = make(**KNOWLEDGE_BASE).knowledge_base_options

    assert (options.collection, options.chroma_host, options.chroma_port) == (
        "test-kb",
        "chroma.test",
        8000,
    )
    assert options.ollama_base_url.startswith("http://ollama.test:11434")
    assert options.chroma_ssl is False


@pytest.mark.parametrize("missing", ["chroma_host", "chroma_port", "ollama_base_url"])
def test_a_collection_without_its_services_is_refused(missing):
    values = {k: v for k, v in KNOWLEDGE_BASE.items() if k != missing}

    with pytest.raises(ValidationError, match=missing.upper()):
        make(**values)


def test_an_invalid_collection_name_is_refused():
    with pytest.raises(ValidationError):
        make(**{**KNOWLEDGE_BASE, "knowledge_base_collection": "../other"})
