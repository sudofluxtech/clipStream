"""API errors. The JSON shape ({"detail": ...} or {"field": [...]}) is what the React client displays."""


class ApiError(Exception):
    def __init__(self, status: int, payload: dict, headers: dict | None = None):
        super().__init__(str(payload))
        self.status, self.payload, self.headers = status, payload, headers


def field_error(field: str, message: str) -> ApiError:
    return ApiError(400, {field: [message]})


def not_found() -> ApiError:
    return ApiError(404, {"detail": "Not found."})


def forbidden() -> ApiError:
    return ApiError(403, {"detail": "You do not have permission to perform this action."})


def unauthorized(message: str = "Authentication credentials were not provided.") -> ApiError:
    return ApiError(401, {"detail": message}, {"WWW-Authenticate": "Bearer"})
