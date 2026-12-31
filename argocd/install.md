# Argo CD Installation & Verification on Minikube

Ordered commands to bootstrap GitOps (Argo CD) for `ismaeel-20/AI381-MLOPS-Project1`.
Tested conceptually alongside the Part 1 [RUNBOOK.md](../RUNBOOK.md).

> **Security rule:** Never commit `ghcr-pull`, tokens, or Argo CD passwords to Git.

---

## 1. Start Minikube (shared team settings)

```bash
minikube start --driver=docker --cpus=4 --memory=8g
minikube status
kubectl get nodes
```

## 2. Create the `ghcr-pull` Secret (manual, one-time per cluster)

Follow Part 1 `RUNBOOK.md §3.0` using a GitHub PAT with **only** `read:packages`:

```bash
read -s GHCR_TOKEN
kubectl create secret docker-registry ghcr-pull \
  --docker-server=ghcr.io \
  --docker-username=<github-username> \
  --docker-password="$GHCR_TOKEN"
unset GHCR_TOKEN
kubectl get secret ghcr-pull
```

> If `app-monitoring.yaml` pulls private images from GHCR in the `monitoring` namespace,
> create the same secret manually in `-n monitoring` after creating the namespace.

## 3. Install Argo CD

```bash
kubectl create namespace argocd
kubectl apply -n argocd -f https://raw.githubusercontent.com/argoproj/argo-cd/stable/manifests/install.yaml
```

Wait for all Argo CD pods to become Ready:

```bash
kubectl rollout status deployment/argocd-server -n argocd --timeout=180s
kubectl rollout status deployment/argocd-repo-server -n argocd --timeout=180s
kubectl get pods -n argocd
```

## 4. Access the Argo CD UI

In a separate terminal:

```bash
kubectl port-forward svc/argocd-server -n argocd 8443:443
```

Open `https://localhost:8443` (accept the self-signed local certificate).
Username is `admin`. Retrieve the temporary password without saving it anywhere:

```bash
kubectl -n argocd get secret argocd-initial-admin-secret \
  -o jsonpath="{.data.password}" | base64 -d && echo
```

*(Optional)* Install the `argocd` CLI or log in from WSL if you prefer terminal commands:

```bash
argocd login localhost:8443 --username admin --insecure
```

## 5. Deploy Applications

### 5.1 Application workloads (`k8s/`)

Apply `app-churn.yaml` first — you can verify GitOps immediately using Part 1's `churn-api`
manifests even before `k8s/agent.yaml` and `k8s/llm.yaml` are merged:

```bash
kubectl apply -f argocd/app-churn.yaml
kubectl get applications -n argocd
```

### 5.2 Observability stack (`monitoring/`)

Coordinate with **Ismaeel** first so `monitoring/` exists on `main`, then apply:

```bash
kubectl apply -f argocd/app-monitoring.yaml
kubectl get applications -n argocd
```

## 6. Verify Self-Healing (`selfHeal: true`)

Delete a managed Deployment manually and watch Argo CD recreate it automatically:

```bash
kubectl delete deployment churn-api -n default
# After Part 2 merge, also test:
# kubectl delete deployment agent -n default

kubectl get applications -n argocd -w
kubectl get deployments -n default
```

Argo CD detects the drift from `main` and restores the Deployment within a few minutes
(typically under 3 minutes on default reconciliation, or faster via UI **Refresh**).

## 7. Verify Full GitOps PR Flow (Demo Scenario)

1. Open a PR on GitHub with a small change (e.g., tweak a sentence in `agent/prompts.py`).
2. Confirm `agent-ci` passes lint, unit tests, and the evaluation gate (`>= 0.8`).
3. Merge the PR into `main`.
4. Confirm `agent-ci` builds, scans with Trivy, pushes `:<github.sha>` to GHCR, and commits
   the updated tag in `k8s/agent.yaml`.
5. Watch Argo CD sync `churn-app` automatically (record total time from merge to Ready pod).
6. Verify `GET /health` on the new pod returns the new `git_sha`:

```bash
kubectl port-forward svc/agent 8000:8000
curl http://localhost:8000/health
```

## 8. Troubleshooting

| Symptom | Likely Cause | Fix |
|---|---|---|
| App status `ComparisonError` / path not found | `monitoring/` or `k8s/` path does not exist yet on `main` | Merge the owning branch first or pause `app-monitoring.yaml` |
| App status `OutOfSync` indefinitely | `selfHeal` overridden or invalid YAML | Check `kubectl describe application churn-app -n argocd` |
| Pods stuck in `ImagePullBackOff` | Missing or expired `ghcr-pull` secret | Recreate `ghcr-pull` manually (Section 2) |
| Repo access denied | Private GitHub repo without Argo CD credentials | Configure a read-only deploy key or PAT in Argo CD UI → Settings → Repositories (never commit it) |
| `localhost:8443` unreachable | `port-forward` stopped | Re-run `kubectl port-forward svc/argocd-server -n argocd 8443:443` |

## 9. Clean Up

```bash
kubectl delete -f argocd/app-monitoring.yaml --ignore-not-found
kubectl delete -f argocd/app-churn.yaml --ignore-not-found
kubectl delete namespace argocd
```
