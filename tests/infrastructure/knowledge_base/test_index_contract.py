import pytest

from src.infrastructure.knowledge_base.index_contract import IndexContract, IndexContractError

VALID = {
    "rag.schema_version": 2,
    "rag.embedding.provider": "ollama",
    "rag.embedding.model": "test-model",
    "rag.embedding.document_prefix": "document: ",
    "rag.embedding.query_prefix": "query: ",
    "rag.distance": "cosine",
}


def test_the_model_and_the_query_prefix_come_from_the_collection():
    assert IndexContract.parse(VALID) == IndexContract("test-model", "query: ")


def test_an_empty_prefix_is_valid():
    assert IndexContract.parse({**VALID, "rag.embedding.query_prefix": ""}).query_prefix == ""


@pytest.mark.parametrize("metadata", [None, {}, {"hnsw:space": "cosine"}])
def test_a_collection_without_a_contract_is_refused(metadata):
    with pytest.raises(IndexContractError, match="no index contract"):
        IndexContract.parse(metadata)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("rag.schema_version", 1),
        ("rag.schema_version", 3),
        ("rag.schema_version", "2"),
        ("rag.schema_version", [2]),
        ("rag.embedding.provider", "other"),
        ("rag.embedding.model", ""),
        ("rag.embedding.model", None),
        ("rag.embedding.query_prefix", None),
        ("rag.distance", "l2"),
    ],
)
def test_an_unsupported_value_is_refused_by_name(key, value):
    with pytest.raises(IndexContractError, match=key):
        IndexContract.parse({**VALID, key: value})


def test_every_problem_is_reported_at_once():
    with pytest.raises(IndexContractError) as error:
        IndexContract.parse({"rag.schema_version": 1})

    for key in ("rag.schema_version", "rag.embedding.provider", "rag.embedding.model"):
        assert key in str(error.value)
