from unittest.mock import patch

import requests

from src.infrastructure.auth.http_session import TimeoutSession


def test_every_request_gets_the_default_timeout():
    session = TimeoutSession(timeout_seconds=7)

    with patch.object(requests.Session, "request", return_value="ok") as sent:
        session.get("https://identity.example/token")

    assert sent.call_args.kwargs["timeout"] == 7


def test_an_explicit_timeout_wins():
    session = TimeoutSession(timeout_seconds=7)

    with patch.object(requests.Session, "request", return_value="ok") as sent:
        session.get("https://identity.example/token", timeout=2)

    assert sent.call_args.kwargs["timeout"] == 2
