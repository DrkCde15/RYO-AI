"""Testes de observabilidade (Fase 4): tracing, métricas, exporters, middleware."""

from __future__ import annotations

import asyncio
import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from api.observability_middleware import ObservabilityMiddleware
from core.events import Event, EventBus
from core.observability.instrumentation import (
    counter,
    gauge,
    histogram,
    traced,
)
from core.observability.metrics import (
    MetricsRegistry,
    get_metrics,
    set_default_metrics,
)
from core.observability.module import ObservabilityModule
from core.observability.tracing import (
    JsonlSpanExporter,
    MemorySpanExporter,
    OtlpHttpExporter,
    Span,
    SpanKind,
    Tracer,
    current_traceparent,
    get_current_span,
    get_current_trace_id,
    get_tracer,
    parse_traceparent,
    sanitize_attributes,
    set_default_tracer,
    trace_context_from_header,
    tracer_scope,
)


class _OtlpHandler(BaseHTTPRequestHandler):
    received: list[tuple[str, str, dict]] = []

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0") or 0)
        body = self.rfile.read(length)
        type(self).received.append(
            (
                self.path,
                self.headers.get("Content-Type", ""),
                json.loads(body.decode("utf-8")),
            )
        )
        if self.path.startswith("/fail"):
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b"erro")
        else:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"{}")

    def log_message(self, format, *args):  # noqa: A002
        return


def _start_otlp_server():
    _OtlpHandler.received = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _OtlpHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, f"http://127.0.0.1:{server.server_port}"


