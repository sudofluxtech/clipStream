"""Health endpoints and replica identification.

* /api/health/        liveness  - "is the process alive?" (no dependencies)
* /api/health/ready/  readiness - "can this replica serve traffic?" (checks DB)

They are answered here, before Django's host validation, because orchestrators
(Kubernetes / Container Apps) probe pods by IP address, not by public hostname.

Every response also carries X-Instance (the container hostname) so load
balancing across replicas can be observed during load tests and the demo.
"""
import socket

from django.db import connection
from django.http import JsonResponse

INSTANCE = socket.gethostname()


class HealthCheckMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path == "/api/health/":
            response = JsonResponse({"status": "ok", "instance": INSTANCE})
        elif request.path == "/api/health/ready/":
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT 1")
                response = JsonResponse({"status": "ok", "database": "ok", "instance": INSTANCE})
            except Exception:  # any DB failure means "not ready"
                response = JsonResponse(
                    {"status": "unavailable", "database": "error", "instance": INSTANCE},
                    status=503,
                )
        else:
            response = self.get_response(request)
        response["X-Instance"] = INSTANCE
        return response
