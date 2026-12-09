"""Application Insights (OpenTelemetry) bootstrap.

Enabled only when APPLICATIONINSIGHTS_CONNECTION_STRING is set, so local runs
and CI do not send telemetry. Auto-instruments Django requests, database calls
(psycopg) and outbound HTTP (requests -> Azure AI services).
"""
import logging
import os

logger = logging.getLogger(__name__)


def configure_telemetry() -> None:
    if not os.environ.get("APPLICATIONINSIGHTS_CONNECTION_STRING"):
        return
    try:
        from azure.monitor.opentelemetry import configure_azure_monitor

        configure_azure_monitor()
        logger.info("Application Insights telemetry enabled")
    except Exception:  # telemetry must never stop the app starting
        logger.exception("Failed to configure Application Insights")
