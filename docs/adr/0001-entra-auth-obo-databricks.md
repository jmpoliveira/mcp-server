# ADR 0001: Entra ID authentication, On-Behalf-Of and Databricks for account-manager tools

Status: accepted (2026-11-29). Amended by [ADR 0002](0002-dynamic-view-for-account-manager-access.md):
the isolation moved from a row filter on the base table to a dynamic view. Amended by
[ADR 0003](0003-service-principal-trusted-subsystem.md): a second data access mode (`service`) for account
managers who are not Databricks users; the On-Behalf-Of exchange moved from the use cases into the
delegated reader adapter.

## Context

Until now the server exposed four mock tools for a support persona, without authentication. A new use
case needs a different persona: an **account manager** asks an agent (in Microsoft Teams) about their
customers, whose data lives in **Azure Databricks**. The hard requirement is that an account manager never
receives another account manager's customers.

Two spikes, outside this repository, settled the data side:

1. A Unity Catalog **row filter** on the customers table compares `current_user()` with an
   account-manager-to-customer mapping table. Account managers need no access to the mapping.
2. A token obtained **On-Behalf-Of** (OBO) the signed-in user, with Azure Databricks as audience, runs a
   SQL warehouse query **as that user**, so the row filter applies to them.

So the server does not decide which rows a user may see: it must carry the user's identity to Databricks,
and refuse to work without it.

## Decision

1. **`AUTH_MODE=none|entra`, default `none`.** `none` keeps today's behaviour (mock tools, no token), so the
   examples, the tests and the agent's evaluation datasets keep working. `entra` turns the server into an
   OAuth 2.1 **resource server** for Microsoft Entra ID and exposes only the account-manager tools
   (`list_my_customers`, `get_customer_details`). One server, two profiles, chosen at start-up.
2. **Token validation in our own `TokenVerifier`** (`src/infrastructure/auth/entra_token_verifier.py`),
   plugged into the MCP SDK (`token_verifier` + `AuthSettings`). It checks the signature against Entra's
   JWKS (PyJWT, keys cached), the issuer (v2 endpoint of one tenant), the audience (this server's app id),
   expiry, the tenant id, and that the token is **delegated** (`scp` present). Application-only tokens are
   refused: without a user there is no row filter to apply. The SDK's middleware then checks the required
   scope (`Customers.Read`), answers 401/403 with `WWW-Authenticate`, and publishes the Protected Resource
   Metadata (RFC 9728). `validate_token_resource` is off because the verifier checks `aud` itself.
3. **OBO is an application step behind a port.** Each use case first exchanges the caller's token
   (`TokenExchanger`) and then reads (`AccountCustomerReader`). The exchange is explicit in the application
   layer because it *is* the security design: a token is never passed through to another service. The MSAL
   adapter runs the blocking MSAL call in a worker thread and reuses MSAL's in-memory token cache.
4. **Databricks through the SQL Statement Execution API with `httpx`**, not `databricks-sql-connector`.
   The spike showed the connector is synchronous (a thread per call), first tries a token-federation
   exchange that fails with 400 when no federation policy exists (an extra request per connection),
   performs many session and polling requests that are hard to follow in traces, and warns about pyarrow.
   The REST API is one asynchronous request per statement, takes named parameters, and returns JSON. SQL
   text is fixed; the only identifier interpolated (the table name) is validated at start-up; values
   always travel as parameters.
5. **Tools never take a user or owner argument.** Identity comes only from the validated token. A
   customer id is accepted, because the row filter returns no row for another manager's customer; the
   tool then answers "not found", so it does not reveal that the customer exists.

## Consequences

- The isolation guarantee lives in Databricks; this server adds defence in depth (scope check, no
  identity arguments, input validation) and an audit trail (`oid`, `azp` and statement ids in the logs).
- With `AUTH_MODE=entra` every `/mcp` request needs a bearer token. `/health` stays open.
- A client secret is needed for OBO while the server runs outside Azure. In Azure it should be replaced by
  a managed identity with a federated credential on the app registration (no secret at all).
- The Protected Resource Metadata lists the short scope (`Customers.Read`) that the SDK compares with the
  token's `scp`; Entra clients request the full `api://<app-id>/Customers.Read`. Fine for clients that
  are configured explicitly (our agent); a discovery-driven client would need the full value.
- One `httpx.AsyncClient` per call: simple and stateless, without connection reuse. Revisit with a shared
  client and lifespan management if latency matters.
- New dependencies: `pyjwt[crypto]`, `msal`, `httpx` (already used by the MCP SDK).

## Alternatives considered

- **Service principal + `WHERE owner = <user>` in the server.** Simpler, but the service principal can
  read every customer, a bug leaks everything, and Databricks audits the service principal, not the user.
- **Token passthrough** (send the caller's token to Databricks). Forbidden by the MCP authorization
  specification, and the audience would be wrong anyway.
- **Databricks managed MCP servers** (Genie, Unity Catalog functions, DBSQL). Less code, but in preview,
  and Genie generates SQL dynamically, which makes a security demonstration less predictable.
- **A separate repository** for the account-manager server. Cleaner separation, but it would duplicate the
  logging, tracing and architecture this server already has.
