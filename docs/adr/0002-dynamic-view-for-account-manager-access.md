# ADR 0002: A dynamic view, not a table row filter, for account-manager access

Status: accepted (2026-12-02). Amends [ADR 0001](0001-entra-auth-obo-databricks.md): the isolation
still lives in Databricks and still depends on the caller's identity, but it moves from a row filter on
the base table to a dynamic view that only account managers query.

## Context

ADR 0001 made Databricks, not this server, decide which customers an account manager sees. The first
implementation used a Unity Catalog **row filter** bound to the base table `crm.gold.customers`:

```sql
CREATE FUNCTION crm.security.am_row_filter(p_customer_id STRING) RETURNS BOOLEAN
RETURN is_account_group_member('crm-sales-leadership')
    OR EXISTS (SELECT 1 FROM crm.security.am_customer_map AS m
               WHERE m.customer_id = p_customer_id AND m.am_upn = lower(current_user()));
ALTER TABLE crm.gold.customers SET ROW FILTER crm.security.am_row_filter ON (customer_id);
```

It worked (validated live with two account managers), but a row filter is a property of the **table**,
so it applies to **every reader of that table**, not only to account managers:

- **Everyone is filtered, the owner included.** After the filter was applied, the workspace admin who
  owns the table saw 0 rows, because they own no customers. ETL jobs, BI reports and data scientists
  reading the same `gold` table would see 0 rows or a partial view unless explicitly exempted.
- **Features are restricted on filtered tables.** Delta Sharing providers cannot share tables with
  row filters or column masks. On dedicated compute, Databricks Runtime 16.2 and below cannot write to
  or refresh such tables; from 16.3, writes are limited to `MERGE INTO`, Delta merge and append. With
  ABAC policies, time travel and clones fail unless the principal is exempt, and pipelines that refresh
  materialized views or streaming tables must run as an exempt identity.
- **Every query pays the policy cost.** A filter or mask introduces a `SecureView` barrier: only simple
  predicates (equality, ranges) are pushed into the scan, and predicates with function calls on
  partition or clustering columns can force full scans. The cost comes from the presence of the policy,
  not from how many rows it removes, so unrelated workloads pay it too.

In a data platform, a `gold` table is usually shared by many consumers. Account managers are one of
them. The question is how to isolate their access **without changing the table for everyone else**.

## Options considered

### A. Keep the table row filter and add exception groups

Add the identities that must see everything (ETL service principals, BI service accounts) to a group
such as `crm-full-access`, and short-circuit the filter for it (`is_account_group_member(...) OR ...`).
Our filter already does this for `crm-sales-leadership`.

- For: secure by default. Every path to the table (notebooks, Genie, a future tool, a new BI report) is
  filtered unless someone is deliberately exempted. The table name does not change.
- Against: every new process that needs the whole table requires a change to a security policy. The
  feature restrictions and the `SecureView` barrier remain for non-exempt readers. Exemptions are easy
  to forget until a pipeline silently processes partial data.

### B. ABAC policy with `EXCEPT`

Attach a row-filter policy at catalog or schema level, matched by governed tags, with
`TO account users EXCEPT <etl service principal>`. Exempt principals are not evaluated at all, so they
get time travel, sharing and full optimisation.

- For: the modern, centrally managed form of option A; scales to many tables with consistent rules; the
  exemption is explicit in the policy.
- Against: the same "filtered by default for everyone" model as A, with governed tags to design and
  maintain. Worth it when the same rule must cover many tables, not for one table and one audience.

### C. A dynamic view in a serving schema (chosen)

A view whose `WHERE` uses `current_user()` and `is_account_group_member()`, which are evaluated for
the user querying the view. The base tables are read with the **view owner's** privileges, so account
managers need no grant on the base table or on the mapping. Databricks documents dynamic views for
exactly this: exposing a curated version of the data to users who do not have access to the
underlying tables.

- For: the base table is untouched, so ETL, BI, sharing, time travel, clones and writes behave as
  before. Dynamic views support query optimisation and predicate pushdown fully, so they can perform
  better than row filters. The view is a product for one audience: it exposes only the columns account
  managers need, so internal columns can be added to `gold` without reaching the agent.
- Against: security now depends on **grant discipline**. The table filter protected every path; the
  view protects only the path through the view. If someone grants `SELECT` on `crm.gold.customers`
  to a broad group (for example `account users`), account managers can bypass the view. The relation
  also has a different name, which clients must use.

### D. A filtered copy per account manager (materialized tables or views)

- Rejected: duplicated data, refresh lag, and one object per manager to secure and maintain.

## Decision

1. **Account managers read `crm.am_serving.my_customers`**, a dynamic view in a schema that holds only
   views for this audience:

   ```sql
   CREATE OR REPLACE VIEW crm.am_serving.my_customers AS
   SELECT c.customer_id, c.name, c.segment, c.country, c.annual_revenue_eur
   FROM crm.gold.customers AS c
   WHERE is_account_group_member('crm-sales-leadership')
      OR EXISTS (SELECT 1 FROM crm.security.am_customer_map AS m
                 WHERE m.customer_id = c.customer_id
                   AND m.am_upn = lower(current_user()));
   ```

   The alias (`c.`) makes the correlation explicit; the row-filter version needed a `p_` parameter
   prefix because an unqualified `customer_id` inside the subquery resolved to the mapping's column.
