"""OpenTelemetry-compatible trace span recorder with optional OTLP & Langfuse export."""

from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import structlog

logger = structlog.get_logger(__name__)


class RunTracer:
    """Captures structured OTel-compatible spans per pipeline stage and exports traces."""

    def __init__(self, run_id: str, service_name: str = "shortspilot") -> None:
        self.run_id = run_id
        self.service_name = service_name
        self.trace_id = uuid.uuid4().hex
        self.root_span_id = uuid.uuid4().hex[:16]
        self.spans: list[dict[str, Any]] = []

    @contextmanager
    def span(
        self, name: str, attributes: dict[str, str | int | float | bool] | None = None
    ) -> Iterator[dict[str, Any]]:
        """Time a pipeline step and record an OTel span dictionary."""
        span_id = uuid.uuid4().hex[:16]
        start_ns = time.time_ns()
        attrs: dict[str, str | int | float | bool] = dict(attributes or {})
        attrs["shortspilot.run_id"] = self.run_id
        rec: dict[str, Any] = {
            "trace_id": self.trace_id,
            "span_id": span_id,
            "parent_span_id": self.root_span_id,
            "name": name,
            "start_time_unix_nano": start_ns,
            "end_time_unix_nano": start_ns,
            "duration_ms": 0.0,
            "status": "OK",
            "attributes": attrs,
        }
        try:
            yield rec
        except Exception as exc:
            rec["status"] = f"ERROR:{type(exc).__name__}"
            attrs["error.type"] = type(exc).__name__
            raise
        finally:
            end_ns = time.time_ns()
            rec["end_time_unix_nano"] = end_ns
            rec["duration_ms"] = round((end_ns - start_ns) / 1_000_000.0, 2)
            self.spans.append(rec)

    def to_otlp_payload(self) -> dict[str, Any]:
        """Serialize spans in standard OTLP/JSON ResourceSpans format."""
        otlp_spans = []
        for sp in self.spans:
            attr_list = []
            for k, v in sp["attributes"].items():
                if isinstance(v, bool):
                    attr_list.append({"key": k, "value": {"boolValue": v}})
                elif isinstance(v, int):
                    attr_list.append({"key": k, "value": {"intValue": str(v)}})
                elif isinstance(v, float):
                    attr_list.append({"key": k, "value": {"doubleValue": v}})
                else:
                    attr_list.append({"key": k, "value": {"stringValue": str(v)}})
            otlp_spans.append(
                {
                    "traceId": sp["trace_id"],
                    "spanId": sp["span_id"],
                    "parentSpanId": sp["parent_span_id"],
                    "name": sp["name"],
                    "kind": 1,
                    "startTimeUnixNano": str(sp["start_time_unix_nano"]),
                    "endTimeUnixNano": str(sp["end_time_unix_nano"]),
                    "attributes": attr_list,
                    "status": {"code": 1 if sp["status"] == "OK" else 2, "message": sp["status"]},
                }
            )
        return {
            "resourceSpans": [
                {
                    "resource": {
                        "attributes": [
                            {"key": "service.name", "value": {"stringValue": self.service_name}}
                        ]
                    },
                    "scopeSpans": [
                        {
                            "scope": {"name": "shortspilot.flow", "version": "0.1.0"},
                            "spans": otlp_spans,
                        }
                    ],
                }
            ]
        }

    def export(self, output_path: Path) -> Path:
        """Write OTLP JSON trace file locally and optionally push to OTLP / Langfuse."""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        payload = self.to_otlp_payload()
        summary = {
            "run_id": self.run_id,
            "trace_id": self.trace_id,
            "generated_at": datetime.now(UTC).isoformat(),
            "span_count": len(self.spans),
            "total_duration_ms": round(sum(float(s["duration_ms"]) for s in self.spans), 2),
            "spans": self.spans,
            "otlp": payload,
        }
        output_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

        otlp_endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
        if otlp_endpoint:
            try:
                url = otlp_endpoint.rstrip("/")
                if not url.endswith("/v1/traces"):
                    url = f"{url}/v1/traces"
                httpx.post(url, json=payload, timeout=5.0)
            except Exception as exc:  # noqa: BLE001
                logger.warning("otlp_export_failed", error=type(exc).__name__)

        lf_pub = os.environ.get("LANGFUSE_PUBLIC_KEY", "").strip()
        lf_sec = os.environ.get("LANGFUSE_SECRET_KEY", "").strip()
        if lf_pub and lf_sec:
            try:
                lf_host = os.environ.get("LANGFUSE_HOST", "https://cloud.langfuse.com").rstrip("/")
                events = [
                    {
                        "id": sp["span_id"],
                        "type": "span-create",
                        "timestamp": datetime.fromtimestamp(
                            sp["start_time_unix_nano"] / 1e9, tz=UTC
                        ).isoformat(),
                        "body": {
                            "id": sp["span_id"],
                            "traceId": self.trace_id,
                            "name": sp["name"],
                            "startTime": datetime.fromtimestamp(
                                sp["start_time_unix_nano"] / 1e9, tz=UTC
                            ).isoformat(),
                            "endTime": datetime.fromtimestamp(
                                sp["end_time_unix_nano"] / 1e9, tz=UTC
                            ).isoformat(),
                            "metadata": sp["attributes"],
                        },
                    }
                    for sp in self.spans
                ]
                httpx.post(
                    f"{lf_host}/api/public/ingestion",
                    auth=(lf_pub, lf_sec),
                    json={"batch": events},
                    timeout=5.0,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("langfuse_export_failed", error=type(exc).__name__)

        return output_path
