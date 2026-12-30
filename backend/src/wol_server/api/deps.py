"""FastAPI dependencies for authentication and configuration."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request, status

from wol_server.core.config import load_config
from wol_server.core.security import auth_ok


def require_auth(request: Request) -> None:
    """Reject unauthenticated requests when server.token is configured."""
    if not auth_ok(request):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="unauthorized",
            headers={"WWW-Authenticate": "Bearer"},
        )


def get_config() -> dict[str, Any]:
    """Load current configuration."""
    return load_config()
