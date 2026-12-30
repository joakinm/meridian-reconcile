from __future__ import annotations

import json
import re
import sqlite3
import uuid
from collections import defaultdict
from datetime import date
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
from app.extractor import CacheMissWithoutKeyError, extract_claim_document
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
UPLOAD_PREFIX_RE = re.compile(r"^([0-9a-f]{64})_(.+)$")
_WINDOWS_RESERVED_STEMS = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_NON_LOCKING_RULE_CODES = {
    "HITL_LOW_CONFIDENCE_EXTRACTION",
    "HITL_DELIVERY_NOTE_NOT_FOUND",
    "HITL_CLIENT_OWNERSHIP_MISMATCH",
    "HITL_PRODUCT_MISMATCH",
}


class PayloadTooLargeError(ValueError):
    """Raised when an uploaded file exceeds max_upload_bytes."""


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10].upper()}"


def _has_cache_file(settings: Settings, file_sha256: str) -> bool:
    return (settings.cache_dir / f"{file_sha256}.json").is_file()


def sanitize_filename(raw_name: str) -> str:
    norm = (raw_name or "").replace("\\", "/").strip()
    base = Path(norm).name.strip()
    if not base or base in {".", ".."} or not re.search(r"[A-Za-z0-9]", base):
        raise ValueError("Invalid filename")

    p = Path(base)
    if base.startswith(".") and p.suffix == "" and len(base) > 1 and "." not in base[1:]:
        raw_stem = ""
        raw_ext = base.lower()
    else:
        raw_stem = p.stem
        raw_ext = p.suffix.lower()

    cleaned_stem = SAFE_FILENAME_RE.sub("_", raw_stem).strip("._")
    if not raw_ext:
        if not cleaned_stem:
            raise ValueError("Invalid filename")
        if cleaned_stem.upper() in _WINDOWS_RESERVED_STEMS:
            cleaned_stem = f"file_{cleaned_stem}"
        return cleaned_stem

    ext_digits = re.sub(r"[^a-z0-9]", "", raw_ext.lstrip("."))
    if not ext_digits:
        raise ValueError("Invalid filename")
    ext_clean = f".{ext_digits}"

    if not cleaned_stem:
        cleaned_stem = "document"
    if cleaned_stem.upper() in _WINDOWS_RESERVED_STEMS:
        cleaned_stem = f"file_{cleaned_stem}"
    return f"{cleaned_stem}{ext_clean}"


def _disambiguate_name(safe_name: str, sha256: str, taken_names: set[str]) -> str:
    if safe_name not in taken_names:
        return safe_name
    p = Path(safe_name)
    candidate = f"{p.stem}_{sha256[:8]}{p.suffix.lower()}"
    if candidate not in taken_names:
        return candidate
    return f"{p.stem}_{sha256[:16]}{p.suffix.lower()}"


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


