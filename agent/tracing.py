"""PLACEHOLDER (owner: Ismaeel). Replace with OpenTelemetry tracing. Contract: docs/CONTRACT.md §4."""

from contextlib import contextmanager


class _NoopSpan:
    def set_attribute(self, key, value) -> None:
        pass


@contextmanager
def trace_span(name: str, **attributes):
    yield _NoopSpan()
