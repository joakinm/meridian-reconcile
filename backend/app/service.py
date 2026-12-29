from __future__ import annotations

import json
import re
import sqlite3
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Optional

from app.analytics import compute_overview, detect_risk_patterns
from app.config import Settings
from app.db import append_audit_log, get_connection, utc_now_iso
from app.engine import (
    ClaimEvaluationInput,
    EngineGlobalRules,
    ErpClientRule,
    ErpDeliveryNote,
    ErpProduct,
    ErpTariff,
    evaluate_batch,
)
from app.extractor import CacheMissWithoutKeyError, extract_claim_document, load_cached_extraction
from app.parsers import compute_sha256_bytes, compute_sha256_file
from app.schemas import (
    ClientRule,
    ClientRuleUpdate,
    GlobalRules,
    GlobalRulesUpdate,
    HitlAction,
    HitlResolveRequest,
)


SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10].upper()}"


def sanitize_filename(raw_name: str) -> str:
    base = Path(raw_name).name
    cleaned = SAFE_FILENAME_RE.sub("_", base).strip("._")
    if not cleaned:
        raise ValueError("Invalid filename")
    return cleaned


def _row_to_claim_line_dict(row: sqlite3.Row) -> dict:
    return {
        "line_id": row["line_id"],
        "correlation_id": row["correlation_id"],
        "file_name": row["file_name"],
        "file_sha256": row["file_sha256"],
        "line_index": row["line_index"],
        "received_date": row["received_date"],
        "client_id": row["client_id"],
        "delivery_note_id": row["delivery_note_id"],
        "candidate_delivery_note_id": row["candidate_delivery_note_id"],
        "confirmed_delivery_note_id": row["confirmed_delivery_note_id"],
        "product_id": row["product_id"],
        "claim_type": row["claim_type"],
        "claimed_kg": row["claimed_kg"],
        "shrinkage_pct": row["shrinkage_pct"],
        "calculated_eur": row["calculated_eur"],
        "decision": row["decision"],
        "action_type": row["action_type"],
        "rule_code": row["rule_code"],
        "reason": row["reason"],
        "confidence": row["confidence"],
        "literal_evidence": row["literal_evidence"],
        "carrier": row["carrier"],
        "origin_hub": row["origin_hub"],
        "extraction_source": row["extraction_source"],
        "cache_status": row["cache_status"],
        "hitl_status": row["hitl_status"],
        "queue_position": row["queue_position"],
        "hold_count": row["hold_count"],
        "reviewer_id": row["reviewer_id"],
        "resolution_note": row["resolution_note"],
        "resolved_at": row["resolved_at"],
        "created_at": row["created_at"],
    }


def _row_to_audit_dict(row: sqlite3.Row) -> dict:
    return {
        "event_id": row["event_id"],
        "timestamp": row["timestamp"],
        "correlation_id": row["correlation_id"],
        "event_type": row["event_type"],
        "actor_type": row["actor_type"],
        "actor_id": row["actor_id"],
        "status": row["status"],
        "cache_status": row["cache_status"],
        "file_name": row["file_name"],
        "file_sha256": row["file_sha256"],
        "line_id": row["line_id"],
        "rule_code": row["rule_code"],
        "summary": row["summary"],
        "details": json.loads(row["details_json"]),
    }


