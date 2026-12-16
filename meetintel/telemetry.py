"""Optional request tracing. Export only method and status, never request data."""


def configure(endpoint):
    if not endpoint:
        return None, None
    try:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError as error:
        raise RuntimeError("Install requirements-otel.txt to enable tracing.") from error
    provider = TracerProvider(resource=Resource.create({"service.name": "meetintel-api"}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, timeout=5)))
    return provider, provider.get_tracer("meetintel.api")
