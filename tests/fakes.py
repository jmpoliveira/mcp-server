"""Fakes shared by several test modules."""

from src.domain.entities.passage import Passage

PASSAGES = [
    Passage(
        document_id="handbook/opening-hours.md",
        title="Opening hours",
        section="Weekdays",
        page=None,
        text="Opening hours > Weekdays\n\nThe office is open from 09:00 to 17:00.",
    ),
    Passage(
        document_id="handbook/building.pdf",
        title="building",
        section="",
        page=3,
        text="The reception closes one hour before the office.",
    ),
]


class FakeKnowledgeBase:
    """Records the searches and answers with fixed passages, or raises ``error``."""

    def __init__(self) -> None:
        self.passages: list[Passage] = list(PASSAGES)
        self.error: Exception | None = None
        self.searches: list[tuple[str, int]] = []

    async def search(self, question: str, limit: int) -> list[Passage]:
        self.searches.append((question, limit))
        if self.error is not None:
            raise self.error
        return self.passages[:limit]
