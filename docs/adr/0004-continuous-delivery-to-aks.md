# ADR 0004: Continuous delivery to AKS with GitHub Actions

Status: accepted (2026-12-13), validated end to end (see Validation). The platform side (pipeline
identity, federated credential, least-privilege roles, managed namespace, push versus GitOps) is azure-infra
ADR 0006: https://github.com/jmpoliveira/azure-infra/blob/main/docs/adr/0006-mcp-server-delivery-to-aks.md

**Delivery paused (2026-12-13):** the `CD` workflow is disabled in the repository settings because the Azure
subscription that hosted the cluster is ending. `cd.yml` stays as the reference implementation; with a
subscription, the platform side and the `dev` environment in place again, re-enable it with
`gh workflow enable cd.yml`.

## Context

The server runs on AKS in `DATA_ACCESS_MODE=service` with workload identity (`deploy/kubernetes`). Today the
image is built and pushed by hand, and the developer applies a git-ignored overlay with real tenant values.
`.github/workflows/ci.yml` runs the checks and a `docker build`, nothing more.

azure-infra ADR 0006 provides a managed identity that GitHub Actions jobs in the `dev` environment can use
without secrets, with AcrPush on the registry and write access to the `mcp-server` namespace only. This ADR
decides how this repository uses it.

Constraints from this repository: `main` only changes through pull requests with required checks
(`check (3.12)`, `check (3.13)`, `docker`) and **rebase merge**, so the commit on `main` has a different SHA
from the one on the branch; the repository and its workflow logs are public.

## Decision

### 1. Two workflows: CI validates, CD delivers

- `ci.yml`: on pull requests, and callable with `workflow_call`. The jobs keep their names, so the ruleset's
  required checks do not change.
- `cd.yml` (push to `main`, `workflow_dispatch`):
  `checks` (calls `ci.yml`) → `publish` (environment `dev`; build, tag, push) → `deploy` (environment
  `dev`; one run at a time).
- Permissions: the workflow gets `contents: read`; only `publish` and `deploy` add `id-token: write`, so no
  other job can obtain an Azure token. Third-party actions are pinned by commit SHA (Dependabot updates
  them).

### 2. Image tag: the commit on `main`

- Tag = the first 7 characters of `GITHUB_SHA` of the push to `main`, which after the rebase merge is the
  commit on `main`, not the branch's.
- Tags are never overwritten: if the tag already exists in the registry, the build is skipped.
- The image carries the OCI labels `org.opencontainers.image.revision` and `.source`.

### 3. The stopped cluster

The `deploy` job reads the cluster power state first. If it is not `Running`, it skips the rollout, writes a
warning and a job summary, and succeeds: the image is in the registry and `main` is not red because of a cost
decision. After `az aks start`, the developer runs `cd.yml` manually on `main`: `publish` finds the tag and
skips the build, `deploy` runs.

### 4. Manifests: the application only, configuration from the GitHub environment

- `deploy/kubernetes` describes the application only. The namespace (now an AKS managed namespace) and the
  OpenTelemetry collectors move to azure-infra; the pipeline is not allowed to create either.
- One committed overlay for this cluster, `overlays/aks-dev`, with no ids in it. Its `tenant.env` is
  git-ignored: the job writes it from the environment; the developer writes it by hand for a local deploy.
  The same overlay serves both, so a local deploy and a pipeline deploy render the same objects.
- The service account's workload identity client id is copied from `DATABRICKS_SERVICE_CLIENT_ID` with a
  Kustomize replacement, so the two values can no longer differ.
- The job writes a small, git-ignored release overlay on top of `overlays/aks-dev` that only sets the image
  (registry and tag). With GitOps this release overlay is the file CI would commit instead.
