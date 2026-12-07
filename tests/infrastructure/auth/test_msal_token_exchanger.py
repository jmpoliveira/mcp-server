import time
from unittest.mock import MagicMock

import pytest

from src.domain.errors import AccessDeniedError, UpstreamError
from src.domain.value_objects.delegated_token import DelegatedToken
from src.infrastructure.auth.msal_token_exchanger import MsalOnBehalfOfExchanger

SCOPE = "2ff814a6-3304-4ab8-85cb-cd0e6f879c1d/user_impersonation"


def exchanger_with(client):
    return MsalOnBehalfOfExchanger(
        client_id="app",
        client_secret="secret",
        authority="https://login.microsoftonline.com/tenant",
        scope=SCOPE,
        timeout_seconds=10,
        client_factory=lambda: client,
    )


async def test_returns_the_new_token_for_the_data_platform():
    # Arrange
    client = MagicMock()
    client.acquire_token_on_behalf_of.return_value = {"access_token": "t3"}

    # Act
    result = await exchanger_with(client).exchange(DelegatedToken("t2"))

    # Assert
    assert result == DelegatedToken("t3")
    client.acquire_token_on_behalf_of.assert_called_once_with(user_assertion="t2", scopes=[SCOPE])


async def test_creates_the_msal_client_once_and_lazily():
    client = MagicMock()
    client.acquire_token_on_behalf_of.return_value = {"access_token": "t3"}
    factory = MagicMock(return_value=client)
    exchanger = MsalOnBehalfOfExchanger(
        client_id="app",
        client_secret="s",
        authority="a",
        scope=SCOPE,
        timeout_seconds=10,
        client_factory=factory,
    )
    factory.assert_not_called()  # no network at start-up

    await exchanger.exchange(DelegatedToken("t2"))
    await exchanger.exchange(DelegatedToken("t2"))

    factory.assert_called_once()


@pytest.mark.parametrize("error", ["invalid_grant", "interaction_required", "consent_required"])
async def test_user_level_refusals_are_access_denied(error):
    client = MagicMock()
    client.acquire_token_on_behalf_of.return_value = {
        "error": error,
        "error_description": "AADSTS65001: consent missing",
        "error_codes": [65001],
    }

    with pytest.raises(AccessDeniedError):
        await exchanger_with(client).exchange(DelegatedToken("t2"))


async def test_other_refusals_are_upstream_errors():
    client = MagicMock()
    client.acquire_token_on_behalf_of.return_value = {"error": "invalid_client"}

    with pytest.raises(UpstreamError):
        await exchanger_with(client).exchange(DelegatedToken("t2"))


async def test_network_failures_are_upstream_errors():
    client = MagicMock()
    client.acquire_token_on_behalf_of.side_effect = ConnectionError("no route")

    with pytest.raises(UpstreamError):
        await exchanger_with(client).exchange(DelegatedToken("t2"))


async def test_never_logs_either_token(caplog):
    client = MagicMock()
    client.acquire_token_on_behalf_of.return_value = {"error": "invalid_grant"}

    with pytest.raises(AccessDeniedError):
        await exchanger_with(client).exchange(DelegatedToken("incoming-secret-token"))

    assert "incoming-secret-token" not in caplog.text


async def test_an_unanswered_exchange_times_out_as_upstream_error():
    # Arrange: Entra ID never answers (the call outlives the timeout)
    client = MagicMock()
    client.acquire_token_on_behalf_of.side_effect = lambda **_: time.sleep(0.5) or {}
    exchanger = MsalOnBehalfOfExchanger(
        client_id="app",
        client_secret="s",
        authority="a",
        scope=SCOPE,
        timeout_seconds=0.05,
        client_factory=lambda: client,
    )

    # Act / Assert
    with pytest.raises(UpstreamError, match="in time"):
        await exchanger.exchange(DelegatedToken("t2"))


def test_the_msal_client_gets_the_http_timeout(monkeypatch):
    created = MagicMock()
    monkeypatch.setattr(
        "src.infrastructure.auth.msal_token_exchanger.msal.ConfidentialClientApplication", created
    )
    exchanger = MsalOnBehalfOfExchanger(
        client_id="app", client_secret="s", authority="a", scope=SCOPE, timeout_seconds=7
    )

    exchanger._get_client()

    assert created.call_args.kwargs["timeout"] == 7
