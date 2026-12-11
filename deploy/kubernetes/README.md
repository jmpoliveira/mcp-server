# mcp-server on Kubernetes (AKS)

Kustomize manifests that run the same image as Azure Container Apps, in `DATA_ACCESS_MODE=service`,
with **Microsoft Entra Workload ID**: the pod's service account token is exchanged for a token of
the user-assigned managed identity, through a federated credential for
`system:serviceaccount:mcp-server:mcp-server`. The cluster, that credential and `AcrPull` for the
kubelet come from the `azure-infra` repository (ADR 0005, runbook `docs/runbooks/aks-cluster.md`).

```
base/                 how the server runs (any tenant): namespace, service account, deployment,
                      service, HPA, common settings
overlays/example/     placeholders: image, tenant settings, managed identity client id
overlays/local/       your copy with real values (git-ignored)
```

## Deploy

```bash
cp -r deploy/kubernetes/overlays/example deploy/kubernetes/overlays/local
# edit overlays/local/kustomization.yaml (image, client id) and overlays/local/tenant.env

kubectl kustomize deploy/kubernetes/overlays/local            # review the rendered manifests
kubectl apply -k deploy/kubernetes/overlays/local --dry-run=server
kubectl apply -k deploy/kubernetes/overlays/local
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
- Traces are off (`OTEL_ENABLED=false`) until an OpenTelemetry Collector runs in the cluster.
