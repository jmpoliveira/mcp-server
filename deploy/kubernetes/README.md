# mcp-server on Kubernetes (AKS)

Kustomize manifests that run the same image as Azure Container Apps, in `DATA_ACCESS_MODE=service`,
with **Microsoft Entra Workload ID**: the pod's service account token is exchanged for a token of
the user-assigned managed identity, through a federated credential for
`system:serviceaccount:mcp-server:mcp-server`. The cluster, that credential and `AcrPull` for the
kubelet come from the `azure-infra` repository (ADR 0005, runbook `docs/runbooks/aks-cluster.md`).

```
base/                 how the server runs (any tenant): namespace, service account, deployment,
                      service, HPA, common settings
otel-collector/       OpenTelemetry Collector, agent (DaemonSet) + gateway (Deployment), in the
                      observability namespace
overlays/example/     placeholders: images, tenant settings, managed identity client id,
                      Application Insights connection string
overlays/local/       your copy with real values (git-ignored)
```

Traces: the pod sends OTLP/HTTP to `otel-agent.observability` (`internalTrafficPolicy: Local`, so
the agent on its own node), the agent adds `k8s.*` attributes from the pod's IP and forwards
OTLP/gRPC to `otel-gateway`, the only component that holds the Application Insights connection
string, which exports with `azuremonitor`. The collector image is imported into the registry once
(`az acr import ... otel/opentelemetry-collector-contrib:<tag>`).

## Deploy

```bash
cp -r deploy/kubernetes/overlays/example deploy/kubernetes/overlays/local
# edit overlays/local/kustomization.yaml (registry, tag, client id) and overlays/local/tenant.env
# write the connection string without printing it:
printf 'APPLICATIONINSIGHTS_CONNECTION_STRING=%s\n' "$(az resource show -g <rg> -n <app insights> \
  --resource-type Microsoft.Insights/components --query properties.ConnectionString -o tsv)" \
  > deploy/kubernetes/overlays/local/appinsights.env

kubectl kustomize deploy/kubernetes/overlays/local            # review the rendered manifests
# a server-side dry run does not keep namespaces, so create them first
kubectl apply -f deploy/kubernetes/base/namespace.yaml -f deploy/kubernetes/otel-collector/namespace.yaml
kubectl apply -k deploy/kubernetes/overlays/local --dry-run=server
kubectl apply -k deploy/kubernetes/overlays/local
kubectl -n observability rollout status daemonset/otel-agent
kubectl -n observability rollout status deployment/otel-gateway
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
- The namespace enforces the Pod Security `restricted` profile; the pod runs as uid 1000 with a
  read-only root filesystem and a writable `/tmp`.
- The Application Insights connection string is a Kubernetes Secret (base64, not encrypted by
  Kustomize). Moving it to Key Vault with the Secrets Store CSI driver is a later hardening step.
- In Application Insights, spans from AKS carry `k8s.pod.name`, `k8s.node.name` and
  `k8s.deployment.name`; spans from Container Apps do not.
