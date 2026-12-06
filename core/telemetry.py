"""OpenTelemetry instrumentation hooks for REVERSE-X tracing and metrics."""

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider


def configure_telemetry(service_name: str = "reverse-x") -> trace.Tracer:
    """Initialize OpenTelemetry TracerProvider without requiring an external collector."""
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    trace.set_tracer_provider(provider)
    return trace.get_tracer(service_name)
