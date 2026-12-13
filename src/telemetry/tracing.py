import base64
import time
from contextlib import contextmanager
from contextvars import ContextVar

from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ALWAYS_ON

timeline = ContextVar("timeline", default=None)


def configure(cfg):
    provider = TracerProvider(
        sampler=ALWAYS_ON,
        resource=Resource.create({"service.name": "operations-assistant"}),
    )
    if cfg.langfuse_project_id:
        auth = (
            cfg.langfuse_public_key + ":" + cfg.langfuse_secret_key.get_secret_value()
        )
        exporter = OTLPSpanExporter(
            endpoint=cfg.langfuse_host.rstrip("/") + "/api/public/otel/v1/traces",
            headers={
    "Authorization": f"Bearer {cfg.langfuse_secret_key.get_secret_value()}",
    "langfuse-project-id": cfg.langfuse_project_id,
    "x-langfuse-ingestion-version": "4",
},
            timeout=5,
        )
        provider.add_span_processor(
            BatchSpanProcessor(exporter, schedule_delay_millis=500)
        )
    return provider


@contextmanager
def step(tracer, name, **attrs):
    start = time.perf_counter()
    with tracer.start_as_current_span(
        name, attributes=attrs, record_exception=False, set_status_on_exception=False
    ) as span:
        state = timeline.get()
        if state:
            origin, events = state
            row = dict(name=name, start_ms=(start - origin) * 1000)
            events.append(row)
        try:
            yield span
        except Exception as exc:
            from opentelemetry.trace import StatusCode

            span.set_status(StatusCode.ERROR, type(exc).__name__)
            raise
        finally:
            elapsed = (time.perf_counter() - start) * 1000
            span.set_attribute("duration_ms", elapsed)
            if state:
                row["ms"] = elapsed
