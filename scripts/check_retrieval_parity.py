"""Check that search_knowledge_base finds what the retrieval evals of rag-ingestion-service found.

The two repositories search the same index with separate code. This script asks the running
server every question of an eval report and compares the passages with the saved ones: same
documents, same text, same order. A difference means that the numbers measured there do not
describe what the agent gets here.

The server must use the collection the report was made on, with the index unchanged since.

Usage:
    python scripts/check_retrieval_parity.py --url http://localhost:3000/mcp \\
        --report ../rag-ingestion-service/evals/baselines/<report>.json
"""

import argparse
import asyncio
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

TOOL = "search_knowledge_base"
# The scope this server always searches: a report made with another one cannot match.
SCOPE = "current, public"

Passage = tuple[str, str]  # document id, text


@dataclass(frozen=True, slots=True)
class Case:
    id: str
    question: str
    expected: list[Passage]


class ReportError(Exception):
    """The file is not a report this check can use."""


def load_cases(report: Path) -> tuple[str, list[Case]]:
    """Return the collection of the report and its cases."""
    try:
        data = json.loads(report.read_text(encoding="utf-8"))
        meta = data["meta"]
        collection, scope = str(meta["collection"]), meta.get("scope")
        cases = [
            Case(
                id=record["case_id"],
                question=record["question"],
                expected=[(hit["document_id"], hit["text"]) for hit in record["hits"]],
            )
            for record in data["records"]
        ]
    except OSError as err:
        raise ReportError(f"cannot read {report}: {err.strerror}") from err
    except (ValueError, KeyError, TypeError) as err:
        raise ReportError(f"{report} is not a retrieval eval report") from err
    if scope != SCOPE:
        raise ReportError(f"the report searched {scope!r}, this server searches {SCOPE!r}")
    if not cases:
        raise ReportError(f"{report} has no cases")
    return collection, cases


def difference(expected: list[Passage], found: list[Passage]) -> str | None:
    """Describe how two results differ, or None when they are the same."""
    if expected == found:
        return None
    if sorted(expected) == sorted(found):
        return "same passages, another order"
    missing = [document for document, text in expected if (document, text) not in found]
    extra = [document for document, text in found if (document, text) not in expected]
    return f"missing {missing}, unexpected {extra}"


def passages_of(content: dict[str, Any] | None) -> list[Passage]:
    results = (content or {}).get("results", [])
    return [(item["document_id"], item["text"]) for item in results]


async def check(url: str, cases: list[Case]) -> int:
    """Ask every question and print the differences. Returns how many there are."""
    different = 0
    async with streamable_http_client(url) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = {tool.name for tool in (await session.list_tools()).tools}
            if TOOL not in tools:
                raise SystemExit(f"{TOOL} is not on this server: set KNOWLEDGE_BASE_COLLECTION")
            for case in cases:
                result = await session.call_tool(TOOL, {"query": case.question})
                if result.isError:
                    raise SystemExit(f"{case.id}: the tool failed, see the server log")
                problem = difference(case.expected, passages_of(result.structuredContent))
                if problem is not None:
                    different += 1
                    print(f"DIFFERENT {case.id}: {problem}")
    return different


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--url", required=True, help="MCP endpoint, e.g. http://localhost:3000/mcp")
    parser.add_argument("--report", required=True, type=Path, help="eval report (JSON)")
    args = parser.parse_args()

    try:
        collection, cases = load_cases(args.report)
    except ReportError as err:
        raise SystemExit(str(err)) from err
    print(f"{len(cases)} questions, report made on collection {collection}")
    different = asyncio.run(check(args.url, cases))
    print(f"{len(cases) - different}/{len(cases)} identical")
    raise SystemExit(1 if different else 0)


if __name__ == "__main__":
    main()
