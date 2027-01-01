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

- `choose_model.py` (Lab 6) picked `<MODEL IT PICKED>` for our laptop (<RAM> GB RAM, no GPU).
- We serve `qwen2.5:1.5b-instruct-q4_K_M` with **Ollama** instead. Qwen2.5 3B has a research-only
  licence and took about twice as long (p50 15.1 s vs 7.3 s); see [docs/LLM_MEMO.md](docs/LLM_MEMO.md) §1–2.
- **Why Ollama and not vLLM:** vLLM on CPU never became ready within 7 GB of memory (killed while
  loading or reserving the KV cache). Ollama runs the same model in 4-bit with 1.5 GB. See
  [docs/LLM_MEMO.md](docs/LLM_MEMO.md) §3.
