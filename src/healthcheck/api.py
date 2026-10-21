"""Inbound hook: CI, uptime tools, n8n, Zapier or any other system can ask for a check over HTTP.

Needs HEALTHCHECK_API_TOKEN (bearer token) and ALLOWED_TARGETS (comma-separated hostnames), so the service
cannot be used to scan sites you do not own or hosts inside your network.
"""
from __future__ import annotations

import hmac
import os
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from . import workflow

app = FastAPI(title="Website health checker")


class CheckRequest(BaseModel):
    url: str = Field(pattern=r"^https?://")
    max_pages: int = Field(30, ge=1, le=100)
    notify: bool = False


def require_token(authorization: str = Header("")) -> None:
    token = os.environ.get("HEALTHCHECK_API_TOKEN", "")
    if not token or not hmac.compare_digest(authorization, f"Bearer {token}"):
        raise HTTPException(401, "missing or wrong bearer token")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/check", dependencies=[Depends(require_token)])
def check(req: CheckRequest):
    allowed = {h.strip().lower() for h in os.environ.get("ALLOWED_TARGETS", "").split(",") if h.strip()}
    if (urlparse(req.url).hostname or "").lower() not in allowed:
        raise HTTPException(403, "target is not in ALLOWED_TARGETS")
    return workflow.run(req.url, max_pages=req.max_pages, notify=req.notify)
