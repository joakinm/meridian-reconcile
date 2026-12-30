from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from app.schemas import ActionType, ClaimType, Decision, ExtractedClaimLine


TWO_DP = Decimal("0.01")
ZERO = Decimal("0.00")

_GENERIC_NAME_STOPWORDS = {
    "inc",
    "inc.",
    "ltd",
    "ltd.",
    "corp",
    "corp.",
    "group",
    "llc",
    "s.a.",
    "s.l.",
    "the",
    "and",
    "for",
    "with",
    "from",
    "size",
    "class",
    "grade",
}


def q2(value: Decimal) -> Decimal:
    return value.quantize(TWO_DP, rounding=ROUND_HALF_UP)


def _normalize_stem(token: str) -> str:
    if token.endswith("ies") and len(token) > 4:
        return token[:-3] + "y"
    if token.endswith("oes") and len(token) > 4:
        return token[:-2]
    if token.endswith("s") and not token.endswith("ss") and len(token) > 3:
        return token[:-1]
    return token


def _meaningful_tokens(text: str) -> set[str]:
    raw_tokens = re.findall(r"[a-z0-9]+", text.lower())
    out: set[str] = set()
    for tok in raw_tokens:
        if tok in _GENERIC_NAME_STOPWORDS:
            continue
        if len(tok) < 3 and not tok.endswith("g"):
            continue
        out.add(_normalize_stem(tok))
    return out


