"""Bearer token verification and Origin CSRF guard."""
from __future__ import annotations

import hmac
from urllib.parse import urlparse

from fastapi import Request
from fastapi.responses import JSONResponse

from wol_server.core.config import load_config


def extract_token(request: Request) -> str:
    """Extract token from Bearer header, query param, or cookie."""
    auth = request.headers.get("authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:]
    return request.query_params.get("token", "") or request.cookies.get("wol_token", "")


def auth_ok(request: Request) -> bool:
    """Validate request token against configured server.token."""
    token = str(load_config().get("server", {}).get("token") or "")
    if not token:
        return True
    given = extract_token(request)
    return bool(given) and hmac.compare_digest(given.encode("utf-8"), token.encode("utf-8"))


def origin_ok(request: Request) -> bool:
    """Verify Origin matches Host for browser mutation requests; allow missing Origin."""
    origin = request.headers.get("origin")
    if not origin:
        return True
    parsed = urlparse(origin)
    if parsed.scheme not in ("http", "https"):
        return False
    return parsed.netloc == request.headers.get("host", "")


async def security_middleware(request: Request, call_next):
    """Enforce Origin CSRF check on writes and apply security headers."""
    if request.method not in ("GET", "HEAD", "OPTIONS") and not origin_ok(request):
        return JSONResponse({"error": "cross-origin request ditolak"}, status_code=403)
    response = await call_next(request)
    if (
        request.url.path == "/"
        or request.url.path.startswith("/api/")
        or request.url.path == "/metrics"
    ):
        response.headers["Cache-Control"] = "no-store"
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response
