"""OpenTelemetry tracing. Off unless OTEL_EXPORTER_OTLP_ENDPOINT is set, so it costs nothing by default.

Spans are made by hand rather than by auto-instrumentation, so you can read exactly what's traced.
The trace context also travels through the outbox, so one booking's trace continues in the worker.
"""
from contextlib import contextmanager

from opentelemetry import propagate, trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from . import config

if config.OTEL_ENDPOINT:
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

    provider = TracerProvider(resource=Resource.create({"service.name": "carebook-api", "service.version": config.VERSION}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{config.OTEL_ENDPOINT.rstrip('/')}/v1/traces")))
    trace.set_tracer_provider(provider)

tracer = trace.get_tracer("carebook.api")


@contextmanager
def span(name, **attributes):
    with tracer.start_as_current_span(name, attributes={k: v for k, v in attributes.items() if v is not None}) as s:
        yield s


def current_traceparent():
    """The current trace context as a W3C traceparent string, to store with an outbox row."""
    carrier = {}
    propagate.inject(carrier)
    return carrier.get("traceparent")


def trace_id():
    context = trace.get_current_span().get_span_context()
    return format(context.trace_id, "032x") if context.is_valid else None
