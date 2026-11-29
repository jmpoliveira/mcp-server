"""Account customer output model of the use cases."""

from dataclasses import dataclass

from src.domain.entities.account_customer import AccountCustomer


@dataclass(frozen=True, slots=True)
class AccountCustomerDTO:
    id: str
    name: str
    segment: str | None
    country: str | None
    # A string keeps the exact decimal value (JSON numbers are floats).
    annual_revenue_eur: str | None

    @classmethod
    def from_entity(cls, customer: AccountCustomer) -> "AccountCustomerDTO":
        revenue = customer.annual_revenue_eur
        return cls(
            id=customer.id,
            name=customer.name,
            segment=customer.segment,
            country=customer.country,
            annual_revenue_eur=None if revenue is None else str(revenue),
        )
