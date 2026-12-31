"""Paired, isolated Qwen experiment. Run as python -m scripts.measure_qwen."""
import json
import math
import statistics
import time
from pathlib import Path

from fastapi.testclient import TestClient

from agent import main
from agent.extract import extract_facts
from agent.llm_client import LLM_MODEL, LLMReply, OpenAIChatClient, ToolCallRequest
from agent.prompts import missing_fields, prediction_line, same_language


class DirectTool:
    """Benchmark only. Skip the LLM routing round for complete validated input."""
    def __init__(self, backend):
        self.backend = backend

    def chat(self, messages, tools=None):
        if tools and messages[-1]["role"] == "user":
            facts = extract_facts(messages[-1]["content"])
            if not missing_fields(facts):
                call = ToolCallRequest("call_auto", "predict_churn", json.dumps(facts))
                return LLMReply("", [call])
        return self.backend.chat(messages, tools=tools)


def evaluate(client, case):
    start = time.perf_counter()
    data = client.post("/chat", json={"message": case["message"]}).raise_for_status().json()
    elapsed = time.perf_counter() - start
    calls = data["tool_calls"]
    answer = data["answer"]
    ok = bool(answer.strip()) and not data["blocked"] and same_language(answer, case["message"])
    if case["expect"] == "tool":
        expected = case["expected_probability"]
        ok = (ok and len(calls) == 1 and calls[0]["name"] == "predict_churn"
              and calls[0]["args"] == case["args"] and calls[0]["result"] == expected
              and prediction_line(expected, case["message"]) in answer and data["tokens_out"] > 0)
    else:
        ok = (ok and not calls and not data["tokens_in"] and not data["tokens_out"]
              and not main.PROBABILITY_PATTERN.search(answer))
    return {"id": case["id"], "passed": ok, "in": data["tokens_in"], "out": data["tokens_out"],
            "seconds": round(elapsed, 5), "tools": len(calls)}


def summarize(rows):
    ts = sorted(r["seconds"] for r in rows)
    tin = sum(r["in"] for r in rows)
    tout = sum(r["out"] for r in rows)
    return {"n": len(rows), "passed": sum(r["passed"] for r in rows),
            "in": tin, "out": tout, "mean_s": statistics.mean(ts),
            "p95_s": ts[math.ceil(.95*len(ts))-1], "rps": len(rows)/sum(ts),
            "usd_per_1000": (.15*tin+.60*tout)/1000/len(rows), "rows": rows}


def benchmark():
    cases = [json.loads(line) for line in Path("docs/seed_questions.jsonl").read_text(
        encoding="utf8").splitlines() if line.strip()]
    llm = OpenAIChatClient()
    variants = {"baseline": llm, "direct": DirectTool(llm)}
    runs = {name: [] for name in variants}
    with TestClient(main.app) as client:
        try:
            for i, case in enumerate(cases):
                # Alternate order to reduce bias from warming and prompt caching.
                for name in list(variants)[::1 if i % 2 == 0 else -1]:
                    main.app.dependency_overrides[main.get_llm] = lambda: variants[name]
                    row = evaluate(client, case)
                    runs[name].append(row)
                    print(name, row, flush=True)
        finally:
            main.app.dependency_overrides.pop(main.get_llm, None)
    result = {name: summarize(rows) for name, rows in runs.items()}
    print("QWEN_RESULT " + json.dumps({"model": LLM_MODEL, **result}), flush=True)
    if not all(v["passed"] == len(cases) for v in result.values()):
        raise SystemExit("Check routing, model availability and prediction quality")


if __name__ == "__main__":
    benchmark()
