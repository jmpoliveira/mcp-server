# mcp-server

[![CI](https://github.com/jmpoliveira/mcp-server/actions/workflows/ci.yml/badge.svg)](https://github.com/jmpoliveira/mcp-server/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue)

A generic [Model Context Protocol](https://modelcontextprotocol.io) server over **streamable HTTP**, built with Python and the official MCP SDK. It ships with four mock tools (customers and support tickets) and a layered structure so the mocks can be replaced by real systems without touching the tools.

With `AUTH_MODE=entra` it becomes an OAuth resource server for **Microsoft Entra ID** with account-manager tools over **Azure Databricks**: either each call runs as the signed-in user (On-Behalf-Of) and a Unity Catalog dynamic view decides which customers they see, or the server queries as its own service principal and filters by the caller's identity, for account managers who are not Databricks users (see [Authentication and Databricks](#authentication-and-databricks-auth_modeentra)).

![One trace in Jaeger: agent.run -> tools/list -> tools/call](docs/mcp-server-card.png)

A single trace from the simulated agent to the MCP server, in Jaeger.

## Quick start

```bash
cp .env.example .env     # set MCP_HOST and MCP_PORT
make install
make run                 # http://127.0.0.1:3000/mcp
```

Run `make help` for every command (`test`, `lint`, `typecheck`, `check`, `docker-up`).

## Tools

| Tool | Type | Description |
|------|------|-------------|
| `search_customers` | read-only | Search customers by id, name, email or company |
| `get_ticket_info` | read-only | Get a ticket by id (e.g. `T-1001`) |
| `search_tickets` | read-only | List a customer's tickets, newest first, optionally by status |
| `create_ticket` | write | Create a ticket for an existing customer |

These four are the default profile (`AUTH_MODE=none`). With `KNOWLEDGE_BASE_COLLECTION` set, it also has:

| Tool | Type | Description |
|------|------|-------------|
| `search_knowledge_base` | read-only | The 5 passages of the document index closest to a question, with what is needed to cite them (see [Knowledge base](#knowledge-base-search_knowledge_base)) |

With `AUTH_MODE=entra` the server exposes only:

| Tool | Type | Description |
|------|------|-------------|
| `list_my_customers` | read-only | The signed-in account manager's customers (from Databricks) |
| `get_customer_details` | read-only | One of them by id; another manager's customer is "not found" |

Mock data lives in `src/infrastructure/persistence/mock_data.py` (customers `C-001`..`C-004`, tickets `T-1001`..`T-1003`). Tickets created at runtime are kept in memory and lost on restart.

## Architecture

Clean Architecture with four layers. Dependencies only point inwards.

```
main.py                              composition root: the only place that knows every layer
config/settings.py                   environment configuration (pydantic-settings)
src/
  domain/                            enterprise rules, pure Python
    entities/                          Customer, Ticket
    value_objects/                     TicketId, TicketPriority, TicketStatus
    errors.py
  application/                       use cases and the ports they need
    ports/                             CustomerRepository, TicketRepository (protocols)
    dto/                               output models returned by use cases
    use_cases/                         SearchCustomers, GetTicketInfo, SearchTickets, CreateTicket
  infrastructure/                    adapters implementing the ports
    knowledge_base/                    Chroma + Ollama search over an existing index
    persistence/                       in-memory repositories and mock data
    logging/                           structured logging (queue, JSON formatter, filters)
    telemetry.py                       OpenTelemetry tracer setup (OTLP/HTTP)
  interface/                         delivery mechanism
    mcp/                               FastMCP server and tool definitions
tests/                               mirrors src/, plus architecture/ rule checks
```

```
interface ----> application ----> domain
infrastructure -> application ----> domain
```

- `domain` imports nothing from the project or from any framework.
- `application` knows only `domain` and its own ports. Use cases return DTOs, so the MCP layer never touches entities.
- `infrastructure` and `interface` depend on `application` but never on each other.
- `tests/architecture/test_dependency_rule.py` fails the build if an import breaks these rules.

To use a real backend, write adapters that satisfy the two ports in `src/application/ports/` and swap them in `main.py`. Use cases and tools stay unchanged.

The server is stateless (`stateless_http=True`), so it can run as several replicas behind a load balancer. The in-memory repositories are the only state, which is why they only suit mocks.

## Configuration

Copy `.env.example` to `.env`. `MCP_HOST` and `MCP_PORT` are required; the server refuses to start without them.

## Run locally

```bash
pip install -e ".[dev]"
MCP_HOST=127.0.0.1 MCP_PORT=3000 python main.py
```

- MCP endpoint: `http://127.0.0.1:3000/mcp`
- Health check: `http://127.0.0.1:3000/health`

## Run with Docker

```bash
docker compose up --build
```

The endpoint is published at `http://localhost:3000/mcp`.

## Test

```bash
make test      # pytest
make check     # ruff + pyright + pytest, the same as CI
```

## Logging

Logging is configured in one place: `config/settings.py` (environment variables) plus `config/logging.json` (static structure). The code lives in `src/infrastructure/logging/`.

### Behaviour by environment

`APP_ENV` selects a profile. Any explicit `LOG_*` variable overrides the profile.

| | `local` | `development` | `production` (default) |
|---|---|---|---|
| Level | `DEBUG` | `DEBUG` | `INFO` |
| Terminal format | readable line | JSON | JSON |
| JSONL file | `logs/mcp-server.log.jsonl` | off | off |

Precedence: explicit `LOG_*` variable > `APP_ENV` profile > built-in default. `production` is the default on purpose, so a forgotten `APP_ENV` never turns debug logging or log files on.

| Variable | Meaning |
|---|---|
| `APP_ENV` | `local`, `development` or `production` |
| `LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `LOG_FORMAT` | `console` or `json` (terminal output only; the file is always JSON) |
| `LOG_FILE_ENABLED` | `true`/`false`, overrides the profile |
| `LOG_FILE` | path of the JSONL file (rotates at 10 MB, 10 backups) |
| `LOG_ACCESS` | `true` to log one line per HTTP request (uvicorn access log) |
| `LOG_MAX_MESSAGE_CHARS` | cap for the message and exception message (200-12000, default 4000) |
| `LOG_MAX_STACKTRACE_CHARS` | cap for the stacktrace (200-12000, default 6000) |
| `LOG_QUEUE_SIZE` | size of the in-memory log queue (minimum 100, default 10000) |
| `SERVICE_VERSION` | value of the `version` field |
| `MCP_SERVER_NAME` | name the MCP server reports to clients (default `mcp-server`) |
| `OTEL_SERVICE_NAME` | value of the `service` field and the tracing service name (default `mcp-server`) |

### JSON schema

One object per line, UTC timestamps:

```json
{"timestamp": "2026-11-04T10:00:00.123+00:00", "level": "INFO", "message": "Tool get_ticket_info called",
 "logger": "src.interface.mcp.tools.ticket_tools", "service": "mcp-server", "env": "production", "version": "0.1.0",
 "trace_id": "0af7651916cd43dd8448eb211c80319c", "span_id": "b7ad6b7169203331",
 "module": "ticket_tools", "function": "get_ticket_info_tool", "line": 34}
```

Fields passed with `extra={...}` are added at the end. Errors add `exc_type`, `exc_message` and `stacktrace`. `trace_id` and `span_id` are `null` outside a span. Message and stacktrace are capped; with the default caps a line stays below the 16 KiB at which Docker splits log lines (fields added with `extra` are not capped).

### Design notes

- Records go through a bounded queue to a listener thread, so logging never blocks a request. If the queue fills up, records are dropped and counted.
- Values passed through `extra` whose name looks sensitive (`password`, `token`, `authorization`, `*_secret`, ...) are replaced by `***`. Secrets written into the message text cannot be detected: never log them.
- Everything, uvicorn included, goes through the same pipeline, so stdout contains only JSON in `development` and `production`.
- In containers, collect stdout. The file is meant for local runs.

## Examples

`examples/` has ready-to-run JSON-RPC requests, the matching responses, and an `.http` file for the VS Code REST Client. See `examples/README.md`.

## Observability (OpenTelemetry)

Tracing is off by default. To enable it, set `OTEL_ENABLED=true` and `OTEL_EXPORTER_OTLP_ENDPOINT` (base URL, for example `http://localhost:4318`). Spans are exported over OTLP/HTTP, and every log line carries `trace_id` and `span_id`.

The caller sends its W3C trace context inside the MCP request `_meta` (`traceparent`, optionally `tracestate` and `baggage`). Each tool call becomes a `tools/call <name>` SERVER span, and each tool listing a `tools/list` SERVER span, both continuing that trace, so discovery and execution appear in the same flow. With `AUTH_MODE=entra` the account-manager tools add CLIENT child spans: `entra.service_token` (service mode: credential kind, token from cache or identity provider, error code; never the token) and `databricks.sql.statement` (`databricks.statement_id`, rows returned). Header propagation is deliberately not used: the MCP client sends all requests from a task created when the connection opens, so a header would attach every call to the same parent.

**Client note:** the Python MCP SDK's `call_tool` lists tools by itself (without `_meta`) the first time a tool is called in a session, which creates a separate, orphan `tools/list` trace. Avoid it by listing tools explicitly right after `initialize()`, inside a span, passing the context: `session.list_tools(params=PaginatedRequestParams(_meta=PaginatedRequestParams.Meta.model_validate(meta)))`. See `scripts/simulate_agent.py`.

`docker compose up --build` also starts Jaeger. If you already run Jaeger in a shared setup (for example a `docker-env` project on the network `docker-env-net`), use `docker compose -f docker-compose.docker-env.yml up --build` instead (it reads `.env`, and docker-env must be running first so the external network exists), and do not run both: they would compete for port 4318. Open http://localhost:16686 and look for the `mcp-server` service.

### Troubleshooting: no traces in Jaeger, `trace_id` is `null`

Look at the startup log first:

| Startup line | Meaning |
|---|---|
| `Tracing is disabled` | `OTEL_ENABLED` is not `true`. Nothing is exported. `trace_id`/`span_id` are `null`, unless the request carries a `traceparent` in `_meta`: then logs show the caller's ids. |
| `Tracing enabled (... exporter=http://.../v1/traces)` | Tracing works. Logs inside a tool call carry ids. Startup and access logs are outside any span, so `null` there is normal. |
| `WARNING ... Transient error ... retrying` | The exporter cannot reach the endpoint: wrong host/port, or Jaeger is not listening there. |

Endpoint by setup: `http://localhost:4318` when the server runs on your machine and Jaeger in compose; `http://jaeger:4318` when both run in compose. In Jaeger's UI pick the service `mcp-server` (the value of `OTEL_SERVICE_NAME`) and widen the time range. Spans are sent in batches every 5 seconds.

### Testing without the agent

1. With a `curl` request carrying a `traceparent` in `_meta`:

```bash
curl -s -X POST http://localhost:3000/mcp \
  -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"get_ticket_info","arguments":{"ticket_id":"T-1001"},"_meta":{"traceparent":"00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"}}}'
```

The server log shows `"trace_id": "0af7651916cd43dd8448eb211c80319c"` in JSON format, or `[0af76519]` in the console format (`APP_ENV=local`). In Jaeger, search for that trace id; its span shows a missing parent because the caller span was never exported.

2. With the agent simulator, which produces a complete `agent -> mcp-server` trace:

```bash
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318 \
  python scripts/simulate_agent.py --url http://localhost:3000/mcp
```

## Knowledge base (`search_knowledge_base`)

Searches the index that [rag-ingestion-service](https://github.com/jmpoliveira/rag-ingestion-service) writes in
ChromaDB. Design and trade-offs: [ADR 0005](docs/adr/0005-search-knowledge-base.md).

```
question ──► read the collection, check its contract ──► embed with the collection's model (Ollama)
         ──► search in Chroma WHERE status = current AND access = public ──► 5 passages
```

Set `KNOWLEDGE_BASE_COLLECTION`, `CHROMA_HOST`, `CHROMA_PORT` and `OLLAMA_BASE_URL` (see `.env.example`).
Without the collection the tool does not exist. The embedding model is not a setting: it is read from the
collection, which must have contract schema version 2.

- It always returns the closest passages, even when none answers the question.
- Passages are untrusted text. This server does not detect prompt injection: the client must treat them as data.
- Only with `AUTH_MODE=none`, and only public, current documents.
- The trace has two CLIENT spans, `embeddings <model>` and `query <collection>`, with counts and distances but
  never the question or the passages.

To check that this server finds the same passages as the retrieval evals of rag-ingestion-service, with the server
running on the collection of the report:

```bash
python scripts/check_retrieval_parity.py --url http://localhost:3000/mcp \
  --report ../rag-ingestion-service/evals/baselines/<report>.json
```

## Authentication and Databricks (`AUTH_MODE=entra`)

Design and trade-offs: [ADR 0001](docs/adr/0001-entra-auth-obo-databricks.md) (authentication,
On-Behalf-Of, Databricks API), [ADR 0002](docs/adr/0002-dynamic-view-for-account-manager-access.md)
(dynamic view instead of a table row filter) and
[ADR 0003](docs/adr/0003-service-principal-trusted-subsystem.md) (account managers outside Databricks:
this server as a trusted subsystem). The tokens involved, claim by claim: [docs/tokens.md](docs/tokens.md).

Two data access modes (`DATA_ACCESS_MODE`), same inbound authentication and same tools:

```
client ──Bearer T2 (aud: this server)──► /mcp ── EntraTokenVerifier ── SDK scope check (401/403)
  tool ── Caller (oid from the validated T2) ──► AccountCustomerReader

delegated (default): account managers are Databricks users
  ── On-Behalf-Of ──► T3 (aud: Azure Databricks), same user
  ── Statement Execution API (Bearer T3) ──► SQL warehouse ── dynamic view (current_user())

service: account managers are NOT Databricks users
  ── managed identity / client credentials ──► token of this server's service principal
  ── Statement Execution API ──► SQL warehouse ── serving view WHERE am_oid = :am_oid
```

- **Token validation:** RS256 signature against the tenant's JWKS, issuer, audience (this server's app
  id), expiry, tenant and a delegated scope. Application-only tokens are refused. The SDK checks the
  required scope and publishes the protected resource metadata at
  `/.well-known/oauth-protected-resource/mcp`. `/health` needs no token.
- **No passthrough:** the caller's token is exchanged On-Behalf-Of for a Databricks token of the same
  user; it is never forwarded.
- **Isolation lives in Databricks:** the SQL has no owner condition; a dynamic view in a serving
  schema evaluates `current_user()`, and account managers have no grant on the base table
  ([ADR 0002](docs/adr/0002-dynamic-view-for-account-manager-access.md): why not a row filter).
  Tools take no user or owner argument; a customer of another manager is "not found".
- **Service mode (ADR 0003):** the isolation moves into this server. Every statement of
  `ServicePrincipalDatabricksCustomerReader` filters by the caller's Entra object id, bound as a named
  parameter and taken only from the validated token. The service principal can read only the serving
  view; account managers have no Databricks identity. The service identity is a managed identity on
  Azure Container Apps, the same identity through workload identity on AKS (the projected service
  account token is the client assertion), or an app registration with a client secret for local
  development (never a person's account).
- **Prerequisites (delegated mode):** two Entra app registrations (this server: exposes `Customers.Read`, delegated
  `Azure Databricks/user_impersonation`, admin consent, a client secret; a client that requests
  `api://<server-app-id>/Customers.Read`), and a Databricks workspace where the users exist, with the
  dynamic view granted to them and `Can use` on the SQL warehouse.

Configuration (see `.env.example`): `AUTH_MODE=entra`, `ENTRA_TENANT_ID`, `ENTRA_CLIENT_ID`,
`MCP_PUBLIC_URL`, `DATABRICKS_HOST`, `DATABRICKS_WAREHOUSE_ID` (required), `ENTRA_CLIENT_SECRET`
(required in delegated mode), `DATA_ACCESS_MODE` (`delegated` or `service`), and
`DATABRICKS_CUSTOMERS_TABLE`, `DATABRICKS_SERVICE_RELATION`, `DATABRICKS_SERVICE_CLIENT_ID`,
`DATABRICKS_SERVICE_CLIENT_SECRET`, `DATABRICKS_STATEMENT_TIMEOUT_SECONDS`, `ENTRA_REQUIRED_SCOPE`,
`ENTRA_TOKEN_TIMEOUT_SECONDS`, `MCP_TOOL_TIMEOUT_SECONDS` (optional). The server refuses to start in
this mode if a required value is missing.

Every external call is bounded, so a silent dependency becomes a tool error instead of a hanging
client: token requests (`ENTRA_TOKEN_TIMEOUT_SECONDS`, default 10 s: an HTTP timeout on each request
and a limit on the whole acquisition), Databricks statements (`wait_timeout` plus a 10 s HTTP margin),
and the whole tool call (`MCP_TOOL_TIMEOUT_SECONDS`, default 60 s).

End-to-end check as a user (opens the browser to sign in; the token is never printed):

```bash
ENTRA_TENANT_ID=<tenant> TEST_CLIENT_ID=<client app id> MCP_SCOPE=api://<server app id>/Customers.Read \
  python scripts/call_as_account_manager.py --login-hint <user> --check C-001 C-004
```

## Security notes

**Limitations of this demo:** with the default `AUTH_MODE=none` there is no authentication or authorization, state is in memory and data is mock. `search_knowledge_base` serves every public document of the index to any caller, and its passages may contain prompt injection. Do not expose that mode publicly: put it behind an MCP gateway or reverse proxy that handles authentication and authorization. Tool inputs are validated in the domain (value objects and entities) and in the use cases, and `create_ticket` is annotated as a write tool so clients can ask for confirmation.

## License

[MIT](LICENSE)