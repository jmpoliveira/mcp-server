"""Knowledge-base passage output model of the use cases."""

from dataclasses import dataclass

from src.domain.entities.passage import Passage


@dataclass(frozen=True, slots=True)
class PassageDTO:
    title: str
    section: str
    document_id: str
    page: int | None
    text: str

    @classmethod
    def from_entity(cls, passage: Passage) -> "PassageDTO":
        return cls(
            title=passage.title,
            section=passage.section,
            document_id=passage.document_id,
            page=passage.page,
            text=passage.text,
        )