class TestTracing:
    def test_traceparent_parse_and_sanitization(self):
        trace_id = "0123456789abcdef0123456789abcdef"
        span_id = "0123456789abcdef"
        assert parse_traceparent(f"00-{trace_id}-{span_id}-01") == (
            trace_id,
            span_id,
        )
        assert parse_traceparent(f"00-{trace_id.upper()}-{span_id}-00") == (
            trace_id,
            span_id,
        )
        for invalid in (
            None,
            "",
            "00-abc-def-01",
            f"00-{'0' * 32}-{span_id}-01",
            f"00-{trace_id}-{'0' * 16}-01",
            f"01-{trace_id}-{span_id}-01",
            f"00-{trace_id}-{span_id}-zz",
            "garbage",
        ):
            assert parse_traceparent(invalid) is None

        attributes = sanitize_attributes(
            {
                "curto": "ok",
                "longo": "x" * 3000,
                "lista": list(range(30)),
                "dict": {"a": 1, "b": {"c": "d" * 3000}},
                "numero": 3.5,
                "bool": True,
                "nulo": None,
            }
        )
        assert len(attributes["longo"]) == 2048
        assert len(attributes["lista"]) == 16
        assert attributes["numero"] == 3.5
        assert attributes["bool"] is True
        assert attributes["nulo"] is None
        assert isinstance(attributes["dict"], dict)
        many = sanitize_attributes({f"k{i}": i for i in range(100)})
        assert len(many) == 64

    def test_span_attributes_events_status_and_finish(self):
        span = Span(
            name="op",
            trace_id="a" * 32,
            span_id="b" * 16,
            parent_span_id=None,
            service_name="svc",
            kind=SpanKind.SERVER,
            attributes={f"k{i}": i for i in range(70)},
        )
        assert len(span.attributes) == 64
        span.set_attribute("k1", 99)
        assert span.attributes["k1"] == 99
        span.set_attribute("nova", 1)
        assert "nova" not in span.attributes

        span.add_event("evt", {"x": 1, "longo": "y" * 2500})
        assert span.events[0]["name"] == "evt"
        assert len(span.events[0]["attributes"]["longo"]) == 2048
        span.set_status("error", "falhou")
        assert span.status == "error" and span.error == "falhou"
        span.set_status("qualquer")
        assert span.status == "ok"
        span.set_status("unset")
        assert span.status == "unset"

        span.finish()
        assert span.end_time is not None
        first_end = span.end_time
        assert span.status == "ok"
        assert span.duration_ms >= 0
        span.finish("error", "ignorado")
        assert span.end_time == first_end
        data = span.to_dict()
        assert data["trace_id"] == "a" * 32
        assert data["kind"] == "server"
        assert data["service_name"] == "svc"
        assert span.traceparent() == f"00-{'a' * 32}-{'b' * 16}-01"

    def test_nested_spans_context_error_and_export(self):
        memory = MemorySpanExporter(max_spans=100)
        tracer = Tracer(service_name="test-svc", memory_exporter=memory)
        assert get_current_span() is None
        with tracer.start_as_current_span(
            "parent", attributes={"user": "alice"}
        ) as parent:
            assert get_current_span() is parent
            assert get_current_trace_id() == parent.trace_id
            assert current_traceparent() == parent.traceparent()
            with tracer.start_as_current_span("child") as child:
                assert get_current_span() is child
                assert child.trace_id == parent.trace_id
                assert child.parent_span_id == parent.span_id
            assert get_current_span() is parent
        assert get_current_span() is None
        assert get_current_trace_id() == ""
        assert current_traceparent() == ""

        with pytest.raises(RuntimeError):
            with tracer.start_as_current_span("falha") as failed:
                raise RuntimeError("erro proposital")
        assert failed.status == "error"
        assert failed.error == "erro proposital"

        spans = memory.get_spans()
        assert len(spans) == 3
        by_name = {span["name"]: span for span in spans}
        assert by_name["parent"]["status"] == "ok"
        assert by_name["parent"]["parent_span_id"] is None
        assert by_name["parent"]["attributes"] == {"user": "alice"}
        assert by_name["child"]["parent_span_id"] == by_name["parent"]["span_id"]
        assert by_name["child"]["trace_id"] == by_name["parent"]["trace_id"]
        assert by_name["falha"]["status"] == "error"
        assert by_name["falha"]["error"] == "erro proposital"
        assert by_name["falha"]["duration_ms"] >= 0

    def test_remote_traceparent_and_trace_context(self):
        memory = MemorySpanExporter()
        tracer = Tracer(memory_exporter=memory)
        trace_id = "1" * 32
        parent_id = "2" * 16
        header = f"00-{trace_id}-{parent_id}-01"
        with trace_context_from_header(header):
            assert get_current_trace_id() == trace_id
            assert current_traceparent() == header
            with tracer.start_as_current_span("remoto") as span:
                assert span.trace_id == trace_id
                assert span.parent_span_id == parent_id
        assert get_current_trace_id() == ""

        with tracer.start_as_current_span(
            "explicito", traceparent=header
        ) as explicit:
            assert explicit.trace_id == trace_id
            assert explicit.parent_span_id == parent_id

        # Header inválido é ignorado e gera trace novo.
        with trace_context_from_header("invalido"):
            assert get_current_trace_id() == ""
            with tracer.start_as_current_span("novo") as fresh:
                assert fresh.trace_id != trace_id

        point = tracer.record_point_span(
            "pontual", attributes={"a": 1}, kind=SpanKind.CLIENT
        )
        assert point is not None and point.status == "ok"
        assert memory.count() == 4

    def test_disabled_tracer_is_noop(self):
        memory = MemorySpanExporter()
        tracer = Tracer(enabled=False, memory_exporter=memory)
        with tracer.start_as_current_span("x") as span:
            assert span.name == "noop"
            assert span.trace_id == "0" * 32
        assert tracer.record_point_span("y") is None
        assert memory.count() == 0

    def test_memory_exporter_capacity_filters_and_clear(self):
        exporter = MemorySpanExporter(max_spans=3)
        for index in range(5):
            exporter.export(
                {
                    "name": f"op{index}",
                    "trace_id": "a" if index < 3 else "b",
                    "status": "ok" if index % 2 == 0 else "error",
                    "start_time": f"2026-01-01T00:00:0{index}+00:00",
                }
            )
        assert exporter.count() == 3
        assert exporter.max_spans == 3
        all_spans = exporter.get_spans()
        assert [s["name"] for s in all_spans] == ["op2", "op3", "op4"]
        assert [s["name"] for s in exporter.get_spans(trace_id="b")] == [
            "op3",
            "op4",
        ]
        assert [s["name"] for s in exporter.get_spans(status="ok")] == [
            "op2",
            "op4",
        ]
        assert [s["name"] for s in exporter.get_spans(name="op3")] == ["op3"]
        assert [s["name"] for s in exporter.get_spans(limit=1)] == ["op4"]
        assert [s["name"] for s in exporter.get_spans(limit=9999)] == [
            "op2",
            "op3",
            "op4",
        ]
        exporter.clear()
        assert exporter.count() == 0

    def test_jsonl_exporter_success_and_failure(self, tmp_path):
        path = tmp_path / "logs" / "spans.jsonl"
        exporter = JsonlSpanExporter(path)
        exporter.export({"name": "a", "n": 1})
        exporter.export({"name": "b", "n": 2})
        assert exporter.exported == 2
        assert exporter.failed == 0
        lines = path.read_text(encoding="utf-8").strip().splitlines()
        assert [json.loads(line)["name"] for line in lines] == ["a", "b"]

        blocker = tmp_path / "arquivo"
        blocker.write_text("nao e diretorio", encoding="utf-8")
        failing = JsonlSpanExporter(blocker / "spans.jsonl")
        failing.export({"name": "c"})
        assert failing.exported == 0
        assert failing.failed == 1

    def test_otlp_exporter_payload_and_http(self):
        empty = OtlpHttpExporter("")
        assert empty.endpoint == ""
        empty.export({"trace_id": "x"})

        exporter = OtlpHttpExporter("http://collector:4318")
        assert exporter.endpoint == "http://collector:4318/v1/traces"
        already = OtlpHttpExporter("http://collector:4318/v1/traces/")
        assert already.endpoint == "http://collector:4318/v1/traces"

        start = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
        end = datetime(2026, 1, 1, 12, 0, 1, tzinfo=timezone.utc)
        data = {
            "trace_id": "a" * 32,
            "span_id": "b" * 16,
            "parent_span_id": "c" * 16,
            "name": "GET /x",
            "kind": "server",
            "service_name": "my-svc",
            "status": "error",
            "error": "falhou",
            "start_time": start.isoformat(),
            "end_time": end.isoformat(),
            "duration_ms": 1000.0,
            "attributes": {
                "str": "texto",
                "int": 3,
                "float": 1.5,
                "bool": True,
                "list": [1, 2],
                "dict": {"a": 1},
            },
            "events": [
                {
                    "name": "evt",
                    "time": end.isoformat(),
                    "attributes": {"x": 1},
                }
            ],
        }
        payload = exporter.build_payload(data)
        resource_spans = payload["resourceSpans"]
        assert len(resource_spans) == 1
        resource = resource_spans[0]["resource"]["attributes"][0]
        assert resource == {
            "key": "service.name",
            "value": {"stringValue": "my-svc"},
        }
        scope = resource_spans[0]["scopeSpans"][0]
        assert scope["scope"] == {"name": "ryo.observability", "version": "1.0.0"}
        span = scope["spans"][0]
        assert span["traceId"] == "a" * 32
        assert span["spanId"] == "b" * 16
        assert span["parentSpanId"] == "c" * 16
        assert span["kind"] == 2
        assert span["status"] == {"code": 2, "message": "falhou"}
        assert int(span["startTimeUnixNano"]) < int(span["endTimeUnixNano"])
        attrs = {item["key"]: item["value"] for item in span["attributes"]}
        assert attrs["str"] == {"stringValue": "texto"}
        assert attrs["int"] == {"intValue": "3"}
        assert attrs["float"] == {"doubleValue": 1.5}
        assert attrs["bool"] == {"boolValue": True}
        assert attrs["list"] == {"stringValue": "[1, 2]"}
        assert attrs["dict"] == {"stringValue": json.dumps({"a": 1})}
        assert span["events"][0]["name"] == "evt"
        assert span["events"][0]["attributes"][0] == {
            "key": "x",
            "value": {"intValue": "1"},
        }

        server, thread, base_url = _start_otlp_server()
        try:
            live = OtlpHttpExporter(base_url, timeout=3)
            live.export(data)
            assert live.exported == 1
            assert live.failed == 0
            assert len(_OtlpHandler.received) == 1
            path, content_type, body = _OtlpHandler.received[0]
            assert path == "/v1/traces"
            assert content_type == "application/json"
            assert body["resourceSpans"][0]["scopeSpans"][0]["spans"][0][
                "name"
            ] == "GET /x"

            failing = OtlpHttpExporter(f"{base_url}/fail", timeout=3)
            failing.export(data)
            assert failing.exported == 0
            assert failing.failed == 1
            assert "500" in failing.last_error
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


