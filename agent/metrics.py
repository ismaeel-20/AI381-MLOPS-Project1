"""PLACEHOLDER (owner: Ismaeel). Replace with Prometheus metrics. Contract: docs/CONTRACT.md §4."""


def record_request(status: str, latency_s: float, blocked: bool) -> None:
    pass


def record_tokens(tokens_in: int, tokens_out: int, model: str) -> None:
    pass


def record_tool_call(name: str, status: str, latency_s: float) -> None:
    pass


def record_prediction(probability: float) -> None:
    pass


def render() -> tuple[bytes, str]:
    return b"", "text/plain; version=0.0.4; charset=utf-8"