- **Environment secrets** hold every tenant-specific id (`AZURE_CLIENT_ID`, `AZURE_TENANT_ID`,
  `AZURE_SUBSCRIPTION_ID`, `ENTRA_CLIENT_ID`, `DATABRICKS_HOST`, `DATABRICKS_WAREHOUSE_ID`,
  `DATABRICKS_SERVICE_CLIENT_ID`): they are not credentials, but the run logs of a public repository are
  public and secrets are masked in them. **Environment variables** hold resource names that are already
  public in azure-infra (`AZURE_RESOURCE_GROUP`, `AKS_CLUSTER_NAME`, `ACR_NAME`) and `MCP_PUBLIC_URL`.

### 5. Rollout and rollback

`deploy` applies the overlay and waits for `kubectl rollout status` with a timeout; a failed rollout fails
the job. The rollback is a `git revert` merged through a pull request, which delivers the previous code with
a new tag; `kubectl rollout undo` stays an emergency tool because the next delivery would overwrite it.

## Consequences

- A merge to `main` reaches the cluster with no human step when the cluster is running, and with one manual
  run when it is not.
- The checks run twice for a merged change (on the pull request and on `main`); that is the price of not
  delivering a commit that was never checked on `main` itself.
- The `docker` check and `publish` both build the image; sharing the build between jobs is not worth the
  complexity yet.
- A production environment means a second GitHub environment with its own identity, a required reviewer, and
  promotion of the image already tested in `dev` (by digest), not a new build.
- Only AKS is delivered. The Container Apps endpoint that the Microsoft Foundry agent calls (azure-infra ADR
  0004) keeps the image it was deployed with until someone runs the azure-infra deployment; from the next
  change to server code the two hosts drift apart. Extending delivery to Container Apps, or keeping a single
  host for the agent, is a separate decision.

## Validation

- 2026-12-12, first run of `cd.yml` (push of the merge to `main`): green in 1 min 51 s. `check (3.12)`,
  `check (3.13)` and `docker` 20 to 27 s in parallel, `publish` 40 s, `deploy` 35 s. The Deployment runs
  `<registry>/mcp-server:2f4bf0d`, the short SHA of the commit on `main`.
- The run also proved what could not be checked before it: `az acr login` works with AcrPush alone (no
  read on the registry resource), `az aks namespace get-credentials --file` with kubelogin works for a
  managed identity, RBAC Writer on the namespace covers every object in the overlay (HorizontalPodAutoscaler
  included), and `az aks install-cli` works on the hosted runner.
- Before merging: `kubectl diff -k` of the release overlay with the running tag showed no difference, so
  moving the namespace and the collectors out and replacing the overlays changed the repository, not the
  cluster.
- 2026-12-13, after `az aks stop` and `az aks start`: the objects applied by the pipeline came back as they
  were; an account manager called the server through `kubectl port-forward` with
  `scripts/call_as_account_manager.py` and got exactly their customers (workload identity to Databricks,
  service data access mode). Successful spans carry `otel.status_code = UNSET`, the OpenTelemetry default
  for success.

## Alternatives considered

- **One workflow with conditional delivery jobs:** fewer files, but pull request validation and delivery
  would share triggers and permissions; separate files keep `id-token: write` out of the PR workflow.
- **Tag `latest` or a semantic version:** `latest` hides what is running and breaks rollbacks; versions need
  a release process this project does not have yet. The commit SHA links every pod to its code.
- **Fail the deploy when the cluster is stopped:** honest but noisy; a stopped cluster is the normal state.
- **`kustomize edit set image` in the job:** the usual pattern, but it needs the standalone kustomize binary;
  a generated release overlay works with the kustomize built into `kubectl`.

## References

- azure-infra ADR 0006 (link above)
- Reusing workflows: https://docs.github.com/en/actions/sharing-automations/reusing-workflows
- Deployment environments: https://docs.github.com/en/actions/deployment/targeting-different-environments/using-environments-for-deployment
- Kustomize replacements: https://kubectl.docs.kubernetes.io/references/kustomize/kustomization/replacements/
