# mcp-server on Kubernetes (AKS)

Kustomize manifests that run the same image as Azure Container Apps, in `DATA_ACCESS_MODE=service`,
with **Microsoft Entra Workload ID**: the pod's service account token is exchanged for a token of
the user-assigned managed identity, through a federated credential for
`system:serviceaccount:mcp-server:mcp-server`. The cluster, that credential and `AcrPull` for the
kubelet come from the `azure-infra` repository (ADR 0005, runbook `docs/runbooks/aks-cluster.md`).

```
base/                   how the server runs (any tenant): service account, deployment, service, HPA,
                        common settings. No Namespace object: the namespace is an AKS managed
                        namespace owned by azure-infra (ADR 0006)
overlays/aks-dev/       the dev cluster: tenant settings from tenant.env (git-ignored; see
                        tenant.env.example); the service account's client id is copied from
                        DATABRICKS_SERVICE_CLIENT_ID
overlays/release/       generated (git-ignored): aks-dev plus the image to run
write-release-overlay.sh  writes overlays/release (make k8s-release)
```

Traces: the pod sends OTLP/HTTP to `otel-agent.observability`, the platform's OpenTelemetry
Collector (azure-infra, `kubernetes/otel-collector`), which adds `k8s.*` attributes and forwards to
the gateway and Application Insights.

## Deploy

Normally the `CD` workflow does this after every merge to `main` (docs/adr/0004). By hand, with
Azure RBAC on the namespace:

```bash
cp deploy/kubernetes/overlays/aks-dev/tenant.env.example deploy/kubernetes/overlays/aks-dev/tenant.env
# edit tenant.env with the real values
make k8s-release REGISTRY=<registry>.azurecr.io TAG=<short sha of a commit on main>

kubectl kustomize deploy/kubernetes/overlays/release      # review the rendered manifests
kubectl diff -k deploy/kubernetes/overlays/release
kubectl apply -k deploy/kubernetes/overlays/release
kubectl -n mcp-server rollout status deployment/mcp-server
```

## Check

```bash
kubectl -n mcp-server get pods,svc,hpa
kubectl -n mcp-server logs deployment/mcp-server
# the webhook injected the federated token file:
kubectl -n mcp-server get pod -l app.kubernetes.io/name=mcp-server \
  -o jsonpath='{.items[0].spec.containers[0].env[*].name}'
```

Call it as an account manager through a local tunnel:

```bash
kubectl -n mcp-server port-forward svc/mcp-server 3000:3000
# in another terminal (MCP_URL defaults to http://localhost:3000/mcp)
python scripts/call_as_account_manager.py --login-hint am1@<domain> --check <customer ids>
```

The Databricks query history shows the managed identity as the user.

## Notes

- No `replicas` in the Deployment: the HorizontalPodAutoscaler (1 to 3, 70% of the CPU request)
  owns the count.
- The namespace (labels set by azure-infra) enforces the Pod Security `restricted` profile and a
  resource quota sized for the HPA maximum plus one surge pod; the pod runs as uid 1000 with a
  read-only root filesystem and a writable `/tmp`.
- In Application Insights, spans from AKS carry `k8s.pod.name`, `k8s.node.name` and
  `k8s.deployment.name`; spans from Container Apps do not.
