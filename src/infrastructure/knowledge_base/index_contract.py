"""The index contract: what a collection says about how to search it.

rag-ingestion-service writes it as collection metadata when it creates the collection (its
ADR 0004). This server reads the embedding model and the query prefix from there, never from
its own configuration: a question embedded in another way still returns five passages, just
worse ones, with no error anywhere.
"""

from collections.abc import Mapping
from dataclasses import dataclass

# A set, so that a new version can be accepted before the index moves to it (ADR 0005).
SUPPORTED_SCHEMA_VERSIONS = frozenset({2})
SUPPORTED_PROVIDER = "ollama"
SUPPORTED_DISTANCE = "cosine"

KEY_SCHEMA = "rag.schema_version"
KEY_PROVIDER = "rag.embedding.provider"
KEY_MODEL = "rag.embedding.model"
KEY_QUERY_PREFIX = "rag.embedding.query_prefix"
KEY_DISTANCE = "rag.distance"


class IndexContractError(Exception):
    """The collection has no contract, or one this server cannot honour."""


@dataclass(frozen=True, slots=True)
class IndexContract:
    """What the reader needs from a contract that was already checked."""

    embedding_model: str
    query_prefix: str

    @classmethod
    def parse(cls, metadata: Mapping[str, object] | None) -> "IndexContract":
        """Check the collection metadata.

        Raises:
            IndexContractError: naming every problem found.
        """
        if not metadata or KEY_SCHEMA not in metadata:
            raise IndexContractError("the collection has no index contract")

        problems: list[str] = []
        version = metadata[KEY_SCHEMA]
        if not isinstance(version, int) or version not in SUPPORTED_SCHEMA_VERSIONS:
            supported = sorted(SUPPORTED_SCHEMA_VERSIONS)
            problems.append(f"{KEY_SCHEMA} is {version!r}, supported: {supported}")
        provider = metadata.get(KEY_PROVIDER)
        if provider != SUPPORTED_PROVIDER:
            problems.append(f"{KEY_PROVIDER} is {provider!r}, supported: {SUPPORTED_PROVIDER!r}")
        distance = metadata.get(KEY_DISTANCE)
        if distance != SUPPORTED_DISTANCE:
            problems.append(f"{KEY_DISTANCE} is {distance!r}, supported: {SUPPORTED_DISTANCE!r}")
        model = metadata.get(KEY_MODEL)
        if not isinstance(model, str) or not model:
            problems.append(f"{KEY_MODEL} is missing")
        # An empty prefix is a valid value; a missing one means nobody knows which to use.
        prefix = metadata.get(KEY_QUERY_PREFIX)
        if not isinstance(prefix, str):
            problems.append(f"{KEY_QUERY_PREFIX} is missing")

        if problems or not isinstance(model, str) or not isinstance(prefix, str):
            raise IndexContractError("; ".join(problems))
        return cls(embedding_model=model, query_prefix=prefix)
