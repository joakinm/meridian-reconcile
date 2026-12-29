from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import init_db
from app.main import app
from app.schemas import ClientRuleUpdate, HitlAction, HitlResolveRequest
from app.service import ReconciliationService


REPO_ROOT = Path(__file__).resolve().parents[2]
GROUND_TRUTH = json.loads((REPO_ROOT / "data" / "expected_ground_truth.json").read_text(encoding="utf-8"))


@pytest.fixture()
def isolated_service(tmp_path: Path) -> ReconciliationService:
    settings = Settings(
        data_dir=REPO_ROOT / "data",
        erp_dir=REPO_ROOT / "data" / "erp",
        claims_dir=REPO_ROOT / "data" / "claims",
        cache_dir=REPO_ROOT / ".cache_ia",
        runtime_dir=tmp_path / "runtime",
        uploads_dir=tmp_path / "uploads",
        db_path=tmp_path / "test_meridian.db",
        gemini_api_key="",
    )
    init_db(settings)
    return ReconciliationService(settings)


def _match_key(file_name: str, delivery_note_id: str, product_id: str) -> tuple[str, str, str]:
    base_file = file_name.split(" (Line")[0]
    dn_clean = delivery_note_id.split(" (candidate:")[0]
    return (base_file, dn_clean, product_id)


def test_all_13_ground_truth_cases_and_kpis(isolated_service: ReconciliationService) -> None:
    res = isolated_service.process_files(force_re_evaluate=False)
    assert res["status"] == "COMPLETED"
    assert res["files_processed"] == 11
    assert res["lines_evaluated"] == 13
    assert res["cache_hits"] == 11
    assert res["llm_calls"] == 0
    assert res["errors"] == []

    actual_by_key = {
        (line["file_name"], line["delivery_note_id"], line["product_id"]): line
        for line in res["lines"]
    }

    for expected in GROUND_TRUTH["cases"]:
        key = _match_key(expected["file"], expected["delivery_note_id"], expected["product_id"])
        assert key in actual_by_key, f"Missing evaluated line for {key}"
        actual = actual_by_key[key]
        assert actual["decision"] == expected["expected_decision"], f"Decision mismatch on {key}"
        assert actual["action_type"] == expected["action_type"], f"Action mismatch on {key}"
        assert actual["rule_code"] == expected["rule_code"], f"Rule mismatch on {key}"
        assert Decimal(actual["calculated_eur"]) == Decimal(expected["calculated_eur"]), f"EUR mismatch on {key}"
        assert Decimal(actual["shrinkage_pct"]) == Decimal(expected["shrinkage_pct"]), f"Pct mismatch on {key}"

    overview = isolated_service.get_overview()
    kpis = GROUND_TRUTH["summary_kpis"]
    assert overview["total_files_processed"] == kpis["total_files"]
    assert overview["total_claim_lines"] == kpis["total_claim_lines"]
    assert overview["autonomous_lines"] == kpis["autonomous_lines"]
    assert overview["autonomous_rate_pct"] == kpis["autonomous_rate_pct"]
    assert overview["human_review_lines"] == kpis["human_review_lines"]
    assert overview["auto_approved_eur"] == kpis["auto_approved_eur"]
    assert overview["hitl_pending_eur"] == kpis["hitl_pending_eur"]
    assert overview["negative_balance_detected_eur"] == kpis["negative_balance_detected_eur"]


def test_scenario_1_duplicate_file_upload_blocked(isolated_service: ReconciliationService) -> None:
    isolated_service.process_files()
    pdf_bytes = (REPO_ROOT / "data" / "claims" / "CLM-01_southpeak_missing_pallet.pdf").read_bytes()

    dup = isolated_service.register_upload("CLM-01_copy.pdf", pdf_bytes)
    assert dup["status"] == "SKIPPED_ALREADY_PROCESSED"
    assert dup["duplicate"] is True

    logs = isolated_service.get_audit_logs(status="BLOCKED")["events"]
    assert any(e["event_type"] == "DUPLICATE_FILE_DETECTED" and e["cache_status"] == "HIT" for e in logs)


def test_scenario_2_rule_mutation_zero_token_reevaluation(isolated_service: ReconciliationService) -> None:
    isolated_service.process_files()

    before = isolated_service.list_claim_lines()["lines"]
    clm03_before = next(l for l in before if l["file_name"] == "CLM-03_northstar_tariff_november.pdf")
    assert clm03_before["decision"] == "AUTO_APPROVED"

    update = isolated_service.update_client_rule(
        "CLI-101",
        ClientRuleUpdate(auto_approval_limit_eur="100.00"),
    )
    assert update["updated"] is True

    re_eval = isolated_service.process_files(force_re_evaluate=True)
    assert re_eval["llm_calls"] == 0
    assert re_eval["cache_hits"] == 11

    after = isolated_service.list_claim_lines()["lines"]
    clm03_after = next(l for l in after if l["file_name"] == "CLM-03_northstar_tariff_november.pdf")
    assert clm03_after["decision"] == "HUMAN_REVIEW"
    assert clm03_after["rule_code"] == "HITL_EXCEEDS_AUTO_APPROVAL_LIMIT"

    rule_logs = [e for e in isolated_service.get_audit_logs()["events"] if e["event_type"] == "RULE_UPDATED"]
    assert len(rule_logs) == 1
    assert rule_logs[0]["details"]["after"]["auto_approval_limit_eur"] == "100.00"


def test_scenario_3_hitl_hold_moves_to_queue_tail(isolated_service: ReconciliationService) -> None:
    isolated_service.process_files()
    queue_before = isolated_service.list_claim_lines(decision="HUMAN_REVIEW")["lines"]
    assert len(queue_before) == 5
    first_item = queue_before[0]
    assert first_item["file_name"] == "CLM-01_southpeak_missing_pallet.pdf"

    resolved = isolated_service.resolve_hitl(
        first_item["line_id"],
        HitlResolveRequest(
            action=HitlAction.HOLD,
            reviewer_id="backoffice.ops@meridianfresh.com",
            note="Waiting for signed POD from COLDEXPRESS",
        ),
    )
    assert resolved["line"]["hitl_status"] == "ON_HOLD"
    assert resolved["audit_event"]["actor_type"] == "HUMAN_REVIEWER"

    queue_after = isolated_service.list_claim_lines(decision="HUMAN_REVIEW")["lines"]
    assert queue_after[-1]["line_id"] == first_item["line_id"]
    assert queue_after[-1]["hold_count"] == 1


def test_scenario_4_risk_patterns_detected(isolated_service: ReconciliationService) -> None:
    isolated_service.process_files()
    patterns = isolated_service.get_patterns()["patterns"]

    assert len(patterns) == 2
    p_types = {p["type"]: p for p in patterns}

    assert "CARRIER_HUB_ANOMALY" in p_types
    pat1 = p_types["CARRIER_HUB_ANOMALY"]
    assert pat1["entity"] == "COLDEXPRESS + VALENCIA"
    assert pat1["severity"] == "HIGH"
    assert pat1["metrics"]["claimed_deliveries"] == 5

    assert "THRESHOLD_PROBING" in p_types
    pat2 = p_types["THRESHOLD_PROBING"]
    assert "CLI-104" in pat2["entity"]
    assert pat2["severity"] == "MEDIUM"
    assert pat2["metrics"]["near_threshold_claims"] == 2


def test_fastapi_health_and_rules_endpoints() -> None:
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        rules = client.get("/api/rules")
        assert rules.status_code == 200
        assert len(rules.json()["clients"]) == 4
