"""Port: search the knowledge base."""

from typing import Protocol

from src.domain.entities.passage import Passage


class KnowledgeBase(Protocol):
    """Finds the passages closest in meaning to a question.

    The implementation returns only current, public passages: leaving a passage out is its
    job, not the use case's. When access by group arrives, ``search`` takes the ``Caller``,
    as ``AccountCustomerReader`` does (ADR 0005).

    Raises:
        UpstreamError: the index or the embedding model failed, or the index was built under
            a contract this server does not support.
    """

    async def search(self, question: str, limit: int) -> list[Passage]:
        """Return up to ``limit`` passages, closest first.

        The closest passages are returned even when none of them answers the question.
        """
        ...
