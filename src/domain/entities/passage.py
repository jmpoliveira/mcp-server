"""A passage of a knowledge-base document."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Passage:
    """One search result, with what is needed to cite it.

    Every field comes from the document, so all of them are untrusted data, ``title`` and
    ``section`` included.
    """

    document_id: str
    title: str
    section: str  # empty when the document has no headings
    page: int | None  # only for paginated formats (PDF)
    text: str
