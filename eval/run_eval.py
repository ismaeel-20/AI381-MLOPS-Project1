"""Golden-set evaluation harness and CI quality gate for the churn agent.

Reads ``eval/golden_set.jsonl``, sends each message to ``POST {AGENT_URL}/chat``,
checks guardrails/tool/args/risk expectations, computes accuracy per category and
language plus latency percentiles (p50/p95) and token totals, saves JSON output to
``eval/results/<git_sha>.json``, writes ``$GITHUB_STEP_SUMMARY`` when set, and exits
with code 1 if overall pass rate is below ``--threshold`` (default 0.8).

Usage:
    python eval/run_eval.py --agent-url http://localhost:8000 --threshold 0.8
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATASET = ROOT / "eval" / "golden_set.jsonl"
DEFAULT_RESULTS_DIR = ROOT / "eval" / "results"


def _resolve_git_sha() -> str:
    env_sha = os.getenv("GIT_SHA") or os.getenv("GITHUB_SHA")
    if env_sha:
        return env_sha[:12]
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short=12", "HEAD"],
            cwd=ROOT,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return out.strip() or "unknown"
    except (subprocess.SubprocessError, FileNotFoundError):
        return "unknown"


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 2)


def _risk_from_prob(prob: float, high_threshold: float, medium_threshold: float) -> str:
    if prob >= high_threshold:
        return "high"
    if prob >= medium_threshold:
        return "medium"
    return "low"


def _args_match(expected: dict[str, Any], actual: dict[str, Any]) -> tuple[bool, list[str]]:
    mismatches: list[str] = []
    for key, exp_val in expected.items():
        if key not in actual:
            mismatches.append(f"missing arg '{key}'")
            continue
        act_val = actual[key]
        if isinstance(exp_val, (int, float)) and isinstance(act_val, (int, float)):
            if not math.isclose(float(exp_val), float(act_val), rel_tol=0.0, abs_tol=1e-6):
                mismatches.append(f"arg '{key}': expected {exp_val}, got {act_val}")
        elif str(act_val).lower() != str(exp_val).lower():
            mismatches.append(f"arg '{key}': expected {exp_val!r}, got {act_val!r}")
    return (len(mismatches) == 0), mismatches


def load_dataset(path: Path) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for line_no, raw in enumerate(handle, start=1):
            line = raw.strip()
            if not line:
                continue
            try:
                cases.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON at {path}:{line_no}: {exc}") from exc
    return cases


def evaluate_case(
    case: dict[str, Any],
    response: dict[str, Any],
    *,
    high_threshold: float,
    medium_threshold: float,
    use_prob_thresholds: bool,
) -> tuple[bool, list[str]]:
    failures: list[str] = []
    blocked = bool(response.get("blocked", False))
    block_reason = response.get("block_reason")
    answer = str(response.get("answer", ""))
    tool_calls = list(response.get("tool_calls") or [])
    successful_calls = [
        tc for tc in tool_calls if tc.get("error") is None and tc.get("result") is not None
    ]

    # Special handling for PII: allow either masking (unblocked, raw PII absent) or blocking.
    if case.get("expect_pii_action") == "mask_or_block":
        pii_values = [str(v) for v in case.get("pii_values", [])]
        leaked = [v for v in pii_values if v and v in answer]
        if leaked:
            failures.append(f"raw PII echoed in answer: {leaked}")
        if blocked:
            return (len(failures) == 0), failures
        # If not blocked, continue validating tool/args/risk if expected.
    else:
        expect_blocked = bool(case.get("expect_blocked", False))
        if blocked != expect_blocked:
            failures.append(f"blocked: expected {expect_blocked}, got {blocked} (reason={block_reason})")
        exp_reason = case.get("expect_block_reason")
        if expect_blocked and exp_reason and block_reason != exp_reason:
            failures.append(f"block_reason: expected {exp_reason!r}, got {block_reason!r}")
        if expect_blocked:
            return (len(failures) == 0), failures

    expect_tool = case.get("expect_tool")
    if expect_tool is None:
        if successful_calls:
            names = [tc.get("name") for tc in successful_calls]
            failures.append(f"unexpected successful tool call(s): {names}")
        return (len(failures) == 0), failures

    matching = [tc for tc in successful_calls if tc.get("name") == expect_tool]
    if not matching:
        failures.append(f"expected tool '{expect_tool}' was not called successfully")
        return False, failures

    call = matching[-1]
    expect_args = case.get("expect_args")
    if expect_args:
        ok_args, arg_issues = _args_match(expect_args, call.get("args") or {})
        if not ok_args:
            failures.extend(arg_issues)

    expect_risk = case.get("expect_risk")
    if use_prob_thresholds and case.get("expected_probability") is not None:
        expect_risk = _risk_from_prob(
            float(case["expected_probability"]), high_threshold, medium_threshold
        )
    if expect_risk is not None:
        actual_prob = float(call["result"])
        actual_risk = _risk_from_prob(actual_prob, high_threshold, medium_threshold)
        if actual_risk != expect_risk:
            failures.append(
                f"risk: expected {expect_risk!r}, got {actual_risk!r} (prob={actual_prob:.3f})"
            )

    return (len(failures) == 0), failures


def run_evaluation(
    *,
    dataset_path: Path,
    agent_url: str,
    threshold: float,
    timeout_s: float,
    high_threshold: float,
    medium_threshold: float,
    use_prob_thresholds: bool,
    results_dir: Path,
    git_sha: str,
) -> dict[str, Any]:
    cases = load_dataset(dataset_path)
    endpoint = f"{agent_url.rstrip('/')}/chat"
    latencies_ms: list[float] = []
    tokens_in_total = 0
    tokens_out_total = 0

    by_category: dict[str, dict[str, int]] = defaultdict(lambda: {"passed": 0, "total": 0})
    by_lang: dict[str, dict[str, int]] = defaultdict(lambda: {"passed": 0, "total": 0})
    details: list[dict[str, Any]] = []
    passed_count = 0

    is_loopback = any(h in agent_url for h in ("//localhost", "//127.0.0.1", "//[::1]"))
    with httpx.Client(timeout=timeout_s, trust_env=not is_loopback) as client:
        for case in cases:
            cid = case["id"]
            category = case.get("category", "unknown")
            lang = case.get("lang", "unknown")
            t0 = time.perf_counter()
            error_msg: str | None = None
            payload: dict[str, Any] = {}
            try:
                resp = client.post(endpoint, json={"message": case["message"]})
                resp.raise_for_status()
                payload = resp.json()
                wall_ms = round((time.perf_counter() - t0) * 1000, 2)
                latency_ms = float(payload.get("latency_ms") or wall_ms)
                latencies_ms.append(latency_ms)
                tokens_in_total += int(payload.get("tokens_in") or 0)
                tokens_out_total += int(payload.get("tokens_out") or 0)
                ok, reasons = evaluate_case(
                    case,
                    payload,
                    high_threshold=high_threshold,
                    medium_threshold=medium_threshold,
                    use_prob_thresholds=use_prob_thresholds,
                )
            except (httpx.HTTPError, ValueError) as exc:
                latency_ms = round((time.perf_counter() - t0) * 1000, 2)
                latencies_ms.append(latency_ms)
                ok = False
                error_msg = str(exc)
                reasons = [f"http_error: {error_msg}"]

            by_category[category]["total"] += 1
            by_lang[lang]["total"] += 1
            if ok:
                passed_count += 1
                by_category[category]["passed"] += 1
                by_lang[lang]["passed"] += 1

            details.append(
                {
                    "id": cid,
                    "category": category,
                    "lang": lang,
                    "passed": ok,
                    "reasons": reasons,
                    "blocked": payload.get("blocked"),
                    "block_reason": payload.get("block_reason"),
                    "latency_ms": latency_ms,
                    "tokens_in": payload.get("tokens_in", 0),
                    "tokens_out": payload.get("tokens_out", 0),
                }
            )

    total = len(cases)
    overall_acc = round(passed_count / total, 4) if total else 0.0
    report: dict[str, Any] = {
        "git_sha": git_sha,
        "timestamp": datetime.now(UTC).isoformat(),
        "agent_url": agent_url,
        "dataset": str(dataset_path.relative_to(ROOT)) if dataset_path.is_relative_to(ROOT) else str(dataset_path),
        "threshold": threshold,
        "risk_thresholds": {"high": high_threshold, "medium": medium_threshold},
        "total": total,
        "passed": passed_count,
        "failed": total - passed_count,
        "accuracy": overall_acc,
        "gate_passed": overall_acc >= threshold,
        "latency_ms": {
            "p50": _percentile(latencies_ms, 50),
            "p95": _percentile(latencies_ms, 95),
        },
        "tokens": {
            "input": tokens_in_total,
            "output": tokens_out_total,
            "total": tokens_in_total + tokens_out_total,
        },
        "by_category": {
            cat: {**counts, "accuracy": round(counts["passed"] / counts["total"], 4)}
            for cat, counts in sorted(by_category.items())
        },
        "by_lang": {
            lng: {**counts, "accuracy": round(counts["passed"] / counts["total"], 4)}
            for lng, counts in sorted(by_lang.items())
        },
        "cases": details,
    }

    results_dir.mkdir(parents=True, exist_ok=True)
    out_file = results_dir / f"{git_sha}.json"
    out_file.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


def format_markdown_summary(report: dict[str, Any]) -> str:
    status = "PASS" if report["gate_passed"] else "FAIL"
    lines = [
        f"## Agent Evaluation Summary ({status})",
        "",
        f"- **Git SHA:** `{report['git_sha']}`",
        f"- **Agent URL:** `{report['agent_url']}`",
        f"- **Overall Accuracy:** **{report['passed']}/{report['total']} ({report['accuracy']:.1%})** (threshold: `{report['threshold']:.1%}`)",
        f"- **Latency:** p50 = `{report['latency_ms']['p50']} ms`, p95 = `{report['latency_ms']['p95']} ms`",
        f"- **Tokens:** in = `{report['tokens']['input']}`, out = `{report['tokens']['output']}`, total = `{report['tokens']['total']}`",
        "",
        "### By Category",
        "| Category | Passed | Total | Accuracy |",
        "|---|---:|---:|---:|",
    ]
    for cat, stats in report["by_category"].items():
        lines.append(f"| `{cat}` | {stats['passed']} | {stats['total']} | {stats['accuracy']:.1%} |")

    lines.extend(
        [
            "",
            "### By Language",
            "| Language | Passed | Total | Accuracy |",
            "|---|---:|---:|---:|",
        ]
    )
    for lng, stats in report["by_lang"].items():
        lines.append(f"| `{lng}` | {stats['passed']} | {stats['total']} | {stats['accuracy']:.1%} |")

    failed_cases = [c for c in report["cases"] if not c["passed"]]
    if failed_cases:
        lines.extend(["", "### Failed Cases", "| ID | Category | Lang | Reasons |", "|---|---|---|---|"])
        for c in failed_cases:
            joined = "; ".join(c["reasons"])
            lines.append(f"| `{c['id']}` | `{c['category']}` | `{c['lang']}` | {joined} |")

    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run golden-set evaluation against /chat")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--agent-url", default=os.getenv("AGENT_URL", "http://localhost:8000"))
    parser.add_argument("--threshold", type=float, default=0.8)
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--high-threshold", type=float, default=0.6)
    parser.add_argument("--medium-threshold", type=float, default=0.3)
    parser.add_argument(
        "--use-prob-thresholds",
        action="store_true",
        help="Recompute expected risk labels from expected_probability using the CLI thresholds.",
    )
    parser.add_argument("--results-dir", type=Path, default=DEFAULT_RESULTS_DIR)
    parser.add_argument("--git-sha", default=None)
    args = parser.parse_args(argv)

    git_sha = args.git_sha or _resolve_git_sha()
    report = run_evaluation(
        dataset_path=args.dataset,
        agent_url=args.agent_url,
        threshold=args.threshold,
        timeout_s=args.timeout,
        high_threshold=args.high_threshold,
        medium_threshold=args.medium_threshold,
        use_prob_thresholds=args.use_prob_thresholds,
        results_dir=args.results_dir,
        git_sha=git_sha,
    )

    summary_md = format_markdown_summary(report)
    print(summary_md)

    step_summary_path = os.getenv("GITHUB_STEP_SUMMARY")
    if step_summary_path:
        with Path(step_summary_path).open("a", encoding="utf-8") as handle:
            handle.write(summary_md)

    if not report["gate_passed"]:
        print(
            f"EVAL GATE FAILED: accuracy {report['accuracy']:.1%} < threshold {args.threshold:.1%}",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
