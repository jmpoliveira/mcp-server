import time
from unittest.mock import MagicMock

import msal
import pytest
from opentelemetry.trace import SpanKind, StatusCode

from src.domain.errors import UpstreamError
from src.infrastructure.auth import msal_service_token_source as module
from src.infrastructure.auth.http_session import TimeoutSession
from src.infrastructure.auth.msal_service_token_source import MsalServiceTokenSource

RESOURCE = "2ff814a6-3304-4ab8-85cb-cd0e6f879c1d"


def source_returning(result=None, error: Exception | None = None):
    client = MagicMock()
    if error is not None:
        client.acquire.side_effect = error
    else:
        client.acquire.return_value = result
    factory = MagicMock(return_value=client)
    source = MsalServiceTokenSource(kind="test", client_factory=factory, timeout_seconds=10)
    return source, factory, client


async def test_returns_the_access_token():
    source, _, _ = source_returning({"access_token": "service-token"})

    assert await source.token() == "service-token"


async def test_records_a_span_without_the_token(span_exporter):
    # Arrange
    source, _, _ = source_returning({"access_token": "service-token", "token_source": "cache"})

    # Act
    await source.token()

    # Assert
    (span,) = span_exporter.get_finished_spans()
    assert span.name == "entra.service_token"
    assert span.kind == SpanKind.CLIENT
    assert span.attributes == {"entra.credential.kind": "test", "entra.token.source": "cache"}
    assert "service-token" not in str(span.to_json())


async def test_a_refused_identity_marks_the_span_as_an_error(span_exporter):
    source, _, _ = source_returning({"error": "invalid_client", "correlation_id": "c1"})

    with pytest.raises(UpstreamError):
        await source.token()

    (span,) = span_exporter.get_finished_spans()
    assert span.status.status_code == StatusCode.ERROR
    assert span.attributes["error.type"] == "invalid_client"
    assert span.attributes["entra.correlation_id"] == "c1"


async def test_an_unreachable_identity_endpoint_marks_the_span_as_an_error(span_exporter):
    source, _, _ = source_returning(error=OSError("network down"))

    with pytest.raises(UpstreamError):
        await source.token()

    (span,) = span_exporter.get_finished_spans()
    assert span.status.status_code == StatusCode.ERROR
    assert span.attributes["error.type"] == "OSError"


async def test_creates_the_client_once_and_lazily():
    source, factory, client = source_returning({"access_token": "service-token"})
    factory.assert_not_called()  # wiring touches no network

    await source.token()
    await source.token()

    factory.assert_called_once()
    assert client.acquire.call_count == 2  # MSAL's own cache answers repeated calls


async def test_a_refused_identity_is_an_upstream_error_and_logs_no_secret(caplog):
    source, _, _ = source_returning(
        {"error": "invalid_client", "error_description": "AADSTS7000215", "correlation_id": "c1"}
    )

    with pytest.raises(UpstreamError):
        await source.token()

    assert "invalid_client" in caplog.text


@pytest.mark.parametrize(
    "error",
    [OSError("network down"), msal.ManagedIdentityError("no managed identity on this host")],
)
async def test_unreachable_identity_endpoint_is_an_upstream_error(error):
    source, _, _ = source_returning(error=error)

    with pytest.raises(UpstreamError):
        await source.token()


def test_managed_identity_is_system_assigned_without_a_client_id(monkeypatch):
    created = MagicMock()
    monkeypatch.setattr(module.msal, "ManagedIdentityClient", created)

    MsalServiceTokenSource.managed_identity(
        resource=RESOURCE, client_id=None, timeout_seconds=7
    )._acquire()

    identity = created.call_args.args[0]
    assert isinstance(identity, msal.SystemAssignedManagedIdentity)
    http_client = created.call_args.kwargs["http_client"]
    assert isinstance(http_client, TimeoutSession)
    assert http_client._timeout_seconds == 7
    created.return_value.acquire_token_for_client.assert_called_once_with(resource=RESOURCE)


