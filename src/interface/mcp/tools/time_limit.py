"""A time limit for a whole tool call."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from src.domain.errors import UpstreamError

logger = logging.getLogger(__name__)


@asynccontextmanager
async def time_limit(tool_name: str, seconds: float) -> AsyncIterator[None]:
    """Bound a whole tool call: the client gets an error instead of waiting forever.

    Cancellation stops the pending awaits (HTTP calls, token waits); each step also has its
    own, shorter timeout where its client supports one, so this is the last line of defence.
    """
    try:
        async with asyncio.timeout(seconds):
            yield
    except TimeoutError as err:
        logger.error("Tool %s did not finish within %s s", tool_name, seconds)
        raise UpstreamError("the request timed out, please try again") from err
