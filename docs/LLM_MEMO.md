# Model-Selection Memo: LLM for the Churn Agent

**Author:** Waleed · **Date:** 2026-12-31 · **Decision:** `qwen2.5:1.5b-instruct-q4_K_M` on Ollama, self-hosted

## 1. Decision

We use **Qwen2.5 1.5B Instruct** (4-bit). It gives some usable Arabic, answers in about 7 seconds on our CPU, and has a
licence that allows a telecom company to use it commercially. No other candidate has all three.

- **Qwen2.5 3B** writes better Arabic, but its licence is for research and evaluation only, and it takes twice as long.
- **Llama 3.2 1B** gave no usable Arabic suggestion, and Arabic is not one of its officially supported languages.

The weak point of the choice is Arabic writing quality (§4). We reduce that risk in code instead of trusting the model.

## 2. Comparison

All numbers were measured on the same laptop (i7-13620H, no GPU), minikube with 8 CPUs and 7 GB, Ollama 0.40.26,
temperature 0, one model loaded at a time.

| Criterion | **Qwen2.5 1.5B** (chosen) | Llama 3.2 1B | Qwen2.5 3B |
|---|---|---|---|
| Golden set, full agent (38 cases) | 38/38 | 38/38 | 38/38 |
| **Model alone**: correct tool decision and values (18 questions) | **8/18** | 3/18 | 7/18 |
| Model alone, Arabic questions that need the tool | 1/8 | 0/8 | 2/8 |
| Arabic suggestions with concrete, fitting advice (8 cases, judged by an AI assistant, see §9) | **2/8** | 0/8 | 4/8 |
| Latency per prediction, p50 / p95 (16 cases) | **7.3 s / 9.4 s** | 6.5 s / 18.6 s | 15.1 s / 17.4 s |
| Tokens per prediction, in / out | 1,576 / 70 | 1,304 / 118 | 1,576 / 87 |
| Memory in use | 1.5 GB | 1.2 GB | 2.5 GB |
| Download size | 0.99 GB | 0.81 GB | 1.9 GB |
| Licence | Apache 2.0 | Llama 3.2 Community | Qwen Research |
| Commercial use | Yes | Yes, with conditions | **No** |
| Arabic officially supported | Yes | No | Yes |

### Why "38/38" does not decide anything

All three models pass the golden set because the agent no longer depends on the model for the hard part. We first ran
the models alone and they **changed customer values silently**: "5 شهور" (5 months) became 60 months, which returns a
real-looking probability for the wrong customer. A better prompt and the larger model did not fix it (best result:
12/18). So the code now reads the five values from the message, makes sure the tool is called, and writes the
probability and risk level. The model decides nothing numeric; it writes the retention suggestion.

The golden set therefore tests the **agent**. The "model alone" rows are the ones that compare the **models**. They use
the prompt from before the fix (commit `c26d5c8`).

## 3. Serving: why Ollama and not vLLM

We tried vLLM 0.27.0 on CPU first, with Qwen2.5 1.5B in bfloat16. It never became ready within 7 GB:

| Attempt | Result |
|---|---|
| Memory limit 5.5 GiB | Killed (out of memory) while loading the 2.88 GiB weights |
| Memory limit 6.2 GiB | Loaded, then killed when reserving the KV cache, after 4.5 minutes |
| 6.2 GiB, no compilation, one request at a time | Used 6.80 of 6.84 GiB; the Kubernetes API stopped answering |

Ollama runs the same model in 4-bit with 1.5 GB. It starts in 74 s including the download and 16 s from the cached
volume. vLLM's main advantage is batching many requests on a GPU, which we do not have. Both expose the same
OpenAI-compatible API, so moving to vLLM later changes only `k8s/llm.yaml` ([vLLM manifest](vllm/llm-vllm.yaml)).

## 4. Arabic quality

The LLM cannot change the probability or risk level in an Arabic answer, because code writes them. The suggestion after
them is the model's own text.

| Model | Case | Suggestion | Comment |
|---|---|---|---|
| Qwen2.5 1.5B | `ar-norm-01` | نرجو تقديم عرض خصم على العقده أو حل مشكلات الدعم المستمرة. | Useful, with a grammar mistake |
| Qwen2.5 1.5B | `ar-norm-02` | هذا زبون مريح من الخسارة، لا تقلق. لا تقلق. | Clumsy, no advice |
| Llama 3.2 1B | `ar-norm-01` | يتركنا في خطر high. | Mixed languages, no advice |
| Llama 3.2 1B | `ar-norm-03` | عقبة سنة، صارلها سنة ونص، بتدفع 70، نتها فايبر، واتصلت 6 مرات بالدعم هالشهر وهي معصبة. | Repeats the staff member's message |
| Qwen2.5 3B | `ar-norm-06` | نصيحة للحفاظ على هذا الزبون: تقييم الفاتورة وتقديم خصم على الدفع المسبق. | Useful and clear |

