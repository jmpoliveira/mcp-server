"""Reads account customers from Azure Databricks with the SQL Statement Execution API.

Implements the ``AccountCustomerReader`` port. Every statement runs with the caller's
delegated token, so Databricks evaluates the dynamic view (``current_user()``) for that user:
this adapter never filters by owner itself (ADR 0001, ADR 0002).

API: ``POST https://<host>/api/2.0/sql/statements`` with named parameters, ``JSON_ARRAY`` +
``INLINE`` results (every non-null value is a string) and ``on_wait_timeout=CANCEL``, so a slow
statement is cancelled instead of left running.
"""

import logging
import time
from decimal import Decimal, InvalidOperation
from typing import Any, cast

import httpx
from opentelemetry import trace
from opentelemetry.trace import SpanKind

from src.domain.entities.account_customer import AccountCustomer
from src.domain.errors import AccessDeniedError, UpstreamError
from src.domain.value_objects.customer_id import CustomerId
from src.domain.value_objects.delegated_token import DelegatedToken

logger = logging.getLogger(__name__)
_tracer = trace.get_tracer("mcp-server.infrastructure")

_COLUMNS = ("customer_id", "name", "segment", "country", "annual_revenue_eur")
_EXTRA_HTTP_SECONDS = 10  # the HTTP timeout must outlast the statement wait_timeout
_MAX_ERROR_BODY = 500


class DatabricksAccountCustomerReader:
    def __init__(
        self,
        *,
        host: str,
        warehouse_id: str,
        table: str,
        statement_timeout_seconds: int,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = f"https://{host}/api/2.0/sql/statements"
        self._warehouse_id = warehouse_id
        # Validated as catalog.schema.name by the settings: the only text interpolated into SQL.
        self._select = f"SELECT {', '.join(_COLUMNS)} FROM {table}"
        self._timeout = statement_timeout_seconds
        self._transport = transport  # tests inject httpx.MockTransport

    async def list_owned(self, token: DelegatedToken, limit: int) -> list[AccountCustomer]:
        statement = f"{self._select} ORDER BY customer_id"
        return await self._query(token, statement, parameters=[], row_limit=limit)

    async def get_owned(
        self, token: DelegatedToken, customer_id: CustomerId
    ) -> AccountCustomer | None:
        statement = f"{self._select} WHERE customer_id = :customer_id"
        parameters = [{"name": "customer_id", "value": customer_id.value, "type": "STRING"}]
        rows = await self._query(token, statement, parameters=parameters, row_limit=1)
        return rows[0] if rows else None

    async def _query(
        self,
        token: DelegatedToken,
        statement: str,
        *,
        parameters: list[dict[str, str]],
        row_limit: int,
    ) -> list[AccountCustomer]:
        body = {
            "warehouse_id": self._warehouse_id,
            "statement": statement,
            "parameters": parameters,
            "wait_timeout": f"{self._timeout}s",
            "on_wait_timeout": "CANCEL",
            "format": "JSON_ARRAY",
            "disposition": "INLINE",
            "row_limit": row_limit,
        }
        with _tracer.start_as_current_span(
            "databricks.sql.statement", kind=SpanKind.CLIENT
        ) as span:
            span.set_attributes({"db.system.name": "databricks", "db.operation.name": "SELECT"})
            started = time.perf_counter()
            payload = await self._post(token, body)
            statement_id = str(payload.get("statement_id", ""))
            span.set_attribute("databricks.statement_id", statement_id)
            rows = _rows_of(payload, statement_id)
            span.set_attribute("db.response.returned_rows", len(rows))
        logger.info(
            "Databricks statement %s returned %d rows in %.0f ms",
            statement_id,
            len(rows),
            (time.perf_counter() - started) * 1000,
        )
        return rows

    async def _post(self, token: DelegatedToken, body: dict[str, Any]) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {token.value}"}
        timeout = httpx.Timeout(self._timeout + _EXTRA_HTTP_SECONDS)
        try:
            async with httpx.AsyncClient(timeout=timeout, transport=self._transport) as client:
                response = await client.post(self._url, json=body, headers=headers)
        except httpx.HTTPError as err:
            logger.error("Databricks request failed: %s", type(err).__name__, exc_info=True)
            raise UpstreamError("the data platform is unavailable") from err

        if response.status_code in (401, 403):
            logger.warning(
                "Databricks rejected the token (HTTP %d): %s",
                response.status_code,
                response.text[:_MAX_ERROR_BODY],
            )
            raise AccessDeniedError("the data platform rejected the caller's identity")
        if response.is_error:
            logger.error(
                "Databricks request rejected (HTTP %d): %s",
                response.status_code,
                response.text[:_MAX_ERROR_BODY],
            )
            raise UpstreamError("the data platform rejected the request")
        try:
            payload = response.json()
        except ValueError as err:
            raise UpstreamError("the data platform returned an invalid response") from err
        if not isinstance(payload, dict):
            raise UpstreamError("the data platform returned an invalid response")
        return cast(dict[str, Any], payload)


def _rows_of(payload: dict[str, Any], statement_id: str) -> list[AccountCustomer]:
    status = payload.get("status") or {}
    state = status.get("state")
    if state == "FAILED":
        error = status.get("error") or {}
        # A failed statement still answers HTTP 200; the reason is in status.error.
        logger.error(
            "Databricks statement %s failed: %s %s",
            statement_id,
            error.get("error_code"),
            str(error.get("message", ""))[:_MAX_ERROR_BODY],
        )
        raise UpstreamError("the data platform could not run the query")
    if state != "SUCCEEDED":
        logger.error("Databricks statement %s ended in state %s", statement_id, state)
        raise UpstreamError("the data platform did not answer in time")

    try:
        columns = [col["name"] for col in payload["manifest"]["schema"]["columns"]]
        positions = {name: columns.index(name) for name in _COLUMNS}
    except (KeyError, TypeError, ValueError) as err:
        raise UpstreamError("the data platform returned an unexpected result") from err

    # Zero rows: Databricks omits data_array.
    data = (payload.get("result") or {}).get("data_array") or []
    try:
        return [_to_customer(row, positions) for row in data]
    except (IndexError, TypeError, ValueError, InvalidOperation) as err:
        raise UpstreamError("the data platform returned an unexpected row") from err


def _to_customer(row: list[str | None], positions: dict[str, int]) -> AccountCustomer:
    def value(name: str) -> str | None:
        return row[positions[name]]

    customer_id, name = value("customer_id"), value("name")
    if customer_id is None or name is None:
        raise ValueError("customer_id and name are required")
    revenue = value("annual_revenue_eur")
    return AccountCustomer(
        id=customer_id,
        name=name,
        segment=value("segment"),
        country=value("country"),
        annual_revenue_eur=None if revenue is None else Decimal(revenue),
    )