def _load_engine_context(
    conn: sqlite3.Connection,
) -> tuple[
    EngineGlobalRules,
    dict[str, ErpClientRule],
    dict[str, ErpProduct],
    list[ErpTariff],
    dict[str, ErpDeliveryNote],
]:
    g_map = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM global_rules").fetchall()}
    g_rules = EngineGlobalRules(
        max_auto_shrinkage_pct=Decimal(g_map["max_auto_shrinkage_pct"]),
        min_ai_confidence=float(g_map["min_ai_confidence"]),
        default_auto_approval_limit_eur=Decimal(g_map["default_auto_approval_limit_eur"]),
    )

    clients = {
        r["client_id"]: ErpClientRule(
            client_id=r["client_id"],
            client_name=r["client_name"],
            shrinkage_tolerance_pct=Decimal(r["shrinkage_tolerance_pct"]),
            max_claim_days=int(r["max_claim_days"]),
            accepts_credit_note=bool(r["accepts_credit_note"]),
            auto_approval_limit_eur=Decimal(r["auto_approval_limit_eur"]),
            country=r["country"],
        )
        for r in conn.execute("SELECT * FROM client_rules ORDER BY client_id").fetchall()
    }

    products = {
        r["product_id"]: ErpProduct(
            product_id=r["product_id"],
            description=r["description"],
            packaging_type=r["packaging_type"],
            kg_per_case=Decimal(r["kg_per_case"]),
            category=r["category"],
        )
        for r in conn.execute("SELECT * FROM products").fetchall()
    }

    from datetime import date

    tariffs = [
        ErpTariff(
            client_id=r["client_id"],
            product_id=r["product_id"],
            valid_from=date.fromisoformat(r["valid_from"]),
            valid_to=date.fromisoformat(r["valid_to"]),
            unit_price_eur_kg=Decimal(r["unit_price_eur_kg"]),
        )
        for r in conn.execute("SELECT * FROM active_tariffs").fetchall()
    ]

    delivery_notes = {
        r["delivery_note_id"]: ErpDeliveryNote(
            delivery_note_id=r["delivery_note_id"],
            invoice_id=r["invoice_id"],
            client_id=r["client_id"],
            product_id=r["product_id"],
            delivery_date=date.fromisoformat(r["delivery_date"]),
            cases_delivered=int(r["cases_delivered"]),
            billed_kg=Decimal(r["billed_kg"]),
            billed_price_eur_kg=Decimal(r["billed_price_eur_kg"]),
            invoice_line_eur=Decimal(r["invoice_line_eur"]),
            origin_hub=r["origin_hub"],
            carrier=r["carrier"],
        )
        for r in conn.execute("SELECT * FROM delivery_notes").fetchall()
    }

    return g_rules, clients, products, tariffs, delivery_notes


