"""Use case: details of one customer of the signed-in account manager."""

import logging

from src.application.dto.account_customer_dto import AccountCustomerDTO
from src.application.ports.account_customer_reader import AccountCustomerReader
from src.application.ports.token_exchanger import TokenExchanger
from src.domain.errors import NotFoundError
from src.domain.value_objects.customer_id import CustomerId
from src.domain.value_objects.delegated_token import DelegatedToken

logger = logging.getLogger(__name__)


class GetMyCustomer:
    def __init__(self, tokens: TokenExchanger, customers: AccountCustomerReader) -> None:
        self._tokens = tokens
        self._customers = customers

    async def execute(self, user_token: DelegatedToken, customer_id: str) -> AccountCustomerDTO:
        parsed = CustomerId.parse(customer_id)  # validate before spending a token exchange
        data_token = await self._tokens.exchange(user_token)
        customer = await self._customers.get_owned(data_token, parsed)
        if customer is None:
            # Same answer whether the customer does not exist or belongs to someone else,
            # so the reply never reveals another account manager's customers.
            logger.warning("Customer %s not visible to the caller", parsed)
            raise NotFoundError(f"Customer {parsed} not found")
        return AccountCustomerDTO.from_entity(customer)
