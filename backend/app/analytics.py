from __future__ import annotations

import sqlite3
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP


def _q2(val: Decimal) -> str:
    return str(val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def compute_overview(conn: sqlite3.Connection) -> dict:
    rows = conn.execute("SELECT * FROM claim_lines").fetchall()
    total_lines = len(rows)
    processed_files_count = conn.execute(
        "SELECT COUNT(*) FROM ingested_files WHERE status = 'PROCESSED'"
    ).fetchone()[0]

    auto_approved_lines = sum(1 for r in rows if r["decision"] == "AUTO_APPROVED")
    auto_rejected_lines = sum(1 for r in rows if r["decision"] == "AUTO_REJECTED")
    autonomous_lines = auto_approved_lines + auto_rejected_lines
    human_review_lines = sum(1 for r in rows if r["decision"] == "HUMAN_REVIEW")

    pending_hitl = sum(
        1 for r in rows if r["decision"] == "HUMAN_REVIEW" and r["hitl_status"] in ("PENDING", "ON_HOLD")
    )
    on_hold_hitl = sum(
        1 for r in rows if r["decision"] == "HUMAN_REVIEW" and r["hitl_status"] == "ON_HOLD"
    )

    auto_approved_eur = sum(
        (Decimal(r["calculated_eur"]) for r in rows if r["decision"] == "AUTO_APPROVED"),
        Decimal("0.00"),
    )
    hitl_approved_eur = sum(
        (
            Decimal(r["calculated_eur"])
            for r in rows
            if r["decision"] == "HUMAN_REVIEW"
            and Decimal(r["calculated_eur"]) > Decimal("0")
            and r["hitl_status"] == "APPROVED"
        ),
        Decimal("0.00"),
    )
    total_approved_eur = auto_approved_eur + hitl_approved_eur
    hitl_pending_eur = sum(
        (
            Decimal(r["calculated_eur"])
            for r in rows
            if r["decision"] == "HUMAN_REVIEW"
            and Decimal(r["calculated_eur"]) > Decimal("0")
            and r["hitl_status"] in ("PENDING", "ON_HOLD")
        ),
        Decimal("0.00"),
    )
    negative_balance_eur = sum(
        (
            Decimal(r["calculated_eur"])
            for r in rows
            if Decimal(r["calculated_eur"]) < Decimal("0")
        ),
        Decimal("0.00"),
    )

    autonomous_rate_pct = (
        float((Decimal(autonomous_lines) / Decimal(total_lines) * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        if total_lines > 0
        else 0.0
    )
    human_review_rate_pct = (
        float((Decimal(human_review_lines) / Decimal(total_lines) * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        if total_lines > 0
        else 0.0
    )

    cache_hits = sum(1 for r in rows if r["cache_status"] == "HIT")
    cache_hit_rate_pct = (
        float((Decimal(cache_hits) / Decimal(total_lines) * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        if total_lines > 0
        else 0.0
    )

    audit_count = conn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0]
    blocked_duplicates = conn.execute(
        "SELECT COUNT(*) FROM audit_logs WHERE event_type = 'DUPLICATE_FILE_DETECTED'"
    ).fetchone()[0]

    by_decision = [
        {"label": "AUTO_APPROVED", "count": auto_approved_lines},
        {"label": "AUTO_REJECTED", "count": auto_rejected_lines},
        {"label": "HUMAN_REVIEW", "count": human_review_lines},
    ]

    rule_counts: dict[str, int] = defaultdict(int)
    for r in rows:
        rule_counts[r["rule_code"]] += 1
    by_rule_code = [
        {"rule_code": code, "count": cnt}
        for code, cnt in sorted(rule_counts.items(), key=lambda x: (-x[1], x[0]))
    ]

    return {
        "currency": "EUR",
        "total_files_processed": processed_files_count,
        "total_claim_lines": total_lines,
        "autonomous_lines": autonomous_lines,
        "auto_approved_lines": auto_approved_lines,
        "auto_rejected_lines": auto_rejected_lines,
        "human_review_lines": human_review_lines,
        "pending_hitl_count": pending_hitl,
        "on_hold_hitl_count": on_hold_hitl,
        "autonomous_rate_pct": autonomous_rate_pct,
        "human_review_rate_pct": human_review_rate_pct,
        "auto_approved_eur": _q2(auto_approved_eur),
        "hitl_approved_eur": _q2(hitl_approved_eur),
        "total_approved_eur": _q2(total_approved_eur),
        "hitl_pending_eur": _q2(hitl_pending_eur),
        "negative_balance_detected_eur": _q2(negative_balance_eur),
        "cache_hit_rate_pct": cache_hit_rate_pct,
        "audit_events_count": audit_count,
        "blocked_duplicate_uploads": blocked_duplicates,
        "breakdown_by_decision": by_decision,
        "breakdown_by_rule": by_rule_code,
    }


def detect_risk_patterns(conn: sqlite3.Connection) -> list[dict]:
    """INV-12: Deterministic Risk & Pattern Detections computed from persisted SQLite data."""
    rows = conn.execute(
        """
        SELECT * FROM claim_lines
        WHERE rule_code NOT IN ('REJECT_DUPLICATE_CLAIM_KEY', 'HITL_LOW_CONFIDENCE_EXTRACTION')
        ORDER BY received_date ASC, line_id ASC
        """
    ).fetchall()

    if not rows:
        return []

    global_cap_row = conn.execute(
        "SELECT value FROM global_rules WHERE key = 'max_auto_shrinkage_pct'"
    ).fetchone()
    max_auto_shrinkage = Decimal(global_cap_row["value"]) if global_cap_row else Decimal("10.0")

    client_tolerances = {
        r["client_id"]: (r["client_name"], Decimal(r["shrinkage_tolerance_pct"]))
        for r in conn.execute("SELECT client_id, client_name, shrinkage_tolerance_pct FROM client_rules").fetchall()
    }
    billed_kg_by_dn = {
        r["delivery_note_id"]: Decimal(r["billed_kg"])
        for r in conn.execute("SELECT delivery_note_id, billed_kg FROM delivery_notes").fetchall()
    }

    patterns: list[dict] = []

    # 1. CARRIER_HUB_ANOMALY
    pair_deliveries: dict[tuple[str, str], set[str]] = defaultdict(set)
    pair_lines: dict[tuple[str, str], list[str]] = defaultdict(list)
    pair_severe: dict[tuple[str, str], int] = defaultdict(int)
    pair_eur: dict[tuple[str, str], Decimal] = defaultdict(lambda: Decimal("0.00"))
    all_deliveries: set[str] = set()

    for r in rows:
        carrier = r["carrier"]
        hub = r["origin_hub"]
        if not carrier or not hub:
            continue
        dn_ref = r["confirmed_delivery_note_id"] or r["candidate_delivery_note_id"] or r["delivery_note_id"]
        all_deliveries.add(dn_ref)
        key = (carrier, hub)
        pair_deliveries[key].add(dn_ref)
        pair_lines[key].append(r["line_id"])
        shrink = Decimal(r["shrinkage_pct"])
        if shrink > max_auto_shrinkage:
            pair_severe[key] += 1
        calc = Decimal(r["calculated_eur"])
        if calc > Decimal("0") and r["hitl_status"] != "REJECTED":
            pair_eur[key] += calc

    total_deliveries = len(all_deliveries)
    pat_idx = 1
    for (carrier, hub), dns in sorted(pair_deliveries.items(), key=lambda x: -len(x[1])):
        share = (Decimal(len(dns)) / Decimal(total_deliveries)) * Decimal("100") if total_deliveries else Decimal("0")
        severe_count = pair_severe[(carrier, hub)]
        if share >= Decimal("35") or severe_count >= 1:
            severity = "HIGH" if severe_count >= 1 and share >= Decimal("35") else "MEDIUM"
            patterns.append(
                {
                    "pattern_id": f"PAT-{pat_idx:02d}",
                    "type": "CARRIER_HUB_ANOMALY",
                    "severity": severity,
                    "entity": f"{carrier} + {hub}",
                    "metrics": {
                        "claimed_deliveries": len(dns),
                        "total_claimed_deliveries": total_deliveries,
                        "share_pct": float(share.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
                        "severe_incidents": severe_count,
                        "exposed_eur": _q2(pair_eur[(carrier, hub)]),
                    },
                    "linked_line_ids": pair_lines[(carrier, hub)],
                    "linked_delivery_notes": sorted(dns),
                    "description": (
                        f"Concentrates {len(dns)} of {total_deliveries} claimed deliveries "
                        f"({share.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}%), including "
                        f"{severe_count} severe shrinkage incident(s) exceeding {max_auto_shrinkage}%."
                    ),
                    "recommended_action": (
                        f"Audit cold-chain telemetry, dock loading seals, and carrier SLA for {carrier} departing {hub}."
                    ),
                }
            )
            pat_idx += 1

    # 2. THRESHOLD_PROBING (evaluated on exact ratio claimed_kg / billed_kg * 100, min/max over Decimal)
    probing_by_client: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        cid = r["client_id"]
        if cid not in client_tolerances or r["claim_type"] != "WEIGHT_SHRINKAGE":
            continue
        _, tol = client_tolerances[cid]
        dn_ref = r["confirmed_delivery_note_id"] or r["candidate_delivery_note_id"] or r["delivery_note_id"]
        erp_billed_kg = billed_kg_by_dn.get(dn_ref)
        if erp_billed_kg is not None and erp_billed_kg > Decimal("0"):
            exact_shrink = (Decimal(r["claimed_kg"]) / erp_billed_kg) * Decimal("100")
        else:
            exact_shrink = Decimal(r["shrinkage_pct"])

        if exact_shrink > Decimal("0") and (tol - Decimal("0.10")) <= exact_shrink <= tol:
            rounded_dec = exact_shrink.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            probing_by_client[cid].append(
                {
                    "line_id": r["line_id"],
                    "dn": dn_ref,
                    "pct": _q2(rounded_dec),
                    "pct_dec": rounded_dec,
                }
            )

    for cid, hits in sorted(probing_by_client.items()):
        if len(hits) >= 2:
            cname, tol = client_tolerances[cid]
            pcts = [h["pct"] for h in hits]
            min_pct = _q2(min(h["pct_dec"] for h in hits))
            max_pct = _q2(max(h["pct_dec"] for h in hits))
            patterns.append(
                {
                    "pattern_id": f"PAT-{pat_idx:02d}",
                    "type": "THRESHOLD_PROBING",
                    "severity": "MEDIUM",
                    "entity": f"{cid} ({cname})",
                    "metrics": {
                        "near_threshold_claims": len(hits),
                        "contractual_tolerance_pct": float(tol),
                        "observed_shrinkage_pcts": pcts,
                    },
                    "linked_line_ids": [h["line_id"] for h in hits],
                    "linked_delivery_notes": [h["dn"] for h in hits],
                    "description": (
                        f"Detected {len(hits)} weight shrinkage claims clustering between {min_pct}% and {max_pct}%, "
                        f"systematically just below the contractual {tol}% tolerance."
                    ),
                    "recommended_action": (
                        f"Schedule receiving-scale calibration check and commercial review with {cname}."
                    ),
                }
            )
            pat_idx += 1

    return patterns
