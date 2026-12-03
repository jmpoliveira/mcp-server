import json
from decimal import Decimal

import httpx
import pytest

from src.domain.errors import AccessDeniedError, UpstreamError
from src.domain.value_objects.customer_id import CustomerId
from src.domain.value_objects.delegated_token import DelegatedToken
from src.infrastructure.databricks.statement_execution_reader import (
    DatabricksAccountCustomerReader,
)

HOST = "adb-123.4.azuredatabricks.net"
COLUMNS = ["customer_id", "name", "segment", "country", "annual_revenue_eur"]
TOKEN = DelegatedToken("t3-token")


def succeeded(rows):
    payload = {
        "statement_id": "stmt-1",
        "status": {"state": "SUCCEEDED"},
        "manifest": {"schema": {"columns": [{"name": name} for name in COLUMNS]}},
        "result": {},
    }
    if rows:
        payload["result"]["data_array"] = rows
    return payload


class Recorder:
    """httpx.MockTransport handler that records requests and replays one response."""

    def __init__(self, response: httpx.Response | Exception):
        self.response = response
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response

    @property
    def body(self) -> dict:
        return json.loads(self.requests[-1].content)


def reader_with(handler) -> DatabricksAccountCustomerReader:
    return DatabricksAccountCustomerReader(
        host=HOST,
        warehouse_id="wh-1",
        table="crm.am_serving.my_customers",
        statement_timeout_seconds=30,
        transport=httpx.MockTransport(handler),
    )


async def test_lists_rows_with_the_callers_token_and_no_owner_filter():
    # Arrange
    rows = [["C-001", "Atlantica", "Enterprise", "PT", "12500000.00"]]
    handler = Recorder(httpx.Response(200, json=succeeded(rows)))

    # Act
    found = await reader_with(handler).list_owned(TOKEN, limit=20)

    # Assert
    request = handler.requests[0]
    assert str(request.url) == f"https://{HOST}/api/2.0/sql/statements"
    assert request.headers["Authorization"] == "Bearer t3-token"
    assert handler.body["warehouse_id"] == "wh-1"
    assert handler.body["row_limit"] == 20
    assert handler.body["on_wait_timeout"] == "CANCEL"
    # Databricks (the dynamic view) decides ownership: no owner condition in the SQL.
    assert "WHERE" not in handler.body["statement"]
    assert found[0].id == "C-001"
    assert found[0].annual_revenue_eur == Decimal("12500000.00")


async def test_get_sends_the_id_as_a_parameter_never_in_the_sql_text():
    handler = Recorder(httpx.Response(200, json=succeeded([["C-004", "Iberia", None, None, None]])))

    found = await reader_with(handler).get_owned(TOKEN, CustomerId("C-004"))

    assert "C-004" not in handler.body["statement"]
    assert ":customer_id" in handler.body["statement"]
    assert handler.body["parameters"] == [
        {"name": "customer_id", "value": "C-004", "type": "STRING"}
    ]
    assert found is not None and found.segment is None and found.annual_revenue_eur is None


async def test_zero_rows_means_none_for_get_and_empty_for_list():
    handler = Recorder(httpx.Response(200, json=succeeded([])))
    reader = reader_with(handler)

    assert await reader.get_owned(TOKEN, CustomerId("C-004")) is None
    assert await reader.list_owned(TOKEN, limit=5) == []


async def test_reads_columns_by_name_not_position():
    payload = succeeded([["PT", "C-009", "Name", "SMB", "1.00"]])
    order = ["country", "customer_id", "name", "segment", "annual_revenue_eur"]
    payload["manifest"]["schema"]["columns"] = [{"name": name} for name in order]

    found = await reader_with(Recorder(httpx.Response(200, json=payload))).list_owned(TOKEN, 5)

    assert (found[0].id, found[0].country) == ("C-009", "PT")


@pytest.mark.parametrize("status", [401, 403])
async def test_rejected_token_is_access_denied(status):
    handler = Recorder(httpx.Response(status, text="Invalid access token"))

    with pytest.raises(AccessDeniedError):
        await reader_with(handler).list_owned(TOKEN, 5)


@pytest.mark.parametrize(
    "response",
    [
        pytest.param(httpx.Response(500, text="boom"), id="server error"),
        pytest.param(httpx.Response(200, text="not json"), id="invalid json"),
        pytest.param(httpx.Response(200, json=["a list"]), id="unexpected json"),
        pytest.param(
            httpx.Response(
                200,
                json={
                    "status": {
                        "state": "FAILED",
                        "error": {"error_code": "BAD_REQUEST", "message": "TABLE_NOT_FOUND"},
                    }
                },
            ),
            id="statement failed",
        ),
        pytest.param(httpx.Response(200, json={"status": {"state": "CANCELED"}}), id="timeout"),
        pytest.param(
            httpx.Response(200, json={"status": {"state": "SUCCEEDED"}}), id="no manifest"
        ),
    ],
)
async def test_failures_are_upstream_errors(response):
    with pytest.raises(UpstreamError):
        await reader_with(Recorder(response)).list_owned(TOKEN, 5)


async def test_corrupted_row_is_an_upstream_error():
    handler = Recorder(httpx.Response(200, json=succeeded([["C-1", None, None, None, None]])))

    with pytest.raises(UpstreamError):
        await reader_with(handler).list_owned(TOKEN, 5)


async def test_network_failure_is_an_upstream_error():
    handler = Recorder(httpx.ConnectError("unreachable"))

    with pytest.raises(UpstreamError):
        await reader_with(handler).list_owned(TOKEN, 5)


async def test_never_logs_the_token(caplog):
    handler = Recorder(httpx.Response(403, text="forbidden"))

    with pytest.raises(AccessDeniedError):
        await reader_with(handler).list_owned(TOKEN, 5)

    assert "t3-token" not in caplog.text