class TestMetricsAndInstrumentation:
    def test_metrics_counter_gauge_histogram_and_prometheus(self):
        metrics = MetricsRegistry(max_series=20)
        metrics.inc("requests_total", 2, {"method": "GET", "status": "200"})
        metrics.inc("requests_total", 1, {"status": "200", "method": "GET"})
        metrics.set_gauge("workers", 4)
        metrics.observe("duration_seconds", 0.5, {"route": "/x"})
        metrics.observe("duration_seconds", 1.5, {"route": "/x"})

        snapshot = metrics.snapshot()
        assert [entry["name"] for entry in snapshot] == [
            "duration_seconds",
            "requests_total",
            "workers",
        ]
        counter_entry = metrics.get(
            "requests_total", {"method": "GET", "status": "200"}
        )
        assert counter_entry["value"] == 3
        assert counter_entry["type"] == "counter"
        assert metrics.get("workers")["value"] == 4
        hist = metrics.get("duration_seconds", {"route": "/x"})
        assert hist["count"] == 2
        assert hist["sum"] == 2.0
        assert hist["avg"] == 1.0
        assert hist["min"] == 0.5
        assert hist["max"] == 1.5
        assert metrics.get("nao_existe") is None

        text = metrics.prometheus_text()
        assert 'requests_total{method="GET",status="200"} 3.0' in text
        assert "workers 4.0" in text
        assert 'duration_seconds_count{route="/x"} 2' in text
        assert 'duration_seconds_sum{route="/x"} 2.0' in text

        metrics.clear()
        assert metrics.snapshot() == []
        assert metrics.prometheus_text() == ""

    def test_metrics_cardinality_limit_and_disabled(self):
        metrics = MetricsRegistry(max_series=2)
        metrics.inc("a")
        metrics.inc("b")
        metrics.inc("a")
        metrics.inc("c")
        assert [entry["name"] for entry in metrics.snapshot()] == ["a", "b"]
        assert metrics.get("a")["value"] == 2
        assert metrics.get("c") is None

        disabled = MetricsRegistry(enabled=False)
        disabled.inc("x")
        disabled.set_gauge("y", 1)
        disabled.observe("z", 2)
        assert disabled.snapshot() == []
        assert disabled.prometheus_text() == ""

    def test_traced_and_metric_helpers(self):
        memory = MemorySpanExporter()
        tracer = Tracer(memory_exporter=memory)
        previous_metrics = get_metrics()
        temp_metrics = MetricsRegistry()
        set_default_metrics(temp_metrics)
        try:
            with tracer_scope(tracer):
                with traced("op", {"a": 1}, kind=SpanKind.CLIENT) as span:
                    assert span is not None and span.name == "op"
                    assert span.kind == SpanKind.CLIENT
                    with pytest.raises(ValueError):
                        with traced("falha") as failing:
                            raise ValueError("boom")
                    assert failing is not None
                    assert failing.status == "error"
                counter("c", 2, {"x": "1"})
                gauge("g", 7)
                histogram("h", 0.25)
                histogram("h", 0.75)
            spans = {s["name"]: s for s in memory.get_spans()}
            assert spans["op"]["status"] == "ok"
            assert spans["falha"]["status"] == "error"
            assert spans["falha"]["error"] == "boom"
            assert temp_metrics.get("c", {"x": "1"})["value"] == 2
            assert temp_metrics.get("g")["value"] == 7
            assert temp_metrics.get("h")["count"] == 2
        finally:
            set_default_metrics(previous_metrics)

        # Tracer desabilitado gera span noop; falhas de métricas são engolidas.
        disabled = Tracer(enabled=False, memory_exporter=MemorySpanExporter())
        with tracer_scope(disabled):
            with traced("noop") as span:
                assert span is not None and span.name == "noop"
        import core.observability.instrumentation as instrumentation

        original_tracer = instrumentation.get_tracer
        original_metrics = instrumentation.get_metrics
        try:
            def explode(*args, **kwargs):
                raise RuntimeError("indisponível")

            instrumentation.get_tracer = explode  # type: ignore[assignment]
            instrumentation.get_metrics = explode  # type: ignore[assignment]
            with traced("sem-tracer") as span:
                assert span is None
            counter("x")
            gauge("y", 1)
            histogram("z", 1)
        finally:
            instrumentation.get_tracer = original_tracer  # type: ignore[assignment]
            instrumentation.get_metrics = original_metrics  # type: ignore[assignment]


