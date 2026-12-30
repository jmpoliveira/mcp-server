import pytest

from src.application.use_cases.search_knowledge_base import (
    MAX_QUERY_LENGTH,
    RESULTS,
    SearchKnowledgeBase,
)
from src.domain.errors import InvalidInputError, UpstreamError


async def test_returns_the_passages_in_order_with_what_is_needed_to_cite(knowledge_base):
    found = await SearchKnowledgeBase(knowledge_base).execute("When do you open?")

    assert [(p.document_id, p.section, p.page) for p in found] == [
        ("handbook/opening-hours.md", "Weekdays", None),
        ("handbook/building.pdf", "", 3),
    ]
    assert "09:00" in found[0].text


async def test_asks_for_the_measured_number_of_results_with_a_trimmed_question(knowledge_base):
    await SearchKnowledgeBase(knowledge_base).execute("  When do you open?\n")

    assert knowledge_base.searches == [("When do you open?", RESULTS)]


@pytest.mark.parametrize("query", ["", "  \n", "x" * (MAX_QUERY_LENGTH + 1)])
async def test_invalid_queries_never_reach_the_index(knowledge_base, query):
    with pytest.raises(InvalidInputError):
        await SearchKnowledgeBase(knowledge_base).execute(query)

    assert knowledge_base.searches == []


async def test_the_longest_query_is_accepted(knowledge_base):
    await SearchKnowledgeBase(knowledge_base).execute("x" * MAX_QUERY_LENGTH)

    assert len(knowledge_base.searches) == 1


async def test_no_passages_is_an_empty_list_and_a_warning(knowledge_base, caplog):
    knowledge_base.passages = []

    assert await SearchKnowledgeBase(knowledge_base).execute("anything") == []
    assert "zero passages" in caplog.text


async def test_upstream_errors_pass_through(knowledge_base):
    knowledge_base.error = UpstreamError("down")

    with pytest.raises(UpstreamError, match="down"):
        await SearchKnowledgeBase(knowledge_base).execute("anything")
