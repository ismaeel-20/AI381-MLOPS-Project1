"""OTLP/gRPC to Jaeger. Only explicitly selected fields leave the process."""
import os
import time
from contextlib import contextmanager

from opentelemetry import trace
from opentelemetry.trace import Status, StatusCode

from agent import metrics


def make_tracer():
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
    if not endpoint:
        return trace.NoOpTracerProvider().get_tracer("agent")

    from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(resource=Resource.create({
        "service.name": "churn-agent", "service.version": os.getenv("GIT_SHA", "local")
    }))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    return provider.get_tracer("agent")


tracer = make_tracer()


def failed(span, reason):
    span.set_status(Status(StatusCode.ERROR, reason))
    span.set_attribute("error.type", reason)


@contextmanager
def trace_span(name, **attributes):
    start = time.perf_counter()
    with tracer.start_as_current_span(name, attributes=attributes, record_exception=False,
                                      set_status_on_exception=False) as span:
        try:
            yield span
        except Exception as exc:
            # Do not export exception bodies, headers or validation inputs.
            failed(span, type(exc).__name__)
            span.record_exception(RuntimeError(type(exc).__name__),
                                  attributes={"exception.stacktrace": "redacted"})
            raise
        finally:
            if name == "llm.chat":
                elapsed = time.perf_counter() - start
                metrics.llm_latency.observe(elapsed)
                span.set_attribute("llm.latency_ms", elapsed * 1000)
