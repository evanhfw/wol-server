"""Pydantic request/response schemas for API v1."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    ok: bool = True


class ScheduleCreate(BaseModel):
    host: str = Field(..., min_length=1)
    action: Literal["wake", "sleep", "reboot", "shutdown"]
    at: str = Field(..., pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    days: str = "*"


class OkResponse(BaseModel):
    ok: bool = True
