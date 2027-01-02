# Production-Grade Customer Churn Prediction Service

AI381 — Machine Learning Operations, Project Part 1 (Jordan University of Science and Technology)

A FastAPI service that predicts whether a telecom customer will churn. The project covers the full
MLOps lifecycle: experiment tracking and a promotion gate in MLflow, automated tests and security
scanning in GitHub Actions, versioned images in GitHub Container Registry, and a self-healing
deployment on Kubernetes (Minikube) managed from Git.

| Team member | GitHub | Component |
|---|---|---|
| Member 1 | `ismaeel-20` | FastAPI, tests, Dockerfile, MLflow, promotion gate |
| Member 2 | `SAIF5M` | CI/CD, security scanning, GHCR publishing |
| Member 3 | `waleed23012` | Kubernetes, reliability, runbook, cost, documentation |

## Architecture

```mermaid
flowchart LR
    D["Dataset<br/>data/churn_v1.csv"] --> T["Training<br/>src/train/train_mlflow.py"]
    T --> M["MLflow<br/>tracking + model registry"]
    M --> G{"Promotion gate<br/>F1 ≥ champion + 0.01<br/>p95 latency ≤ 20 ms"}
    G -- PROMOTED --> A["artifacts/<br/>model.joblib, metadata.json"]
    G -- BLOCKED --> X["exit 1<br/>champion unchanged"]
    A --> R["GitHub repository<br/>main branch"]
    R --> CI["GitHub Actions<br/>ruff · pytest · pip-audit"]
    CI --> B["Docker build<br/>GIT_SHA baked in"]
    B --> S["Trivy scan<br/>HIGH / CRITICAL"]
    S --> GH["GHCR<br/>churn-api:&lt;git-sha&gt;"]
    R -. "k8s/ manifests (GitOps)" .-> K
    GH -- "imagePullSecret" --> K["Minikube<br/>Deployment · 2 replicas<br/>startup/readiness/liveness probes"]
    K --> SVC["Service<br/>NodePort 30080"]
    SVC --> U["Client<br/>GET /health · POST /predict"]
```

**Traceability:** every image is tagged with the full Git commit SHA, and the same SHA is written into
the image at build time. `GET /health` returns it as `model_version`, so the running code can always
be traced back to its exact commit.

## Repository structure

```text
.
├── .github/workflows/
│   ├── ci.yml                 # lint, tests, dependency audit, build, Trivy scan, push to GHCR
│   └── train.yml              # train candidates and run the promotion gate
├── artifacts/                 # champion model, metadata and champion record
├── data/                      # training datasets
├── k8s/
│   ├── deployment.yaml        # 2 replicas, probes, resources, pinned GHCR image
│   └── service.yaml           # NodePort service
├── scripts/
│   ├── promote.py             # promotion gate
│   └── smoke_test.sh          # endpoint smoke test
├── src/
│   ├── app/main.py            # FastAPI service
│   └── train/                 # training scripts (MLflow)
├── tests/                     # 12 pytest tests
├── Dockerfile                 # multi-stage, non-root, healthcheck
├── docker-compose.deploy.yml  # run the API locally
├── docker-compose.mlflow.yml  # local MLflow server
├── MODEL_SELECTION.md         # model comparison and champion choice
├── RUNBOOK.md                 # operations: deploy, verify, recover, roll back, troubleshoot
├── COST.md                    # cost estimate: local demo vs. production
└── sample_request.json        # valid /predict request
```

## API

| Method | Path | Description |
|---|---|---|
| GET | `/health` | Service status, model version (Git SHA) and MLflow run ID |
| POST | `/predict` | Churn probability for one customer |

Request (`sample_request.json`):

```json
{"tenure_months": 5, "monthly_charges": 89.9, "contract": "month-to-month", "internet_service": "fiber", "support_calls": 3}
```

Response:

```json
{"churn_probability": 0.827}
```

Inputs are validated with Pydantic: negative values, missing fields, wrong types and unknown fields
are rejected with HTTP 422.

## Prerequisites

- Docker Desktop (on Windows, enable WSL integration for your Ubuntu distro)
- Python 3.12 (for local tests and training)
- kubectl and Minikube (for the Kubernetes deployment)
- Access to the GHCR package (a GitHub token with `read:packages`)

## Quick start

### One command on Kubernetes

After the one-time setup in [RUNBOOK.md §2–3.0](RUNBOOK.md) (start Minikube, create the `ghcr-pull` secret):

```bash
kubectl apply -f k8s/
```

Verify:

```bash
kubectl rollout status deployment/churn-api
kubectl port-forward svc/churn-api 8080:80      # in a second terminal
curl http://localhost:8080/health
curl -X POST http://localhost:8080/predict -H "Content-Type: application/json" -d @sample_request.json
```

