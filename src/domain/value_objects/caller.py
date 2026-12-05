"""The authenticated caller of an account-manager tool."""

from dataclasses import dataclass

from src.domain.value_objects.account_manager_id import AccountManagerId
from src.domain.value_objects.delegated_token import DelegatedToken


@dataclass(frozen=True, slots=True)
class Caller:
    """Who is calling, as proven by a validated token.

    ``token`` is the caller's own token: the delegated data path exchanges it On-Behalf-Of
    (ADR 0001); the service data path never sends it anywhere and filters by
    ``account_manager_id`` instead (ADR 0003).
    """

    account_manager_id: AccountManagerId
    token: DelegatedToken
