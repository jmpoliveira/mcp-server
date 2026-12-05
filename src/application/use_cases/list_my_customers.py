"""Use case: list the customers of the signed-in account manager."""

import logging

from src.application.dto.account_customer_dto import AccountCustomerDTO
from src.application.ports.account_customer_reader import AccountCustomerReader
from src.domain.value_objects.caller import Caller

logger = logging.getLogger(__name__)

MAX_RESULTS_LIMIT = 50


class ListMyCustomers:
    """There is no owner argument: whose customers they are comes only from the caller."""

    def __init__(self, customers: AccountCustomerReader) -> None:
        self._customers = customers

    async def execute(self, caller: Caller, max_results: int = 20) -> list[AccountCustomerDTO]:
        limit = max(1, min(max_results, MAX_RESULTS_LIMIT))
        found = await self._customers.list_owned(caller, limit)
        logger.info("Account manager customer list returned %d results", len(found))
        return [AccountCustomerDTO.from_entity(customer) for customer in found]