### One command with Docker

```bash
docker build --build-arg GIT_SHA=$(git rev-parse HEAD) -t churn-api:local . && docker compose -f docker-compose.deploy.yml up -d
bash scripts/smoke_test.sh http://localhost:8000
```

## Testing

```bash
python -m pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -v tests/          # 12 tests
python -m ruff check src/ tests/
```

The tests cover the health contract, model loading, successful and deterministic predictions,
probability range, and validation of negative, missing, mistyped and unexpected fields.

## Model training and promotion

Three candidates are trained and tracked in MLflow (parameters, F1, AUC, p95 latency, model size,
per-contract F1, dataset SHA-256, artifacts and signatures).

| Model | F1 | AUC | p95 latency |
|---|---:|---:|---:|
| **Logistic Regression (champion)** | **0.495** | **0.798** | **4.8 ms** |
| Random Forest | 0.454 | 0.759 | 17.2 ms |
| Gradient Boosting | 0.417 | 0.748 | 4.1 ms |

Champion: registered model `churn-model`, version 1, alias `champion`,
MLflow run `861b5e99b5fe4c5aa4e968f1426d9cc9`.

Run locally:

```bash
docker compose -f docker-compose.mlflow.yml up -d          # MLflow UI at http://localhost:5001
MLFLOW_TRACKING_URI=http://localhost:5001 python -m src.train.train_mlflow
MLFLOW_TRACKING_URI=http://localhost:5001 python scripts/promote.py
```

**Promotion gate** (`scripts/promote.py`): a candidate replaces the champion only if its F1 is at
least **0.01** higher and its p95 latency is at most **20 ms**. Otherwise the script prints
`BLOCKED` and exits with code 1, leaving the champion unchanged. A newer model is never promoted
just because it is newer. See [MODEL_SELECTION.md](MODEL_SELECTION.md).

## CI/CD

**`ci.yml`**

| Trigger | Job | Steps |
|---|---|---|
| Pull request and push to `main` | Lint and Test | Ruff, 12 pytest tests, `pip-audit` dependency scan |
| Push to `main` only (after tests pass) | Build Scan and Push | Docker build with `GIT_SHA`, Trivy image scan (HIGH/CRITICAL), login with `GITHUB_TOKEN`, push `ghcr.io/ismaeel-20/churn-api:<full-git-sha>` |

Images are never published from pull requests. Workflow permissions are least-privilege
(`contents: read`, plus `packages: write` only for the publishing job). No credentials are stored
in the repository.

**`train.yml` (train-and-gate)**: on changes to code, data or artifacts, it starts a fresh MLflow
server, trains the candidates, runs the promotion gate against the champion from the base commit,
and on `main` builds the image and runs the smoke test.

## Kubernetes deployment

| Setting | Value |
|---|---|
| Image | `ghcr.io/ismaeel-20/churn-api:<git-sha>` (pinned, immutable) |
| Replicas | 2 |
| Probes | startup (≤ 120 s boot), readiness, liveness — all on `/health` |
| Resources | requests 100m CPU / 192Mi, limits 500m CPU / 384Mi (measured usage ≈ 125 MiB) |
| Rolling update | `maxUnavailable: 0`, `maxSurge: 1` (zero downtime) |
| Security | non-root (UID 10001), no privilege escalation, private registry via `imagePullSecrets` |

**GitOps:** the manifests in `k8s/` are the source of truth. To deploy a new version, change the image
tag in `k8s/deployment.yaml`, commit, and run `kubectl apply -f k8s/`.

**Self-healing (verified):** deleting a running pod causes the Deployment to create a replacement,
which becomes Ready in about 30 seconds while the second replica keeps serving traffic.

## Operations and cost

- [RUNBOOK.md](RUNBOOK.md): deployment, health checks, logs, pod recovery, rollback, troubleshooting
- [COST.md](COST.md): $0 for the local demonstration; about $131/month for an equivalent AWS EKS setup,
  or about $18/month on a single small VM

## Troubleshooting

| Problem | See |
|---|---|
| `ImagePullBackOff` | RUNBOOK §3.0 and §8 (pull secret, package access) |
| Pod stuck `0/1` or restarting | RUNBOOK §5 and §8 (probes, logs, events) |
| Rollback a bad release | RUNBOOK §7 |
| `curl` fails after deleting a pod | restart `kubectl port-forward` (it is bound to one pod) |

---

## Part 2 architecture: churn agent