def levenshtein_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    if len(a) < len(b):
        return levenshtein_distance(b, a)
    prev = list(range(len(b) + 1))
    for i, ch_a in enumerate(a, start=1):
        curr = [i]
        for j, ch_b in enumerate(b, start=1):
            cost = 0 if ch_a == ch_b else 1
            curr.append(min(curr[j - 1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


@dataclass(frozen=True)
class EngineGlobalRules:
    max_auto_shrinkage_pct: Decimal
    min_ai_confidence: float
    default_auto_approval_limit_eur: Decimal


@dataclass(frozen=True)
class ErpClientRule:
    client_id: str
    client_name: str
    shrinkage_tolerance_pct: Decimal
    max_claim_days: int
    accepts_credit_note: bool
    auto_approval_limit_eur: Decimal
    country: str


@dataclass(frozen=True)
class ErpProduct:
    product_id: str
    description: str
    packaging_type: str  # BULK | PACKAGED
    kg_per_case: Decimal
    category: str


@dataclass(frozen=True)
class ErpTariff:
    client_id: str
    product_id: str
    valid_from: date
    valid_to: date
    unit_price_eur_kg: Decimal


@dataclass(frozen=True)
class ErpDeliveryNote:
    delivery_note_id: str
    invoice_id: str
    client_id: str
    product_id: str
    delivery_date: date
    cases_delivered: int
    billed_kg: Decimal
    billed_price_eur_kg: Decimal
    invoice_line_eur: Decimal
    origin_hub: str
    carrier: str


@dataclass(frozen=True)
class ClaimEvaluationInput:
    file_name: str
    file_sha256: str
    extraction_source: str
    cache_status: str
    extracted: ExtractedClaimLine


@dataclass(frozen=True)
class EvaluationResult:
    file_name: str
    file_sha256: str
    line_index: int
    received_date: str
    client_id: str
    delivery_note_id: str
    candidate_delivery_note_id: Optional[str]
    product_id: str
    claim_type: str
    claimed_kg: str
    shrinkage_pct: str
    calculated_eur: str
    decision: Decision
    action_type: ActionType
    rule_code: str
    reason: str
    confidence: float
    literal_evidence: str
    carrier: Optional[str]
    origin_hub: Optional[str]
    extraction_source: str
    cache_status: str


def _resolve_active_tariff(
    tariffs: list[ErpTariff],
    client_id: str,
    product_id: str,
    delivery_date: date,
) -> tuple[Optional[ErpTariff], bool]:
    """Returns (tariff, is_ambiguous_overlap). Sorted by valid_from DESC."""
    matching = sorted(
        [
            t
            for t in tariffs
            if t.client_id == client_id
            and t.product_id == product_id
            and t.valid_from <= delivery_date <= t.valid_to
        ],
        key=lambda t: (t.valid_from, t.valid_to),
        reverse=True,
    )
    if not matching:
        return None, False
    if len(matching) > 1:
        return None, True
    return matching[0], False


def _resolve_client_id(
    extracted: ExtractedClaimLine,
    clients: dict[str, ErpClientRule],
) -> Optional[str]:
    if extracted.client_id is not None:
        cid_clean = extracted.client_id.strip().upper()
        if cid_clean:
            return cid_clean if cid_clean in clients else None
    if extracted.client_name_raw:
        needle = extracted.client_name_raw.strip().lower()
        if len(needle) < 3 or needle in _GENERIC_NAME_STOPWORDS:
            return None
        matches = [
            cid
            for cid, rule in clients.items()
            if needle in rule.client_name.lower() or rule.client_name.lower() in needle
        ]
        if len(matches) == 1:
            return matches[0]
    return None


def _resolve_product_id(
    extracted: ExtractedClaimLine,
    products: dict[str, ErpProduct],
) -> Optional[str]:
    if extracted.product_id is not None:
        pid_clean = extracted.product_id.strip().upper()
        if pid_clean:
            return pid_clean if pid_clean in products else None
    if extracted.product_name_raw:
        needle = extracted.product_name_raw.strip().lower()
        if len(needle) < 3 or needle in _GENERIC_NAME_STOPWORDS:
            return None
        matches = [
            pid
            for pid, prod in products.items()
            if needle in prod.description.lower() or prod.description.lower() in needle
        ]
        if len(matches) == 1:
            return matches[0]
    return None


def _resolve_compatible_from_dn(
    extracted: ExtractedClaimLine,
    dn: ErpDeliveryNote,
    resolved_client_id: Optional[str],
    resolved_product_id: Optional[str],
    clients: dict[str, ErpClientRule],
    products: dict[str, ErpProduct],
) -> tuple[Optional[str], Optional[str]]:
    """BUG-06: When an exact ERP delivery note exists and confidence is high,
    resolve missing client_id/product_id from the DN only if the raw description
    is token-compatible with the DN's entity and does not match any competing entity.
    """
    if resolved_client_id is None and not (extracted.client_id and extracted.client_id.strip()):
        raw_client = (extracted.client_name_raw or "").strip()
        if len(raw_client) >= 3 and dn.client_id in clients:
            raw_tokens = _meaningful_tokens(raw_client)
            dn_client_tokens = _meaningful_tokens(clients[dn.client_id].client_name)
            competing = [
                cid
                for cid, rule in clients.items()
                if cid != dn.client_id and (raw_tokens & _meaningful_tokens(rule.client_name))
            ]
            if raw_tokens and (raw_tokens & dn_client_tokens) and not competing:
                resolved_client_id = dn.client_id

    if resolved_product_id is None and not (extracted.product_id and extracted.product_id.strip()):
        raw_prod = (extracted.product_name_raw or "").strip()
        if len(raw_prod) >= 3 and dn.product_id in products:
            raw_tokens = _meaningful_tokens(raw_prod)
            dn_prod_tokens = _meaningful_tokens(products[dn.product_id].description)
            competing = [
                pid
                for pid, prod in products.items()
                if pid != dn.product_id and (raw_tokens & _meaningful_tokens(prod.description))
            ]
            if raw_tokens and (raw_tokens & dn_prod_tokens) and not competing:
                resolved_product_id = dn.product_id

    return resolved_client_id, resolved_product_id


def _find_fuzzy_delivery_note(
    dn_raw: str,
    client_id: Optional[str],
    delivery_date_raw: Optional[str],
    billed_kg_stated: Optional[str],
    delivery_notes: dict[str, ErpDeliveryNote],
) -> Optional[ErpDeliveryNote]:
    candidates: list[ErpDeliveryNote] = []
    target_date = date.fromisoformat(delivery_date_raw) if delivery_date_raw else None
    target_kg = Decimal(billed_kg_stated) if billed_kg_stated else None

    for dn in delivery_notes.values():
        dist = levenshtein_distance(dn_raw.upper(), dn.delivery_note_id.upper())
        if dist > 2:
            continue
        if client_id and dn.client_id != client_id:
            continue
        if target_date and dn.delivery_date != target_date:
            continue
        if target_kg is not None and dn.billed_kg != target_kg:
            continue
        candidates.append(dn)

    if len(candidates) == 1:
        return candidates[0]
    return None


def evaluate_batch(
    *,
    inputs: list[ClaimEvaluationInput],
    global_rules: EngineGlobalRules,
    clients: dict[str, ErpClientRule],
    products: dict[str, ErpProduct],
    tariffs: list[ErpTariff],
    delivery_notes: dict[str, ErpDeliveryNote],
    initial_seen_keys: Optional[dict[tuple[str, str], str]] = None,
) -> list[EvaluationResult]:
    # INV-03: evaluate chronologically by received_date so first submission owns composite key
    ordered = sorted(
        inputs,
        key=lambda item: (
            item.extracted.received_date,
            item.file_name,
            item.extracted.line_index,
        ),
    )

    seen_composite_keys: dict[tuple[str, str], str] = (
        dict(initial_seen_keys) if initial_seen_keys else {}
    )
    results: list[EvaluationResult] = []

    for item in ordered:
        ext = item.extracted
        resolved_client_id = _resolve_client_id(ext, clients)
        resolved_product_id = _resolve_product_id(ext, products)

        dn_key_prelim = ext.delivery_note_id.strip().upper() if ext.delivery_note_id else ""
        dn_prelim = delivery_notes.get(dn_key_prelim) if dn_key_prelim else None

        if (
            dn_prelim is not None
            and ext.confidence >= global_rules.min_ai_confidence
            and ext.claim_type != ClaimType.AMBIGUOUS
        ):
            resolved_client_id, resolved_product_id = _resolve_compatible_from_dn(
                extracted=ext,
                dn=dn_prelim,
                resolved_client_id=resolved_client_id,
                resolved_product_id=resolved_product_id,
                clients=clients,
                products=products,
            )

        # INV-04: Low-confidence safety gate runs BEFORE deduplication or rejection rules
        if (
            ext.confidence < global_rules.min_ai_confidence
            or ext.claim_type == ClaimType.AMBIGUOUS
            or not dn_key_prelim
            or not resolved_client_id
            or not resolved_product_id
        ):
            results.append(
                EvaluationResult(
                    file_name=item.file_name,
                    file_sha256=item.file_sha256,
                    line_index=ext.line_index,
                    received_date=ext.received_date,
                    client_id=resolved_client_id or "UNKNOWN",
                    delivery_note_id=ext.delivery_note_id or "NOT_FOUND",
                    candidate_delivery_note_id=None,
                    product_id=resolved_product_id or "AMBIGUOUS",
                    claim_type=ext.claim_type.value,
                    claimed_kg=f"{Decimal(ext.claimed_kg)}" if ext.claimed_kg else "0.0",
                    shrinkage_pct="0.00",
                    calculated_eur="0.00",
                    decision=Decision.HUMAN_REVIEW,
                    action_type=ActionType.REQUEST_DOCUMENTATION,
                    rule_code="HITL_LOW_CONFIDENCE_EXTRACTION",
                    reason=(
                        f"Extraction confidence ({ext.confidence:.2f}) below minimum "
                        f"({global_rules.min_ai_confidence:.2f}) or missing mandatory ERP identifiers "
                        "(client, delivery note, or SKU)."
                    ),
                    confidence=ext.confidence,
                    literal_evidence=ext.literal_evidence,
                    carrier=None,
                    origin_hub=None,
                    extraction_source=item.extraction_source,
                    cache_status=item.cache_status,
                )
            )
            continue

        dn_key = dn_key_prelim
        dn = dn_prelim

        # INV-08: Fuzzy delivery note match if exact ERP key does not exist
        if dn is None:
            candidate = _find_fuzzy_delivery_note(
                dn_raw=dn_key,
                client_id=resolved_client_id,
                delivery_date_raw=ext.delivery_date_raw,
                billed_kg_stated=ext.billed_kg_stated,
                delivery_notes=delivery_notes,
            )
            if candidate is not None:
                # Do not overwrite an explicit contradictory product_id
                if resolved_product_id != candidate.product_id:
                    results.append(
                        EvaluationResult(
                            file_name=item.file_name,
                            file_sha256=item.file_sha256,
                            line_index=ext.line_index,
                            received_date=ext.received_date,
                            client_id=resolved_client_id,
                            delivery_note_id=dn_key,
                            candidate_delivery_note_id=None,
                            product_id=resolved_product_id,
                            claim_type=ext.claim_type.value,
                            claimed_kg=f"{Decimal(ext.claimed_kg)}" if ext.claimed_kg else "0.0",
                            shrinkage_pct="0.00",
                            calculated_eur="0.00",
                            decision=Decision.HUMAN_REVIEW,
                            action_type=ActionType.REQUEST_DOCUMENTATION,
                            rule_code="HITL_PRODUCT_MISMATCH",
                            reason=(
                                f"Delivery Note {dn_key} fuzzy candidate {candidate.delivery_note_id} "
                                f"delivered {candidate.product_id} in ERP, contradicting claimed {resolved_product_id}."
                            ),
                            confidence=ext.confidence,
                            literal_evidence=ext.literal_evidence,
                            carrier=candidate.carrier,
                            origin_hub=candidate.origin_hub,
                            extraction_source=item.extraction_source,
                            cache_status=item.cache_status,
                        )
                    )
                    continue

                fuzzy_composite_key = (candidate.delivery_note_id, candidate.product_id)
                if fuzzy_composite_key in seen_composite_keys:
                    first_file = seen_composite_keys[fuzzy_composite_key]
                    claimed_kg_dup = Decimal(ext.claimed_kg) if ext.claimed_kg else Decimal("0")
                    shrink_pct_dup = (
                        q2((claimed_kg_dup / candidate.billed_kg) * Decimal("100"))
                        if ext.claim_type == ClaimType.WEIGHT_SHRINKAGE and candidate.billed_kg > ZERO
                        else ZERO
                    )
                    results.append(
                        EvaluationResult(
                            file_name=item.file_name,
                            file_sha256=item.file_sha256,
                            line_index=ext.line_index,
                            received_date=ext.received_date,
                            client_id=resolved_client_id,
                            delivery_note_id=dn_key,
                            candidate_delivery_note_id=candidate.delivery_note_id,
                            product_id=candidate.product_id,
                            claim_type=ext.claim_type.value,
                            claimed_kg=str(claimed_kg_dup),
                            shrinkage_pct=str(shrink_pct_dup),
                            calculated_eur="0.00",
                            decision=Decision.AUTO_REJECTED,
                            action_type=ActionType.NO_ADJUSTMENT,
                            rule_code="REJECT_DUPLICATE_CLAIM_KEY",
                            reason=(
                                f"Duplicate composite key ({candidate.delivery_note_id} + {candidate.product_id}) "
                                f"via fuzzy candidate for {dn_key}: incident already registered in {first_file}."
                            ),
                            confidence=ext.confidence,
                            literal_evidence=ext.literal_evidence,
                            carrier=candidate.carrier,
                            origin_hub=candidate.origin_hub,
                            extraction_source=item.extraction_source,
                            cache_status=item.cache_status,
                        )
                    )
                    continue

                seen_composite_keys[fuzzy_composite_key] = item.file_name
                client_rule = clients[resolved_client_id]
                default_action = (
                    ActionType.CREDIT_NOTE
                    if client_rule.accepts_credit_note
                    else ActionType.VOID_AND_REISSUE_INVOICE
                )

                if ext.claim_type == ClaimType.PRICE_DISCREPANCY:
                    active_tariff, is_ambiguous = _resolve_active_tariff(
                        tariffs, resolved_client_id, candidate.product_id, candidate.delivery_date
                    )
                    claimed_kg_str = str(candidate.billed_kg)
                    shrink_pct = ZERO
                    if active_tariff is None or is_ambiguous or candidate.billed_kg <= ZERO:
                        calc_eur = ZERO
                        action = ActionType.REQUEST_DOCUMENTATION
                    else:
                        diff_per_kg = candidate.billed_price_eur_kg - active_tariff.unit_price_eur_kg
                        calc_eur = q2(diff_per_kg * candidate.billed_kg)
                        if calc_eur < ZERO:
                            action = ActionType.COMMERCIAL_REBILL_DECISION
                        elif calc_eur == ZERO:
                            action = ActionType.NO_ADJUSTMENT
                        else:
                            action = default_action
                else:
                    claimed_kg = Decimal(ext.claimed_kg) if ext.claimed_kg else Decimal("0")
                    claimed_kg_str = str(claimed_kg)
                    if candidate.billed_kg <= ZERO or claimed_kg <= ZERO or claimed_kg > candidate.billed_kg:
                        shrink_pct = ZERO
                        calc_eur = ZERO
                        action = ActionType.REQUEST_DOCUMENTATION
                    else:
                        shrink_pct = q2((claimed_kg / candidate.billed_kg) * Decimal("100"))
                        calc_eur = q2(claimed_kg * candidate.billed_price_eur_kg)
                        action = default_action

                results.append(
                    EvaluationResult(
                        file_name=item.file_name,
                        file_sha256=item.file_sha256,
                        line_index=ext.line_index,
                        received_date=ext.received_date,
                        client_id=resolved_client_id,
                        delivery_note_id=dn_key,
                        candidate_delivery_note_id=candidate.delivery_note_id,
                        product_id=candidate.product_id,
                        claim_type=ext.claim_type.value,
                        claimed_kg=claimed_kg_str,
                        shrinkage_pct=str(shrink_pct),
                        calculated_eur=str(calc_eur),
                        decision=Decision.HUMAN_REVIEW,
                        action_type=action,
                        rule_code="HITL_FUZZY_DELIVERY_NOTE_TYPO",
                        reason=(
                            f"Delivery Note {dn_key} not found in ERP. Unique candidate matched via "
                            f"edit distance/date/weight: {candidate.delivery_note_id} ({calc_eur} EUR). "
                            "Requires human confirmation."
                        ),
                        confidence=ext.confidence,
                        literal_evidence=ext.literal_evidence,
                        carrier=candidate.carrier,
                        origin_hub=candidate.origin_hub,
                        extraction_source=item.extraction_source,
                        cache_status=item.cache_status,
                    )
                )
            else:
                results.append(
                    EvaluationResult(
                        file_name=item.file_name,
                        file_sha256=item.file_sha256,
                        line_index=ext.line_index,
                        received_date=ext.received_date,
                        client_id=resolved_client_id,
                        delivery_note_id=dn_key,
                        candidate_delivery_note_id=None,
                        product_id=resolved_product_id,
                        claim_type=ext.claim_type.value,
                        claimed_kg=ext.claimed_kg or "0.0",
                        shrinkage_pct="0.00",
                        calculated_eur="0.00",
                        decision=Decision.HUMAN_REVIEW,
                        action_type=ActionType.REQUEST_DOCUMENTATION,
                        rule_code="HITL_DELIVERY_NOTE_NOT_FOUND",
                        reason=f"Delivery Note {dn_key} does not match any ERP record or unique candidate.",
                        confidence=ext.confidence,
                        literal_evidence=ext.literal_evidence,
                        carrier=None,
                        origin_hub=None,
                        extraction_source=item.extraction_source,
                        cache_status=item.cache_status,
                    )
                )
            continue

        # Ownership mismatch check
        if dn.client_id != resolved_client_id:
            results.append(
                EvaluationResult(
                    file_name=item.file_name,
                    file_sha256=item.file_sha256,
                    line_index=ext.line_index,
                    received_date=ext.received_date,
                    client_id=resolved_client_id,
                    delivery_note_id=dn.delivery_note_id,
                    candidate_delivery_note_id=None,
                    product_id=resolved_product_id,
                    claim_type=ext.claim_type.value,
                    claimed_kg=ext.claimed_kg or "0.0",
                    shrinkage_pct="0.00",
                    calculated_eur="0.00",
                    decision=Decision.HUMAN_REVIEW,
                    action_type=ActionType.REQUEST_DOCUMENTATION,
                    rule_code="HITL_CLIENT_OWNERSHIP_MISMATCH",
                    reason=(
                        f"Claim submitted by {resolved_client_id}, but Delivery Note {dn.delivery_note_id} "
                        f"belongs to {dn.client_id} in ERP."
                    ),
                    confidence=ext.confidence,
                    literal_evidence=ext.literal_evidence,
                    carrier=dn.carrier,
                    origin_hub=dn.origin_hub,
                    extraction_source=item.extraction_source,
                    cache_status=item.cache_status,
                )
            )
            continue

        # Product mismatch check against ERP delivery note (BUG-07)
        if dn.product_id != resolved_product_id:
            results.append(
                EvaluationResult(
                    file_name=item.file_name,
                    file_sha256=item.file_sha256,
                    line_index=ext.line_index,
                    received_date=ext.received_date,
                    client_id=resolved_client_id,
                    delivery_note_id=dn.delivery_note_id,
                    candidate_delivery_note_id=None,
                    product_id=resolved_product_id,
                    claim_type=ext.claim_type.value,
                    claimed_kg=ext.claimed_kg or "0.0",
                    shrinkage_pct="0.00",
                    calculated_eur="0.00",
                    decision=Decision.HUMAN_REVIEW,
                    action_type=ActionType.REQUEST_DOCUMENTATION,
                    rule_code="HITL_PRODUCT_MISMATCH",
                    reason=(
                        f"Claim references {resolved_product_id}, but Delivery Note {dn.delivery_note_id} "
                        f"delivered {dn.product_id} in ERP."
                    ),
                    confidence=ext.confidence,
                    literal_evidence=ext.literal_evidence,
                    carrier=dn.carrier,
                    origin_hub=dn.origin_hub,
                    extraction_source=item.extraction_source,
                    cache_status=item.cache_status,
                )
            )
            continue

        # INV-03: Cross-channel deduplication on composite key (delivery_note_id, product_id)
        composite_key = (dn.delivery_note_id, resolved_product_id)
        if composite_key in seen_composite_keys:
            first_file = seen_composite_keys[composite_key]
            claimed_kg = Decimal(ext.claimed_kg) if ext.claimed_kg else Decimal("0")
            shrink_pct = (
                q2((claimed_kg / dn.billed_kg) * Decimal("100"))
                if ext.claim_type == ClaimType.WEIGHT_SHRINKAGE and dn.billed_kg > ZERO
                else ZERO
            )
            results.append(
                EvaluationResult(
                    file_name=item.file_name,
                    file_sha256=item.file_sha256,
                    line_index=ext.line_index,
                    received_date=ext.received_date,
                    client_id=resolved_client_id,
                    delivery_note_id=dn.delivery_note_id,
                    candidate_delivery_note_id=None,
                    product_id=resolved_product_id,
                    claim_type=ext.claim_type.value,
                    claimed_kg=str(claimed_kg),
                    shrinkage_pct=str(shrink_pct),
                    calculated_eur="0.00",
                    decision=Decision.AUTO_REJECTED,
                    action_type=ActionType.NO_ADJUSTMENT,
                    rule_code="REJECT_DUPLICATE_CLAIM_KEY",
                    reason=(
                        f"Duplicate composite key ({dn.delivery_note_id} + {resolved_product_id}): "
                        f"incident already registered in {first_file}."
                    ),
                    confidence=ext.confidence,
                    literal_evidence=ext.literal_evidence,
                    carrier=dn.carrier,
                    origin_hub=dn.origin_hub,
                    extraction_source=item.extraction_source,
                    cache_status=item.cache_status,
                )
            )
            continue

        seen_composite_keys[composite_key] = item.file_name

        client_rule = clients[resolved_client_id]
        product = products[resolved_product_id]
        received_dt = date.fromisoformat(ext.received_date)
        days_elapsed = (received_dt - dn.delivery_date).days
        preferred_action = (
            ActionType.CREDIT_NOTE
            if client_rule.accepts_credit_note
            else ActionType.VOID_AND_REISSUE_INVOICE
        )
        effective_limit = min(
            global_rules.default_auto_approval_limit_eur,
            client_rule.auto_approval_limit_eur,
        )

        # Guard against impossible claim date prior to ERP delivery date (BUG-11)
        if days_elapsed < 0:
            results.append(
                EvaluationResult(
                    file_name=item.file_name,
                    file_sha256=item.file_sha256,
                    line_index=ext.line_index,
                    received_date=ext.received_date,
                    client_id=resolved_client_id,
                    delivery_note_id=dn.delivery_note_id,
                    candidate_delivery_note_id=None,
                    product_id=resolved_product_id,
                    claim_type=ext.claim_type.value,
                    claimed_kg=ext.claimed_kg or str(dn.billed_kg),
                    shrinkage_pct="0.00",
                    calculated_eur="0.00",
                    decision=Decision.HUMAN_REVIEW,
                    action_type=ActionType.REQUEST_DOCUMENTATION,
                    rule_code="HITL_INVALID_CLAIM_DATE_BEFORE_DELIVERY",
                    reason=(
                        f"Claim received date ({ext.received_date}) precedes ERP delivery date "
                        f"({dn.delivery_date}) by {abs(days_elapsed)} day(s)."
                    ),
                    confidence=ext.confidence,
                    literal_evidence=ext.literal_evidence,
                    carrier=dn.carrier,
                    origin_hub=dn.origin_hub,
                    extraction_source=item.extraction_source,
                    cache_status=item.cache_status,
                )
            )
            continue

        # Guard against zero or negative ERP billed weight (BUG-12)
        if dn.billed_kg <= ZERO:
            results.append(
                EvaluationResult(
                    file_name=item.file_name,
                    file_sha256=item.file_sha256,
                    line_index=ext.line_index,
                    received_date=ext.received_date,
                    client_id=resolved_client_id,
                    delivery_note_id=dn.delivery_note_id,
                    candidate_delivery_note_id=None,
                    product_id=resolved_product_id,
                    claim_type=ext.claim_type.value,
                    claimed_kg=ext.claimed_kg or "0.0",
                    shrinkage_pct="0.00",
                    calculated_eur="0.00",
                    decision=Decision.HUMAN_REVIEW,
                    action_type=ActionType.REQUEST_DOCUMENTATION,
                    rule_code="HITL_INVALID_ERP_BILLED_WEIGHT",
                    reason=f"ERP Delivery Note {dn.delivery_note_id} has non-positive billed_kg ({dn.billed_kg}).",
                    confidence=ext.confidence,
                    literal_evidence=ext.literal_evidence,
                    carrier=dn.carrier,
                    origin_hub=dn.origin_hub,
                    extraction_source=item.extraction_source,
                    cache_status=item.cache_status,
                )
            )
            continue

        # Evaluate Price Discrepancy (INV-05 & INV-07)
        if ext.claim_type == ClaimType.PRICE_DISCREPANCY:
            active_tariff, is_ambiguous_tariff = _resolve_active_tariff(
                tariffs, resolved_client_id, resolved_product_id, dn.delivery_date
            )
            if is_ambiguous_tariff:
                results.append(
                    EvaluationResult(
                        file_name=item.file_name,
                        file_sha256=item.file_sha256,
                        line_index=ext.line_index,
                        received_date=ext.received_date,
                        client_id=resolved_client_id,
                        delivery_note_id=dn.delivery_note_id,
                        candidate_delivery_note_id=None,
                        product_id=resolved_product_id,
                        claim_type=ext.claim_type.value,
                        claimed_kg=str(dn.billed_kg),
                        shrinkage_pct="0.00",
                        calculated_eur="0.00",
                        decision=Decision.HUMAN_REVIEW,
                        action_type=ActionType.REQUEST_DOCUMENTATION,
                        rule_code="HITL_AMBIGUOUS_OVERLAPPING_TARIFF",
                        reason=(
                            f"Multiple overlapping active tariffs found for {resolved_client_id}/"
                            f"{resolved_product_id} on {dn.delivery_date}; manual commercial review required."
                        ),
                        confidence=ext.confidence,
                        literal_evidence=ext.literal_evidence,
                        carrier=dn.carrier,
                        origin_hub=dn.origin_hub,
                        extraction_source=item.extraction_source,
                        cache_status=item.cache_status,
                    )
                )
                continue

            if active_tariff is None:
                results.append(
                    EvaluationResult(
                        file_name=item.file_name,
                        file_sha256=item.file_sha256,
                        line_index=ext.line_index,
                        received_date=ext.received_date,
                        client_id=resolved_client_id,
                        delivery_note_id=dn.delivery_note_id,
                        candidate_delivery_note_id=None,
                        product_id=resolved_product_id,
                        claim_type=ext.claim_type.value,
                        claimed_kg=str(dn.billed_kg),
                        shrinkage_pct="0.00",
                        calculated_eur="0.00",
                        decision=Decision.HUMAN_REVIEW,
                        action_type=ActionType.REQUEST_DOCUMENTATION,
                        rule_code="HITL_MISSING_ACTIVE_TARIFF",
                        reason=f"No active contract tariff found for {resolved_client_id}/{resolved_product_id} on {dn.delivery_date}.",
                        confidence=ext.confidence,
                        literal_evidence=ext.literal_evidence,
                        carrier=dn.carrier,
                        origin_hub=dn.origin_hub,
                        extraction_source=item.extraction_source,
                        cache_status=item.cache_status,
                    )
                )
                continue

            diff_per_kg = dn.billed_price_eur_kg - active_tariff.unit_price_eur_kg
            calc_eur = q2(diff_per_kg * dn.billed_kg)

            # Out of claim window
            if days_elapsed > client_rule.max_claim_days:
                results.append(
                    EvaluationResult(
                        file_name=item.file_name,
                        file_sha256=item.file_sha256,
                        line_index=ext.line_index,
                        received_date=ext.received_date,
                        client_id=resolved_client_id,
                        delivery_note_id=dn.delivery_note_id,
                        candidate_delivery_note_id=None,
                        product_id=resolved_product_id,
                        claim_type=ext.claim_type.value,
                        claimed_kg=str(dn.billed_kg),
                        shrinkage_pct="0.00",
                        calculated_eur="0.00",
                        decision=Decision.AUTO_REJECTED,
                        action_type=ActionType.NO_ADJUSTMENT,
                        rule_code="REJECT_OUT_OF_WINDOW",
                        reason=(
                            f"Claim submitted {days_elapsed} days after delivery ({dn.delivery_date}), "
                            f"exceeding the {client_rule.max_claim_days}-day contractual window for {resolved_client_id}."
                        ),
                        confidence=ext.confidence,
                        literal_evidence=ext.literal_evidence,
                        carrier=dn.carrier,
                        origin_hub=dn.origin_hub,
                        extraction_source=item.extraction_source,
                        cache_status=item.cache_status,
                    )
                )
                continue

            # INV-07: Negative balance (underbilled in Meridian's favor)
            if calc_eur < ZERO:
                results.append(
                    EvaluationResult(
                        file_name=item.file_name,
                        file_sha256=item.file_sha256,
                        line_index=ext.line_index,
                        received_date=ext.received_date,
                        client_id=resolved_client_id,
                        delivery_note_id=dn.delivery_note_id,
                        candidate_delivery_note_id=None,
                        product_id=resolved_product_id,
                        claim_type=ext.claim_type.value,
                        claimed_kg=str(dn.billed_kg),
                        shrinkage_pct="0.00",
                        calculated_eur=str(calc_eur),
                        decision=Decision.HUMAN_REVIEW,
                        action_type=ActionType.COMMERCIAL_REBILL_DECISION,
                        rule_code="HITL_NEGATIVE_BALANCE_UNDERBILLED",
                        reason=(
                            f"Negative balance in Meridian's favor ({calc_eur} EUR): billed at "
                            f"{dn.billed_price_eur_kg} EUR/kg vs active tariff {active_tariff.unit_price_eur_kg} EUR/kg. "
                            "Escalated to Commercial."
                        ),
                        confidence=ext.confidence,
                        literal_evidence=ext.literal_evidence,
                        carrier=dn.carrier,
                        origin_hub=dn.origin_hub,
                        extraction_source=item.extraction_source,
                        cache_status=item.cache_status,
                    )
                )
                continue

            # INV-05: Billed price matches active tariff on delivery date
            if calc_eur == ZERO:
                results.append(
                    EvaluationResult(
                        file_name=item.file_name,
                        file_sha256=item.file_sha256,
                        line_index=ext.line_index,
                        received_date=ext.received_date,
                        client_id=resolved_client_id,
                        delivery_note_id=dn.delivery_note_id,
                        candidate_delivery_note_id=None,
                        product_id=resolved_product_id,
                        claim_type=ext.claim_type.value,
                        claimed_kg=str(dn.billed_kg),
                        shrinkage_pct="0.00",
                        calculated_eur="0.00",
                        decision=Decision.AUTO_REJECTED,
                        action_type=ActionType.NO_ADJUSTMENT,
                        rule_code="REJECT_TARIFF_VALID_ON_DELIVERY_DATE",
                        reason=(
                            f"Delivered on {dn.delivery_date} when active tariff was "
                            f"{active_tariff.unit_price_eur_kg} EUR/kg (correctly billed)."
                        ),
                        confidence=ext.confidence,
                        literal_evidence=ext.literal_evidence,
                        carrier=dn.carrier,
                        origin_hub=dn.origin_hub,
                        extraction_source=item.extraction_source,
                        cache_status=item.cache_status,
                    )
                )
                continue

            # Overbilling confirmed -> check limit & credit-note policy (INV-09)
            if calc_eur > effective_limit or not client_rule.accepts_credit_note:
                results.append(
                    EvaluationResult(
                        file_name=item.file_name,
                        file_sha256=item.file_sha256,
                        line_index=ext.line_index,
                        received_date=ext.received_date,
                        client_id=resolved_client_id,
                        delivery_note_id=dn.delivery_note_id,
                        candidate_delivery_note_id=None,
                        product_id=resolved_product_id,
                        claim_type=ext.claim_type.value,
                        claimed_kg=str(dn.billed_kg),
                        shrinkage_pct="0.00",
                        calculated_eur=str(calc_eur),
                        decision=Decision.HUMAN_REVIEW,
                        action_type=preferred_action,
                        rule_code="HITL_EXCEEDS_AUTO_APPROVAL_LIMIT",
                        reason=(
                            f"Confirmed tariff overbilling of {calc_eur} EUR exceeds auto-approval limit "
                            f"({effective_limit} EUR) or requires invoice void/reissue."
                        ),
                        confidence=ext.confidence,
                        literal_evidence=ext.literal_evidence,
                        carrier=dn.carrier,
                        origin_hub=dn.origin_hub,
                        extraction_source=item.extraction_source,
                        cache_status=item.cache_status,
                    )
                )
            else:
                results.append(
                    EvaluationResult(
                        file_name=item.file_name,
                        file_sha256=item.file_sha256,
                        line_index=ext.line_index,
                        received_date=ext.received_date,
                        client_id=resolved_client_id,
                        delivery_note_id=dn.delivery_note_id,
                        candidate_delivery_note_id=None,
                        product_id=resolved_product_id,
                        claim_type=ext.claim_type.value,
                        claimed_kg=str(dn.billed_kg),
                        shrinkage_pct="0.00",
                        calculated_eur=str(calc_eur),
                        decision=Decision.AUTO_APPROVED,
                        action_type=ActionType.CREDIT_NOTE,
                        rule_code="APPROVE_TARIFF_OVERBILLING",
                        reason=(
                            f"Delivered on {dn.delivery_date} billed at {dn.billed_price_eur_kg} EUR/kg vs "
                            f"active tariff {active_tariff.unit_price_eur_kg} EUR/kg. "
                            f"Exact credit: {dn.billed_kg} kg x {q2(diff_per_kg)} EUR = {calc_eur} EUR "
                            f"(<= {effective_limit} EUR)."
                        ),
                        confidence=ext.confidence,
                        literal_evidence=ext.literal_evidence,
                        carrier=dn.carrier,
                        origin_hub=dn.origin_hub,
                        extraction_source=item.extraction_source,
                        cache_status=item.cache_status,
                    )
                )
            continue

        # Evaluate Weight Shrinkage (INV-06 & INV-09)
        claimed_kg = Decimal(ext.claimed_kg) if ext.claimed_kg else Decimal("0")

        # Guard against non-positive or greater-than-billed claimed weight (BUG-11)
        if claimed_kg <= ZERO:
            results.append(
                EvaluationResult(
                    file_name=item.file_name,
                    file_sha256=item.file_sha256,
                    line_index=ext.line_index,
                    received_date=ext.received_date,
                    client_id=resolved_client_id,
                    delivery_note_id=dn.delivery_note_id,
                    candidate_delivery_note_id=None,
                    product_id=resolved_product_id,
                    claim_type=ext.claim_type.value,
                    claimed_kg=str(claimed_kg),
                    shrinkage_pct="0.00",
                    calculated_eur="0.00",
                    decision=Decision.HUMAN_REVIEW,
                    action_type=ActionType.REQUEST_DOCUMENTATION,
                    rule_code="HITL_INVALID_CLAIMED_WEIGHT",
                    reason=f"Claimed shrinkage weight ({claimed_kg} kg) must be strictly positive.",
                    confidence=ext.confidence,
                    literal_evidence=ext.literal_evidence,
                    carrier=dn.carrier,
                    origin_hub=dn.origin_hub,
                    extraction_source=item.extraction_source,
                    cache_status=item.cache_status,
                )
            )
            continue

        shrink_pct = q2((claimed_kg / dn.billed_kg) * Decimal("100"))
        exact_shrink_pct = (claimed_kg / dn.billed_kg) * Decimal("100")

        if claimed_kg > dn.billed_kg:
            results.append(
                EvaluationResult(
                    file_name=item.file_name,
                    file_sha256=item.file_sha256,
                    line_index=ext.line_index,
                    received_date=ext.received_date,
                    client_id=resolved_client_id,
                    delivery_note_id=dn.delivery_note_id,
                    candidate_delivery_note_id=None,
                    product_id=resolved_product_id,
                    claim_type=ext.claim_type.value,
                    claimed_kg=str(claimed_kg),
                    shrinkage_pct=str(shrink_pct),
                    calculated_eur="0.00",
                    decision=Decision.HUMAN_REVIEW,
                    action_type=ActionType.REQUEST_DOCUMENTATION,
                    rule_code="HITL_CLAIMED_WEIGHT_EXCEEDS_BILLED",
                    reason=(
                        f"Claimed weight ({claimed_kg} kg) exceeds total ERP billed weight "
                        f"({dn.billed_kg} kg) on {dn.delivery_note_id}."
                    ),
                    confidence=ext.confidence,
                    literal_evidence=ext.literal_evidence,
                    carrier=dn.carrier,
                    origin_hub=dn.origin_hub,
                    extraction_source=item.extraction_source,
                    cache_status=item.cache_status,
                )
            )
            continue

        # 1. Claim window check
        if days_elapsed > client_rule.max_claim_days:
            results.append(
                EvaluationResult(
                    file_name=item.file_name,
                    file_sha256=item.file_sha256,
                    line_index=ext.line_index,
                    received_date=ext.received_date,
                    client_id=resolved_client_id,
                    delivery_note_id=dn.delivery_note_id,
                    candidate_delivery_note_id=None,
                    product_id=resolved_product_id,
                    claim_type=ext.claim_type.value,
                    claimed_kg=str(claimed_kg),
                    shrinkage_pct=str(shrink_pct),
                    calculated_eur="0.00",
                    decision=Decision.AUTO_REJECTED,
                    action_type=ActionType.NO_ADJUSTMENT,
                    rule_code="REJECT_OUT_OF_WINDOW",
                    reason=(
                        f"Claim submitted {days_elapsed} days after delivery ({dn.delivery_date}), "
                        f"exceeding the {client_rule.max_claim_days}-day contractual window for {resolved_client_id}."
                    ),
                    confidence=ext.confidence,
                    literal_evidence=ext.literal_evidence,
                    carrier=dn.carrier,
                    origin_hub=dn.origin_hub,
                    extraction_source=item.extraction_source,
                    cache_status=item.cache_status,
                )
            )
            continue

        # 2. Contractual tolerance check
        if exact_shrink_pct <= client_rule.shrinkage_tolerance_pct:
            results.append(
                EvaluationResult(
                    file_name=item.file_name,
                    file_sha256=item.file_sha256,
                    line_index=ext.line_index,
                    received_date=ext.received_date,
                    client_id=resolved_client_id,
                    delivery_note_id=dn.delivery_note_id,
                    candidate_delivery_note_id=None,
                    product_id=resolved_product_id,
                    claim_type=ext.claim_type.value,
                    claimed_kg=str(claimed_kg),
                    shrinkage_pct=str(shrink_pct),
                    calculated_eur="0.00",
                    decision=Decision.AUTO_REJECTED,
                    action_type=ActionType.NO_ADJUSTMENT,
                    rule_code="REJECT_WITHIN_TOLERANCE",
                    reason=(
                        f"Shrinkage of {exact_shrink_pct.quantize(Decimal('0.001')).normalize()}% falls within the "
                        f"{client_rule.shrinkage_tolerance_pct}% contractual tolerance for {resolved_client_id}."
                    ),
                    confidence=ext.confidence,
                    literal_evidence=ext.literal_evidence,
                    carrier=dn.carrier,
                    origin_hub=dn.origin_hub,
                    extraction_source=item.extraction_source,
                    cache_status=item.cache_status,
                )
            )
            continue

        # 3. Calculate exact EUR credit using billed price on ERP delivery note
        calc_eur = q2(claimed_kg * dn.billed_price_eur_kg)

        # 4. INV-06: Packaged unit integrity (must be integer multiple of kg_per_case)
        if product.packaging_type == "PACKAGED":
            if product.kg_per_case <= ZERO:
                results.append(
                    EvaluationResult(
                        file_name=item.file_name,
                        file_sha256=item.file_sha256,
                        line_index=ext.line_index,
                        received_date=ext.received_date,
                        client_id=resolved_client_id,
                        delivery_note_id=dn.delivery_note_id,
                        candidate_delivery_note_id=None,
                        product_id=resolved_product_id,
                        claim_type=ext.claim_type.value,
                        claimed_kg=str(claimed_kg),
                        shrinkage_pct=str(shrink_pct),
                        calculated_eur="0.00",
                        decision=Decision.HUMAN_REVIEW,
                        action_type=ActionType.REQUEST_DOCUMENTATION,
                        rule_code="HITL_INVALID_PRODUCT_CASE_WEIGHT",
                        reason=f"Packaged SKU {resolved_product_id} has non-positive kg_per_case ({product.kg_per_case}).",
                        confidence=ext.confidence,
                        literal_evidence=ext.literal_evidence,
                        carrier=dn.carrier,
                        origin_hub=dn.origin_hub,
                        extraction_source=item.extraction_source,
                        cache_status=item.cache_status,
                    )
                )
                continue

            remainder = claimed_kg % product.kg_per_case
            if remainder != Decimal("0"):
                case_ratio = (claimed_kg / product.kg_per_case).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
                results.append(
                    EvaluationResult(
                        file_name=item.file_name,
                        file_sha256=item.file_sha256,
                        line_index=ext.line_index,
                        received_date=ext.received_date,
                        client_id=resolved_client_id,
                        delivery_note_id=dn.delivery_note_id,
                        candidate_delivery_note_id=None,
                        product_id=resolved_product_id,
                        claim_type=ext.claim_type.value,
                        claimed_kg=str(claimed_kg),
                        shrinkage_pct=str(shrink_pct),
                        calculated_eur=str(calc_eur),
                        decision=Decision.HUMAN_REVIEW,
                        action_type=preferred_action,
                        rule_code="HITL_PACKAGED_NON_INTEGER_CASES",
                        reason=(
                            f"Packaged SKU ({product.kg_per_case} kg/case): {claimed_kg} kg equals "
                            f"{case_ratio} cases (non-integer). Likely tare or receiving scale discrepancy."
                        ),
                        confidence=ext.confidence,
                        literal_evidence=ext.literal_evidence,
                        carrier=dn.carrier,
                        origin_hub=dn.origin_hub,
                        extraction_source=item.extraction_source,
                        cache_status=item.cache_status,
                    )
                )
                continue

        # 5. INV-09: Risk thresholds (severe shrinkage, monetary cap, invoice void/reissue policy)
        high_amount = calc_eur > effective_limit
        severe_shrink = exact_shrink_pct > global_rules.max_auto_shrinkage_pct
        if high_amount or severe_shrink or not client_rule.accepts_credit_note:
            if high_amount and severe_shrink:
                rule_code = "HITL_HIGH_IMPACT_AND_SEVERE_SHRINKAGE"
                reason = (
                    f"Amount ({calc_eur} EUR > {effective_limit} EUR) and shrinkage "
                    f"({shrink_pct}% > {global_rules.max_auto_shrinkage_pct}% cap)"
                )
            elif severe_shrink:
                rule_code = "HITL_SEVERE_SHRINKAGE"
                reason = f"Shrinkage ({shrink_pct}%) exceeds {global_rules.max_auto_shrinkage_pct}% auto-approval cap"
            elif high_amount:
                rule_code = "HITL_EXCEEDS_AUTO_APPROVAL_LIMIT"
                reason = f"Amount ({calc_eur} EUR) exceeds {effective_limit} EUR auto-approval limit"
            else:
                rule_code = "HITL_POLICY_REQUIRES_INVOICE_REISSUE"
                reason = f"Client policy requires voiding and reissuing full invoice ({calc_eur} EUR)"

            if not client_rule.accepts_credit_note:
                reason += "; client policy requires voiding and reissuing the full invoice."
            else:
                reason += "."

            results.append(
                EvaluationResult(
                    file_name=item.file_name,
                    file_sha256=item.file_sha256,
                    line_index=ext.line_index,
                    received_date=ext.received_date,
                    client_id=resolved_client_id,
                    delivery_note_id=dn.delivery_note_id,
                    candidate_delivery_note_id=None,
                    product_id=resolved_product_id,
                    claim_type=ext.claim_type.value,
                    claimed_kg=str(claimed_kg),
                    shrinkage_pct=str(shrink_pct),
                    calculated_eur=str(calc_eur),
                    decision=Decision.HUMAN_REVIEW,
                    action_type=preferred_action,
                    rule_code=rule_code,
                    reason=reason,
                    confidence=ext.confidence,
                    literal_evidence=ext.literal_evidence,
                    carrier=dn.carrier,
                    origin_hub=dn.origin_hub,
                    extraction_source=item.extraction_source,
                    cache_status=item.cache_status,
                )
            )
            continue

        # 6. Auto-approved valid shrinkage
        if product.packaging_type == "PACKAGED":
            cases_count = int(claimed_kg / product.kg_per_case)
            rule_code = "APPROVE_EXACT_PACKAGED_CASES"
            reason = (
                f"{claimed_kg} kg matches exactly {cases_count} full cases of {product.kg_per_case} kg "
                f"({shrink_pct}% shrinkage, within claim window and <= {effective_limit} EUR)."
            )
        else:
            rule_code = "APPROVE_VALID_SHRINKAGE"
            reason = (
                f"Shrinkage of {shrink_pct}% ({claimed_kg} kg x {dn.billed_price_eur_kg} EUR = {calc_eur} EUR) "
                f"within claim window and below auto-approval threshold ({effective_limit} EUR)."
            )

        results.append(
            EvaluationResult(
                file_name=item.file_name,
                file_sha256=item.file_sha256,
                line_index=ext.line_index,
                received_date=ext.received_date,
                client_id=resolved_client_id,
                delivery_note_id=dn.delivery_note_id,
                candidate_delivery_note_id=None,
                product_id=resolved_product_id,
                claim_type=ext.claim_type.value,
                claimed_kg=str(claimed_kg),
                shrinkage_pct=str(shrink_pct),
                calculated_eur=str(calc_eur),
                decision=Decision.AUTO_APPROVED,
                action_type=ActionType.CREDIT_NOTE,
                rule_code=rule_code,
                reason=reason,
                confidence=ext.confidence,
                literal_evidence=ext.literal_evidence,
                carrier=dn.carrier,
                origin_hub=dn.origin_hub,
                extraction_source=item.extraction_source,
                cache_status=item.cache_status,
            )
        )

    return results
