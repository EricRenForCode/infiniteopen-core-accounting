"""Request correlation IDs for HTTP tracing."""

import uuid
from typing import Callable

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware


class CorrelationIDMiddleware(BaseHTTPMiddleware):
    """Middleware that ensures every request has an X-Correlation-ID.

    If the client sends the header, its value is preserved.
    If absent, a new UUID (v4) is generated.

    The correlation ID is attached to the request state and included in
    the response header for traceability across services.
    """

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        correlation_id = request.headers.get("X-Correlation-ID")
        if not correlation_id:
            correlation_id = str(uuid.uuid4())

        # Store in request state for logging and audit
        request.state.correlation_id = correlation_id

        response: Response = await call_next(request)

        # Echo back in response header
        response.headers["X-Correlation-ID"] = correlation_id
        return response
