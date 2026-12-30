from __future__ import annotations

import csv
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Iterator

from app.config import Settings


DEFAULT_GLOBAL_RULES = {
    "max_auto_shrinkage_pct": "10.0",
    "min_ai_confidence": "0.90",
    "default_auto_approval_limit_eur": "300.00",
}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


@contextmanager
def get_connection(db_path: Path, *, immediate: bool = False) -> Iterator[sqlite3.Connection]:
    if immediate:
        conn = sqlite3.connect(str(db_path), timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("BEGIN IMMEDIATE;")
        try:
            yield conn
            if conn.in_transaction:
                conn.commit()
        except Exception:
            if conn.in_transaction:
                conn.rollback()
            raise
        finally:
            conn.close()
    else:
        conn = sqlite3.connect(str(db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def init_db(settings: Settings) -> None:
    settings.ensure_directories()
    with get_connection(settings.db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS global_rules (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS client_rules (
                client_id TEXT PRIMARY KEY,
                client_name TEXT NOT NULL,
                shrinkage_tolerance_pct TEXT NOT NULL,
                max_claim_days INTEGER NOT NULL,
                accepts_credit_note INTEGER NOT NULL,
                auto_approval_limit_eur TEXT NOT NULL,
                country TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS products (
                product_id TEXT PRIMARY KEY,
                description TEXT NOT NULL,
                packaging_type TEXT NOT NULL,
                kg_per_case TEXT NOT NULL,
                category TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS active_tariffs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                client_id TEXT NOT NULL,
                product_id TEXT NOT NULL,
                valid_from TEXT NOT NULL,
                valid_to TEXT NOT NULL,
                unit_price_eur_kg TEXT NOT NULL,
                UNIQUE(client_id, product_id, valid_from, valid_to)
            );

            CREATE TABLE IF NOT EXISTS delivery_notes (
                delivery_note_id TEXT PRIMARY KEY,
                invoice_id TEXT NOT NULL,
                client_id TEXT NOT NULL,
                product_id TEXT NOT NULL,
                delivery_date TEXT NOT NULL,
                cases_delivered INTEGER NOT NULL,
                billed_kg TEXT NOT NULL,
                billed_price_eur_kg TEXT NOT NULL,
                invoice_line_eur TEXT NOT NULL,
                origin_hub TEXT NOT NULL,
                carrier TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS ingested_files (
                file_sha256 TEXT PRIMARY KEY,
                file_name TEXT NOT NULL,
                source_type TEXT NOT NULL,
                storage_path TEXT NOT NULL,
                size_bytes INTEGER NOT NULL,
                status TEXT NOT NULL,
                first_correlation_id TEXT,
                uploaded_at TEXT NOT NULL,
                processed_at TEXT
            );

            CREATE TABLE IF NOT EXISTS claim_lines (
                line_id TEXT PRIMARY KEY,
                correlation_id TEXT NOT NULL,
                file_name TEXT NOT NULL,
                file_sha256 TEXT NOT NULL,
                line_index INTEGER NOT NULL,
                received_date TEXT NOT NULL,
                client_id TEXT NOT NULL,
                delivery_note_id TEXT NOT NULL,
                candidate_delivery_note_id TEXT,
                confirmed_delivery_note_id TEXT,
                product_id TEXT NOT NULL,
                claim_type TEXT NOT NULL,
                claimed_kg TEXT NOT NULL,
                shrinkage_pct TEXT NOT NULL,
                calculated_eur TEXT NOT NULL,
                decision TEXT NOT NULL,
                action_type TEXT NOT NULL,
                rule_code TEXT NOT NULL,
                reason TEXT NOT NULL,
                confidence REAL NOT NULL,
                literal_evidence TEXT NOT NULL,
                carrier TEXT,
                origin_hub TEXT,
                extraction_source TEXT NOT NULL,
                cache_status TEXT NOT NULL,
                hitl_status TEXT,
                queue_position INTEGER NOT NULL DEFAULT 0,
                hold_count INTEGER NOT NULL DEFAULT 0,
                reviewer_id TEXT,
                resolution_note TEXT,
                resolved_at TEXT,
                created_at TEXT NOT NULL,
                UNIQUE(file_sha256, line_index)
            );

            CREATE TABLE IF NOT EXISTS audit_logs (
                event_id TEXT PRIMARY KEY,
                timestamp TEXT NOT NULL,
                correlation_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                actor_type TEXT NOT NULL,
                actor_id TEXT NOT NULL,
                status TEXT NOT NULL,
                cache_status TEXT,
                file_name TEXT,
                file_sha256 TEXT,
                line_id TEXT,
                rule_code TEXT,
                summary TEXT NOT NULL,
                details_json TEXT NOT NULL
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_claim_lines_sha_line ON claim_lines(file_sha256, line_index);
            CREATE INDEX IF NOT EXISTS idx_claim_lines_decision ON claim_lines(decision);
            CREATE INDEX IF NOT EXISTS idx_claim_lines_hitl ON claim_lines(hitl_status, queue_position);
            CREATE INDEX IF NOT EXISTS idx_audit_logs_ts ON audit_logs(timestamp DESC);
            CREATE INDEX IF NOT EXISTS idx_audit_logs_corr ON audit_logs(correlation_id);
            CREATE INDEX IF NOT EXISTS idx_audit_logs_sha ON audit_logs(file_sha256);
            """
        )
        _seed_defaults(conn, settings)


def _seed_defaults(conn: sqlite3.Connection, settings: Settings) -> None:
    now = utc_now_iso()
    for key, value in DEFAULT_GLOBAL_RULES.items():
        conn.execute(
            "INSERT OR IGNORE INTO global_rules (key, value, updated_at) VALUES (?, ?, ?)",
            (key, value, now),
        )

    client_csv = settings.erp_dir / "client_rules.csv"
    if client_csv.exists():
        count = conn.execute("SELECT COUNT(*) FROM client_rules").fetchone()[0]
        if count == 0:
            with client_csv.open("r", encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    accepts = 1 if row["accepts_credit_note"].strip().lower() == "true" else 0
                    limit_eur = f"{Decimal(row['auto_approval_limit_eur']).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}"
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO client_rules (
                            client_id, client_name, shrinkage_tolerance_pct,
                            max_claim_days, accepts_credit_note, auto_approval_limit_eur,
                            country, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            row["client_id"].strip(),
                            row["client_name"].strip(),
                            row["shrinkage_tolerance_pct"].strip(),
                            int(row["max_claim_days"]),
                            accepts,
                            limit_eur,
                            row["country"].strip(),
                            now,
                        ),
                    )

    products_csv = settings.erp_dir / "products.csv"
    if products_csv.exists():
        with products_csv.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                conn.execute(
                    """
                    INSERT INTO products (
                        product_id, description, packaging_type, kg_per_case, category
                    ) VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(product_id) DO UPDATE SET
                        description = excluded.description,
                        packaging_type = excluded.packaging_type,
                        kg_per_case = excluded.kg_per_case,
                        category = excluded.category
                    """,
                    (
                        row["product_id"].strip(),
                        row["description"].strip(),
                        row["packaging_type"].strip().upper(),
                        row["kg_per_case"].strip(),
                        row["category"].strip(),
                    ),
                )

    tariffs_csv = settings.erp_dir / "active_tariffs.csv"
    if tariffs_csv.exists():
        with tariffs_csv.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                conn.execute(
                    """
                    INSERT INTO active_tariffs (
                        client_id, product_id, valid_from, valid_to, unit_price_eur_kg
                    ) VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(client_id, product_id, valid_from, valid_to) DO UPDATE SET
                        unit_price_eur_kg = excluded.unit_price_eur_kg
                    """,
                    (
                        row["client_id"].strip(),
                        row["product_id"].strip(),
                        row["valid_from"].strip(),
                        row["valid_to"].strip(),
                        f"{Decimal(row['unit_price_eur_kg']).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}",
                    ),
                )

    dn_csv = settings.erp_dir / "delivery_notes.csv"
    if dn_csv.exists():
        with dn_csv.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                conn.execute(
                    """
                    INSERT INTO delivery_notes (
                        delivery_note_id, invoice_id, client_id, product_id,
                        delivery_date, cases_delivered, billed_kg,
                        billed_price_eur_kg, invoice_line_eur, origin_hub, carrier
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(delivery_note_id) DO UPDATE SET
                        invoice_id = excluded.invoice_id,
                        client_id = excluded.client_id,
                        product_id = excluded.product_id,
                        delivery_date = excluded.delivery_date,
                        cases_delivered = excluded.cases_delivered,
                        billed_kg = excluded.billed_kg,
                        billed_price_eur_kg = excluded.billed_price_eur_kg,
                        invoice_line_eur = excluded.invoice_line_eur,
                        origin_hub = excluded.origin_hub,
                        carrier = excluded.carrier
                    """,
                    (
                        row["delivery_note_id"].strip(),
                        row["invoice_id"].strip(),
                        row["client_id"].strip(),
                        row["product_id"].strip(),
                        row["delivery_date"].strip(),
                        int(row["cases_delivered"]),
                        row["billed_kg"].strip(),
                        f"{Decimal(row['billed_price_eur_kg']).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}",
                        f"{Decimal(row['invoice_line_eur']).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}",
                        row["origin_hub"].strip().upper(),
                        row["carrier"].strip().upper(),
                    ),
                )


def append_audit_log(
    conn: sqlite3.Connection,
    *,
    event_id: str,
    correlation_id: str,
    event_type: str,
    actor_type: str,
    actor_id: str,
    status: str,
    summary: str,
    details: dict,
    cache_status: str | None = None,
    file_name: str | None = None,
    file_sha256: str | None = None,
    line_id: str | None = None,
    rule_code: str | None = None,
) -> dict:
    ts = utc_now_iso()
    conn.execute(
        """
        INSERT INTO audit_logs (
            event_id, timestamp, correlation_id, event_type, actor_type, actor_id,
            status, cache_status, file_name, file_sha256, line_id, rule_code,
            summary, details_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event_id,
            ts,
            correlation_id,
            event_type,
            actor_type,
            actor_id,
            status,
            cache_status,
            file_name,
            file_sha256,
            line_id,
            rule_code,
            summary,
            json.dumps(details, ensure_ascii=False),
        ),
    )
    return {
        "event_id": event_id,
        "timestamp": ts,
        "correlation_id": correlation_id,
        "event_type": event_type,
        "actor_type": actor_type,
        "actor_id": actor_id,
        "status": status,
        "cache_status": cache_status,
        "file_name": file_name,
        "file_sha256": file_sha256,
        "line_id": line_id,
        "rule_code": rule_code,
        "summary": summary,
        "details": details,
    }
