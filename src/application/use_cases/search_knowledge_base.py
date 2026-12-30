"""Use case: search the knowledge base."""

import logging

from src.application.dto.passage_dto import PassageDTO
from src.application.ports.knowledge_base import KnowledgeBase
from src.domain.errors import InvalidInputError

logger = logging.getLogger(__name__)

MAX_QUERY_LENGTH = 1000
# The k the retrieval evals of rag-ingestion-service measured. Not a tool argument: the model
# has no basis to choose another value (ADR 0005).
RESULTS = 5


class SearchKnowledgeBase:
    def __init__(self, knowledge_base: KnowledgeBase) -> None:
        self._knowledge_base = knowledge_base

    async def execute(self, query: str) -> list[PassageDTO]:
        cleaned = query.strip()
        if not cleaned:
            raise InvalidInputError("query must not be empty")
        if len(cleaned) > MAX_QUERY_LENGTH:
            raise InvalidInputError(f"query must be at most {MAX_QUERY_LENGTH} characters")

        found = await self._knowledge_base.search(cleaned, RESULTS)
        if found:
            logger.info("Knowledge base search returned %d passages", len(found))
        else:
            # A search always finds the closest passages, so nothing at all means that the
            # collection is empty or that every chunk was filtered out.
            logger.warning("Knowledge base search returned zero passages")
        return [PassageDTO.from_entity(passage) for passage in found]
