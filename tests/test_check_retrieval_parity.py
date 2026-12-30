import json

import pytest

from scripts.check_retrieval_parity import ReportError, difference, load_cases

A, B, C = ("a.md", "one"), ("b.md", "two"), ("c.md", "three")


def write_report(path, **meta):
    record = {
        "case_id": "hours",
        "question": "When?",
        "hits": [{"document_id": "a.md", "text": "one", "distance": 0.1}],
    }
    values = {"collection": "test-kb", "scope": "current, public", **meta}
    path.write_text(json.dumps({"meta": values, "records": [record]}), encoding="utf-8")
    return path


def test_loads_the_questions_and_the_expected_passages(tmp_path):
    collection, (case,) = load_cases(write_report(tmp_path / "report.json"))

    assert collection == "test-kb"
    assert (case.id, case.question, case.expected) == ("hours", "When?", [A])


def test_an_unfiltered_report_is_refused(tmp_path):
    with pytest.raises(ReportError, match="this server searches"):
        load_cases(write_report(tmp_path / "report.json", scope="everything"))


@pytest.mark.parametrize("content", ["not json", "{}", "[]"])
def test_another_file_is_refused(tmp_path, content):
    path = tmp_path / "report.json"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(ReportError, match="not a retrieval eval report"):
        load_cases(path)


def test_a_missing_file_is_refused(tmp_path):
    with pytest.raises(ReportError, match="cannot read"):
        load_cases(tmp_path / "missing.json")


def test_differences_are_described():
    assert difference([A, B], [A, B]) is None
    assert difference([A, B], [B, A]) == "same passages, another order"
    assert difference([A, B], [A, C]) == "missing ['b.md'], unexpected ['c.md']"