def _extract_composite_key_from_row(row: sqlite3.Row) -> Optional[tuple[str, str]]:
    product_id = row["product_id"]
    if not product_id or product_id in ("AMBIGUOUS", "UNKNOWN"):
        return None
    if row["confirmed_delivery_note_id"]:
        return (row["confirmed_delivery_note_id"], product_id)
    if row["rule_code"] in _NON_LOCKING_RULE_CODES:
        return None
    eff_dn = row["candidate_delivery_note_id"] or row["delivery_note_id"]
    if not eff_dn or eff_dn == "NOT_FOUND":
        return None
    return (eff_dn, product_id)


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

    tariffs = [
        ErpTariff(
            client_id=r["client_id"],
            product_id=r["product_id"],
            valid_from=date.fromisoformat(r["valid_from"]),
            valid_to=date.fromisoformat(r["valid_to"]),
            unit_price_eur_kg=Decimal(r["unit_price_eur_kg"]),
        )
        for r in conn.execute(
            "SELECT * FROM active_tariffs ORDER BY valid_from DESC, valid_to DESC, id DESC"
        ).fetchall()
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

        with get_connection(self.settings.db_path, immediate=True) as conn:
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
        with get_connection(self.settings.db_path, immediate=True) as conn:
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

    def _discover_seed_files(self) -> list[dict]:
        items: list[dict] = []
        if not self.settings.claims_dir.exists():
            return items
        for path in sorted(self.settings.claims_dir.iterdir()):
            if not path.is_file() or path.suffix.lower() not in self.settings.allowed_extensions:
                continue
            sha = compute_sha256_file(path)
            items.append(
                {
                    "file_name": path.name,
                    "source_type": "SEED",
                    "extension": path.suffix.lower().lstrip("."),
                    "size_bytes": path.stat().st_size,
                    "sha256": sha,
                    "storage_path": path,
                    "is_cached": _has_cache_file(self.settings, sha),
                }
            )
        return items

    def _discover_source_files(self) -> list[dict]:
        items = self._discover_seed_files()
        taken_names: set[str] = {it["file_name"] for it in items}
        seen_upload_shas: set[str] = set()

        db_names_by_sha: dict[str, str] = {}
        if self.settings.db_path.exists():
            with get_connection(self.settings.db_path) as conn:
                for r in conn.execute("SELECT file_sha256, file_name FROM ingested_files WHERE source_type = 'UPLOAD'").fetchall():
                    db_names_by_sha[r["file_sha256"]] = r["file_name"]

        if self.settings.uploads_dir.exists():
            for path in sorted(self.settings.uploads_dir.iterdir()):
                if not path.is_file() or path.suffix.lower() not in self.settings.allowed_extensions:
                    continue
                sha = compute_sha256_file(path)
                if sha in seen_upload_shas:
                    continue
                seen_upload_shas.add(sha)

                m = UPLOAD_PREFIX_RE.match(path.name)
                raw_logical = m.group(2) if m else path.name
                preferred_name = db_names_by_sha.get(sha, raw_logical)
                display_name = _disambiguate_name(preferred_name, sha, taken_names)
                taken_names.add(display_name)

                items.append(
                    {
                        "file_name": display_name,
                        "source_type": "UPLOAD",
                        "extension": path.suffix.lower().lstrip("."),
                        "size_bytes": path.stat().st_size,
                        "sha256": sha,
                        "storage_path": path,
                        "is_cached": _has_cache_file(self.settings, sha),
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
        return self.register_uploads([(original_filename, content)])[0]

    def register_uploads(self, uploads: list[tuple[str, bytes]]) -> list[dict]:
        if not uploads:
            raise ValueError("No files provided for upload")

        # Phase 1: Atomic pre-validation before writing anything to disk or SQLite
        validated: list[tuple[str, bytes, str]] = []
        for original_filename, content in uploads:
            safe_name = sanitize_filename(original_filename)
            ext = Path(safe_name).suffix.lower()
            if ext not in self.settings.allowed_extensions:
                raise ValueError(
                    f"Unsupported extension '{ext}'. Allowed: {', '.join(self.settings.allowed_extensions)}"
                )
            if len(content) == 0:
                raise ValueError(f"Uploaded file '{safe_name}' is empty")
            if len(content) > self.settings.max_upload_bytes:
                raise PayloadTooLargeError(
                    f"File '{safe_name}' exceeds maximum size of {self.settings.max_upload_bytes // (1024 * 1024)} MB"
                )
            sha = compute_sha256_bytes(content)
            validated.append((safe_name, content, sha))

        seed_files = self._discover_seed_files()
        seed_by_sha = {it["sha256"]: it["file_name"] for it in seed_files}
        taken_names: set[str] = {it["file_name"] for it in seed_files}

        results: list[dict] = []
        written_paths: list[Path] = []

        try:
            with get_connection(self.settings.db_path, immediate=True) as conn:
                existing_by_sha = {
                    r["file_sha256"]: dict(r)
                    for r in conn.execute("SELECT * FROM ingested_files").fetchall()
                }
                for rec in existing_by_sha.values():
                    taken_names.add(rec["file_name"])

                for safe_name, content, sha in validated:
                    existing = existing_by_sha.get(sha)
                    if existing is not None and existing["status"] in ("PROCESSED", "READY"):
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
                                "original_status": existing["status"],
                                "original_correlation_id": existing["first_correlation_id"],
                                "file_sha256": sha,
                                "reason": "INV-02 SHA-256 file idempotency guard",
                            },
                        )
                        results.append(
                            {
                                "file_name": safe_name,
                                "sha256": sha,
                                "status": "SKIPPED_ALREADY_PROCESSED",
                                "duplicate": True,
                                "original_file_name": existing["file_name"],
                                "original_correlation_id": existing["first_correlation_id"],
                            }
                        )
                        continue

                    if sha in seed_by_sha:
                        seed_orig = seed_by_sha[sha]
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
                            summary=f"Duplicate upload blocked for {safe_name} (matches seed file {seed_orig})",
                            details={
                                "uploaded_file_name": safe_name,
                                "original_file_name": seed_orig,
                                "original_status": "SEED_INBOX",
                                "original_correlation_id": None,
                                "file_sha256": sha,
                                "reason": "INV-02 SHA-256 file idempotency guard",
                            },
                        )
                        results.append(
                            {
                                "file_name": safe_name,
                                "sha256": sha,
                                "status": "SKIPPED_ALREADY_PROCESSED",
                                "duplicate": True,
                                "original_file_name": seed_orig,
                                "original_correlation_id": None,
                            }
                        )
                        continue

                    display_name = _disambiguate_name(safe_name, sha, taken_names)
                    taken_names.add(display_name)

                    self.settings.uploads_dir.mkdir(parents=True, exist_ok=True)
                    dest = self.settings.uploads_dir / f"{sha}_{safe_name}"
                    dest.write_bytes(content)
                    written_paths.append(dest)
                    now = utc_now_iso()

                    conn.execute(
                        """
                        INSERT OR REPLACE INTO ingested_files (
                            file_sha256, file_name, source_type, storage_path, size_bytes,
                            status, first_correlation_id, uploaded_at, processed_at
                        ) VALUES (?, ?, 'UPLOAD', ?, ?, 'READY', NULL, ?, NULL)
                        """,
                        (sha, display_name, str(dest), len(content), now),
                    )
                    existing_by_sha[sha] = {
                        "file_sha256": sha,
                        "file_name": display_name,
                        "status": "READY",
                        "first_correlation_id": None,
                    }
                    results.append(
                        {
                            "file_name": display_name,
                            "sha256": sha,
                            "status": "READY",
                            "duplicate": False,
                            "is_cached": _has_cache_file(self.settings, sha),
                        }
                    )
        except Exception:
            for p in written_paths:
                p.unlink(missing_ok=True)
            raise

        return results

    def process_files(self, file_names: Optional[list[str]] = None, force_re_evaluate: bool = False) -> dict:
        discovered = self._discover_source_files()
        by_name: dict[str, list[dict]] = defaultdict(list)
        for d in discovered:
            by_name[d["file_name"]].append(d)

        if file_names:
            missing = [name for name in file_names if name not in by_name]
            if missing:
                raise FileNotFoundError(f"Requested files not found: {', '.join(missing)}")
            targets: list[dict] = []
            for name in file_names:
                targets.extend(by_name[name])
        else:
            targets = discovered

        corr_id = _new_id("CORR")
        llm_calls = 0
        cache_hits = 0
        skipped_duplicates: list[dict] = []
        errors: list[dict] = []

        with get_connection(self.settings.db_path, immediate=True) as conn:
            already_processed = {
                r["file_sha256"]: dict(r)
                for r in conn.execute("SELECT * FROM ingested_files WHERE status = 'PROCESSED'").fetchall()
            }

            to_process: list[dict] = []
            seen_batch_shas: set[str] = set()

            if force_re_evaluate:
                if not already_processed:
                    return {
                        "status": "NO_FILES_TO_PROCESS",
                        "correlation_id": corr_id,
                        "force_re_evaluate": True,
                        "files_processed": 0,
                        "lines_evaluated": 0,
                        "cache_hits": 0,
                        "llm_calls": 0,
                        "skipped_duplicates": [],
                        "errors": [],
                        "lines": [],
                    }
                candidate_pool = targets if file_names else discovered
                for item in candidate_pool:
                    sha = item["sha256"]
                    if sha not in already_processed or sha in seen_batch_shas:
                        continue
                    seen_batch_shas.add(sha)
                    to_process.append(item)
            else:
                for item in targets:
                    sha = item["sha256"]
                    if sha in already_processed:
                        orig = already_processed[sha]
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
                            file_sha256=sha,
                            summary=f"Skipped already processed file {item['file_name']} (SHA-256 match)",
                            details={
                                "original_file_name": orig["file_name"],
                                "original_correlation_id": orig["first_correlation_id"],
                                "file_sha256": sha,
                            },
                        )
                        skipped_duplicates.append(
                            {
                                "file_name": item["file_name"],
                                "sha256": sha,
                                "status": "SKIPPED_ALREADY_PROCESSED",
                                "original_correlation_id": orig["first_correlation_id"],
                            }
                        )
                    elif sha in seen_batch_shas:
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
                            file_sha256=sha,
                            summary=f"Skipped intra-batch duplicate file {item['file_name']} (SHA-256 match)",
                            details={
                                "file_name": item["file_name"],
                                "file_sha256": sha,
                                "reason": "Duplicate SHA-256 within same processing batch",
                            },
                        )
                        skipped_duplicates.append(
                            {
                                "file_name": item["file_name"],
                                "sha256": sha,
                                "status": "SKIPPED_ALREADY_PROCESSED",
                                "original_correlation_id": corr_id,
                            }
                        )
                    else:
                        seen_batch_shas.add(sha)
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

            extracted_bundles: list[tuple[dict, object, str]] = []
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
                except Exception as exc:
                    err_cache = "HIT" if item.get("is_cached") else "MISS"
                    append_audit_log(
                        conn,
                        event_id=_new_id("EVT"),
                        correlation_id=corr_id,
                        event_type="EXTRACTION_ERROR",
                        actor_type="AI_ENGINE",
                        actor_id="extractor.pipeline",
                        status="ERROR",
                        cache_status=err_cache,
                        file_name=item["file_name"],
                        file_sha256=item["sha256"],
                        summary=f"Document extraction/validation failed for {item['file_name']}",
                        details={"error_type": type(exc).__name__, "error": str(exc)},
                    )
                    errors.append({"file_name": item["file_name"], "error": f"{type(exc).__name__}: {exc}"})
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
                extracted_bundles.append((item, extraction, cache_status))

            if not extracted_files:
                return {
                    "status": "COMPLETED",
                    "correlation_id": corr_id,
                    "force_re_evaluate": force_re_evaluate,
                    "files_processed": 0,
                    "lines_evaluated": 0,
                    "cache_hits": cache_hits,
                    "llm_calls": llm_calls,
                    "skipped_duplicates": skipped_duplicates,
                    "errors": errors,
                    "lines": [],
                }

            all_existing_rows = conn.execute(
                "SELECT * FROM claim_lines ORDER BY received_date ASC, file_name ASC, line_index ASC"
            ).fetchall()
            existing_by_sha_idx: dict[tuple[str, int], sqlite3.Row] = {
                (r["file_sha256"], r["line_index"]): r for r in all_existing_rows
            }
            batch_shas = {it["sha256"] for it in extracted_files}

            # Preload composite keys from all lines outside the active batch AND any closed HITL lines inside the batch
            initial_seen_keys: dict[tuple[str, str], str] = {}
            for r in all_existing_rows:
                is_outside_batch = r["file_sha256"] not in batch_shas
                is_closed_hitl = force_re_evaluate and r["hitl_status"] in ("APPROVED", "REJECTED")
                if is_outside_batch or is_closed_hitl:
                    comp_key = _extract_composite_key_from_row(r)
                    if comp_key is not None and comp_key not in initial_seen_keys:
                        initial_seen_keys[comp_key] = r["file_name"]

            eval_inputs: list[ClaimEvaluationInput] = []
            preserved_rows: list[sqlite3.Row] = []

            for item, extraction, cache_status in extracted_bundles:
                for line in extraction.lines:
                    ex_row = existing_by_sha_idx.get((item["sha256"], line.line_index))
                    if (
                        force_re_evaluate
                        and ex_row is not None
                        and ex_row["hitl_status"] in ("APPROVED", "REJECTED")
                    ):
                        preserved_rows.append(ex_row)
                    else:
                        eval_inputs.append(
                            ClaimEvaluationInput(
                                file_name=item["file_name"],
                                file_sha256=item["sha256"],
                                extraction_source=extraction.extraction_source,
                                cache_status=cache_status,
                                extracted=line,
                            )
                        )

            persisted_lines: list[dict] = []

            for ex_row in preserved_rows:
                append_audit_log(
                    conn,
                    event_id=_new_id("EVT"),
                    correlation_id=corr_id,
                    event_type="HITL_RESOLUTION_PRESERVED",
                    actor_type="DETERMINISTIC_ENGINE",
                    actor_id="engine.decimal_v1",
                    status="SUCCESS",
                    cache_status=ex_row["cache_status"],
                    file_name=ex_row["file_name"],
                    file_sha256=ex_row["file_sha256"],
                    line_id=ex_row["line_id"],
                    rule_code=ex_row["rule_code"],
                    summary=(
                        f"Preserved finalized HITL resolution ({ex_row['hitl_status']}) "
                        f"for {ex_row['delivery_note_id']} during re-evaluation"
                    ),
                    details={
                        "line_id": ex_row["line_id"],
                        "preserved_hitl_status": ex_row["hitl_status"],
                        "reviewer_id": ex_row["reviewer_id"],
                        "resolution_note": ex_row["resolution_note"],
                        "confirmed_delivery_note_id": ex_row["confirmed_delivery_note_id"],
                        "resolved_at": ex_row["resolved_at"],
                    },
                )
                persisted_lines.append(_row_to_claim_line_dict(ex_row))

            g_rules, clients, products, tariffs, delivery_notes = _load_engine_context(conn)
            eval_results = evaluate_batch(
                inputs=eval_inputs,
                global_rules=g_rules,
                clients=clients,
                products=products,
                tariffs=tariffs,
                delivery_notes=delivery_notes,
                initial_seen_keys=initial_seen_keys,
            )

            next_queue_pos = conn.execute(
                "SELECT COALESCE(MAX(queue_position), 0) FROM claim_lines"
            ).fetchone()[0]
            now = utc_now_iso()

            for res in eval_results:
                ex_row = existing_by_sha_idx.get((res.file_sha256, res.line_index))
                line_id = ex_row["line_id"] if ex_row is not None else _new_id("CLM")
                created_at = ex_row["created_at"] if ex_row is not None else now
                is_hitl = res.decision.value == "HUMAN_REVIEW"
                closed_prior_hitl = False

                if is_hitl:
                    if ex_row is not None and ex_row["hitl_status"] == "ON_HOLD":
                        hitl_status: Optional[str] = "ON_HOLD"
                        queue_pos = ex_row["queue_position"]
                        hold_count = ex_row["hold_count"]
                        reviewer_id = ex_row["reviewer_id"]
                        resolution_note = ex_row["resolution_note"]
                        resolved_at = ex_row["resolved_at"]
                        confirmed_dn = ex_row["confirmed_delivery_note_id"]
                    elif ex_row is not None and ex_row["hitl_status"] == "PENDING":
                        hitl_status = "PENDING"
                        if ex_row["queue_position"] > 0:
                            queue_pos = ex_row["queue_position"]
                        else:
                            next_queue_pos += 1
                            queue_pos = next_queue_pos
                        hold_count = ex_row["hold_count"]
                        reviewer_id = None
                        resolution_note = None
                        resolved_at = None
                        confirmed_dn = ex_row["confirmed_delivery_note_id"]
                    else:
                        hitl_status = "PENDING"
                        next_queue_pos += 1
                        queue_pos = next_queue_pos
                        hold_count = 0
                        reviewer_id = None
                        resolution_note = None
                        resolved_at = None
                        confirmed_dn = None
                else:
                    if ex_row is not None and ex_row["hitl_status"] in ("ON_HOLD", "PENDING"):
                        closed_prior_hitl = True
                    hitl_status = None
                    queue_pos = 0
                    hold_count = ex_row["hold_count"] if ex_row is not None else 0
                    reviewer_id = None
                    resolution_note = None
                    resolved_at = None
                    confirmed_dn = None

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
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(file_sha256, line_index) DO UPDATE SET
                        correlation_id = excluded.correlation_id,
                        file_name = excluded.file_name,
                        received_date = excluded.received_date,
                        client_id = excluded.client_id,
                        delivery_note_id = excluded.delivery_note_id,
                        candidate_delivery_note_id = excluded.candidate_delivery_note_id,
                        confirmed_delivery_note_id = excluded.confirmed_delivery_note_id,
                        product_id = excluded.product_id,
                        claim_type = excluded.claim_type,
                        claimed_kg = excluded.claimed_kg,
                        shrinkage_pct = excluded.shrinkage_pct,
                        calculated_eur = excluded.calculated_eur,
                        decision = excluded.decision,
                        action_type = excluded.action_type,
                        rule_code = excluded.rule_code,
                        reason = excluded.reason,
                        confidence = excluded.confidence,
                        literal_evidence = excluded.literal_evidence,
                        carrier = excluded.carrier,
                        origin_hub = excluded.origin_hub,
                        extraction_source = excluded.extraction_source,
                        cache_status = excluded.cache_status,
                        hitl_status = excluded.hitl_status,
                        queue_position = excluded.queue_position,
                        hold_count = excluded.hold_count,
                        reviewer_id = excluded.reviewer_id,
                        resolution_note = excluded.resolution_note,
                        resolved_at = excluded.resolved_at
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
                        confirmed_dn,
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
                        hold_count,
                        reviewer_id,
                        resolution_note,
                        resolved_at,
                        created_at,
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

                if closed_prior_hitl and ex_row is not None:
                    append_audit_log(
                        conn,
                        event_id=_new_id("EVT"),
                        correlation_id=corr_id,
                        event_type="HITL_CLOSED_BY_REEVALUATION",
                        actor_type="DETERMINISTIC_ENGINE",
                        actor_id="engine.decimal_v1",
                        status="SUCCESS",
                        cache_status=res.cache_status,
                        file_name=res.file_name,
                        file_sha256=res.file_sha256,
                        line_id=line_id,
                        rule_code=res.rule_code,
                        summary=(
                            f"Closed HITL ticket ({ex_row['hitl_status']}) for {res.delivery_note_id}: "
                            f"transitioned to {res.decision.value} [{res.rule_code}]"
                        ),
                        details={
                            "line_id": line_id,
                            "previous_hitl_status": ex_row["hitl_status"],
                            "previous_hold_count": ex_row["hold_count"],
                            "previous_reviewer_id": ex_row["reviewer_id"],
                            "previous_resolution_note": ex_row["resolution_note"],
                            "new_decision": res.decision.value,
                            "new_rule_code": res.rule_code,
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
        with get_connection(self.settings.db_path, immediate=True) as conn:
            row = conn.execute("SELECT * FROM claim_lines WHERE line_id = ?", (line_id,)).fetchone()
            if row is None:
                raise KeyError(f"Claim line {line_id} not found")
            if row["decision"] != "HUMAN_REVIEW":
                raise ValueError(f"Claim line {line_id} is not in HUMAN_REVIEW state")
            if row["hitl_status"] not in ("PENDING", "ON_HOLD"):
                raise ValueError(
                    f"Claim line {line_id} is already finalized with hitl_status={row['hitl_status']}"
                )
            if payload.action in (HitlAction.HOLD, HitlAction.REJECT) and not (payload.note and payload.note.strip()):
                raise ValueError(f"A non-empty note is required for action {payload.action.value}")

            note = payload.note.strip() if payload.note else None
            now = utc_now_iso()

            confirmed_dn: Optional[str] = row["confirmed_delivery_note_id"]
            if payload.confirmed_delivery_note_id is not None:
                cdn_clean = payload.confirmed_delivery_note_id.strip().upper()
                if not cdn_clean:
                    raise ValueError("confirmed_delivery_note_id cannot be blank")
                dn_row = conn.execute(
                    "SELECT * FROM delivery_notes WHERE delivery_note_id = ?",
                    (cdn_clean,),
                ).fetchone()
                if dn_row is None:
                    raise ValueError(f"Confirmed Delivery Note '{cdn_clean}' does not exist in ERP")
                if row["client_id"] not in ("UNKNOWN", "") and dn_row["client_id"] != row["client_id"]:
                    raise ValueError(
                        f"Confirmed Delivery Note '{cdn_clean}' belongs to {dn_row['client_id']}, not {row['client_id']}"
                    )
                confirmed_dn = cdn_clean

            if payload.action == HitlAction.APPROVE and confirmed_dn is None:
                dn_exists = conn.execute(
                    "SELECT 1 FROM delivery_notes WHERE delivery_note_id = ?",
                    (row["delivery_note_id"],),
                ).fetchone()
                if dn_exists is None:
                    raise ValueError(
                        f"Cannot APPROVE line with unresolved Delivery Note '{row['delivery_note_id']}' "
                        "without a valid confirmed_delivery_note_id in ERP"
                    )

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
                summary = f"Approved by {payload.reviewer_id} for {confirmed_dn or row['delivery_note_id']} ({row['calculated_eur']} EUR)"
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
        file_sha256: Optional[str] = None,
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
        if file_sha256:
            clauses.append("file_sha256 = ?")
            params.append(file_sha256.strip().lower())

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
