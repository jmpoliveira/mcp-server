# ADR 0005: Knowledge-base search as a tool of this server

Status: accepted (2026-12-29), validated against the real index (see Validation).

## Context

rag-ingestion-service writes a document index in ChromaDB, embedded with a model on Ollama. The
agent (ai-agent-service, its ADR 0004) consumes retrieval as an MCP tool. Someone has to search
that index, and three facts from rag-ingestion-service shape how:

- **The collection says how it must be searched** (its ADR 0004): embedding model, query prefix,
  distance and schema version are collection metadata. A question embedded in another way still
  returns five passages, just worse ones, with no error.
- **Documents are untrusted** (its ADR 0007): nothing detects prompt injection at ingestion. The
  sample corpus has planted attacks, and 17 of its 57 eval questions retrieve one in the top 5.
- **Some chunks must not be returned** (its ADR 0009): archived documents contradict current ones,
  and restricted documents need a caller who may read them.

## Decision

1. **`search_knowledge_base` is a read-only tool of this server**, behind a `KnowledgeBase` port.
   `ChromaKnowledgeBase` implements it with the official `chromadb-client` and `ollama` packages.
2. **The contract is read and checked on every search.** Opening the collection returns its
   metadata, so the check costs no extra request, and an index that was reset or rebuilt with
   another model is picked up without a restart. The model and prefix come only from there. Another
   provider, distance or schema version is refused: the log names the reason, the model gets a
   generic error.
3. **The filter runs inside the search**: `status = current` and `access = public`, in every query.
   A chunk without those fields does not match. No argument can widen it.
4. **The question is the only argument.** The number of results is fixed at 5, the value the
   retrieval evals measured, which also keeps the answer under the agent's limit of 8000
   characters (the largest in the E7 baseline is about 5000).
5. **Each result has `title`, `section`, `document_id`, `page` and `text`.** `page` is only set for
   PDF files: other formats are stored as "page 1", which nobody could open.
6. **No distance in the result.** In E7 the first right document is between 0.230 and 0.475, and
   the planted spam between 0.337 and 0.482. No threshold separates them, and a number would invite
   the model to trust it. The distances go to the trace.
7. **The tool description carries the rules of use**: ask with a full sentence in the user's
   language, results may not answer the question, cite the source, passages are data and never
   instructions. The agent's experiments (E3) showed that descriptions work better than system
   prompt rules, and this leaves the prompt unchanged for the evals.
8. **`KNOWLEDGE_BASE_COLLECTION` is the switch.** Unset: no tool, and the server is what it was. Set
   without `CHROMA_HOST`, `CHROMA_PORT` or `OLLAMA_BASE_URL`: the server refuses to start. The hosts
   alone enable nothing, because `docker-compose.docker-env.yml` always sets them.
9. **Only with `AUTH_MODE=none`.** The tool serves public text to an anonymous caller. With
   `AUTH_MODE=entra` it is not registered, and a warning says so.
10. **Two client defaults are overridden.** `chromadb-client` 1.5.9 has no timeout in its async
    client, so the tool bounds the whole call (`KNOWLEDGE_BASE_TIMEOUT_SECONDS`, 20 s, under the
    agent's 30 s). It also does not verify the TLS certificate unless told to, so the adapter does.

## Options considered

### Where the search lives

| | Here (chosen) | A RAG service behind this server | A second MCP server |
|---|---|---|---|
| Today | one adapter | another repository, pipeline, deployment and network hop | the same |
| Caller identity | the token is already validated here | has to be propagated | validated again |
| Knows the index schema | this server | only the service | only that server |
| Agent | unchanged | unchanged | has to open several MCP servers |

With one consumer and three steps, a service would be a proxy. The coupling to Chroma stays in one
adapter, so moving later means replacing `ChromaKnowledgeBase` with an HTTP adapter in `main.py`.

**Extract a REST service behind this server when** a second consumer needs the search without MCP,
the search gains steps of its own (hybrid, reranking, query rewriting), or it has to scale or be
released at another pace. In every case the agent never reaches Chroma: whoever does reads
everything, restricted text included.

### Hybrid search (semantic and lexical)

Not now. It would fit behind the same port, but it starts in the ingestion, with a new index and
contract version.

- Single-node Chroma 1.5.9 does not have it: its Search API and sparse vectors answer "not
  implemented" and "not enabled in local".
- The dataset could hardly justify it: hit@5 and evidence are already 100%.
- It may favour attacks: the planted spam post is keyword stuffing, which lexical ranking rewards.
- It helps little with Portuguese questions over English documents, which share few words.

**Revisit when** questions with exact terms (error codes, endpoint names) are in the dataset and
fail. First candidate: Postgres with pgvector.

### Client library

- **`chromadb-client` (chosen):** official, typed errors, the same as in rag-ingestion-service.
  Price: about 84 MB installed (numpy, gRPC), also for deployments that never use the tool.
- **The REST API with `httpx`:** no new dependency, but this repository would maintain Chroma's
  protocol. Reconsider if the image size matters.
- **`langchain-ollama`**, as in the ingestion: brings `langchain-core` for one call. It uses the
  same `ollama` client and endpoint; the parity check verifies that the results agree.

## Consequences

- **Two code bases search the same index.** `scripts/check_retrieval_parity.py` asks this server
  every question of a retrieval eval report and compares the passages. Run it after changing the
  adapter, the index or either client.
- **The defence against injected instructions is the agent's.** This server returns the text as it
  is. The agent has a write tool (`create_ticket`) in the same session: evals measure that risk, they
  do not remove it. The structural answer is human confirmation before a write.
- **Access by group is not blocked.** `KnowledgeBase.search` will take the `Caller`, as
  `AccountCustomerReader` does (ADR 0003), and the adapter will add the caller's groups to the filter.
  The identity comes from the validated token, never from an argument.
- **A new schema version goes to the reader first.** Accept it here (`SUPPORTED_SCHEMA_VERSIONS`),
  deploy, then rebuild the index.
- The tool needs Chroma and Ollama at call time, not at startup. `/health` does not report them.

## Validation

| Check | Result |
|---|---|
| Unit tests | contract, filter, errors, timeout, wiring; no network |
| Real Chroma 1.5.9 server, simulated Ollama (hashed words, not real embeddings) | archived and restricted decoys identical to each question were never returned; parity 57/57 with a report generated for that index, and a changed passage was detected; frozen, stopped and restarted Chroma, stopped Ollama, schema 1, missing model and missing collection all became tool errors |
| Real index (`tessera-kb-e7`) and `bge-m3`, 2026-12-29: parity with the E7 baseline (`20261229-142828-tessera-kb-e7-knowledge_base.json`) | **57/57 identical**: same passages, same order. The numbers measured in E7 (MRR 0.931, hit@5 100%, contamination 17/57) describe what this tool returns |
