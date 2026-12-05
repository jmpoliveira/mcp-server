# The tokens of `AUTH_MODE=entra`, claim by claim

This server sits in the middle of a chain of Microsoft Entra ID access tokens. It **receives** one
(T2) and **creates** another (T3) On-Behalf-Of the same user. The design is in
[ADR 0001](adr/0001-entra-auth-obo-databricks.md); this page shows what the tokens look like.

```
client (agent) ──T2──► this server ──OBO──► Entra ID ──T3──► this server ──T3──► Azure Databricks
```

This is the default `DATA_ACCESS_MODE=delegated`. With `DATA_ACCESS_MODE=service`
([ADR 0003](adr/0003-service-principal-trusted-subsystem.md)) there is **no T3**: T2 is validated the
same way, its `oid` becomes the filter of every query, and this server calls Databricks with a token of
its own service principal (managed identity), which represents no user.

The examples are **decoded payloads with placeholder values**. Real ids (tenant, users, apps) are
not secrets, but they identify an organisation and its people, so they stay out of a public
repository. A token is three base64url parts, `header.payload.signature`; only the payload is shown.

## Placeholders

| Placeholder | Meaning |
|---|---|
| `<tenant-id>` | The Entra tenant (directory) |
| `<server-app-id>` | This server's app registration (`ENTRA_CLIENT_ID`) |
| `<client-app-id>` | The calling application (the agent, or the test client) |
| `<user-oid>` | The signed-in user's object id |
| `am1@contoso.example` | The signed-in user's sign-in name |
| `2ff814a6-3304-4ab8-85cb-cd0e6f879c1d` | Azure Databricks, a Microsoft first-party application (the same in every tenant) |

## T2: the token this server receives

Requested by the client for `api://<server-app-id>/Customers.Read`. It is a **v2** token because
this server's app registration sets `requestedAccessTokenVersion: 2`.

```json
{
  "aud": "<server-app-id>",
  "iss": "https://login.microsoftonline.com/<tenant-id>/v2.0",
  "iat": 1764835200,
  "nbf": 1764835200,
  "exp": 1764839100,
  "azp": "<client-app-id>",
  "name": "Account Manager 1",
  "oid": "<user-oid>",
  "preferred_username": "am1@contoso.example",
  "scp": "Customers.Read",
  "sub": "<pairwise subject>",
  "tid": "<tenant-id>",
  "ver": "2.0"
}
```

| Claim | Meaning | What this server does with it |
|---|---|---|
| `aud` | Audience: the API the token is for. In v2 tokens, the app id (GUID), not the `api://` URI | **Must equal** `ENTRA_CLIENT_ID`. A token for any other API is rejected (401) |
| `iss` | Issuer: who signed it (the tenant's v2 endpoint) | **Must equal** `https://login.microsoftonline.com/<tenant-id>/v2.0` |
| `iat`, `nbf`, `exp` | Issued at, not before, expires (Unix seconds); usually about an hour of validity | **Checked**, with 60 s tolerance for clock skew; expired → 401 |
| `azp` | Authorized party: the client application that asked for the token | Logged (`azp`) for auditing: *which app* called |
| `oid` | The user's immutable object id in the tenant | Logged (`oid`) for auditing: *which user* called. Never used to filter data |
| `preferred_username` | The sign-in name, for display | Not used: it can change and is not meant for authorization |
| `scp` | Delegated scopes, space-separated: what the app may do **on behalf of the user** | **Required**: no `scp` = application-only token, rejected. The SDK then requires `Customers.Read` (403 without it) |
| `sub` | Subject, unique per user **and** per application | Not used (`oid` is the stable cross-app id) |
| `tid` | Tenant id | **Must equal** `ENTRA_TENANT_ID` |
| `ver` | Token version | Informational: the issuer check already pins v2 |

Not in the payload but checked: the **signature** (RS256 only), against the public keys published at
`https://login.microsoftonline.com/<tenant-id>/discovery/v2.0/keys`. The header's `kid` says which key.

An **application-only** token (client credentials, no user) has `roles` instead of `scp`:

```json
{ "aud": "<server-app-id>", "azp": "<client-app-id>", "roles": ["Customers.Read.All"], "...": "..." }
```

This server refuses it: without a user there is no `current_user()` in Databricks, so nothing
could scope the data.

## T3: the token this server creates (On-Behalf-Of)

This server sends T2 to Entra ID as the *assertion* of an On-Behalf-Of request, authenticated with its
own credentials, asking for `2ff814a6-3304-4ab8-85cb-cd0e6f879c1d/user_impersonation`. Entra returns a
token **for the same user**, now for Azure Databricks. It is a **v1** token, because the version is
chosen by the resource (Databricks), not by us; that is why some names differ from T2.

```json
{
  "aud": "2ff814a6-3304-4ab8-85cb-cd0e6f879c1d",
  "iss": "https://sts.windows.net/<tenant-id>/",
  "iat": 1764835201,
  "nbf": 1764835201,
  "exp": 1764839400,
  "appid": "<server-app-id>",
  "name": "Account Manager 1",
  "oid": "<user-oid>",
  "scp": "user_impersonation",
  "tid": "<tenant-id>",
  "unique_name": "am1@contoso.example",
  "upn": "am1@contoso.example",
  "ver": "1.0"
}
```

| Claim | Meaning | Why it matters |
|---|---|---|
| `aud` | Azure Databricks | The only API that accepts it. Useless anywhere else, including this server |
| `iss` | The tenant's **v1** issuer (`sts.windows.net`) | Same tenant, different endpoint format |
| `appid` | v1 name for `azp`: the application that obtained the token | **This server**, not the agent: Entra records who did the exchange |
| `oid` | The same user as in T2 | Proof that OBO kept the user: same `oid` on both sides |
| `scp` | `user_impersonation` | Databricks may act as the user, nothing more |
| `upn` | The user principal name | Databricks maps it to its user; it becomes `current_user()`, which the dynamic view compares with the mapping (ADR 0002) |

This server never reads T3: it passes it to Databricks as `Authorization: Bearer ...` and Databricks
validates it.

## Side by side

| | T2 (received) | T3 (created) |
|---|---|---|
| Audience | this server | Azure Databricks |
| Version | 2.0 | 1.0 |
| Caller application | `azp` = agent | `appid` = this server |
| User | `oid` = U | `oid` = U (same) |
| User name claim | `preferred_username` | `upn` |
| Scope | `Customers.Read` | `user_impersonation` |
| Obtained by | the agent (or test client), from the user's sign-in | this server, On-Behalf-Of T2 |

Why two tokens instead of forwarding T2: each token is usable only by its audience. A leaked T3
cannot call this server, and T2 cannot query Databricks. Forwarding ("token passthrough") is
forbidden by the MCP authorization specification.

## Inspecting your own tokens

- `scripts/call_as_account_manager.py` never prints tokens. To look at claims while developing,
  decode the payload locally (base64url of the middle part) or use a client-side decoder such as
  [jwt.ms](https://jwt.ms). Never paste tokens into chats, tickets or third-party sites, and never
  commit them: a valid token is a credential until it expires.
- The server logs only `oid`, `azp` and the scopes of accepted tokens, and the reason (exception type)
  of rejected ones.
- Optional claims (`name`, `ipaddr`, `aio`, `uti`, ...) vary with tenant configuration; the claims
  this server relies on are the ones marked **must** or **required** above.
