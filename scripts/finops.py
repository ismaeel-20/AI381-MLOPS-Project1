"""Benchmark exact response reuse on synthetic, repeated post-tool requests."""
import argparse
import ast
import json
import math
import re
import statistics
import time
import urllib.request
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--url", default="http://127.0.0.1:18182/v1")
parser.add_argument("--model", default="llama3.2-1b")
args = parser.parse_args()
source = ast.parse(Path("agent/prompts.py").read_text(encoding="utf8"))
system = next(ast.literal_eval(n.value) for n in source.body if isinstance(n, ast.Assign)
              and n.targets[0].id == "SYSTEM_PROMPT")
cases = [(83, "high"), (15, "low"), (42, "medium"), (67, "high"), (21, "low"), (36, "medium")]


def run(reuse):
    cache, rows = {}, []
    for p, risk in cases * 2:
        start = time.perf_counter()
        question = (f"Customer on a monthly fiber contract with 3 support calls. "
                    f"The verified predict_churn tool result is {p/100}. "
                    "State the percentage, risk level and one retention tip in one short sentence.")
        payload = json.dumps(dict(model=args.model, temperature=0, max_tokens=80, messages=[
            dict(role="system", content=system), dict(role="user", content=question)])).encode()
        hit = reuse and payload in cache
        if hit:
            answer = cache[payload]
            tin = tout = 0
        else:
            req = urllib.request.Request(args.url + "/chat/completions", payload,
                                         {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=180) as response:
                data = json.load(response)
            answer = data["choices"][0]["message"]["content"]
            tin, tout = (data["usage"][key] for key in ("prompt_tokens", "completion_tokens"))
            if reuse:
                cache[payload] = answer
        seconds = time.perf_counter() - start
        ok = bool(re.search(rf"\b{p}\s*%", answer) and re.search(rf"\b{risk}\b", answer.lower()))
        rows.append(dict(expected=p, hit=hit, seconds=round(seconds, 6), tokens_in=tin,
                         tokens_out=tout, passed=ok, answer=answer))
    times = sorted(r["seconds"] for r in rows)
    cost = sum(r["tokens_in"] * .15 + r["tokens_out"] * .60 for r in rows) / 1e6
    return dict(requests=len(rows), passed=sum(r["passed"] for r in rows),
                tokens_in=sum(r["tokens_in"] for r in rows), tokens_out=sum(r["tokens_out"] for r in rows),
                mean_s=statistics.mean(times), p95_s=times[math.ceil(.95 * len(rows))-1],
                rps=len(times)/sum(times), usd_per_1000=1000*cost/len(rows), rows=rows)


print(json.dumps(dict(model=args.model, before=run(False), after=run(True)), indent=2))
