from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Optional

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware

from app.config import Settings, get_settings
from app.db import init_db
from app.schemas import (
    ActorType,
    AuditStatus,
    ClientRuleUpdate,
    Decision,
    GlobalRulesUpdate,
    HitlResolveRequest,
    HitlStatus,
    ProcessRequest,
)
from app.service import PayloadTooLargeError, ReconciliationService


UPLOAD_READ_CHUNK_BYTES = 64 * 1024


def get_service(request: Request) -> ReconciliationService:
    svc: Optional[ReconciliationService] = getattr(request.app.state, "service", None)
    if svc is None:
        resolved_settings: Settings = getattr(request.app.state, "settings", None) or get_settings()
        init_db(resolved_settings)
        svc = ReconciliationService(resolved_settings)
        request.app.state.settings = resolved_settings
        request.app.state.service = svc
    return svc


def create_app(custom_settings: Optional[Settings] = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI):
        active_settings: Settings = (
            custom_settings
            or getattr(application.state, "settings", None)
            or get_settings()
        )
        init_db(active_settings)
        application.state.settings = active_settings
        application.state.service = ReconciliationService(active_settings)
        yield

    boot_settings = custom_settings or get_settings()

    application = FastAPI(
        title=boot_settings.app_name,
        version=boot_settings.app_version,
        description=(
            "Deterministic post-delivery claims reconciliation with AI extraction cache, "
            "HITL governance, and Entra ID-style audit telemetry."
        ),
        lifespan=lifespan,
    )
    application.state.settings = custom_settings
    application.state.service = None

    application.add_middleware(
        CORSMiddleware,
        allow_origins=list(boot_settings.cors_origins),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.get("/api/health")
    def health(svc: ReconciliationService = Depends(get_service)):
        return svc.get_health()

    @application.get("/api/rules")
    def get_rules(svc: ReconciliationService = Depends(get_service)):
        return svc.get_rules()

    @application.patch("/api/rules/global")
    def patch_global_rules(
        payload: GlobalRulesUpdate,
        svc: ReconciliationService = Depends(get_service),
    ):
        return svc.update_global_rules(payload)

    @application.patch("/api/rules/clients/{client_id}")
    def patch_client_rule(
        client_id: str,
        payload: ClientRuleUpdate,
        svc: ReconciliationService = Depends(get_service),
    ):
        try:
            return svc.update_client_rule(client_id, payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.get("/api/claims/files")
    def list_claim_files(svc: ReconciliationService = Depends(get_service)):
        return svc.list_files()

    @application.post("/api/claims/upload")
    async def upload_claim_files(
        files: list[UploadFile] = File(...),
        svc: ReconciliationService = Depends(get_service),
    ):
        max_bytes = svc.settings.max_upload_bytes
        staged: list[tuple[str, bytes]] = []
        for upload in files:
            chunks: list[bytes] = []
            total = 0
            try:
                while True:
                    chunk = await upload.read(UPLOAD_READ_CHUNK_BYTES)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise HTTPException(
                            status_code=413,
                            detail=(
                                f"File '{upload.filename or 'upload'}' exceeds maximum size "
                                f"of {max_bytes // (1024 * 1024)} MB"
                            ),
                        )
                    chunks.append(chunk)
            finally:
                await upload.close()
            staged.append((upload.filename or "upload.txt", b"".join(chunks)))

        try:
            results = svc.register_uploads(staged)
        except PayloadTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"uploaded": results}

    @application.post("/api/claims/process")
    def process_claim_files(
        payload: ProcessRequest,
        svc: ReconciliationService = Depends(get_service),
    ):
        try:
            return svc.process_files(
                file_names=payload.file_names,
                force_re_evaluate=payload.force_re_evaluate,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @application.get("/api/claims/lines")
    def list_claim_lines(
        decision: Optional[Decision] = Query(default=None),
        client_id: Optional[str] = Query(default=None),
        rule_code: Optional[str] = Query(default=None),
        hitl_status: Optional[HitlStatus] = Query(default=None),
        svc: ReconciliationService = Depends(get_service),
    ):
        return svc.list_claim_lines(
            decision=decision.value if decision else None,
            client_id=client_id,
            rule_code=rule_code,
            hitl_status=hitl_status.value if hitl_status else None,
        )

    @application.post("/api/hitl/{line_id}/resolve")
    def resolve_hitl_item(
        line_id: str,
        payload: HitlResolveRequest,
        svc: ReconciliationService = Depends(get_service),
    ):
        try:
            return svc.resolve_hitl(line_id, payload)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.get("/api/analytics/overview")
    def analytics_overview(svc: ReconciliationService = Depends(get_service)):
        return svc.get_overview()

    @application.get("/api/analytics/audit-logs")
    def analytics_audit_logs(
        actor_type: Optional[ActorType] = Query(default=None),
        status: Optional[AuditStatus] = Query(default=None),
        correlation_id: Optional[str] = Query(default=None),
        file_sha256: Optional[str] = Query(default=None),
        limit: int = Query(default=200, ge=1, le=500),
        svc: ReconciliationService = Depends(get_service),
    ):
        return svc.get_audit_logs(
            actor_type=actor_type.value if actor_type else None,
            status=status.value if status else None,
            correlation_id=correlation_id,
            file_sha256=file_sha256,
            limit=limit,
        )

    @application.get("/api/analytics/patterns")
    def analytics_patterns(svc: ReconciliationService = Depends(get_service)):
        return svc.get_patterns()

    return application


app = create_app()
