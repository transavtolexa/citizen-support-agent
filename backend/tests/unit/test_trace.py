from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from structlog.testing import capture_logs

from citizen_support.core.logging import StageLog, job_context, job_parent


def test_trace_crosses_job_boundary_without_exporting_message_or_exception() -> None:
    provider = TracerProvider()
    provider.add_span_processor(StageLog())
    tracer = provider.get_tracer(__name__)
    with tracer.start_as_current_span("http.request") as request:
        parent = job_parent()
    assert not trace.get_current_span(job_context("old-id")).get_span_context().is_valid
    with capture_logs() as logs:
        with tracer.start_as_current_span("agent.process", context=job_context(parent)) as child:
            child.set_attribute("message", "private")
            child.record_exception(ValueError("private"))
    assert len(logs) == 1
    assert "private" not in str(logs)
    ctx = request.get_span_context()
    assert logs[0]["trace_id"] == trace.format_trace_id(ctx.trace_id)
    assert logs[0]["parent_id"] == trace.format_span_id(ctx.span_id)
    assert logs[0]["operation"] == "agent.process"
    assert logs[0]["elapsed_ms"] >= 0
