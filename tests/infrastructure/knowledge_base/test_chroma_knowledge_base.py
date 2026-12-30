"""The adapter against a scripted client. Result shapes follow chromadb-client 1.5."""

import chromadb
import httpx
import pytest
from chromadb.errors import InvalidArgumentError, NotFoundError

from src.domain.errors import UpstreamError
from src.infrastructure.knowledge_base.chroma_knowledge_base import (
    ChromaKnowledgeBase,
    chroma_client_factory,
)

CONTRACT = {
    "rag.schema_version": 2,
    "rag.embedding.provider": "ollama",
    "rag.embedding.model": "test-model",
    "rag.embedding.document_prefix": "",
    "rag.embedding.query_prefix": "query: ",
    "rag.distance": "cosine",
}
MARKDOWN = {
    "document_id": "a.md",
    "title": "A",
    "section": "Intro",
    "page": 1,
    "media_type": "text/markdown",
}
PDF = {**MARKDOWN, "document_id": "b.pdf", "page": 3, "media_type": "application/pdf"}


class FakeCollection:
    def __init__(self, metadata):
        self.metadata = metadata
        self.queries = []
        self.error = None
        self.result = {
            "ids": [["1", "2"]],
            "documents": [["text a", "text b"]],
            "metadatas": [[MARKDOWN, PDF]],
            "distances": [[0.2, 0.4]],
        }

    async def query(self, **kwargs):
        self.queries.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.result


class FakeClient:
    def __init__(self, collection):
        self.collection = collection
        self.opened = []

    async def get_collection(self, name, embedding_function="not given"):
        self.opened.append((name, embedding_function))
        if self.collection is None:
            raise NotFoundError("missing")
        return self.collection


class FakeEmbedder:
    def __init__(self):
        self.calls = []

    async def embed(self, model, text):
        self.calls.append((model, text))
        return [1.0, 0.0]


class Setup:
    def __init__(self, metadata=CONTRACT):
        self.collection = FakeCollection(metadata)
        self.client = FakeClient(self.collection)
        self.embedder = FakeEmbedder()
        self.connections = 0
        self.connect_error = None
        self.knowledge_base = ChromaKnowledgeBase(
            connect=self.connect, collection="test-kb", embedder=self.embedder
        )

    async def connect(self):
        self.connections += 1
        if self.connect_error is not None:
            raise self.connect_error
        return self.client


async def test_embeds_the_question_as_the_contract_says():
    setup = Setup()

    await setup.knowledge_base.search("when?", 5)

    assert setup.embedder.calls == [("test-model", "query: when?")]
    # None: Chroma must never run an embedding model of its own.
    assert setup.client.opened == [("test-kb", None)]


async def test_every_query_filters_current_and_public_inside_the_search():
    setup = Setup()

    await setup.knowledge_base.search("when?", 5)

    (query,) = setup.collection.queries
    assert query["where"] == {"$and": [{"status": "current"}, {"access": "public"}]}
    assert query["n_results"] == 5
    assert query["query_embeddings"] == [[1.0, 0.0]]


async def test_passages_keep_the_order_and_only_a_pdf_has_a_page():
    found = await Setup().knowledge_base.search("when?", 5)

    assert [(p.document_id, p.page, p.text) for p in found] == [
        ("a.md", None, "text a"),
        ("b.pdf", 3, "text b"),
    ]
    assert (found[0].title, found[0].section) == ("A", "Intro")


async def test_no_match_is_an_empty_list():
    setup = Setup()
    setup.collection.result = {
        "ids": [[]],
        "documents": [[]],
        "metadatas": [[]],
        "distances": [[]],
    }

    assert await setup.knowledge_base.search("when?", 5) == []


async def test_another_schema_version_is_refused_before_embedding_or_searching(caplog):
    setup = Setup({**CONTRACT, "rag.schema_version": 1})

    with pytest.raises(UpstreamError) as error:
        await setup.knowledge_base.search("when?", 5)

    assert (setup.embedder.calls, setup.collection.queries) == ([], [])
    # The operator gets the reason, the model does not.
    assert "rag.schema_version is 1" in caplog.text
    assert "schema" not in str(error.value)


async def test_the_contract_is_read_again_on_every_search_over_one_connection():
    setup = Setup()
    await setup.knowledge_base.search("one", 5)

    # The collection is rebuilt with another model while the server runs.
    setup.client.collection = FakeCollection({**CONTRACT, "rag.embedding.model": "new-model"})
    await setup.knowledge_base.search("two", 5)

    assert [model for model, _ in setup.embedder.calls] == ["test-model", "new-model"]
    assert setup.connections == 1


async def test_a_failed_connection_is_tried_again_on_the_next_search():
    setup = Setup()
    setup.connect_error = httpx.ConnectError("refused")
    with pytest.raises(UpstreamError, match="unavailable"):
        await setup.knowledge_base.search("one", 5)

    setup.connect_error = None

    assert len(await setup.knowledge_base.search("two", 5)) == 2


async def test_a_missing_collection_is_an_upstream_error(caplog):
    setup = Setup()
    setup.client.collection = None

    with pytest.raises(UpstreamError, match="unavailable"):
        await setup.knowledge_base.search("when?", 5)

    assert "test-kb does not exist" in caplog.text


# The client raises a plain Exception for HTTP errors it does not recognise.
@pytest.mark.parametrize("error", [InvalidArgumentError("dimension"), Exception("<html>")])
async def test_a_failed_query_is_an_upstream_error_without_details(error):
    setup = Setup()
    setup.collection.error = error

    with pytest.raises(UpstreamError) as raised:
        await setup.knowledge_base.search("when?", 5)

    assert str(raised.value) == "the knowledge base is unavailable"


async def test_the_span_has_distances_but_no_text(span_exporter):
    await Setup().knowledge_base.search("a private question", 5)

    (span,) = span_exporter.get_finished_spans()
    assert span.name == "query test-kb"
    assert span.attributes["knowledge_base.distance.closest"] == 0.2
    assert span.attributes["knowledge_base.distance.farthest"] == 0.4
    attributes = str(dict(span.attributes))
    assert "private question" not in attributes
    assert "text a" not in attributes


async def test_the_client_verifies_certificates_and_sends_no_telemetry(monkeypatch):
    calls = []

    async def fake_http_client(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(chromadb, "AsyncHttpClient", fake_http_client)

    await chroma_client_factory(host="chroma.test", port=443, ssl=True)()

    (call,) = calls
    assert (call["host"], call["port"], call["ssl"]) == ("chroma.test", 443, True)
    assert call["settings"].chroma_server_ssl_verify is True
    assert call["settings"].anonymized_telemetry is False
