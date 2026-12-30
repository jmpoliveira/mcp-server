"""Knowledge base on ChromaDB, in a collection written by rag-ingestion-service (ADR 0005).

Every search reads the collection first. That request is needed anyway (it returns the id and
the metadata), so checking the contract each time is free, and a collection that was reset or
rebuilt with another model is picked up without a restart.

The filter is part of the query, never applied to its results: removing passages from a top 5
afterwards would leave a top 3. A chunk without the fields does not match, so what is not
known to be current and public stays out.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Protocol

import chromadb
from chromadb.api import AsyncClientAPI
from chromadb.config import Settings as ChromaSettings
from chromadb.errors import NotFoundError
from opentelemetry import trace
from opentelemetry.trace import SpanKind

from src.domain.entities.passage import Passage
from src.domain.errors import UpstreamError
from src.infrastructure.knowledge_base.index_contract import IndexContract, IndexContractError

logger = logging.getLogger(__name__)
_tracer = trace.get_tracer("mcp-server.infrastructure")

ClientFactory = Callable[[], Awaitable[AsyncClientAPI]]

VISIBLE: dict[str, Any] = {"$and": [{"status": "current"}, {"access": "public"}]}
_PDF = "application/pdf"
_UNAVAILABLE = "the knowledge base is unavailable"


class QueryEmbedder(Protocol):
    async def embed(self, model: str, text: str) -> list[float]: ...


def chroma_client_factory(*, host: str, port: int, ssl: bool) -> ClientFactory:
    """How to connect. Nothing happens until the factory is called.

    ``chroma_server_ssl_verify`` is explicit because the async client does not verify the
    server certificate when it is left unset (chromadb-client 1.5.9).
    """

    async def connect() -> AsyncClientAPI:
        return await chromadb.AsyncHttpClient(
            host=host,
            port=port,
            ssl=ssl,
            settings=ChromaSettings(anonymized_telemetry=False, chroma_server_ssl_verify=True),
        )

    return connect


class ChromaKnowledgeBase:
    """Implements the ``KnowledgeBase`` port.

    The Chroma client has no timeout of its own: the tool bounds the whole call.
    """

    def __init__(self, *, connect: ClientFactory, collection: str, embedder: QueryEmbedder) -> None:
        self._connect = connect
        self._collection = collection
        self._embedder = embedder
        self._client: AsyncClientAPI | None = None
        self._connecting = asyncio.Lock()

    async def search(self, question: str, limit: int) -> list[Passage]:
        collection = await self._call(self._open_collection())
        try:
            contract = IndexContract.parse(collection.metadata)
        except IndexContractError as err:
            logger.error("Collection %s cannot be searched: %s", self._collection, err)
            raise UpstreamError(_UNAVAILABLE) from err

        vector = await self._embedder.embed(
            contract.embedding_model, contract.query_prefix + question
        )
        with _tracer.start_as_current_span(
            f"query {self._collection}", kind=SpanKind.CLIENT
        ) as span:
            span.set_attributes(
                {
                    "db.system.name": "chroma",
                    "db.operation.name": "query",
                    "db.collection.name": self._collection,
                }
            )
            result = await self._call(
                collection.query(
                    query_embeddings=[vector],
                    n_results=limit,
                    where=VISIBLE,
                    include=["documents", "metadatas", "distances"],
                )
            )
            distances = (result["distances"] or [[]])[0]
            span.set_attribute("db.response.returned_rows", len(distances))
            if distances:
                # Only for the operator: distances of right and wrong passages overlap, so
                # they would mislead a model (ADR 0005).
                span.set_attribute("knowledge_base.distance.closest", float(distances[0]))
                span.set_attribute("knowledge_base.distance.farthest", float(distances[-1]))

        documents = (result["documents"] or [[]])[0]
        metadatas = (result["metadatas"] or [[]])[0]
        return [
            _to_passage(text, metadata) for text, metadata in zip(documents, metadatas, strict=True)
        ]

    async def _open_collection(self) -> Any:
        client = await self._connected_client()
        return await client.get_collection(name=self._collection, embedding_function=None)

    async def _connected_client(self) -> AsyncClientAPI:
        """Connect on first use and keep the client: connecting costs three requests."""
        async with self._connecting:
            if self._client is None:
                self._client = await self._connect()
            return self._client

    async def _call(self, operation: Awaitable[Any]) -> Any:
        """Turn every client failure into a domain error.

        The last clause is broad because the client raises a plain ``Exception`` for HTTP
        errors it does not recognise. It is logged and re-raised.
        """
        try:
            return await operation
        except NotFoundError as err:
            logger.error("Collection %s does not exist", self._collection)
            raise UpstreamError(_UNAVAILABLE) from err
        except Exception as err:
            logger.error("Chroma request failed: %s", type(err).__name__, exc_info=True)
            raise UpstreamError(_UNAVAILABLE) from err


def _to_passage(text: str | None, metadata: Mapping[str, Any]) -> Passage:
    page = metadata.get("page")
    # Text and Markdown are always "page 1": citing it would point to a page nobody can open.
    paginated = metadata.get("media_type") == _PDF and isinstance(page, int)
    return Passage(
        document_id=str(metadata.get("document_id", "")),
        title=str(metadata.get("title", "")),
        section=str(metadata.get("section", "")),
        page=page if paginated else None,
        text=text or "",
    )
