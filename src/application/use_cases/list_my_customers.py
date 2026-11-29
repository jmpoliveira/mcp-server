"""Use case: list the customers of the signed-in account manager."""

import logging

from src.application.dto.account_customer_dto import AccountCustomerDTO
from src.application.ports.account_customer_reader import AccountCustomerReader
from src.application.ports.token_exchanger import TokenExchanger
from src.domain.value_objects.delegated_token import DelegatedToken

logger = logging.getLogger(__name__)

MAX_RESULTS_LIMIT = 50


class ListMyCustomers:
    """There is no owner argument: whose customers they are comes only from the token."""

    def __init__(self, tokens: TokenExchanger, customers: AccountCustomerReader) -> None:
        self._tokens = tokens
        self._customers = customers

    async def execute(
        self, user_token: DelegatedToken, max_results: int = 20
    ) -> list[AccountCustomerDTO]:
        limit = max(1, min(max_results, MAX_RESULTS_LIMIT))
        # On-Behalf-Of: a new token for the data platform, for the same user (never passthrough).
        data_token = await self._tokens.exchange(user_token)
        found = await self._customers.list_owned(data_token, limit)
        logger.info("Account manager customer list returned %d results", len(found))
        return [AccountCustomerDTO.from_entity(customer) for customer in found]