A customer-service assistant. A staff member describes a customer in Arabic or English; the agent
checks the message, asks the LLM, calls the **Part 1 churn model** as a tool and answers with the
churn risk. Everything runs in the `default` namespace of Minikube and is delivered by Argo CD.

### 1. One request through the system (runtime)

```mermaid
flowchart TB
    U(["Staff member · POST /chat"]) --> A

    subgraph K8S["Minikube · namespace default · synced by Argo CD"]
        A["agent · FastAPI :8000<br/>agent/main.py"]
        A -- "1 · check input" --> G{"guardrails<br/>agent/guardrails.py"}
        G -- "injection · too long · empty" --> BL(["blocked: true"])
        G -- "2 · clean_text (PII masked)" --> L["llm · Ollama :8000<br/>qwen2.5:1.5b-instruct-q4_K_M<br/>k8s/llm.yaml"]
        L -- "3 · tool call (max 3 rounds)" --> T["tool: predict_churn<br/>agent/tools.py"]
        X["extract.py<br/>customer values by fixed AR/EN rules"] -- "tenure · charges · contract…" --> T
        T -- "4 · POST /predict" --> C["churn-api :80<br/>Part 1 model"]
        C -- "5 · churn_probability" --> T
        T -- "6 · tool result" --> L
        L -- "7 · final answer" --> R(["answer + tool_calls + tokens"])

        A -. "OTLP spans" .-> J[("Jaeger · traces")]
        P[("Prometheus · alert rules")] -. "scrapes /metrics" .-> A
        P --> GF["Grafana<br/>golden signals · tokens · drift · SLO"]
    end
```

### 2. One change through the system (delivery)

```mermaid
flowchart LR
    D(["Developer<br/>pull request"]) --> CI

    subgraph GHA["GitHub Actions · agent-ci.yml"]
        direction TB
        CI["ruff + pytest"] --> EV{"Golden-set eval gate<br/>38 cases · threshold 0.8<br/>Ollama qwen2.5:0.5b in CI"}
        EV -- "below 0.8" --> RED(["PR blocked ✗"])
        EV -- "pass" --> OK(["PR green ✓"])
    end
    OK --> M["reviewer merges to main"]
    M --> B
    subgraph MAIN["GitHub Actions on main"]
        direction TB
        B["build agent image<br/>+ Trivy scan"]
        B --> PUSH["push to GHCR<br/>churn-agent:&lt;git-sha&gt;"]
        PUSH --> BUMP["commit new tag<br/>to k8s/agent.yaml"]
    end

    BUMP --> GIT[("GitHub main<br/>k8s/ · monitoring/")]
    GIT --> ARGO["Argo CD<br/>churn-app · churn-monitoring<br/>auto-sync · selfHeal"]
    ARGO --> K(["Minikube<br/>new agent pod"])
    PUSH -. "image pull (ghcr-pull)" .-> K
```

### Components

| Component | What it does | Files | Owner |
|---|---|---|---|
| **LLM server** | Serves Qwen2.5 1.5B on CPU through Ollama's OpenAI-compatible API | `k8s/llm.yaml` | Waleed |
| **Agent** | Runs the LLM ↔ tool loop and returns the answer, tool calls and token counts | `agent/main.py`, `agent/llm_client.py`, `agent/prompts.py`, `agent/extract.py`, `agent/tools.py`, `k8s/agent.yaml` | Waleed |
| **Churn API (Part 1)** | Predicts the churn probability for one customer | `src/app/main.py`, `k8s/deployment.yaml` | Part 1 |
| **Guardrails** | Blocks injection and over-long input, masks phone numbers, e-mails and national IDs | `agent/guardrails.py` | Saif |
| **Evaluation gate** | Runs the golden set against the agent in CI and fails the PR below 0.8 | `eval/`, `.github/workflows/agent-ci.yml` | Saif |
| **GitOps** | Keeps the cluster equal to `main` | `argocd/` | Saif |
| **Tracing** | One trace per request: guardrails → LLM → tool | `agent/tracing.py`, `monitoring/jaeger.yaml` | Ismaeel |
| **Metrics, dashboard, SLO** | Golden signals, tokens, drift and alerts | `agent/metrics.py`, `monitoring/` | Ismaeel |
| **Cost** | Unit cost per 1,000 chats, before and after one optimisation | `COST.md`, `docs/FINOPS.md`, `scripts/finops.py` | Ismaeel |
| **Model memo** | Qwen2.5 1.5B vs 3B vs Llama 3.2 1B | `docs/LLM_MEMO.md` | Waleed |

### Following one request

