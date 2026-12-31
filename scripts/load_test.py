"""Send synthetic traffic or a JSONL file of messages to the real agent."""
import argparse
import json
import math
import time
import urllib.request
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("--url", default="http://127.0.0.1:8000")
parser.add_argument("-n", type=int, default=12)
parser.add_argument("--interval", type=float, default=0)
parser.add_argument("--drift", action="store_true")
parser.add_argument("--golden", type=Path)
args = parser.parse_args()
messages = []
if args.golden:
    messages = [json.loads(line)["message"] for line in args.golden.read_text(encoding="utf8").splitlines() if line.strip()]
    if not messages:
        parser.error("empty golden set")
if args.n < 1:
    parser.error("n must be positive")
times = []
tin = tout = errors = predictions = blocked = zero_token = 0
for i in range(args.n):
    contract = "two-year" if args.drift else ("month-to-month", "one-year", "month-to-month")[i % 3]
    message = (messages[i % len(messages)] if messages else
               f"Customer has been with us 5 months, pays 89.9 a month, {contract} contract, "
               "fiber internet, called support 3 times. Are they likely to churn?")
    req = urllib.request.Request(args.url.rstrip("/") + "/chat", json.dumps({"message": message}).encode(),
                                 {"Content-Type": "application/json"})
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=510) as response:
            data = json.load(response)
        tin += data["tokens_in"]
        tout += data["tokens_out"]
        blocked += int(data["blocked"])
        predictions += sum(c["result"] is not None for c in data["tool_calls"])
        # Missing information can legitimately bypass inference. Use the explicit
        # status header from instrumented agents instead of inferring failure from usage.
        errors += int(response.headers.get("X-Agent-Status") == "error" or
                      any(c.get("error") for c in data["tool_calls"]))
        zero_token += int(not data["blocked"] and not data["tokens_in"] and not data["tokens_out"])
    except (OSError, ValueError, KeyError) as exc:
        errors += 1
        print(type(exc).__name__)
    times.append(time.perf_counter() - start)
    print(i+1, "errors", errors, "predictions", predictions, flush=True)
    if i+1 < args.n:
        time.sleep(args.interval)
print(json.dumps(dict(requests=args.n, errors=errors, predictions=predictions, blocked=blocked, zero_token=zero_token,
                      tokens_in=tin, tokens_out=tout, p95_s=sorted(times)[math.ceil(.95*args.n)-1],
                      active_rps=args.n/sum(times), usd_per_1000=(.15*tin+.60*tout)/1000/args.n)))