2. **Grants:** `crm-account-managers` gets `USE CATALOG crm`, `USE SCHEMA crm.am_serving` and
   `SELECT` on the view, and **nothing** on `crm.gold` or `crm.security`.
3. **The base table has no row filter.** Its access is managed with ordinary grants for the teams and
   service principals that own and consume it.
4. **Every object is owned by a group, never a person.** The catalog, schemas, tables, mapping,
   function and the view belong to the Entra group `crm-data-owners`: the view owner's privileges are
   what read the base tables, and people leave. A separate group, `databricks-metastore-admins`, is the
   metastore admin (needed to transfer objects one does not own; an automatically created metastore
   has no metastore admin until an account admin assigns one).
5. **This server does not change**, apart from configuration: `DATABRICKS_CUSTOMERS_TABLE` (a validated
   `catalog.schema.name`, table or view) now defaults to `crm.am_serving.my_customers`. The SQL stays
   fixed and parameterised, with no owner condition; the tools, use cases and ports are unchanged.

### Migration order

The order is part of the decision, because a wrong order opens a window in which account managers can
read every customer:

1. Create the schema and the view, and grant them to `crm-account-managers` (new path available).
2. Revoke `SELECT` on `crm.gold.customers` and `USE SCHEMA` on `crm.gold` (old path closed).
3. Only then drop the row filter from the base table.

Rollback in the reverse, equally safe order: set the row filter again first, then restore the grants.
The filter function is kept until the view is accepted. Scripts: `05_dynamic_view.sql` and
`06_verify_view_as_account_manager.sql` in the PoC project.

## Consequences

- Other workloads read `crm.gold.customers` unfiltered and without the policy barrier.
- **Guardrails that replace "filtered by default":**
  - Grant the base table only to named groups and service principals, never to `account users` or to
    any group that contains account managers.
  - Check it automatically: a scheduled `SHOW GRANTS ON TABLE crm.gold.customers` (or a query on
    `system.information_schema.table_privileges`) that fails if `crm-account-managers` or
    `account users` appear.
  - Keep `crm.am_serving` free of tables: everything in it is a view meant for account managers.
- The `EXISTS` lookup on the mapping still runs per query; keep the mapping small and clustered by
  `am_upn` so it stays a broadcast join.
- A new direct path to the base data (a notebook, Genie space or another tool) is **not** protected by
  the view. New account-manager features must use views in `crm.am_serving`.
- Defence in depth from ADR 0001 is unchanged: delegated tokens only, OBO, no identity argument in the
  tools, "not found" for another manager's customer.

### When to revisit

- The same per-user rule must cover many tables → ABAC policies (option B), managed centrally.
- Many people need direct, ad hoc access to the base table and must be filtered whatever tool they
  use → a filter on the table again (A or B), with explicit exemptions for pipelines.
- Data must be shared outside the workspace with the same isolation → views are also the supported
  way to share filtered data.

### Ownership incident (why decision 4 exists)

During the migration the objects could not be changed: they had been created by a personal account
that could no longer sign in to the workspace, so nobody owned them in practice. Recreating them
would only have moved the problem to another person. The fix was the production pattern: assign a
group as metastore admin, then transfer every object to `crm-data-owners` (step 0 of the migration
script). Members now come and go in Entra ID without touching the data.

## Validation (2026-12-03, live)

- Migration as the admin: every object owned by `crm-data-owners`; base table back to 7 rows for the
  admin; the view returns 0 rows for the admin, who owns no customers; account managers appear only
  in the grants of `crm.am_serving`.
- SQL editor (`06_verify_view_as_account_manager.sql`), as each account manager:

  | Check | am1 | am2 |
  |---|---|---|
  | Customers through the view | C-001, C-002, C-003 | C-004, C-005, C-006 |
  | Another manager's customer | 0 rows | 0 rows |
  | `crm.gold.customers` | `INSUFFICIENT_PERMISSIONS` | `INSUFFICIENT_PERMISSIONS` |
  | `crm.security.am_customer_map` | `INSUFFICIENT_PERMISSIONS` | `INSUFFICIENT_PERMISSIONS` |

- End to end with this server (`scripts/call_as_account_manager.py`, default
  `DATABRICKS_CUSTOMERS_TABLE=crm.am_serving.my_customers`): the same results as with the row filter
  in ADR 0001; each manager gets "not found" for the other's customer. No code change was needed.

## References

- Access control methods compared (ABAC, row filters, dynamic views):
  https://learn.microsoft.com/azure/databricks/data-governance/unity-catalog/abac/abac-vs-rls-cm
- Dynamic views: https://learn.microsoft.com/azure/databricks/views/dynamic
- Row filters and column masks: https://learn.microsoft.com/azure/databricks/tables/row-and-column-filters
- ABAC requirements and limitations (EXCEPT, time travel, clones, pipelines):
  https://learn.microsoft.com/azure/databricks/data-governance/unity-catalog/abac/requirements
- Fine-grained access control on dedicated compute (writes, Runtime 16.3):
  https://learn.microsoft.com/azure/databricks/compute/single-user-fgac
- Performance of filters and masks (SecureView barrier):
  https://learn.microsoft.com/azure/databricks/data-governance/unity-catalog/abac/performance