1. The staff member sends `POST /chat`: *"زبون رقمه 0791234567 صارله 5 شهور، بيدفع 89.9، عقده شهري، نته فايبر، واتصل بالدعم 3 مرات"*.
2. **Guardrails** mask the phone number (`[PHONE]`, reason `pii_masked`) and let the message through.
3. The **LLM** reads the masked text and decides to call `predict_churn`.
4. The values sent to the tool come from **`extract.py`**, not from the LLM, because small CPU models copy numbers wrongly.
5. The **tool** validates the values and calls **`churn-api /predict`**, which returns `0.827`.
6. The LLM writes the final Arabic answer; the agent returns it with `tool_calls` and token counts.
7. Each step is a **span in Jaeger**; request, token, tool and drift metrics go to **Prometheus** and **Grafana**.
8. If `churn-api` is down, the `tool.predict_churn` span shows the error and the **`ChurnToolFailing`** alert fires.

---

## Part 2: Evaluation, Guardrails & GitOps (Saif)

> Part 1 files and workflows remain untouched.

### Guardrails (`agent/guardrails.py`)

- `check_input(text)` enforces length limits (`empty_input`, `input_too_long` at 2,000 chars),
  blocks English/Arabic prompt injection (`prompt_injection`), and masks Jordanian PII
  (`07[789]XXXXXXX`, `+9627...`, `009627...`, emails, 10-digit national IDs, 13–16 digit card
  numbers) while leaving normal numbers such as `89.9` or `5 شهور` untouched.
- **Masking vs. blocking:** PII is masked by default (`allowed=True, reason="pii_masked"`) so
  support reps do not lose productivity when pasting customer notes, while the LLM never sees raw
  personal identifiers. Pass `mask_pii=False` to hard-block instead (`reason="pii"`).
- `check_output(text)` checks LLM responses for system-prompt leakage and echoed PII.

### Golden-Set Evaluation (`eval/`)

```bash
python -m uvicorn eval.mock_agent:app --host 127.0.0.1 --port 8000
python eval/run_eval.py --agent-url http://127.0.0.1:8000 --threshold 0.8
```

- `eval/golden_set.jsonl` contains 38 bilingual (EN/AR) cases across normal predictions,
  missing info, prompt injection, PII, off-topic requests, and invalid/out-of-domain values.
- `eval/run_eval.py` reports overall, per-category, and per-language accuracy, p50/p95 latency,
  and token totals, writes `eval/results/<git_sha>.json`, appends `$GITHUB_STEP_SUMMARY`, and
  exits with code `1` when overall accuracy is below `--threshold` (default `0.8`).

### Agent CI (`.github/workflows/agent-ci.yml`)

- Runs on PRs and pushes to `main` touching `agent/**`, `eval/**`, or `k8s/agent.yaml`.
- **Smaller model in CI:** GitHub-hosted runners have limited CPU/RAM and cannot run large vLLM
  models quickly, so CI uses a small quantized model (`qwen2.5:0.5b` via Ollama on CPU) for the
  automated evaluation gate. Production/Minikube runs the larger model configured in `k8s/llm.yaml`.
  *(Trade-off: smaller models may score slightly lower on nuanced Arabic extraction, so final model
  selection is validated against the production candidate in `docs/LLM_MEMO.md`.)*
- On `main` only (after the eval gate passes): builds `agent/Dockerfile`, scans with Trivy
  (`HIGH,CRITICAL`), pushes `ghcr.io/ismaeel-20/churn-agent:<git-sha>`, and bumps `k8s/agent.yaml`.

### GitOps with Argo CD (`argocd/`)

- `argocd/install.md` contains ordered Minikube setup, verification, and `selfHeal` test commands.
- `argocd/app-churn.yaml` reconciles `k8s/` on `main` (`prune: true`, `selfHeal: true`).
- `argocd/app-monitoring.yaml` reconciles `monitoring/` on `main` (`prune: true`, `selfHeal: true`).
- No secrets are stored in Git: `ghcr-pull` is created manually per cluster (see [RUNBOOK.md §3.0](RUNBOOK.md)).

### Model choice and serving

- In Lab 6, we ran `qwen2.5:3b` on CPU. For Part 2, we compared three models on a Minikube cluster with 8 CPUs and 7 GB of RAM.
- We serve `qwen2.5:1.5b-instruct-q4_K_M` with **Ollama** instead. Qwen2.5 3B has a research-only
  licence and took about twice as long (p50 15.1 s vs 7.3 s); see [docs/LLM_MEMO.md](docs/LLM_MEMO.md) §1–2.
- **Why Ollama and not vLLM:** vLLM on CPU never became ready within 7 GB of memory (killed while
  loading or reserving the KV cache). Ollama runs the same model in 4-bit with 1.5 GB. See
  [docs/LLM_MEMO.md](docs/LLM_MEMO.md) §3.
