from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _parse_strict_decimal(
    v: str,
    *,
    non_negative: bool = False,
    quantize_cents: bool = False,
) -> str:
    if not isinstance(v, str):
        raise ValueError("Invalid decimal value. Use dot decimal format, e.g. 100.50")
    s = v.strip()
    if not s or "," in s:
        raise ValueError("Invalid decimal value. Use dot decimal format, e.g. 100.50")
    try:
        d = Decimal(s)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Invalid decimal value. Use dot decimal format, e.g. 100.50") from exc
    if not d.is_finite():
        raise ValueError("Decimal value must be finite. Use dot decimal format, e.g. 100.50")
    if non_negative and d < Decimal("0"):
        raise ValueError("Limit must be non-negative")
    if quantize_cents:
        return f"{d.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}"
    return s


def _parse_iso_date(v: str) -> str:
    if not isinstance(v, str):
        raise ValueError("Date must be an ISO YYYY-MM-DD string")
    s = v.strip()
    if len(s) != 10 or s[4] != "-" or s[7] != "-":
        raise ValueError(f"Invalid ISO date '{v}'; expected YYYY-MM-DD")
    date.fromisoformat(s)
    return s


class ClaimType(str, Enum):
    WEIGHT_SHRINKAGE = "WEIGHT_SHRINKAGE"
    PRICE_DISCREPANCY = "PRICE_DISCREPANCY"
    AMBIGUOUS = "AMBIGUOUS"


class Decision(str, Enum):
    AUTO_APPROVED = "AUTO_APPROVED"
    AUTO_REJECTED = "AUTO_REJECTED"
    HUMAN_REVIEW = "HUMAN_REVIEW"


class ActionType(str, Enum):
    CREDIT_NOTE = "CREDIT_NOTE"
    VOID_AND_REISSUE_INVOICE = "VOID_AND_REISSUE_INVOICE"
    NO_ADJUSTMENT = "NO_ADJUSTMENT"
    REQUEST_DOCUMENTATION = "REQUEST_DOCUMENTATION"
    COMMERCIAL_REBILL_DECISION = "COMMERCIAL_REBILL_DECISION"


class HitlStatus(str, Enum):
    PENDING = "PENDING"
    ON_HOLD = "ON_HOLD"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class HitlAction(str, Enum):
    APPROVE = "APPROVE"
    REJECT = "REJECT"
    HOLD = "HOLD"


class ActorType(str, Enum):
    AI_ENGINE = "AI_ENGINE"
    DETERMINISTIC_ENGINE = "DETERMINISTIC_ENGINE"
    HUMAN_REVIEWER = "HUMAN_REVIEWER"


class AuditStatus(str, Enum):
    SUCCESS = "SUCCESS"
    ESCALATED = "ESCALATED"
    BLOCKED = "BLOCKED"
    ERROR = "ERROR"


# --- Extraction Contract (INV-01: no monetary calculations allowed here) ---

class ExtractedClaimLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    line_index: int = Field(ge=1)
    received_date: str = Field(description="ISO YYYY-MM-DD date when the claim was received/issued")
    client_id: Optional[str] = None
    client_name_raw: Optional[str] = None
    delivery_note_id: Optional[str] = None
    invoice_id: Optional[str] = None
    product_id: Optional[str] = None
    product_name_raw: Optional[str] = None
    delivery_date_raw: Optional[str] = None
    claim_type: ClaimType
    claimed_kg: Optional[str] = Field(default=None, description="Decimal string of missing kg")
    billed_kg_stated: Optional[str] = Field(default=None, description="Decimal string stated by client")
    billed_price_stated: Optional[str] = Field(default=None, description="Decimal string stated by client")
    claimed_price_stated: Optional[str] = Field(default=None, description="Decimal string claimed by client")
    confidence: float = Field(ge=0.0, le=1.0)
    literal_evidence: str = Field(min_length=1)

    @field_validator("received_date")
    @classmethod
    def validate_received_date(cls, v: str) -> str:
        return _parse_iso_date(v)

    @field_validator("delivery_date_raw")
    @classmethod
    def validate_optional_date(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        s = v.strip()
        if not s:
            return None
        return _parse_iso_date(s)

    @field_validator(
        "claimed_kg",
        "billed_kg_stated",
        "billed_price_stated",
        "claimed_price_stated",
    )
    @classmethod
    def validate_optional_decimal_fields(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        s = v.strip()
        if not s:
            return None
        return _parse_strict_decimal(s)


class GeminiClaimLineSchema(BaseModel):
    line_index: int = Field(ge=1)
    received_date: str = Field(description="ISO YYYY-MM-DD date when the claim was received/issued")
    client_id: Optional[str] = None
    client_name_raw: Optional[str] = None
    delivery_note_id: Optional[str] = None
    invoice_id: Optional[str] = None
    product_id: Optional[str] = None
    product_name_raw: Optional[str] = None
    delivery_date_raw: Optional[str] = None
    claim_type: ClaimType
    claimed_kg: Optional[str] = None
    billed_kg_stated: Optional[str] = None
    billed_price_stated: Optional[str] = None
    claimed_price_stated: Optional[str] = None
    confidence: float
    literal_evidence: str


class GeminiExtractionPayload(BaseModel):
    lines: list[GeminiClaimLineSchema]


class CachedExtraction(BaseModel):
    file_name: str
    file_sha256: str
    extraction_source: str = Field(description="seeded_replay_benchmark | live_gemini")
    model_name: str
    extracted_at: str
    raw_document_text: str
    lines: list[ExtractedClaimLine]


# --- API Request / Response Models ---

class GlobalRules(BaseModel):
    max_auto_shrinkage_pct: float = Field(gt=0.0, le=100.0)
    min_ai_confidence: float = Field(ge=0.0, le=1.0)
    default_auto_approval_limit_eur: str

    @field_validator("default_auto_approval_limit_eur")
    @classmethod
    def validate_decimal_str(cls, v: str) -> str:
        return _parse_strict_decimal(v, non_negative=True, quantize_cents=True)


class GlobalRulesUpdate(BaseModel):
    max_auto_shrinkage_pct: Optional[float] = Field(default=None, gt=0.0, le=100.0)
    min_ai_confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    default_auto_approval_limit_eur: Optional[str] = None

    @field_validator("default_auto_approval_limit_eur")
    @classmethod
    def validate_optional_decimal(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        return _parse_strict_decimal(v, non_negative=True, quantize_cents=True)


class ClientRule(BaseModel):
    client_id: str
    client_name: str
    shrinkage_tolerance_pct: float = Field(ge=0.0, le=100.0)
    max_claim_days: int = Field(gt=0, le=365)
    accepts_credit_note: bool
    auto_approval_limit_eur: str
    country: str

    @field_validator("auto_approval_limit_eur")
    @classmethod
    def validate_client_limit(cls, v: str) -> str:
        return _parse_strict_decimal(v, non_negative=True, quantize_cents=True)


class ClientRuleUpdate(BaseModel):
    shrinkage_tolerance_pct: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    max_claim_days: Optional[int] = Field(default=None, gt=0, le=365)
    accepts_credit_note: Optional[bool] = None
    auto_approval_limit_eur: Optional[str] = None

    @field_validator("auto_approval_limit_eur")
    @classmethod
    def validate_optional_decimal(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        return _parse_strict_decimal(v, non_negative=True, quantize_cents=True)


class RulesResponse(BaseModel):
    global_rules: GlobalRules
    clients: list[ClientRule]


class ProcessRequest(BaseModel):
    file_names: Optional[list[str]] = None
    force_re_evaluate: bool = False


class HitlResolveRequest(BaseModel):
    action: HitlAction
    reviewer_id: str = Field(min_length=3, max_length=120)
    note: Optional[str] = Field(default=None, max_length=1000)
    confirmed_delivery_note_id: Optional[str] = Field(default=None, max_length=64)

    @field_validator("reviewer_id")
    @classmethod
    def strip_reviewer(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("reviewer_id cannot be blank")
        return s


class HealthResponse(BaseModel):
    status: str
    version: str
    llm_mode: str
    gemini_model: str
    seed_files_count: int
    cached_extractions_count: int
    processed_lines_count: int
    pending_hitl_count: int


class AuditLogRecord(BaseModel):
    event_id: str
    timestamp: str
    correlation_id: str
    event_type: str
    actor_type: ActorType
    actor_id: str
    status: AuditStatus
    cache_status: Optional[str] = None
    file_name: Optional[str] = None
    file_sha256: Optional[str] = None
    line_id: Optional[str] = None
    rule_code: Optional[str] = None
    summary: str
    details: dict[str, Any]
