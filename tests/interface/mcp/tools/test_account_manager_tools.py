import asyncio

import pytest

from src.domain.errors import UpstreamError
from src.interface.mcp.tools.account_manager_tools import time_limit


async def test_a_call_within_the_limit_is_untouched():
    async with time_limit("list_my_customers", 1):
        await asyncio.sleep(0)


async def test_a_call_over_the_limit_becomes_an_upstream_error(caplog):
    with pytest.raises(UpstreamError, match="timed out"):
        async with time_limit("list_my_customers", 0.05):
            await asyncio.sleep(1)

    assert "list_my_customers did not finish within 0.05 s" in caplog.text


async def test_other_errors_pass_through_unchanged():
    with pytest.raises(ValueError, match="boom"):
        async with time_limit("get_customer_details", 1):
            raise ValueError("boom")
