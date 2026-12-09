"""Gunicorn (production WSGI server) settings, tunable via environment variables.

Workers = processes (use multiple CPU cores); threads = concurrent requests per
worker (good for I/O-bound work such as database and Azure API calls).
"""
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '8000')}"
workers = int(os.environ.get("GUNICORN_WORKERS", "2"))
threads = int(os.environ.get("GUNICORN_THREADS", "4"))
worker_class = "gthread"
timeout = int(os.environ.get("GUNICORN_TIMEOUT", "60"))
graceful_timeout = 30
keepalive = 5
accesslog = "-"
errorlog = "-"
