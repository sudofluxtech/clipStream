"""Structured logs, correlation IDs, Request Unit (RU) accounting and Application Insights.

Every HTTP response carries:
  X-Instance        which replica answered (shows load balancing)
  X-Request-ID      correlation ID, also stored in queue messages and worker logs
  X-Request-Charge  total Cosmos DB RUs used by the request (used by the load tests)
"""
import json
import logging
import os
import re
import socket
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass

from starlette.datastructures import Headers, MutableHeaders

INSTANCE = socket.gethostname()
logger = logging.getLogger("clipstream")
request_id: ContextVar[str] = ContextVar("request_id", default="-")


@dataclass
class CosmosUsage:
    charge: float = 0.0
    calls: int = 0
    throttled: int = 0


# The object is mutable and shared, so concurrent sub-tasks of one request add to the same total.
cosmos_usage: ContextVar[CosmosUsage | None] = ContextVar("cosmos_usage", default=None)


def record_cosmos_response(response) -> None:
    """Called by the Cosmos SDK pipeline for every HTTP response, including retried ones."""
    usage = cosmos_usage.get()
    if usage is None:
        return
    http = response.http_response
    usage.calls += 1
    usage.charge += float(http.headers.get("x-ms-request-charge", 0) or 0)
    if http.status_code == 429:
        usage.throttled += 1


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": request_id.get(),
            "instance": INSTANCE,
            **getattr(record, "data", {}),
        }
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def log(message: str, level: int = logging.INFO, **data) -> None:
    logger.log(level, message, extra={"data": data})


def configure_observability() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(os.environ.get("LOG_LEVEL", "INFO"))
    for noisy in ("azure", "httpx", "opentelemetry"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    if os.environ.get("APPLICATIONINSIGHTS_CONNECTION_STRING"):
        try:
            from azure.monitor.opentelemetry import configure_azure_monitor

            configure_azure_monitor(logger_name="clipstream")
        except Exception:  # telemetry must never stop the app starting
            logger.exception("Application Insights could not be configured")


class RequestContextMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        supplied = Headers(scope=scope).get("x-request-id", "")
        rid = supplied if re.fullmatch(r"[\w-]{8,64}", supplied) else uuid.uuid4().hex
        usage = CosmosUsage()
        id_token, usage_token = request_id.set(rid), cosmos_usage.set(usage)
        started, status = time.perf_counter(), 500

        async def send_with_headers(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Instance"] = INSTANCE
                headers["X-Request-ID"] = rid
                headers["X-Request-Charge"] = f"{usage.charge:.2f}"
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        finally:
            if not scope["path"].startswith("/api/health"):
                log(
                    "request",
                    method=scope["method"],
                    path=scope["path"],
                    status=status,
                    duration_ms=round((time.perf_counter() - started) * 1000, 1),
                    ru=round(usage.charge, 2),
                    cosmos_calls=usage.calls,
                    throttled=usage.throttled,
                )
            request_id.reset(id_token)
            cosmos_usage.reset(usage_token)
