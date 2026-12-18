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


def create_app(store: Store = None, keys: Dict[str, str] = None) -> FastAPI:
    """keys maps an API key to a role: admin, reader or sdk. The default is for local use only."""
    store = store if store is not None else Store()
    keys = keys if keys is not None else {"admin-key": "admin", "reader-key": "reader", "sdk-key": "sdk"}
    app = FastAPI(title="Feature flags and experiments", version=__version__)
    app.state.store = store
    counters, lock = {}, threading.Lock()

    def count(name, **labels):
        with lock:
            key = (name, tuple(sorted(labels.items())))
            counters[key] = counters.get(key, 0) + 1

    def need(role: str):
        def check(x_api_key: Optional[str] = Header(default=None)) -> str:
            granted = keys.get(x_api_key or "")
            if granted is None:
                raise HTTPException(401, "missing or unknown API key")
            if role not in ROLES[granted]:
                raise HTTPException(403, f"this key has role {granted!r}; {role!r} is required")
            return x_api_key
        return check

    def found(key: str) -> dict:
        try:
            return store.get(key)
        except NotFound:
            raise HTTPException(404, f"no flag {key!r}")

    @app.exception_handler(rules.FlagError)
    async def bad_flag(request: Request, exc: rules.FlagError):
        return Response(content='{"detail": %s}' % __import__("json").dumps(str(exc)), status_code=422, media_type="application/json")

    @app.exception_handler(Conflict)
    async def conflict(request: Request, exc: Conflict):
        return Response(content='{"detail": %s}' % __import__("json").dumps(str(exc)), status_code=409, media_type="application/json")

    # management ----------------------------------------------------------------------------------------
    @app.get("/v1/flags")
    def list_flags(include_archived: bool = False, _: str = Depends(need("reader"))):
        return store.list(include_archived)

    @app.post("/v1/flags", status_code=201)
    def create_flag(flag: Dict[str, Any], response: Response, actor: str = Depends(need("admin"))):
        created = store.create(flag, actor)
        response.headers["ETag"] = f'"{created["version"]}"'
        return created

    @app.get("/v1/flags/{key}")
    def read_flag(key: str, response: Response, _: str = Depends(need("reader"))):
        flag = found(key)
        response.headers["ETag"] = f'"{flag["version"]}"'
        return flag

    @app.patch("/v1/flags/{key}")
    def change_flag(key: str, changes: Dict[str, Any], response: Response, if_match: Optional[str] = Header(default=None), actor: str = Depends(need("admin"))):
        found(key)
        expected = None
        if if_match is not None:
            try:
                expected = int(if_match.strip('"'))
            except ValueError:
                raise HTTPException(400, "If-Match must be a version number")
        updated = store.update(key, changes, actor, expected)
        response.headers["ETag"] = f'"{updated["version"]}"'
        return updated

    @app.post("/v1/flags/{key}/kill")
    def kill(key: str, actor: str = Depends(need("admin"))):
        found(key)
        count("flagd_kills_total")
        return store.update(key, {"enabled": False}, actor, action="kill")

    @app.delete("/v1/flags/{key}")
    def archive(key: str, actor: str = Depends(need("admin"))):
        found(key)
        return store.archive(key, actor)

    @app.get("/v1/audit")
    def audit(key: Optional[str] = None, limit: int = 100, _: str = Depends(need("reader"))):
        return store.audit(key, min(limit, 1000))

    # SDKs ----------------------------------------------------------------------------------------------
    @app.get("/v1/sdk/ruleset")
    def ruleset(response: Response, if_none_match: Optional[str] = Header(default=None), _: str = Depends(need("sdk"))):
        etag = f'"{store.ruleset_version()}"'
        if if_none_match == etag:                       # nothing changed: no body, no JSON to build
            count("flagd_ruleset_requests_total", result="not_modified")
            return Response(status_code=304, headers={"ETag": etag})
        body = store.ruleset()
        count("flagd_ruleset_requests_total", result="full")
        response.headers["ETag"] = f'"{body["version"]}"'
        return body

    @app.post("/v1/evaluate")
    def evaluate(body: EvaluateRequest, _: str = Depends(need("sdk"))):
        flag = found(body.flag)
        if flag["archived"]:
            raise HTTPException(404, f"flag {body.flag!r} is archived")
        result = rules.evaluate(flag["flag"], body.unit, body.context)
        if body.log_exposure and result["in_experiment"]:
            store.record_exposures([(body.flag, body.unit, result["variant"])])
        count("flagd_evaluations_total", flag=body.flag, variant=result["variant"])
        return dict(result, flag=body.flag, version=flag["version"])

    @app.post("/v1/exposures")
    def exposures(rows: List[Exposure], _: str = Depends(need("sdk"))):
        if len(rows) > 5000:
            raise HTTPException(413, "at most 5000 exposures per request")
        return {"received": len(rows), "new": store.record_exposures([(r.flag, r.unit, r.variant) for r in rows])}

    @app.post("/v1/events")
    def events(rows: List[Event], _: str = Depends(need("sdk"))):
        if len(rows) > 5000:
            raise HTTPException(413, "at most 5000 events per request")
        return {"received": store.record_events([(r.unit, r.metric, r.value) for r in rows])}

    # analysis ------------------------------------------------------------------------------------------
