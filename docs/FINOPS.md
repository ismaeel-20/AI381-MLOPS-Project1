# Part 2 | Cost per 1,000 chats

The final Qwen2.5 1.5B Q4 benchmark measured 11,564 tokens for ten chats with the current agent and 6,003 when complete inputs went directly to the tool. Both passed 10/10 routing and response checks. At the assumed token prices, the projected cost per 1,000 chats fell from $0.195420 to $0.097065 (50.3% less). The optimized route runs only in the benchmark.

## Paired experiment

[CPU benchmark run](https://github.com/ismaeel-20/AI381-MLOPS-Project1/actions/runs/52959516256/job/163968647537) · [Raw timings and usage](qwen-benchmark.json) · [Seed cases](seed_questions.jsonl) · [Experiment code](../scripts/measure_qwen.py)

The runner used Ollama 0.40.26 with `qwen2.5:1.5b-instruct-q4_K_M`, a warmed model, the FastAPI test client and the real Part 1 HTTP prediction service. Both variants used the same five Arabic and five English requests. The execution order alternated by case. Seven cases supplied all five fields. Three asked for clarification without an LLM call, so the denominator includes three successful zero-token replies in each arm.

The baseline asks Qwen to select a tool. In the experimental route, when all fields are available, the benchmark supplies the initial tool request directly using the parsed values. The real tool validates the arguments and predicts churn. Qwen still produces the follow-up suggestion. Both arms keep the same formatted risk and probability rules.

| Measurement | Current agent | Direct tool experiment |
|---|---:|---:|
| Cases passing | 10/10 | 10/10 |
| Tool calls | 7 | 7 |
| Input tokens | 11076 | 5847 |
| Output tokens | 488 | 156 |
| Tokens per chat | 1156.4 | 600.3 |
| Mean seconds | 2.46406 | 1.29087 |
| p95 seconds | 5.53824 | 3.63408 |
| Serial chats per second | 0.40583 | 0.77467 |
| Projected USD per 1,000 | 0.195420 | 0.097065 |
| Projected USD per 10,000 | 1.95420 | 0.97065 |

The checks compare arguments, model probability, risk line and language for predictions. For incomplete cases they check a nonempty same-language response without a probability, inference or a tool call. They do not grade the quality of retention advice or replace the full guardrail and golden-set gate. With ten requests, nearest-rank p95 is the maximum. These times include local inference and HTTP tool calls but exclude Minikube routing.

## Pricing and decision

The dashboard uses illustrative rates of $0.15 per million input tokens and $0.60 per million output tokens. Projected USD per 1,000 = (0.15 × input tokens + 0.60 × output tokens) / (1,000 × chats). No hosted-model fee was incurred. This is a token-equivalent comparison, not a cloud bill.

At $0.20/h for an illustrative always-on 4-vCPU, 16 GiB host, 730 hours cost $146. That is $14.60 per 1,000 at 10,000 monthly chats. Lower token use only reduces fixed spending if it changes the capacity needed. At baseline rates, equal spend occurs near 747,109 chats/month. Check throughput and concurrency before assuming that volume fits. Hardware depreciation, electricity, storage, egress and operations are excluded.

Keep the deployed route until the full team suite checks ambiguous cases and guardrails. Direct routing saves one model decision for complete cases but relies on the extraction rules. The earlier [Llama cache trial](benchmark.json) used repeated prompts and a different model. Its 50% hit rate is unrelated to the Qwen estimate.

## Reproduction

From the repository root run the qwen job in [monitoring.yml](../.github/workflows/monitoring.yml), or use its environment variables with the Part 1 API on port 8000 and Ollama on 11434. Run `python -m scripts.measure_qwen`. Read the QWEN_RESULT line. For the deployed agent, forward its port and run `python scripts/load_test.py --golden eval/golden_set.jsonl -n 38` after the evaluation branch lands. Record model tag, usage, p95, quality and a Grafana screenshot for the same interval.
