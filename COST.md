# COST.md — Cost Estimate

This document separates the **actual cost of our local demonstration** from a
**hypothetical production deployment**. Prices are public list prices (USD,
AWS us-east-1, on-demand, December 2026) and will vary by region and over time.

## 1. Workload profile (measured)

| Metric | Value | Source |
|---|---|---|
| Container memory at idle | ~125 MiB | `docker stats` |
| Kubernetes requests per pod | 100m CPU / 192 MiB | `k8s/deployment.yaml` |
| Kubernetes limits per pod | 500m CPU / 384 MiB | `k8s/deployment.yaml` |
| Replicas | 2 | `k8s/deployment.yaml` |
| Image size | 987 MB on disk / 219 MB compressed (registry) | `docker images` |
| Model | Logistic Regression, p95 latency ≈ 4.8 ms | MLflow |
| Training data | small CSV (`data/churn_v1.csv`) | repository |

## 2. Actual cost — local Minikube demonstration

| Item | Cost |
|---|---|
| Kubernetes (Minikube on a student laptop, WSL2 + Docker Desktop) | $0 |
| Compute (2 CPUs, 4 GB RAM allocated to Minikube) | $0 (existing hardware) |
| Docker Desktop (personal/education use) | $0 |
| MLflow tracking (local Docker Compose) | $0 |
| GitHub repository (private) | $0 (GitHub Free) |
| GitHub Actions CI | $0 (within 2,000 free minutes/month) |
| GHCR image storage | $0 (public package, or under 500 MB if private) |
| **Total cash cost** | **$0** |

The only real cost is the laptop's electricity while Minikube runs, which is negligible.

## 3. CI/CD and registry usage

**Assumptions**
- One CI run (tests + security scan + Docker build + push) ≈ 6 minutes.
  Dependency installation alone took ~97 s and the full image build ~150 s locally.
- About 60 runs per month during active development (3 members, PRs and pushes).

| Item | Estimate | Included in GitHub Free | Cost |
|---|---|---|---|
| CI minutes | 60 × 6 = ~360 min/month | 2,000 min/month | $0 |
| GHCR storage (private) | first image ~219 MB; later images add only changed layers | 500 MB, shared with Actions artifacts | $0 if old tags are cleaned up |
| GHCR storage (public package) | free for public packages | — | $0 |

**Risk:** every commit publishes a new SHA-tagged image. Shared layers (Python base and
dependencies) are stored once, so each new image adds only a few MB. A change to
`requirements.txt` rebuilds the large dependency layer (~200 MB) and can exhaust the
500 MB private allowance. Mitigation: make the package public or delete unused tags.
The SHA tag referenced by `k8s/deployment.yaml` must never be deleted.

## 4. Model training

Training three scikit-learn models (Logistic Regression, Random Forest, Gradient Boosting)
on a small tabular dataset takes seconds on a standard CPU. No GPU is required.

| Where | Cost |
|---|---|
| Developer laptop | $0 |
| GitHub-hosted runner (inside the CI minutes above) | $0 |

## 5. Hypothetical production deployment (AWS)

**Assumptions**
- Managed Kubernetes (Amazon EKS), standard version support.
- 2 worker nodes (t3.small: 2 vCPU, 2 GiB) for high availability across availability zones.
- 730 hours per month, on-demand pricing, light traffic.

| Component | Calculation | Monthly cost |
|---|---|---|
| EKS control plane | $0.10/h × 730 h | $73.00 |
| Worker nodes | 2 × t3.small × $0.0208/h × 730 h | $30.37 |
| Node disks (EBS gp3) | 2 × 20 GB × ~$0.08/GB | ~$3.20 |
| Load balancer (to replace NodePort) | ~$0.0225/h × 730 h + light usage | ~$18.00 |
| Logs and monitoring (CloudWatch, light) | estimate | ~$5.00 |
| Data transfer out (light API traffic) | estimate | ~$2.00 |
| Container registry (GHCR public) | — | $0 |
| CI/CD (GitHub Actions Free) | — | $0 |
| **Total** | | **≈ $131 / month** |

The fixed EKS control-plane fee is more than half of the bill. Our two pods use only
~250 MiB of memory together, so the cluster is heavily underutilised at this scale.

## 6. Cheaper alternatives

| Option | Approx. monthly cost | Trade-off |
|---|---|---|
| Single t3.small VM running k3s (lightweight Kubernetes) | ~$18 | No managed control plane, single point of failure |
| Same, with 1-year reserved/savings pricing | ~$12 | Commitment required |
| Spot instances for worker nodes | 50–70% cheaper nodes | Nodes can be interrupted; acceptable only with 2+ replicas |
| Serverless container (e.g. Cloud Run / Fargate) | pay per request, near $0 at low traffic | Cold starts; less control |

## 7. Recommendation

For a low-traffic internal churn service, a small k3s VM (~$18/month) is the most cost-effective
production option. EKS (~$131/month) is justified only when the team needs managed upgrades,
multi-node high availability or runs many services on the same cluster.

## 8. Sources

- AWS EKS pricing: https://aws.amazon.com/eks/pricing/
- AWS EC2 on-demand pricing: https://aws.amazon.com/ec2/pricing/on-demand/
- GitHub Actions billing: https://docs.github.com/en/billing/concepts/product-billing/github-actions

## 9. Part 2 · Qwen inference cost

The final Qwen2.5 1.5B Q4 benchmark measured 11,564 tokens for ten chats with the current agent and 6,003 when complete inputs went directly to the tool. Both passed 10/10 routing and response checks. At the assumed token prices, the projected cost per 1,000 chats fell from $0.195420 to $0.097065 (50.3% less). The optimized route runs only in the benchmark.

See [FinOps methods and assumptions](docs/FINOPS.md) and [per-request evidence](docs/qwen-benchmark.json).
