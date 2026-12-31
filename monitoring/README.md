# Churn agent operations

```mermaid
flowchart TD
  U[POST /chat] --> A[Agent]
  A --> G[Guardrails]
  G -->|allowed| E[Extract customer fields]
  E -->|missing data| Q[Ask for clarification]
  E -->|complete| L[Ollama]
  L -->|tool request| T[Agent tool]
  E -->|validated arguments| T
  T --> C[Part 1 /predict]
  C -->|probability| T
  T -->|result| L
  A -->|OTLP| J[Jaeger]
  A -->|metrics| P[Prometheus]
  P --> F[Grafana]
  P --> M[Alertmanager]
  CI[Tests and evaluation] --> Git[Reviewed main]
  Git --> Argo[Argo CD]
  Argo --> A
```

The agent extracts the five customer fields from Arabic or English text. A partial description can return a clarification with zero tokens and no llm.chat or tool span. This is a successful chat. Check X-Agent-Status for handled failures even if HTTP is 200. The agent orchestrates both LLM rounds for complete cases. There is no retrieval step in the tool-only design. Trace names follow the team contract. The root chat contains guardrails, llm.chat and tool.predict_churn spans as applicable. Validated tool values appear in traces, so use synthetic data only. No message text is exported. The lab Jaeger store is ephemeral.

## Install from the repository root

Use the Minikube context. Check `helm list -n monitoring` first. The example uses the existing release name monitoring. If your release differs, use its name throughout. Avoid a second Prometheus operator. For an existing installation, preserve the existing chart version and custom values when applying the settings below. Waleed's Service must have app=agent and port http on 8000. Set OTEL_EXPORTER_OTLP_ENDPOINT=http://jaeger:4317 on the agent. Use a single Uvicorn worker per pod.

```sh
kubectl config current-context
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm repo update
helm upgrade --install monitoring prometheus-community/kube-prometheus-stack -n monitoring --create-namespace -f monitoring/prometheus-values.yaml --wait --timeout 15m
kubectl apply --dry-run=server -k monitoring
kubectl apply -k monitoring
kubectl rollout status deployment/jaeger
kubectl get servicemonitor,prometheusrule
kubectl get svc -n monitoring
```

For GitOps sync the monitoring Application at path monitoring after Helm installs the CRDs. The chart runs in monitoring. The Kustomize resources explicitly target default alongside the agent, regardless of the Application's fallback namespace. In the existing lab cluster, the churn service in namespace churn is separate from the project Service in default. Check the namespace before a fault drill. Kustomize builds the labeled dashboard ConfigMap. Do not recursively apply Helm values or raw dashboard JSON. Use the existing Grafana Prometheus datasource uid prometheus. Use separate terminals for each forward.

```sh
kubectl port-forward svc/agent 8000:8000
kubectl port-forward svc/jaeger 16686:16686
kubectl -n monitoring port-forward svc/monitoring-grafana 3000:80
kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-stack-prometheus 9090:9090
kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-stack-alertmanager 9093:9093
```

Check http://localhost:9090/targets for agent UP and http://localhost:9090/rules for churn-agent. Use the chart credentials locally. Open http://localhost:3000/d/ai381-churn and http://localhost:16686 (service churn-agent). Wait for two scrapes before sending traffic.

## Objectives and drift

Target 99% success over 30 days among completed, validated chats. A handled LLM failure or any failed tool counts against the 1% error budget even when HTTP is 200. Policy refusals count as successful handling. This application SLI excludes invalid requests, crashes and unreachable pods, so a separate missing-scrape alert covers outages. At 10,000 chats the budget is 100 failures. Remaining fraction = 1 − observed failure fraction / 0.01. A negative value means overspend. No traffic means no ratio. On fresh clusters the window only covers available samples.

Five-minute errors above 5% for two minutes page at 5× budget burn. Secondary latency goal is 95% within 60 s, a provisional CPU allowance for multiple inference rounds. Review after a sustained load test. The alert requires five minutes over target. A single tool failure triggers the shorter demo alert.

Run python scripts/dashboard.py after a dataset change. Baselines use all 1,200 training CSV rows. Live features describe successful predictions only. Watch five-minute means, category proportions and prediction quantiles. A two-year share far above 20.42% indicates a changed mix. Check sample size, field normalization and an equivalent period before investigating quality with labels.

## Demonstration on disposable Minikube only

1. Run `python scripts/load_test.py -n 30 --interval 1`. Confirm predictions rise and select a trace containing both LLM and tool spans. Use `--drift` for two-year traffic. Verify model arguments in the trace.
2. Check `kubectl -n default get deployment churn-api` and note the original replica count. Coordinate with Argo self-healing. Only during the demo, run `kubectl -n default scale deployment churn-api --replicas=0` and repeat a known working prompt. Check the tool error panel, http://localhost:9090/alerts and the red tool span. An invalid_args error instead indicates argument validation, not an outage.
3. Immediately restore the original count (normally `kubectl -n default scale deployment churn-api --replicas=2`). Run `kubectl -n default rollout status deployment/churn-api`, repeat the request and verify a probability, successful trace and alert clearance after the one-minute window. Capture Grafana evidence during the same workload before and after recovery.
4. For cost assumptions and the isolated optimization experiment see [FinOps](../docs/FINOPS.md). For tests install requirements-dev.txt and run `python -m pytest tests/agent` from the repository root.
