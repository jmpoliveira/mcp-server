"""Port: exchange the caller's token for a token to the data platform, for the same user."""

from typing import Protocol

from src.domain.value_objects.delegated_token import DelegatedToken


class TokenExchanger(Protocol):
    async def exchange(self, user_token: DelegatedToken) -> DelegatedToken:
        """Return a token for the data platform that still acts for the same user (OBO).

        Never returns ``user_token`` itself: passing a token through to another service is
        what this step exists to avoid.

        Raises:
            AccessDeniedError: the identity provider refused the exchange for this user.
            UpstreamError: the identity provider could not be reached or failed.
        """
        ...
