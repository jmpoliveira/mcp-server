"""Runs customer queries on an Azure Databricks SQL warehouse (SQL Statement Execution API).

Shared by both account-manager readers (ADR 0003): the caller of this client decides which
token to send (the user's, exchanged On-Behalf-Of, or this server's service identity) and
which fixed statement to run. This module only sends it and turns the result into entities.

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

logger = logging.getLogger(__name__)
_tracer = trace.get_tracer("mcp-server.infrastructure")

CUSTOMER_COLUMNS = ("customer_id", "name", "segment", "country", "annual_revenue_eur")
_EXTRA_HTTP_SECONDS = 10  # the HTTP timeout must outlast the statement wait_timeout
_MAX_ERROR_BODY = 500


def select_customers(relation: str) -> str:
    """``SELECT <customer columns> FROM <relation>``.

    ``relation`` is validated as ``catalog.schema.name`` by the settings: it is the only text
    interpolated into SQL. Every value goes in as a named parameter.
    """
    return f"SELECT {', '.join(CUSTOMER_COLUMNS)} FROM {relation}"


def string_parameter(name: str, value: str) -> dict[str, str]:
    return {"name": name, "value": value, "type": "STRING"}


class DatabricksStatementClient:
    def __init__(
        self,
        *,
        host: str,
        warehouse_id: str,
        statement_timeout_seconds: int,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = f"https://{host}/api/2.0/sql/statements"
        self._warehouse_id = warehouse_id
        self._timeout = statement_timeout_seconds
        self._transport = transport  # tests inject httpx.MockTransport

    async def query_customers(
        self,
        bearer_token: str,
        statement: str,
        *,
        parameters: list[dict[str, str]],
        row_limit: int,
        audit: dict[str, str] | None = None,
    ) -> list[AccountCustomer]:
        """Run ``statement`` with ``bearer_token`` and map every row to an AccountCustomer.

        The token is only placed in the Authorization header; it is never logged. ``audit``
        is added to the log line of the statement (for example the caller's object id), so a
        query in the Databricks history can be traced back to the account manager.
        """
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
            payload = await self._post(bearer_token, body)
            statement_id = str(payload.get("statement_id", ""))
            span.set_attribute("databricks.statement_id", statement_id)
            rows = _rows_of(payload, statement_id)
            span.set_attribute("db.response.returned_rows", len(rows))
        logger.info(
            "Databricks statement %s returned %d rows in %.0f ms",
            statement_id,
            len(rows),
            (time.perf_counter() - started) * 1000,
            extra={"statement_id": statement_id, **(audit or {})},
        )
        return rows

    async def _post(self, bearer_token: str, body: dict[str, Any]) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {bearer_token}"}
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
            raise AccessDeniedError("the data platform rejected the identity")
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
        positions = {name: columns.index(name) for name in CUSTOMER_COLUMNS}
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
