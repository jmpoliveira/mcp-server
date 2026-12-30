import json

import httpx
import pytest

from src.domain.errors import UpstreamError
from src.infrastructure.knowledge_base.ollama_embedder import OllamaQueryEmbedder


def embedder(handler) -> OllamaQueryEmbedder:
    return OllamaQueryEmbedder(
        base_url="http://ollama.test:11434",
        timeout_seconds=1,
        transport=httpx.MockTransport(handler),
    )


async def test_embeds_the_text_with_the_given_model(span_exporter):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"embeddings": [[0.1, 0.2]]})

    vector = await embedder(handler).embed("test-model", "a private question")

    assert vector == [0.1, 0.2]
    assert requests[0].url == "http://ollama.test:11434/api/embed"
    body = json.loads(requests[0].content)
    assert (body["model"], body["input"]) == ("test-model", "a private question")
    (span,) = span_exporter.get_finished_spans()
    assert span.name == "embeddings test-model"
    assert "a private question" not in str(dict(span.attributes))


@pytest.mark.parametrize("status", [404, 500])
async def test_an_http_error_is_an_upstream_error(status, caplog):
    with pytest.raises(UpstreamError, match="unavailable"):
        await embedder(lambda _: httpx.Response(status, json={"error": "x"})).embed("m", "q")

    assert f"HTTP {status}" in caplog.text


@pytest.mark.parametrize("error", [httpx.ConnectError("refused"), httpx.ReadTimeout("slow")])
async def test_a_network_failure_is_an_upstream_error(error):
    def handler(_):
        raise error

    with pytest.raises(UpstreamError, match="unavailable"):
        await embedder(handler).embed("m", "q")


@pytest.mark.parametrize("embeddings", [[], [[]]])
async def test_an_answer_without_a_vector_is_an_upstream_error(embeddings):
    with pytest.raises(UpstreamError):
        await embedder(lambda _: httpx.Response(200, json={"embeddings": embeddings})).embed(
            "m", "q"
        )
