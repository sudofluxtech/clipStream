"""WSGI entry point used by Gunicorn."""
import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

from config.telemetry import configure_telemetry  # noqa: E402

configure_telemetry()
application = get_wsgi_application()
