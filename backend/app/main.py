from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.db import init_db
from app.schemas import (
    ClientRuleUpdate,
    GlobalRulesUpdate,
    HitlResolveRequest,
    ProcessRequest,
)
from app.service import ReconciliationService


settings = get_settings()
service = ReconciliationService(settings)


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db(settings)
    yield


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description=(
        "Deterministic post-delivery claims reconciliation with AI extraction cache, "
        "HITL governance, and Entra ID-style audit telemetry."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health():
    return service.get_health()


@app.get("/api/rules")
def get_rules():
    return service.get_rules()


@app.patch("/api/rules/global")
def patch_global_rules(payload: GlobalRulesUpdate):
    return service.update_global_rules(payload)


@app.patch("/api/rules/clients/{client_id}")
def patch_client_rule(client_id: str, payload: ClientRuleUpdate):
    try:
        return service.update_client_rule(client_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/claims/files")
def list_claim_files():
    return service.list_files()


@app.post("/api/claims/upload")
async def upload_claim_files(files: list[UploadFile] = File(...)):
    results = []
    for upload in files:
        content = await upload.read()
        try:
            res = service.register_upload(upload.filename or "upload.txt", content)
            results.append(res)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"uploaded": results}


@app.post("/api/claims/process")
def process_claim_files(payload: ProcessRequest):
    try:
        return service.process_files(
            file_names=payload.file_names,
            force_re_evaluate=payload.force_re_evaluate,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/claims/lines")
def list_claim_lines(
    decision: Optional[str] = Query(default=None),
    client_id: Optional[str] = Query(default=None),
    rule_code: Optional[str] = Query(default=None),
    hitl_status: Optional[str] = Query(default=None),
):
    return service.list_claim_lines(
        decision=decision,
        client_id=client_id,
        rule_code=rule_code,
        hitl_status=hitl_status,
    )


@app.post("/api/hitl/{line_id}/resolve")
def resolve_hitl_item(line_id: str, payload: HitlResolveRequest):
    try:
        return service.resolve_hitl(line_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/analytics/overview")
def analytics_overview():
    return service.get_overview()


@app.get("/api/analytics/audit-logs")
def analytics_audit_logs(
    actor_type: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    correlation_id: Optional[str] = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
):
    return service.get_audit_logs(
        actor_type=actor_type,
        status=status,
        correlation_id=correlation_id,
        limit=limit,
    )


@app.get("/api/analytics/patterns")
def analytics_patterns():
    return service.get_patterns()