When a suggestion is empty, repeats a probability or switches language, the agent replaces it with a fixed one. This
happened in 3 of 8 cases for Qwen2.5 1.5B, 1 for Llama and 3 for Qwen2.5 3B. The checks do not catch clumsy or unhelpful
Arabic: Llama passed them 7 times without one useful suggestion. Until a better model is available, the staff member
should treat the suggestion as a hint and rely on the probability line.

## 5. Cost

Self-hosting has no price per token, but the machine costs money all the time. For comparison we priced the same
traffic on an API model, **calculated from the list price, not measured**:

| | Self-hosted Qwen2.5 1.5B | Claude Haiku 5.5 API |
|---|---|---|
| Price basis | $146/month for an always-on 4-vCPU, 16 GiB host (assumption from [FINOPS.md](FINOPS.md)) | $0.10 / $0.50 per million input / output tokens |
| 1,000 predictions | Fixed cost, does not depend on volume | about $0.19 |
| 10,000 predictions a month | $146 | about $1.93 |
| Break-even | about 758,000 predictions a month | |

The API estimate uses our token counts. Its tokenizer counts differently and it may add thinking tokens, so the real
bill would be higher.

[FINOPS.md](FINOPS.md) gives a break-even near 747,000. It uses illustrative token rates and counts every chat, including
the ones that never reach the LLM. This memo uses one real price list and counts only predictions. Both lead to the same
conclusion.

**The API is much cheaper at our volume**, and one replica could not even reach the break-even point: at 7.2 s per
prediction it can serve about 366,000 a month. We do not self-host to save money. We do it for the reason in §6.

## 6. Where the data goes

Messages describe real customers: how long they have been with the company, what they pay and when they complained.

- **Self-hosted:** the message stays in our cluster. Phone numbers, emails and IDs are also masked before the model.
- **External API:** the message leaves the company, and usually the country.

Jordan's Personal Data Protection Law (No. 24 of 2023, in force since 17 March 2024) allows transfers abroad only under
conditions, including that the recipient gives adequate protection. An API could be possible after legal review, but
self-hosting avoids the question. This is our reading for a course project, not legal advice.

## 7. Licences

We read the licence text shipped with each model (`ollama show --license`).

- **Qwen2.5 1.5B, Apache 2.0:** commercial use, changes and redistribution are allowed.
- **Llama 3.2 Community:** commercial use is allowed. Redistributing it requires showing "Built with Llama", and
  companies above 700 million monthly users need a separate licence from Meta.
- **Qwen2.5 3B, Qwen Research:** non-commercial only, defined as "research or evaluation purposes". It is fine for this
  comparison but not for a telecom company's product. Most other Qwen2.5 sizes are Apache 2.0, so check each size.

## 8. When we would change this decision

| If this happens | Then |
|---|---|
| We get a GPU | Test Qwen2.5 7B (Apache 2.0) on vLLM |
| Staff find the Arabic suggestions unhelpful | Use the fixed suggestions only, or ask Alibaba Cloud for a commercial licence for 3B |
| Legal approves sending masked data abroad | Test an API model; it is cheaper below about 758,000 predictions a month |
| Several staff use it at the same time and wait too long | Add replicas or a GPU; Ollama serves one request at a time here |

## 9. Limits of this evaluation

- The sets are small (38 and 18 questions), so one case moves a score by 3 to 6 points.
- We wrote the 18 questions, and the golden set includes several of the same ones. The extraction rules were improved
  with one golden-set case, so 38/38 is not a score on unseen data.
- An AI assistant (Claude Code) judged the 8 Arabic suggestions per model. The judgement is subjective and a native
  speaker on the team should confirm it from the [saved suggestions](llm-results/memo/).
- Latency is for one user at a time on a laptop, through a port-forward, with the agent process outside the cluster.
- The models are 4-bit. Full-precision versions may be better, but they do not fit in our memory.

## 10. Evidence and sources

- Raw results: [golden set, suggestions and the 8 extra questions](llm-results/memo/), [seed-question runs](llm-results/)
- Licences: [Qwen2.5 release](https://qwenlm.github.io/blog/qwen2.5/), [Llama 3.2 licence](https://developer.meta.com/ai/llama3_2/license/)
- Languages: [Qwen2.5 1.5B card](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct), [Llama 3.2 on Ollama](https://ollama.com/library/llama3.2)
- API price: [Claude Haiku 5.5](https://platform.claude.com/docs/en/models/haiku-5-5/overview) (read 2026-12-31)
- Data law: [Ministry of Digital Economy FAQ](https://modee.gov.jo/EN/Pages/FAQs) (question 13), [Clyde & Co summary](https://www.clydeco.com/en/insights/2023/10/jordan-issues-first-personal-data-protection-law)
