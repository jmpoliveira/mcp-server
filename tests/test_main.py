import signal

import pytest

import main


def test_sigterm_handler_raises_a_clean_system_exit():
    with pytest.raises(SystemExit) as exit_info:
        main.exit_on_sigterm(signal.SIGTERM, None)

    assert exit_info.value.code == 0


def test_ctrl_c_is_a_clean_shutdown_that_still_flushes(monkeypatch):
    from unittest.mock import MagicMock

    shutdown_tracing, shutdown_logging = MagicMock(), MagicMock()
    monkeypatch.setenv("MCP_HOST", "127.0.0.1")
    monkeypatch.setenv("MCP_PORT", "8000")
    monkeypatch.setattr(main.signal, "signal", MagicMock())
    monkeypatch.setattr(main, "setup_logging", MagicMock())
    monkeypatch.setattr(main, "setup_tracing", MagicMock())
    monkeypatch.setattr(main, "run_http", MagicMock(side_effect=KeyboardInterrupt))
    monkeypatch.setattr(main, "shutdown_tracing", shutdown_tracing)
    monkeypatch.setattr(main, "shutdown_logging", shutdown_logging)

    main.main()  # must not raise

    shutdown_tracing.assert_called_once()
    shutdown_logging.assert_called_once()


def test_entra_mode_wires_the_account_manager_server_without_network(monkeypatch):
    # Arrange: no network may be touched while wiring (JWKS and MSAL are lazy).
    for name, value in {
        "MCP_HOST": "127.0.0.1",
        "MCP_PORT": "8000",
        "AUTH_MODE": "entra",
        "ENTRA_TENANT_ID": "tenant",
        "ENTRA_CLIENT_ID": "server-app",
        "ENTRA_CLIENT_SECRET": "secret",
        "MCP_PUBLIC_URL": "http://localhost:8000/mcp",
        "DATABRICKS_HOST": "adb-1.2.azuredatabricks.net",
        "DATABRICKS_WAREHOUSE_ID": "wh",
    }.items():
        monkeypatch.setenv(name, value)
    from config.settings import Settings

    # Act
    server = main.build_application(Settings(_env_file=None))

    # Assert
    assert set(server._tool_manager._tools) == {"list_my_customers", "get_customer_details"}


def test_service_mode_wires_the_service_principal_reader_without_network(monkeypatch):
    # Arrange: no ENTRA_CLIENT_SECRET (no On-Behalf-Of) and no managed identity call yet.
    for name, value in {
        "MCP_HOST": "127.0.0.1",
        "MCP_PORT": "8000",
        "AUTH_MODE": "entra",
        "DATA_ACCESS_MODE": "service",
        "ENTRA_TENANT_ID": "tenant",
        "ENTRA_CLIENT_ID": "server-app",
        "MCP_PUBLIC_URL": "http://localhost:8000/mcp",
        "DATABRICKS_HOST": "adb-1.2.azuredatabricks.net",
        "DATABRICKS_WAREHOUSE_ID": "wh",
    }.items():
        monkeypatch.setenv(name, value)
    from config.settings import Settings
    from src.infrastructure.databricks.service_principal_customer_reader import (
        ServicePrincipalDatabricksCustomerReader,
    )

    # Act
    settings = Settings(_env_file=None)
    reader = main.build_customer_reader(settings.account_manager_options)
    server = main.build_application(settings)

    # Assert
    assert isinstance(reader, ServicePrincipalDatabricksCustomerReader)
    assert set(server._tool_manager._tools) == {"list_my_customers", "get_customer_details"}


@pytest.mark.parametrize(
    ("extra", "kind"),
    [
        (
            {"databricks_service_client_id": "app", "databricks_service_client_secret": "x"},
            "client credentials",
        ),
        (
            {"databricks_service_client_id": "mi", "databricks_service_federated_token_file": "/t"},
            "workload identity",
        ),
        ({"databricks_service_client_id": "mi"}, "managed identity"),
        ({}, "managed identity"),
    ],
)
def test_the_service_identity_flow_follows_the_configuration(extra, kind):
    from config.settings import Settings

    settings = Settings(
        _env_file=None,
        mcp_host="127.0.0.1",
        mcp_port=8000,
        auth_mode="entra",
        data_access_mode="service",
        entra_tenant_id="tenant",
        entra_client_id="server-app",
        mcp_public_url="http://localhost:8000/mcp",
        databricks_host="adb-1.2.azuredatabricks.net",
        databricks_warehouse_id="wh",
        **extra,
    )

    source = main.build_service_token_source(settings.account_manager_options)

    assert source._kind == kind


KNOWLEDGE_BASE = {
    "knowledge_base_collection": "test-kb",
    "chroma_host": "chroma.test",
    "chroma_port": 8000,
    "ollama_base_url": "http://ollama.test:11434",
}


@pytest.mark.parametrize(("extra", "expected"), [(KNOWLEDGE_BASE, True), ({}, False)])
def test_the_knowledge_base_tool_needs_configuration_and_no_network(extra, expected):
    from config.settings import Settings

    settings = Settings(_env_file=None, mcp_host="127.0.0.1", mcp_port=8000, **extra)

    server = main.build_application(settings)

    assert ("search_knowledge_base" in server._tool_manager._tools) is expected


def test_entra_mode_ignores_the_knowledge_base_and_says_so(caplog):
    from config.settings import Settings

    settings = Settings(
        _env_file=None,
        mcp_host="127.0.0.1",
        mcp_port=8000,
        auth_mode="entra",
        entra_tenant_id="tenant",
        entra_client_id="server-app",
        entra_client_secret="secret",
        mcp_public_url="http://localhost:8000/mcp",
        databricks_host="adb-1.2.azuredatabricks.net",
        databricks_warehouse_id="wh",
        **KNOWLEDGE_BASE,
    )

    server = main.build_application(settings)

    assert set(server._tool_manager._tools) == {"list_my_customers", "get_customer_details"}
    assert "KNOWLEDGE_BASE_COLLECTION is ignored" in caplog.text
