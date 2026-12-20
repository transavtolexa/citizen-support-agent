import logging
from functools import cache

import structlog
from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor, TracerProvider
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

_propagator = TraceContextTextMapPropagator()
log = structlog.get_logger(__name__)


def job_parent() -> str:
    carrier: dict[str, str] = {}
    _propagator.inject(carrier)
    return carrier.get("traceparent", "")


def job_context(parent: str) -> Context:
    return _propagator.extract({"traceparent": parent}, context=Context())


class StageLog(SpanProcessor):
    """Only emit internal operation names, identifiers and duration. No attributes or payloads."""

    def on_end(self, span: ReadableSpan) -> None:
        if not span.name.startswith(("agent.", "cloud.")) or not span.context:
            return
        if span.start_time is not None and span.end_time is not None:
            log.info(
                "span",
                operation=span.name,
                trace_id=trace.format_trace_id(span.context.trace_id),
                span_id=trace.format_span_id(span.context.span_id),
                parent_id=trace.format_span_id(span.parent.span_id) if span.parent else None,
                elapsed_ms=round((span.end_time - span.start_time) / 1e6, 2),
            )


@cache
def configure() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    for name in ("openai", "httpx", "httpx2", "httpcore"):
        logging.getLogger(name).setLevel(logging.ERROR)
    provider = TracerProvider()
    provider.add_span_processor(StageLog())
    trace.set_tracer_provider(provider)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.JSONRenderer(ensure_ascii=False),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        cache_logger_on_first_use=True,
    )
