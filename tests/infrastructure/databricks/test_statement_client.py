import json
from decimal import Decimal

import httpx
import pytest

from src.domain.errors import AccessDeniedError, UpstreamError
from src.infrastructure.databricks.statement_client import (
    DatabricksStatementClient,
    select_customers,
    string_parameter,
)

HOST = "adb-123.4.azuredatabricks.net"
COLUMNS = ["customer_id", "name", "segment", "country", "annual_revenue_eur"]
TOKEN = "t3-token"
SELECT = select_customers("crm.am_serving.my_customers")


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


def client_with(handler) -> DatabricksStatementClient:
    return DatabricksStatementClient(
        host=HOST,
        warehouse_id="wh-1",
        statement_timeout_seconds=30,
        transport=httpx.MockTransport(handler),
    )


async def query(client: DatabricksStatementClient, **kwargs):
    arguments = {"parameters": [], "row_limit": 5, **kwargs}
    return await client.query_customers(TOKEN, SELECT, **arguments)


async def test_sends_the_statement_with_the_given_token_and_maps_rows():
    # Arrange
    rows = [["C-001", "Atlantica", "Enterprise", "PT", "12500000.00"]]
    handler = Recorder(httpx.Response(200, json=succeeded(rows)))
    parameters = [string_parameter("customer_id", "C-001")]

    # Act
    found = await query(client_with(handler), parameters=parameters, row_limit=20)

    # Assert
    request = handler.requests[0]
    assert str(request.url) == f"https://{HOST}/api/2.0/sql/statements"
    assert request.headers["Authorization"] == "Bearer t3-token"
    assert handler.body["warehouse_id"] == "wh-1"
    assert handler.body["statement"] == SELECT
    assert handler.body["parameters"] == [
        {"name": "customer_id", "value": "C-001", "type": "STRING"}
    ]
    assert handler.body["row_limit"] == 20
    assert handler.body["on_wait_timeout"] == "CANCEL"
    assert found[0].id == "C-001"
    assert found[0].annual_revenue_eur == Decimal("12500000.00")


def test_select_names_the_customer_columns_and_the_relation():
    assert select_customers("crm.s.v") == (
        "SELECT customer_id, name, segment, country, annual_revenue_eur FROM crm.s.v"
    )


async def test_zero_rows_is_an_empty_list():
    handler = Recorder(httpx.Response(200, json=succeeded([])))

    assert await query(client_with(handler)) == []


async def test_null_optional_columns_stay_none():
    handler = Recorder(httpx.Response(200, json=succeeded([["C-004", "Iberia", None, None, None]])))

    found = await query(client_with(handler))

    assert found[0].segment is None and found[0].annual_revenue_eur is None


async def test_reads_columns_by_name_not_position():
    payload = succeeded([["PT", "C-009", "Name", "SMB", "1.00"]])
    order = ["country", "customer_id", "name", "segment", "annual_revenue_eur"]
    payload["manifest"]["schema"]["columns"] = [{"name": name} for name in order]

    found = await query(client_with(Recorder(httpx.Response(200, json=payload))))

    assert (found[0].id, found[0].country) == ("C-009", "PT")


async def test_logs_the_statement_id_and_the_audit_fields(caplog):
    caplog.set_level("INFO")
    handler = Recorder(httpx.Response(200, json=succeeded([])))

    await query(client_with(handler), audit={"am_oid": "oid-1"})

    record = next(r for r in caplog.records if "returned" in r.getMessage())
    assert (record.statement_id, record.am_oid) == ("stmt-1", "oid-1")


@pytest.mark.parametrize("status", [401, 403])
async def test_rejected_token_is_access_denied(status):
    handler = Recorder(httpx.Response(status, text="Invalid access token"))

    with pytest.raises(AccessDeniedError):
        await query(client_with(handler))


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
        await query(client_with(Recorder(response)))


async def test_corrupted_row_is_an_upstream_error():
    handler = Recorder(httpx.Response(200, json=succeeded([["C-1", None, None, None, None]])))

    with pytest.raises(UpstreamError):
        await query(client_with(handler))


async def test_network_failure_is_an_upstream_error():
    handler = Recorder(httpx.ConnectError("unreachable"))

    with pytest.raises(UpstreamError):
        await query(client_with(handler))


async def test_never_logs_the_token(caplog):
    handler = Recorder(httpx.Response(403, text="forbidden"))

    with pytest.raises(AccessDeniedError):
        await query(client_with(handler))

    assert "t3-token" not in caplog.text
