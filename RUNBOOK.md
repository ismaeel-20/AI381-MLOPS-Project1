# RUNBOOK — Churn Prediction API on Kubernetes (Minikube)

Operational guide for deploying, verifying, troubleshooting and rolling back the
churn prediction service. All commands were tested on Windows + WSL2 (Ubuntu),
Docker Desktop, Minikube v1.39 and kubectl v1.37.

## 1. Service facts

| Item | Value |
|---|---|
| Deployment / Service name | `churn-api` |
| Namespace | `default` |
| Replicas | 2 |
| Container port | 8000 |
| Service | NodePort, port 80 → 8000, nodePort 30080 |
| Health endpoint | `GET /health` |
| Probes | startup (≤120 s boot), readiness, liveness — all on `/health` |
| Prediction endpoint | `POST /predict` |
| Image (final) | `ghcr.io/ismaeel-20/churn-api:<git-sha>` |
| Manifests | `k8s/deployment.yaml`, `k8s/service.yaml` |

## 2. Prerequisites

```bash
docker --version          # Docker Desktop with WSL integration enabled for Ubuntu
kubectl version --client
minikube version
```

Start the cluster:

```bash
minikube start --driver=docker --cpus=2 --memory=4096
minikube status
kubectl get nodes          # STATUS must be Ready
```

## 3. Deployment

### 3.0 Registry credentials (one-time per cluster)

The GHCR package is private, so the cluster needs a pull secret.
Create a GitHub token with **only** the `read:packages` scope (least privilege), then:

```bash
read -s GHCR_TOKEN        # paste the token; it is not echoed or saved in shell history
kubectl create secret docker-registry ghcr-pull \
  --docker-server=ghcr.io \
  --docker-username=<github-username> \
  --docker-password="$GHCR_TOKEN"
unset GHCR_TOKEN
kubectl get secret ghcr-pull
```

The secret is **never committed to Git**. `k8s/deployment.yaml` only references it by name
(`imagePullSecrets: ghcr-pull`).
### 3.1 Standard deployment (GHCR image)

The image tag is pinned to a Git commit SHA in `k8s/deployment.yaml`.
The manifests in Git are the source of truth (GitOps): change the file, commit it, then apply.

```bash
kubectl apply -f k8s/
kubectl rollout status deployment/churn-api --timeout=120s
kubectl get pods -l app=churn-api
```

### 3.2 Local fallback (no registry access)

Minikube uses the containerd runtime, so `eval $(minikube docker-env)` does not apply.
Build locally and load the image into the cluster instead:

```bash
docker build -t churn-api:local --build-arg GIT_SHA=$(git rev-parse --short HEAD) .
minikube image load churn-api:local
minikube image ls | grep churn
```

Then set `image: churn-api:local` in `k8s/deployment.yaml` and apply.
`imagePullPolicy: IfNotPresent` is required for local images.

## 4. Health verification

Open a tunnel in a separate terminal and keep it running:

```bash
kubectl port-forward svc/churn-api 8080:80
```

Then:

```bash
curl http://localhost:8080/health
# {"status":"ok","model_version":"<git-sha>","mlflow_run_id":"861b5e99b5fe4c5aa4e968f1426d9cc9"}

curl -X POST http://localhost:8080/predict \
  -H "Content-Type: application/json" -d @sample_request.json
# {"churn_probability":0.827}

curl -X POST http://localhost:8080/predict \
  -H "Content-Type: application/json" -d '{"tenure_months": -1}'
# HTTP 422 with validation details
```

Check that `model_version` matches the image tag in `k8s/deployment.yaml`.

Alternative access without port-forward: `minikube service churn-api --url`.

## 5. Viewing logs and state

```bash
kubectl get pods -l app=churn-api -o wide
kubectl logs deployment/churn-api              # logs from one pod
kubectl logs -l app=churn-api --tail=50        # recent logs from all pods
kubectl logs <pod-name> --previous             # logs from the crashed container
kubectl describe pod <pod-name>                # events, probe failures, OOMKilled
kubectl get events --sort-by=.lastTimestamp | tail -20
kubectl top pods                               # needs: minikube addons enable metrics-server
```

## 6. Pod recovery

The pods are managed by a Deployment (ReplicaSet). If a pod dies, Kubernetes replaces it.

Demonstration:

```bash
kubectl get pods
kubectl delete pod $(kubectl get pods -l app=churn-api -o jsonpath='{.items[0].metadata.name}')
kubectl get pods        # new pod appears, first 0/1 (readiness not yet passed)
sleep 15
kubectl get pods        # new pod 1/1 Running
```

Observed result: the replacement pod reached Ready in under 30 seconds. The second replica
kept serving traffic, so the service stayed available during recovery.

Note: `kubectl port-forward` is bound to a single pod. If that pod is deleted, restart the port-forward.

## 7. Rollback

### 7.1 Fast rollback (emergency)

```bash
kubectl rollout history deployment/churn-api
kubectl rollout undo deployment/churn-api
# or a specific revision:
kubectl rollout undo deployment/churn-api --to-revision=<n>
kubectl rollout status deployment/churn-api
```

### 7.2 GitOps rollback (required follow-up)

After a `rollout undo`, the cluster no longer matches Git. Restore consistency:

```bash
git log --oneline -- k8s/deployment.yaml
git revert <commit-that-changed-the-image>
git push
kubectl apply -f k8s/
```

Or edit the image tag in `k8s/deployment.yaml` back to the last known-good SHA, commit and apply.

Because the rolling update uses `maxUnavailable: 0`, a bad image never replaces healthy pods:
the new pod fails its readiness probe and the old pods keep serving traffic until it is fixed or rolled back.

## 8. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `ImagePullBackOff` / `ErrImagePull` | GHCR package is private or tag does not exist | Check the tag exists in GHCR. Make the package public, or create an `imagePullSecret` with a `read:packages` token |
| `ImagePullBackOff` with `403 Forbidden` on `ghcr.io/token` | Token inside `ghcr-pull` was revoked or expired. Old pods keep running because their image is cached and `maxUnavailable: 0` blocks the rollout | Create a new `read:packages` token, recreate `ghcr-pull` (§3.0), then `kubectl delete pod -l app=churn-api --field-selector=status.phase=Pending` |
| `ErrImageNeverPull` / pull error for `churn-api:local` | Local image not loaded into Minikube | `minikube image load churn-api:local` |
| Pod stuck `0/1 Running` | Readiness probe failing | `kubectl describe pod <pod>` → check Events; `kubectl logs <pod>` |
| `CrashLoopBackOff` | App fails at startup (missing model file, import error) | `kubectl logs <pod> --previous` |
| `OOMKilled` in describe output | Memory limit too low | Raise `limits.memory` in `deployment.yaml` (app uses ~125 MiB at idle) |
| `Pending` pod | Not enough cluster CPU/memory | `kubectl describe pod`; restart Minikube with more resources |
| `docker: command not found` in WSL | Docker Desktop WSL integration disabled | Docker Desktop → Settings → Resources → WSL integration → enable Ubuntu |
| `curl: connection refused` on 8080 | port-forward not running or bound to a deleted pod | Restart `kubectl port-forward svc/churn-api 8080:80` |
| Port 8000/8080 already in use | Another container or process uses the port | `docker ps`, stop the conflicting container or use another local port |
| `kubectl` connects to the wrong cluster | Context points to Docker Desktop Kubernetes | `kubectl config use-context minikube` |

## 9. Stop and clean up

```bash
kubectl delete -f k8s/      # remove the application
minikube stop               # stop the cluster, keep state
minikube delete             # delete the cluster completely
```