class TestObservabilityMiddleware:
    def _scope(self, method="GET", path="/x", headers=None, scheme="http"):
        return {
            "type": "http",
            "http_version": "1.1",
            "method": method,
            "scheme": scheme,
            "path": path,
            "raw_path": path.encode("ascii"),
            "query_string": b"",
            "headers": headers or [],
            "client": ("127.0.0.1", 1234),
            "server": ("test", 80),
        }

    async def _receive(self):
        return {"type": "http.request", "body": b"", "more_body": False}

    def test_request_span_headers_metrics_and_incoming_traceparent(self):
        memory = MemorySpanExporter()
        tracer = Tracer(service_name="api-test", memory_exporter=memory)
        metrics = MetricsRegistry()
        previous_metrics = get_metrics()
        previous_tracer = get_tracer()
        set_default_metrics(metrics)
        set_default_tracer(tracer)
        try:
            async def app(scope, receive, send):
                await send(
                    {
                        "type": "http.response.start",
                        "status": 201,
                        "headers": [(b"x-original", b"1")],
                    }
                )
                await send(
                    {"type": "http.response.body", "body": b"ok", "more_body": False}
                )

            trace_id = "f" * 32
            parent_id = "e" * 16
            incoming = f"00-{trace_id}-{parent_id}-01"
            middleware = ObservabilityMiddleware(app)
            sent: list[dict] = []

            async def send(message):
                sent.append(message)

            asyncio.run(
                middleware(
                    self._scope(
                        method="GET",
                        path="/x",
                        headers=[(b"traceparent", incoming.encode("ascii"))],
                    ),
                    self._receive,
                    send,
                )
            )
            start_message = sent[0]
            headers = {
                key.decode("latin-1").lower(): value.decode("latin-1")
                for key, value in start_message["headers"]
            }
            assert headers["x-original"] == "1"
            assert headers["x-trace-id"] == trace_id
            assert headers["traceparent"].startswith(f"00-{trace_id}-")
            assert headers["traceparent"].endswith("-01")
            assert sent[1]["body"] == b"ok"

            spans = memory.get_spans()
            assert len(spans) == 1
            span = spans[0]
            assert span["name"] == "GET /x"
            assert span["kind"] == "server"
            assert span["trace_id"] == trace_id
            assert span["parent_span_id"] == parent_id
            assert span["status"] == "ok"
            assert span["attributes"]["http.method"] == "GET"
            assert span["attributes"]["http.route"] == "/x"
            assert span["attributes"]["http.status_code"] == 201
            assert span["attributes"]["http.scheme"] == "http"

            request_metrics = metrics.get(
                "http_server_requests_total",
                {"method": "GET", "status": "201"},
            )
            assert request_metrics["value"] == 1
            duration = metrics.get(
                "http_server_request_duration_seconds",
                {"method": "GET", "status": "201"},
            )
            assert duration["count"] == 1
        finally:
            set_default_tracer(previous_tracer)
            set_default_metrics(previous_metrics)

    def test_server_error_and_exception_metrics(self):
        memory = MemorySpanExporter()
        tracer = Tracer(memory_exporter=memory)
        metrics = MetricsRegistry()
        previous_metrics = get_metrics()
        previous_tracer = get_tracer()
        set_default_metrics(metrics)
        set_default_tracer(tracer)
        try:
            async def ok_app(scope, receive, send):
                await send(
                    {"type": "http.response.start", "status": 503, "headers": []}
                )
                await send({"type": "http.response.body", "body": b""})

            sent: list[dict] = []

            async def send(message):
                sent.append(message)

            middleware = ObservabilityMiddleware(ok_app)
            asyncio.run(middleware(self._scope(), self._receive, send))
            span = memory.get_spans()[0]
            assert span["status"] == "error"
            assert span["error"] == "HTTP 503"
            assert span["attributes"]["http.status_code"] == 503
            assert metrics.get(
                "http_server_requests_total",
                {"method": "GET", "status": "503"},
            )["value"] == 1

            async def broken_app(scope, receive, send):
                raise RuntimeError("falha inesperada")

            middleware2 = ObservabilityMiddleware(broken_app)
            with pytest.raises(RuntimeError):
                asyncio.run(middleware2(self._scope(path="/boom"), self._receive, send))
            broken_span = [
                item for item in memory.get_spans() if item["name"] == "GET /boom"
            ][0]
            assert broken_span["status"] == "error"
            assert broken_span["error"] == "falha inesperada"
            assert broken_span["attributes"]["http.status_code"] == 500
            assert metrics.get(
                "http_server_requests_total",
                {"method": "GET", "status": "500"},
            )["value"] == 1
        finally:
            set_default_tracer(previous_tracer)
            set_default_metrics(previous_metrics)

    def test_disabled_tracer_and_non_http_scope(self):
        memory = MemorySpanExporter()
        tracer = Tracer(enabled=False, memory_exporter=memory)
        metrics = MetricsRegistry()
        previous_metrics = get_metrics()
        previous_tracer = get_tracer()
        set_default_metrics(metrics)
        set_default_tracer(tracer)
        try:
            async def app(scope, receive, send):
                await send(
                    {"type": "http.response.start", "status": 204, "headers": []}
                )
                await send({"type": "http.response.body", "body": b""})

            sent: list[dict] = []

            async def send(message):
                sent.append(message)

            middleware = ObservabilityMiddleware(app)
            asyncio.run(middleware(self._scope(), self._receive, send))
            assert sent[0]["headers"] == []
            assert memory.count() == 0
            assert metrics.snapshot() == []

            # Escopo não-HTTP passa direto sem tracing.
            called = []

            async def lifespan_app(scope, receive, send):
                called.append(scope["type"])

            asyncio.run(
                ObservabilityMiddleware(lifespan_app)(
                    {"type": "lifespan"}, self._receive, send
                )
            )
            assert called == ["lifespan"]
        finally:
            set_default_tracer(previous_tracer)
            set_default_metrics(previous_metrics)


