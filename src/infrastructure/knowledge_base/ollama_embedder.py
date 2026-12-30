"""Embeds a question with Ollama (the official ``ollama`` client).

rag-ingestion-service embeds the documents through ``langchain-ollama``, which calls the same
client and endpoint. The model is an argument, not configuration: it comes from the index
contract.
"""

import logging

import httpx
from ollama import AsyncClient, ResponseError
from opentelemetry import trace
from opentelemetry.trace import SpanKind

from src.domain.errors import UpstreamError

logger = logging.getLogger(__name__)
_tracer = trace.get_tracer("mcp-server.infrastructure")

_UNAVAILABLE = "the knowledge base is unavailable"


class OllamaQueryEmbedder:
    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        # Creating the client opens no connection. Tests inject httpx.MockTransport.
        self._client = AsyncClient(host=base_url, timeout=timeout_seconds, transport=transport)

    async def embed(self, model: str, text: str) -> list[float]:
        with _tracer.start_as_current_span(f"embeddings {model}", kind=SpanKind.CLIENT) as span:
            span.set_attributes(
                {
                    "gen_ai.operation.name": "embeddings",
                    "gen_ai.provider.name": "ollama",
                    "gen_ai.request.model": model,
                }
            )
            try:
                response = await self._client.embed(model=model, input=text)
            except ResponseError as err:
                # 404: the model named by the contract is not pulled on this Ollama.
                logger.error("Ollama rejected model %s (HTTP %d)", model, err.status_code)
                raise UpstreamError(_UNAVAILABLE) from err
            # The client turns a refused connection into the builtin ConnectionError.
            except (httpx.HTTPError, ConnectionError) as err:
                logger.error("Ollama request failed: %s", type(err).__name__, exc_info=True)
                raise UpstreamError(_UNAVAILABLE) from err

            if len(response.embeddings) != 1 or not response.embeddings[0]:
                logger.error("Ollama returned no vector for the question")
                raise UpstreamError(_UNAVAILABLE)
            vector = list(response.embeddings[0])
            span.set_attribute("gen_ai.embeddings.dimension.count", len(vector))
            return vector