class ReconciliationService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def get_health(self) -> dict:
        seed_files = self._discover_source_files()
        cached_count = len(list(self.settings.cache_dir.glob("*.json"))) if self.settings.cache_dir.exists() else 0
        with get_connection(self.settings.db_path) as conn:
            lines_count = conn.execute("SELECT COUNT(*) FROM claim_lines").fetchone()[0]
            pending_hitl = conn.execute(
                "SELECT COUNT(*) FROM claim_lines WHERE decision = 'HUMAN_REVIEW' AND hitl_status IN ('PENDING', 'ON_HOLD')"
            ).fetchone()[0]
        return {
            "status": "ok",
            "version": self.settings.app_version,
            "llm_mode": self.settings.llm_mode,
            "gemini_model": self.settings.gemini_model,
            "seed_files_count": sum(1 for f in seed_files if f["source_type"] == "SEED"),
            "cached_extractions_count": cached_count,
            "processed_lines_count": lines_count,
            "pending_hitl_count": pending_hitl,
        }

    def get_rules(self) -> dict:
        with get_connection(self.settings.db_path) as conn:
            g_map = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM global_rules").fetchall()}
            global_rules = GlobalRules(
                max_auto_shrinkage_pct=float(g_map["max_auto_shrinkage_pct"]),
                min_ai_confidence=float(g_map["min_ai_confidence"]),
                default_auto_approval_limit_eur=g_map["default_auto_approval_limit_eur"],
            )
            clients = [
                ClientRule(
                    client_id=r["client_id"],
                    client_name=r["client_name"],
                    shrinkage_tolerance_pct=float(r["shrinkage_tolerance_pct"]),
                    max_claim_days=int(r["max_claim_days"]),
                    accepts_credit_note=bool(r["accepts_credit_note"]),
                    auto_approval_limit_eur=r["auto_approval_limit_eur"],
                    country=r["country"],
                )
                for r in conn.execute("SELECT * FROM client_rules ORDER BY client_id").fetchall()
            ]
        return {
            "global_rules": global_rules.model_dump(),
            "clients": [c.model_dump() for c in clients],
        }

    def update_global_rules(self, payload: GlobalRulesUpdate, actor_id: str = "backoffice.admin@meridianfresh.com") -> dict:
        updates = payload.model_dump(exclude_none=True)
        if not updates:
            return {"updated": False, "audit_event_id": None, **self.get_rules()}

        with get_connection(self.settings.db_path) as conn:
            before = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM global_rules").fetchall()}
            now = utc_now_iso()
            after = dict(before)
            for key, val in updates.items():
                str_val = str(val)
                conn.execute(
                    "UPDATE global_rules SET value = ?, updated_at = ? WHERE key = ?",
                    (str_val, now, key),
                )
                after[key] = str_val

            corr_id = _new_id("CORR")
            event = append_audit_log(
                conn,
                event_id=_new_id("EVT"),
                correlation_id=corr_id,
                event_type="RULE_UPDATED",
                actor_type="HUMAN_REVIEWER",
                actor_id=actor_id,
                status="SUCCESS",
                summary=f"Global rules updated ({', '.join(updates.keys())})",
                details={"scope": "global", "before": before, "after": after},
            )
        return {"updated": True, "audit_event_id": event["event_id"], **self.get_rules()}

    def update_client_rule(
        self,
        client_id: str,
        payload: ClientRuleUpdate,
        actor_id: str = "backoffice.admin@meridianfresh.com",
    ) -> dict:
        cid = client_id.strip().upper()
        updates = payload.model_dump(exclude_none=True)
        with get_connection(self.settings.db_path) as conn:
            row = conn.execute("SELECT * FROM client_rules WHERE client_id = ?", (cid,)).fetchone()
            if row is None:
                raise KeyError(f"Client {cid} not found")
            if not updates:
                return {"updated": False, "audit_event_id": None, **self.get_rules()}

            before = {
                "shrinkage_tolerance_pct": float(row["shrinkage_tolerance_pct"]),
                "max_claim_days": int(row["max_claim_days"]),
                "accepts_credit_note": bool(row["accepts_credit_note"]),
                "auto_approval_limit_eur": row["auto_approval_limit_eur"],
            }
            after = dict(before)
            after.update(updates)
            conn.execute(
                """
                UPDATE client_rules
                SET shrinkage_tolerance_pct = ?, max_claim_days = ?, accepts_credit_note = ?,
                    auto_approval_limit_eur = ?, updated_at = ?
                WHERE client_id = ?
                """,
                (
                    str(after["shrinkage_tolerance_pct"]),
                    int(after["max_claim_days"]),
                    1 if after["accepts_credit_note"] else 0,
                    str(after["auto_approval_limit_eur"]),
                    utc_now_iso(),
                    cid,
                ),
            )
            event = append_audit_log(
                conn,
                event_id=_new_id("EVT"),
                correlation_id=_new_id("CORR"),
                event_type="RULE_UPDATED",
                actor_type="HUMAN_REVIEWER",
                actor_id=actor_id,
                status="SUCCESS",
                summary=f"Client rule updated for {cid} ({', '.join(updates.keys())})",
                details={"scope": "client", "client_id": cid, "before": before, "after": after},
            )
        return {"updated": True, "audit_event_id": event["event_id"], **self.get_rules()}

    def _discover_source_files(self) -> list[dict]:
        items: list[dict] = []
        seen_paths: set[str] = set()
        for source_type, folder in (("SEED", self.settings.claims_dir), ("UPLOAD", self.settings.uploads_dir)):
            if not folder.exists():
                continue
            for path in sorted(folder.iterdir()):
                if not path.is_file() or path.suffix.lower() not in self.settings.allowed_extensions:
                    continue
                sha = compute_sha256_file(path)
                key = f"{source_type}:{path.name}"
                if key in seen_paths:
                    continue
                seen_paths.add(key)
                items.append(
                    {
                        "file_name": path.name,
                        "source_type": source_type,
                        "extension": path.suffix.lower().lstrip("."),
                        "size_bytes": path.stat().st_size,
                        "sha256": sha,
                        "storage_path": path,
                        "is_cached": load_cached_extraction(self.settings, sha) is not None,
                    }
                )
        return items

    def list_files(self) -> dict:
        discovered = self._discover_source_files()
        with get_connection(self.settings.db_path) as conn:
            ingested = {
                r["file_sha256"]: dict(r)
                for r in conn.execute("SELECT * FROM ingested_files").fetchall()
            }
            lines_by_sha = {
                r["file_sha256"]: r["cnt"]
                for r in conn.execute(
                    "SELECT file_sha256, COUNT(*) AS cnt FROM claim_lines GROUP BY file_sha256"
                ).fetchall()
            }

        files_out = []
        for item in discovered:
            rec = ingested.get(item["sha256"])
            files_out.append(
                {
                    "file_name": item["file_name"],
                    "source_type": item["source_type"],
                    "extension": item["extension"],
                    "size_bytes": item["size_bytes"],
                    "sha256": item["sha256"],
                    "is_cached": item["is_cached"],
                    "status": rec["status"] if rec else "UNPROCESSED",
                    "first_correlation_id": rec["first_correlation_id"] if rec else None,
                    "processed_at": rec["processed_at"] if rec else None,
                    "claim_lines_count": lines_by_sha.get(item["sha256"], 0),
                }
            )
        return {"files": files_out}

    def register_upload(self, original_filename: str, content: bytes) -> dict:
        safe_name = sanitize_filename(original_filename)
        ext = Path(safe_name).suffix.lower()
        if ext not in self.settings.allowed_extensions:
            raise ValueError(f"Unsupported extension '{ext}'. Allowed: {', '.join(self.settings.allowed_extensions)}")
        if len(content) == 0:
            raise ValueError("Uploaded file is empty")
        if len(content) > self.settings.max_upload_bytes:
            raise ValueError(f"File exceeds maximum size of {self.settings.max_upload_bytes // (1024 * 1024)} MB")

        sha = compute_sha256_bytes(content)
        with get_connection(self.settings.db_path) as conn:
            existing = conn.execute("SELECT * FROM ingested_files WHERE file_sha256 = ?", (sha,)).fetchone()
            if existing is not None and existing["status"] == "PROCESSED":
                corr_id = _new_id("CORR")
                append_audit_log(
                    conn,
                    event_id=_new_id("EVT"),
                    correlation_id=corr_id,
                    event_type="DUPLICATE_FILE_DETECTED",
                    actor_type="DETERMINISTIC_ENGINE",
                    actor_id="ingest.sha256_guard",
                    status="BLOCKED",
                    cache_status="HIT",
                    file_name=safe_name,
                    file_sha256=sha,
                    summary=f"Duplicate upload blocked for {safe_name} (matches {existing['file_name']})",
                    details={
                        "uploaded_file_name": safe_name,
                        "original_file_name": existing["file_name"],
                        "original_correlation_id": existing["first_correlation_id"],
                        "file_sha256": sha,
                        "reason": "INV-02 SHA-256 file idempotency guard",
                    },
                )
                return {
                    "file_name": safe_name,
                    "sha256": sha,
                    "status": "SKIPPED_ALREADY_PROCESSED",
                    "duplicate": True,
                    "original_file_name": existing["file_name"],
                    "original_correlation_id": existing["first_correlation_id"],
                }

            self.settings.uploads_dir.mkdir(parents=True, exist_ok=True)
            dest = self.settings.uploads_dir / safe_name
            dest.write_bytes(content)
            conn.execute(
                """
                INSERT OR REPLACE INTO ingested_files (
                    file_sha256, file_name, source_type, storage_path, size_bytes,
                    status, first_correlation_id, uploaded_at, processed_at
                ) VALUES (?, ?, 'UPLOAD', ?, ?, 'READY', NULL, ?, NULL)
                """,
                (sha, safe_name, str(dest), len(content), utc_now_iso()),
            )

        return {
            "file_name": safe_name,
            "sha256": sha,
            "status": "READY",
            "duplicate": False,
            "is_cached": load_cached_extraction(self.settings, sha) is not None,
        }

    def process_files(self, file_names: Optional[list[str]] = None, force_re_evaluate: bool = False) -> dict:
        discovered = self._discover_source_files()
        by_name = {d["file_name"]: d for d in discovered}
        if file_names:
            targets = [by_name[name] for name in file_names if name in by_name]
            missing = [name for name in file_names if name not in by_name]
            if missing:
                raise FileNotFoundError(f"Requested files not found: {', '.join(missing)}")
        else:
            targets = discovered

        corr_id = _new_id("CORR")
        llm_calls = 0
        cache_hits = 0
        skipped_duplicates: list[dict] = []
        errors: list[dict] = []

        with get_connection(self.settings.db_path) as conn:
            already_processed = {
                r["file_sha256"]: dict(r)
                for r in conn.execute("SELECT * FROM ingested_files WHERE status = 'PROCESSED'").fetchall()
            }

            if force_re_evaluate:
                # Re-evaluate all previously processed files (+ requested targets) using cached extractions only
                to_process = targets if file_names else [d for d in discovered if d["sha256"] in already_processed or d["is_cached"]]
            else:
                to_process = []
                for item in targets:
                    if item["sha256"] in already_processed:
                        orig = already_processed[item["sha256"]]
                        append_audit_log(
                            conn,
                            event_id=_new_id("EVT"),
                            correlation_id=corr_id,
                            event_type="DUPLICATE_FILE_DETECTED",
                            actor_type="DETERMINISTIC_ENGINE",
                            actor_id="ingest.sha256_guard",
                            status="BLOCKED",
                            cache_status="HIT",
                            file_name=item["file_name"],
                            file_sha256=item["sha256"],
                            summary=f"Skipped already processed file {item['file_name']} (SHA-256 match)",
                            details={
                                "original_file_name": orig["file_name"],
                                "original_correlation_id": orig["first_correlation_id"],
                                "file_sha256": item["sha256"],
                            },
                        )
                        skipped_duplicates.append(
                            {
                                "file_name": item["file_name"],
                                "sha256": item["sha256"],
                                "status": "SKIPPED_ALREADY_PROCESSED",
                                "original_correlation_id": orig["first_correlation_id"],
                            }
                        )
                    else:
                        to_process.append(item)

            if not to_process:
                return {
                    "status": "SKIPPED_ALREADY_PROCESSED" if skipped_duplicates else "NO_FILES_TO_PROCESS",
                    "correlation_id": corr_id,
                    "force_re_evaluate": force_re_evaluate,
                    "files_processed": 0,
                    "lines_evaluated": 0,
                    "cache_hits": 0,
                    "llm_calls": 0,
                    "skipped_duplicates": skipped_duplicates,
                    "errors": [],
                    "lines": [],
                }

            # When force_re_evaluate is True, rebuild evaluation snapshot across all selected items
            # while keeping audit_logs strictly immutable (append-only).
            eval_inputs: list[ClaimEvaluationInput] = []
            extracted_files: list[dict] = []

            for item in to_process:
                try:
                    extraction, cache_status = extract_claim_document(
                        self.settings,
                        item["storage_path"],
                        force_live=False,
                    )
                except CacheMissWithoutKeyError as exc:
                    append_audit_log(
                        conn,
                        event_id=_new_id("EVT"),
                        correlation_id=corr_id,
                        event_type="EXTRACTION_ERROR",
                        actor_type="AI_ENGINE",
                        actor_id="extractor.gemini",
                        status="ERROR",
                        cache_status="MISS",
                        file_name=item["file_name"],
                        file_sha256=item["sha256"],
                        summary=f"Cache miss without API key for {item['file_name']}",
                        details={"error": str(exc)},
                    )
                    errors.append({"file_name": item["file_name"], "error": str(exc)})
                    continue

                if cache_status == "HIT":
                    cache_hits += 1
                else:
                    llm_calls += 1

                append_audit_log(
                    conn,
                    event_id=_new_id("EVT"),
                    correlation_id=corr_id,
                    event_type="DOCUMENT_EXTRACTED",
                    actor_type="AI_ENGINE",
                    actor_id=extraction.model_name,
                    status="SUCCESS",
                    cache_status=cache_status,
                    file_name=item["file_name"],
                    file_sha256=item["sha256"],
                    summary=f"Extracted {len(extraction.lines)} line(s) from {item['file_name']} (cache {cache_status})",
                    details={
                        "extraction_source": extraction.extraction_source,
                        "model_name": extraction.model_name,
                        "line_count": len(extraction.lines),
                        "raw_document_text": extraction.raw_document_text,
                    },
                )
                extracted_files.append(item)
                for line in extraction.lines:
                    eval_inputs.append(
                        ClaimEvaluationInput(
                            file_name=item["file_name"],
                            file_sha256=item["sha256"],
                            extraction_source=extraction.extraction_source,
                            cache_status=cache_status,
                            extracted=line,
                        )
                    )

            # For incremental single-file uploads (not force_re_evaluate), include already-cached processed lines
            # in the dedup context by pulling existing extractions from cache so cross-channel INV-03 holds.
            existing_shas_in_batch = {i["sha256"] for i in extracted_files}
            if not force_re_evaluate and already_processed:
                for sha, rec in already_processed.items():
                    if sha in existing_shas_in_batch:
                        continue
                    cached_prev = load_cached_extraction(self.settings, sha)
                    if cached_prev is not None:
                        for line in cached_prev.lines:
                            eval_inputs.append(
                                ClaimEvaluationInput(
                                    file_name=rec["file_name"],
                                    file_sha256=sha,
                                    extraction_source=cached_prev.extraction_source,
                                    cache_status="HIT",
                                    extracted=line,
                                )
                            )

            g_rules, clients, products, tariffs, delivery_notes = _load_engine_context(conn)
            eval_results = evaluate_batch(
                inputs=eval_inputs,
                global_rules=g_rules,
                clients=clients,
                products=products,
                tariffs=tariffs,
                delivery_notes=delivery_notes,
            )

            # Persist claim_lines cleanly
            if force_re_evaluate:
                conn.execute("DELETE FROM claim_lines")
                results_to_persist = eval_results
            else:
                results_to_persist = [r for r in eval_results if r.file_sha256 in existing_shas_in_batch]

            next_queue_pos = conn.execute(
                "SELECT COALESCE(MAX(queue_position), 0) FROM claim_lines"
            ).fetchone()[0]
            now = utc_now_iso()
            persisted_lines: list[dict] = []

            for res in results_to_persist:
                line_id = _new_id("CLM")
                is_hitl = res.decision.value == "HUMAN_REVIEW"
                hitl_status = "PENDING" if is_hitl else None
                queue_pos = 0
                if is_hitl:
                    next_queue_pos += 1
                    queue_pos = next_queue_pos

                conn.execute(
                    """
                    INSERT INTO claim_lines (
                        line_id, correlation_id, file_name, file_sha256, line_index,
                        received_date, client_id, delivery_note_id, candidate_delivery_note_id,
                        confirmed_delivery_note_id, product_id, claim_type, claimed_kg,
                        shrinkage_pct, calculated_eur, decision, action_type, rule_code,
                        reason, confidence, literal_evidence, carrier, origin_hub,
                        extraction_source, cache_status, hitl_status, queue_position,
                        hold_count, reviewer_id, resolution_note, resolved_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, NULL, NULL, ?)
                    """,
                    (
                        line_id,
                        corr_id,
                        res.file_name,
                        res.file_sha256,
                        res.line_index,
                        res.received_date,
                        res.client_id,
                        res.delivery_note_id,
                        res.candidate_delivery_note_id,
                        res.product_id,
                        res.claim_type,
                        res.claimed_kg,
                        res.shrinkage_pct,
                        res.calculated_eur,
                        res.decision.value,
                        res.action_type.value,
                        res.rule_code,
                        res.reason,
                        res.confidence,
                        res.literal_evidence,
                        res.carrier,
                        res.origin_hub,
                        res.extraction_source,
                        res.cache_status,
                        hitl_status,
                        queue_pos,
                        now,
                    ),
                )

                append_audit_log(
                    conn,
                    event_id=_new_id("EVT"),
                    correlation_id=corr_id,
                    event_type="CLAIM_REEVALUATED" if force_re_evaluate else "CLAIM_EVALUATED",
                    actor_type="DETERMINISTIC_ENGINE",
                    actor_id="engine.decimal_v1",
                    status="ESCALATED" if is_hitl else "SUCCESS",
                    cache_status=res.cache_status,
                    file_name=res.file_name,
                    file_sha256=res.file_sha256,
                    line_id=line_id,
                    rule_code=res.rule_code,
                    summary=f"{res.decision.value} [{res.rule_code}] for {res.delivery_note_id} ({res.calculated_eur} EUR)",
                    details={
                        "line_id": line_id,
                        "client_id": res.client_id,
                        "delivery_note_id": res.delivery_note_id,
                        "candidate_delivery_note_id": res.candidate_delivery_note_id,
                        "product_id": res.product_id,
                        "claim_type": res.claim_type,
                        "claimed_kg": res.claimed_kg,
                        "shrinkage_pct": res.shrinkage_pct,
                        "calculated_eur": res.calculated_eur,
                        "decision": res.decision.value,
                        "action_type": res.action_type.value,
                        "reason": res.reason,
                        "confidence": res.confidence,
                        "literal_evidence": res.literal_evidence,
                        "force_re_evaluate": force_re_evaluate,
                    },
                )

                row = conn.execute("SELECT * FROM claim_lines WHERE line_id = ?", (line_id,)).fetchone()
                persisted_lines.append(_row_to_claim_line_dict(row))

            for item in extracted_files:
                conn.execute(
                    """
                    INSERT INTO ingested_files (
                        file_sha256, file_name, source_type, storage_path, size_bytes,
                        status, first_correlation_id, uploaded_at, processed_at
                    ) VALUES (?, ?, ?, ?, ?, 'PROCESSED', ?, ?, ?)
                    ON CONFLICT(file_sha256) DO UPDATE SET
                        status = 'PROCESSED',
                        processed_at = excluded.processed_at
                    """,
                    (
                        item["sha256"],
                        item["file_name"],
                        item["source_type"],
                        str(item["storage_path"]),
                        item["size_bytes"],
                        corr_id,
                        now,
                        now,
                    ),
                )

        return {
            "status": "COMPLETED",
            "correlation_id": corr_id,
            "force_re_evaluate": force_re_evaluate,
            "files_processed": len(extracted_files),
            "lines_evaluated": len(persisted_lines),
            "cache_hits": cache_hits,
            "llm_calls": llm_calls,
            "skipped_duplicates": skipped_duplicates,
            "errors": errors,
            "lines": persisted_lines,
        }

    def list_claim_lines(
        self,
        *,
        decision: Optional[str] = None,
        client_id: Optional[str] = None,
        rule_code: Optional[str] = None,
        hitl_status: Optional[str] = None,
    ) -> dict:
        clauses: list[str] = []
        params: list[str] = []
        if decision:
            clauses.append("decision = ?")
            params.append(decision)
        if client_id:
            clauses.append("client_id = ?")
            params.append(client_id.upper())
        if rule_code:
            clauses.append("rule_code = ?")
            params.append(rule_code)
        if hitl_status:
            clauses.append("hitl_status = ?")
            params.append(hitl_status)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order_sql = (
            "ORDER BY queue_position ASC, received_date ASC, line_id ASC"
            if (decision == "HUMAN_REVIEW" or hitl_status in ("PENDING", "ON_HOLD"))
            else "ORDER BY received_date ASC, file_name ASC, line_index ASC"
        )
        with get_connection(self.settings.db_path) as conn:
            rows = conn.execute(f"SELECT * FROM claim_lines {where_sql} {order_sql}", params).fetchall()
        return {"lines": [_row_to_claim_line_dict(r) for r in rows]}

    def resolve_hitl(self, line_id: str, payload: HitlResolveRequest) -> dict:
        with get_connection(self.settings.db_path) as conn:
            row = conn.execute("SELECT * FROM claim_lines WHERE line_id = ?", (line_id,)).fetchone()
            if row is None:
                raise KeyError(f"Claim line {line_id} not found")
            if row["decision"] != "HUMAN_REVIEW":
                raise ValueError(f"Claim line {line_id} is not in HUMAN_REVIEW state")
            if payload.action in (HitlAction.HOLD, HitlAction.REJECT) and not (payload.note and payload.note.strip()):
                raise ValueError(f"A non-empty note is required for action {payload.action.value}")

            note = payload.note.strip() if payload.note else None
            now = utc_now_iso()
            confirmed_dn = payload.confirmed_delivery_note_id.strip().upper() if payload.confirmed_delivery_note_id else row["confirmed_delivery_note_id"]

            if payload.action == HitlAction.HOLD:
                max_pos = conn.execute(
                    "SELECT COALESCE(MAX(queue_position), 0) FROM claim_lines WHERE decision = 'HUMAN_REVIEW'"
                ).fetchone()[0]
                new_pos = max_pos + 1
                new_status = "ON_HOLD"
                conn.execute(
                    """
                    UPDATE claim_lines
                    SET hitl_status = ?, queue_position = ?, hold_count = hold_count + 1,
                        reviewer_id = ?, resolution_note = ?
                    WHERE line_id = ?
                    """,
                    (new_status, new_pos, payload.reviewer_id, note, line_id),
                )
                audit_status = "ESCALATED"
                event_type = "HITL_HOLD"
                summary = f"Held by {payload.reviewer_id} and moved to queue tail (pos {new_pos})"
            elif payload.action == HitlAction.APPROVE:
                new_status = "APPROVED"
                conn.execute(
                    """
                    UPDATE claim_lines
                    SET hitl_status = ?, reviewer_id = ?, resolution_note = ?,
                        confirmed_delivery_note_id = ?, resolved_at = ?
                    WHERE line_id = ?
                    """,
                    (new_status, payload.reviewer_id, note, confirmed_dn, now, line_id),
                )
                audit_status = "SUCCESS"
                event_type = "HITL_APPROVED"
                summary = f"Approved by {payload.reviewer_id} for {row['delivery_note_id']} ({row['calculated_eur']} EUR)"
            else:
                new_status = "REJECTED"
                conn.execute(
                    """
                    UPDATE claim_lines
                    SET hitl_status = ?, reviewer_id = ?, resolution_note = ?, resolved_at = ?
                    WHERE line_id = ?
                    """,
                    (new_status, payload.reviewer_id, note, now, line_id),
                )
                audit_status = "SUCCESS"
                event_type = "HITL_REJECTED"
                summary = f"Rejected by {payload.reviewer_id} for {row['delivery_note_id']}"

            event = append_audit_log(
                conn,
                event_id=_new_id("EVT"),
                correlation_id=row["correlation_id"],
                event_type=event_type,
                actor_type="HUMAN_REVIEWER",
                actor_id=payload.reviewer_id,
                status=audit_status,
                file_name=row["file_name"],
                file_sha256=row["file_sha256"],
                line_id=line_id,
                rule_code=row["rule_code"],
                summary=summary,
                details={
                    "action": payload.action.value,
                    "new_hitl_status": new_status,
                    "note": note,
                    "confirmed_delivery_note_id": confirmed_dn,
                },
            )
            updated_row = conn.execute("SELECT * FROM claim_lines WHERE line_id = ?", (line_id,)).fetchone()
        return {"line": _row_to_claim_line_dict(updated_row), "audit_event": event}

    def get_overview(self) -> dict:
        with get_connection(self.settings.db_path) as conn:
            return compute_overview(conn)

    def get_audit_logs(
        self,
        *,
        actor_type: Optional[str] = None,
        status: Optional[str] = None,
        correlation_id: Optional[str] = None,
        limit: int = 200,
    ) -> dict:
        clauses: list[str] = []
        params: list = []
        if actor_type:
            clauses.append("actor_type = ?")
            params.append(actor_type)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if correlation_id:
            clauses.append("correlation_id = ?")
            params.append(correlation_id)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        safe_limit = max(1, min(limit, 500))
        with get_connection(self.settings.db_path) as conn:
            rows = conn.execute(
                f"SELECT * FROM audit_logs {where_sql} ORDER BY timestamp DESC, rowid DESC LIMIT ?",
                [*params, safe_limit],
            ).fetchall()
            total = conn.execute(
                f"SELECT COUNT(*) FROM audit_logs {where_sql}",
                params,
            ).fetchone()[0]
        return {"total": total, "events": [_row_to_audit_dict(r) for r in rows]}

    def get_patterns(self) -> dict:
        with get_connection(self.settings.db_path) as conn:
            return {"patterns": detect_risk_patterns(conn)}