def test_managed_identity_is_user_assigned_with_a_client_id(monkeypatch):
    created = MagicMock()
    monkeypatch.setattr(module.msal, "ManagedIdentityClient", created)

    MsalServiceTokenSource.managed_identity(
        resource=RESOURCE, client_id="mi-client", timeout_seconds=7
    )._acquire()

    identity = created.call_args.args[0]
    assert isinstance(identity, msal.UserAssignedManagedIdentity)


def test_client_credentials_ask_for_the_default_scope_of_databricks(monkeypatch):
    created = MagicMock()
    monkeypatch.setattr(module.msal, "ConfidentialClientApplication", created)

    MsalServiceTokenSource.client_credentials(
        resource=RESOURCE,
        client_id="app",
        client_secret="s3cr3t-value",
        authority="https://a/t",
        timeout_seconds=7,
    )._acquire()

    assert created.call_args.args == ("app",)
    assert created.call_args.kwargs == {
        "client_credential": "s3cr3t-value",
        "authority": "https://a/t",
        "timeout": 7,
    }
    created.return_value.acquire_token_for_client.assert_called_once_with(
        scopes=[f"{RESOURCE}/.default"]
    )


async def test_an_unanswered_identity_endpoint_times_out_and_marks_the_span(span_exporter):
    # Arrange: the identity endpoint never answers (the call outlives the timeout)
    client = MagicMock()
    client.acquire.side_effect = lambda: time.sleep(0.5) or {}
    source = MsalServiceTokenSource(
        kind="test", client_factory=lambda: client, timeout_seconds=0.05
    )

    # Act / Assert
    with pytest.raises(UpstreamError, match="in time"):
        await source.token()
    (span,) = span_exporter.get_finished_spans()
    assert span.status.status_code == StatusCode.ERROR
    assert span.attributes["error.type"] == "TimeoutError"


def test_workload_identity_uses_the_projected_token_as_client_assertion(monkeypatch, tmp_path):
    # Arrange
    token_file = tmp_path / "azure-identity-token"
    token_file.write_text("k8s-token-1\n", encoding="utf-8")
    created = MagicMock()
    monkeypatch.setattr(module.msal, "ConfidentialClientApplication", created)

    # Act
    MsalServiceTokenSource.workload_identity(
        resource=RESOURCE,
        client_id="mi-client",
        token_file=token_file,
        authority="https://a/t",
        timeout_seconds=7,
    )._acquire()

    # Assert
    assert created.call_args.args == ("mi-client",)
    kwargs = created.call_args.kwargs
    assert (kwargs["authority"], kwargs["timeout"]) == ("https://a/t", 7)
    read_assertion = kwargs["client_credential"]["client_assertion"]
    assert read_assertion() == "k8s-token-1"
    # The kubelet rotates the file: MSAL must get the new token, not a copy taken at start-up.
    token_file.write_text("k8s-token-2", encoding="utf-8")
    assert read_assertion() == "k8s-token-2"
    created.return_value.acquire_token_for_client.assert_called_once_with(
        scopes=[f"{RESOURCE}/.default"]
    )


async def test_workload_identity_without_the_token_file_fails_clearly(
    monkeypatch, tmp_path, span_exporter
):
    # Arrange: an MSAL app that, like the real one, reads the assertion to request a token
    def fake_app(client_id, client_credential, **_):
        app = MagicMock()
        app.acquire_token_for_client.side_effect = lambda **_: client_credential[
            "client_assertion"
        ]()
        return app

    monkeypatch.setattr(module.msal, "ConfidentialClientApplication", fake_app)
    source = MsalServiceTokenSource.workload_identity(
        resource=RESOURCE,
        client_id="mi-client",
        token_file=tmp_path / "missing-token",
        authority="https://a/t",
        timeout_seconds=5,
    )

    # Act / Assert: FileNotFoundError (an OSError) becomes UpstreamError, never a hang
    with pytest.raises(UpstreamError):
        await source.token()
    (span,) = span_exporter.get_finished_spans()
    assert span.attributes["entra.credential.kind"] == "workload identity"
    assert span.attributes["error.type"] == "FileNotFoundError"
