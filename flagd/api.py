"""The service.

  Management (role admin; reads also for role reader)
    GET    /v1/flags                     list
    POST   /v1/flags                     create
    GET    /v1/flags/{key}               read, with ETag = version
    PATCH  /v1/flags/{key}               change; If-Match: <version> makes it fail with 409 instead of overwriting
    POST   /v1/flags/{key}/kill          switch the flag off now (the emergency button)
    DELETE /v1/flags/{key}               archive
    GET    /v1/audit                     who changed what, newest first

  SDKs (role sdk)
    GET    /v1/sdk/ruleset               all flags for local evaluation; If-None-Match gives 304 when nothing changed
    POST   /v1/evaluate                  evaluate on the server (for clients that cannot run an SDK)
    POST   /v1/exposures                 batch of {flag, unit, variant}
    POST   /v1/events                    batch of {unit, metric, value}

  Analysis
    GET    /v1/experiments/{key}/results?metric=purchase&control=control&binary=true
    GET    /v1/experiments/sample-size?base_rate=0.1&relative_lift=0.05

  GET /health, /metrics, /dashboard
"""
import pathlib
import threading
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field

from . import __version__, rules, stats
from .store import Conflict, NotFound, Store

DASHBOARD = pathlib.Path(__file__).parent / "dashboard" / "index.html"
ROLES = {"admin": {"admin", "reader", "sdk"}, "reader": {"reader"}, "sdk": {"sdk"}}


class EvaluateRequest(BaseModel):
    flag: str
    unit: str = Field(min_length=1, max_length=256)
    context: Dict[str, Any] = {}
    log_exposure: bool = True


class Exposure(BaseModel):
    flag: str = Field(min_length=1, max_length=64)
    unit: str = Field(min_length=1, max_length=256)
    variant: str = Field(min_length=1, max_length=64)


class Event(BaseModel):
    unit: str = Field(min_length=1, max_length=256)
    metric: str = Field(min_length=1, max_length=64)
    value: float = 1.0
