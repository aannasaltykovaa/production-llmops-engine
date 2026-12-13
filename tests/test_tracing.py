from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock

import pytest

from src.cache.semantic_cache import topics


def test_context(client):
    state = client.app.state
    create = AsyncMock(
        return_value=Obj(
            choices=[Obj(message=Obj(content="Reset link"), finish_reason="stop")],
            usage=Obj(prompt_tokens=40, completion_tokens=10),
        )
    )
    state.client = Obj(chat=Obj(completions=Obj(create=create)), close=AsyncMock())
    for q in topics["password"]:
        r = client.post("/api/chat", json=dict(message=q, session_id="qa")).json()
        spans = {
            s.name: s
            for s in client.exporter.get_finished_spans()
            if s.context.trace_id == int(r["trace_id"], 16)
        }
        root = spans["Agent run"]
        assert root.attributes["session.id"] == "qa"
        assert spans["Semantic Cache Lookup"].parent.span_id == root.context.span_id
        assert all(s.end_time > s.start_time for s in spans.values())
        if r["cached"]:
            assert "LLM Generation" not in spans and not r["cost_usd"]
        else:
            for name in ("Tool Execution", "LLM Generation"):
                assert spans[name].parent.span_id == root.context.span_id
            attrs = spans["LLM Generation"].attributes
            assert (
                attrs["gen_ai.usage.input_tokens"] == 40
                and attrs["gen_ai.usage.output_tokens"] == 10
            )
            assert r["cost_usd"] == pytest.approx(0.000012)
    create.assert_awaited_once()


def test_private_trace(client):
    text = "Where is order 44219?"
    result = client.post("/api/chat", json={"message": text}).json()
    assert result["status"] == "BYPASS"
    for span in client.exporter.get_finished_spans():
        assert text not in str(span.attributes)


def test_otlp_transport(monkeypatch):
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
        ExportTraceServiceRequest,
    )

    from src.config import Settings
    from src.telemetry import tracing

    sent = []

    class Receiver(BaseHTTPRequestHandler):
        def do_POST(self):
            sent.append(
                ExportTraceServiceRequest.FromString(
                    self.rfile.read(int(self.headers["content-length"]))
                )
            )
            self.send_response(200)
            self.end_headers()

    cfg = Settings(
        _env_file=None,
        langfuse_host="https://example.org",
        langfuse_project_id="qa",
        langfuse_public_key="test",
        langfuse_secret_key="example",
    )
    with HTTPServer(("127.0.0.1", 0), Receiver) as server:
        real = tracing.OTLPSpanExporter

        def local(endpoint, **kw):
            assert endpoint == "https://example.org/api/public/otel/v1/traces"
            return real(
                endpoint=f"http://127.0.0.1:{server.server_port}/v1/traces", **kw
            )

        monkeypatch.setattr(tracing, "OTLPSpanExporter", local)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            provider = tracing.configure(cfg)
            with tracing.step(provider.get_tracer("test"), "Agent run"):
                pass
            provider.shutdown()
        finally:
            server.shutdown()
            thread.join()
    assert sent[0].resource_spans[0].scope_spans[0].spans[0].name == "Agent run"
