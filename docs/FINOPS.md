# Cost per 1,000 requests

## What the team actually served

Waleed's [Ollama results](https://github.com/ismaeel-20/AI381-MLOPS-Project1/blob/c26d5c8ccdcd03b27e68b5d01f0df41d220490da/docs/llm-results/seed-qwen2.5-1.5b-q4.json) for Qwen2.5 1.5B Q4 cover 10 seed requests. They consumed 10,220 input and 578 output tokens in 42.638 summed seconds. Nearest-rank p95 was 6.803 s. Four passed, including just one of five Arabic cases. Four responses invoked the tool. Recheck the final model and guardrails on the full team suite before release.

At illustrative USD rates of $0.15 per million input tokens and $0.60 per million output tokens, that mix costs (10,220 × 0.15 + 578 × 0.60) / 1,000,000 = $0.0018798 per batch, **$0.18798 per 1,000 requests** or $1.8798 for 10,000. At 4 passes per 10 the equivalent is $0.46995 per 1,000 passing cases. These are planning assumptions, not provider quotes or actual charges.

## Measured optimization

I tested exact response reuse in an isolated benchmark on a local CPU using llama.cpp, Llama 3.2 1B Instruct Q4_K_M, five threads, one slot, 4,096 context, temperature zero and an 80-token cap. Each arm ran six synthetic final-answer prompts twice in order with the actual agent system prompt. The harness supplies fixed probabilities in the question to isolate answer generation. It does not time guardrails, tool selection, Part 1 or network hops to Kubernetes.

| Per 12 requests | No response cache | Empty cache then reuse |
|---|---:|---:|
| Calls to LLM | 12 | 6 |
| Input / output tokens | 5,040 / 402 | 2,520 / 201 |
| Tokens per request | 453.5 | 226.75 |
| Mean seconds | 1.607 | 0.746 |
| p95 seconds | 2.627 | 2.539 |
| Sequential requests/s | 0.622 | 1.340 |
| USD per request | 0.00008310 | 0.00004155 |
| USD per 1,000 | 0.08310 | 0.04155 |
| USD per 10,000 | 0.8310 | 0.4155 |
| Expected integer percent and risk word | 4/12 | 4/12 |

**Decision.** The 50% hit rate halved billable tokens. Tail latency still included slow misses. The test is small, the second arm had a warm server and the quality check only looks for two strings. For example the model answered 83% for a 21% case. Caching preserves mistakes. Keep it disabled for customers. If adopted, check guardrails first, isolate tenants, key on sanitized inputs and model, tool and prompt versions, expire entries quickly and never cache errors or PII. Measure real repeat frequency and rerun Saif's gate before adoption.

## Capacity and reproducibility

A hypothetical always-on 4-vCPU, 16-GiB host at $0.20/h costs $146 for 730 h or $14.60 per 1,000 at 10,000 monthly requests. Fixed spend does not fall when cache hits rise. At the measured Qwen mix the nominal crossover is about 776,678 requests/month. At 4.264 s per request a single serial worker could only handle about 616,000/month at full utilization. Validate concurrency and memory first. Local runs incurred no API fees. Electricity, storage, engineering time, egress and quality differences are excluded.

From the repo root, serve the model on loopback with llama-server using flags `-ngl 0 -t 5 -c 4096 -np 1 --alias llama3.2-1b --port 18182 --jinja` and `-m` pointing to the GGUF. Run `python scripts/finops.py > repeat.json`. Compare against [raw output](benchmark.json). For the deployed chat endpoint use `python scripts/load_test.py --golden messages.jsonl -n 100` with one message field per line. Record the dashboard over the same time window. Never mix these separate workloads in one savings claim.
