"""Customer as seen by its account manager (data platform record)."""

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True, slots=True)
class AccountCustomer:
    id: str
    name: str
    segment: str | None
    country: str | None
    annual_revenue_eur: Decimal | None