class TestObservabilityModule:
    class _Container:
        def __init__(self, settings):
            self.settings = settings
            self.event_bus = EventBus()
            self.services: dict = {}

        def register(self, name, instance):
            self.services[name] = instance

    def _settings(self, **overrides):
        values = {
            "observability_enabled": True,
            "observability_service_name": "svc-test",
            "observability_max_spans": 10,
            "observability_max_metric_series": 50,
            "observability_exporter": "memory",
            "observability_jsonl_path": "",
            "observability_otlp_endpoint": "",
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    def _unpack_bool(self, value):
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "on"}
        return bool(value)

    def test_module_event_bridge_exporters_and_health(self, tmp_path):
        previous_tracer = get_tracer()
        previous_metrics = get_metrics()
        server, thread, base_url = _start_otlp_server()
        module = None
        try:
            settings = self._settings(
                observability_exporter="jsonl,otlp",
                observability_jsonl_path=str(tmp_path / "spans.jsonl"),
                observability_otlp_endpoint=base_url,
            )
            container = self._Container(settings)
            module = ObservabilityModule(container)
            module.init()
            assert module.enabled is True
            assert get_tracer() is module.tracer
            assert get_metrics() is module.metrics
            assert container.services["tracer"] is module.tracer
            assert container.services["metrics"] is module.metrics
            assert container.services["observability"] is module
            assert [type(e).__name__ for e in module.tracer.exporters] == [
                "JsonlSpanExporter",
                "OtlpHttpExporter",
            ]
            assert "JsonlSpanExporter" in module.exporter_summary
            assert "OtlpHttpExporter" in module.exporter_summary

            module.start()
            assert module.metrics.get("observability_enabled")["value"] == 1.0

            # Evento sem span ativo vira span pontual de domínio.
            container.event_bus.publish(
                Event("scheduler.job.created", {"job_id": "j1", "content": "sigilo"})
            )
            event_spans = module.list_spans(name="event.scheduler.job.created")
            assert len(event_spans) == 1
            assert event_spans[0]["status"] == "ok"
            assert "content" not in event_spans[0]["attributes"]
            assert event_spans[0]["attributes"]["job_id"] == "j1"

            # Evento com span ativo vira evento do span (sem novo span).
            with module.tracer.start_as_current_span("op") as span:
                container.event_bus.publish(
                    Event(
                        "agent.ran",
                        {
                            "username": "alice",
                            "content": "segredo",
                            "prompt": "segredo",
                            "response": "segredo",
                            "result": "segredo",
                        },
                    )
                )
            op_spans = module.list_spans(name="op")
            assert len(op_spans) == 1
            assert op_spans[0]["events"][0]["name"] == "agent.ran"
            assert op_spans[0]["events"][0]["attributes"] == {"username": "alice"}
            assert len(module.list_spans(name="event.agent.ran")) == 0

            events_metric = module.metrics.get(
                "events_total", {"name": "scheduler.job.created"}
            )
            assert events_metric["value"] == 1
            assert module.metrics.get(
                "events_total", {"name": "agent.ran"}
            )["value"] == 1

            # Exportadores receberam os spans encerrados.
            deadline = datetime.now().timestamp() + 3
            jsonl_path = tmp_path / "spans.jsonl"
            while datetime.now().timestamp() < deadline:
                if jsonl_path.exists() and len(
                    jsonl_path.read_text(encoding="utf-8").strip().splitlines()
                ) >= 2:
                    break
                import time

                time.sleep(0.02)
            exported_names = {
                json.loads(line)["name"]
                for line in jsonl_path.read_text(encoding="utf-8")
                .strip()
                .splitlines()
            }
            assert {"event.scheduler.job.created", "op"} <= exported_names
            assert any(
                body["resourceSpans"][0]["resource"]["attributes"][0]["value"][
                    "stringValue"
                ]
                == "svc-test"
                for _, _, body in _OtlpHandler.received
            )

            health = module.health()
            assert health["enabled"] is True
            assert health["service_name"] == "svc-test"
            assert health["spans_buffered"] == 2
            assert health["metrics_series"] >= 1
            assert health["exporters"] == (
                "memory,JsonlSpanExporter,OtlpHttpExporter"
            )
            assert module.get_trace(op_spans[0]["trace_id"])[0]["name"] == "op"
            assert isinstance(module.now_monotonic(), float)

            module.clear()
            assert module.list_spans() == []
            assert module.metrics_snapshot() == []
            assert module.get_trace("inexistente") == []
            module.stop()
        finally:
            set_default_tracer(previous_tracer)
            set_default_metrics(previous_metrics)
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_module_disabled_makes_no_op(self, tmp_path):
        previous_tracer = get_tracer()
        previous_metrics = get_metrics()
        module = None
        try:
            container = self._Container(
                self._settings(observability_enabled="false")
            )
            module = ObservabilityModule(container)
            module.init()
            assert module.enabled is False
            module.start()
            assert module.metrics.get("observability_enabled") is None
            container.event_bus.publish(Event("app.startup", {}))
            assert module.list_spans() == []
            assert module.metrics_snapshot() == []
            with module.tracer.start_as_current_span("x") as span:
                assert span.name == "noop"
            health = module.health()
            assert health["enabled"] is False
            assert health["spans_buffered"] == 0
            assert health["exporters"] == "memory"
            module.stop()
        finally:
            set_default_tracer(previous_tracer)
            set_default_metrics(previous_metrics)
