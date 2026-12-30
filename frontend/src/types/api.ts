export type Decision = "AUTO_APPROVED" | "AUTO_REJECTED" | "HUMAN_REVIEW";

export type ActionType =
  | "CREDIT_NOTE"
  | "VOID_AND_REISSUE_INVOICE"
  | "NO_ADJUSTMENT"
  | "REQUEST_DOCUMENTATION"
  | "COMMERCIAL_REBILL_DECISION";

export type HitlStatus = "PENDING" | "ON_HOLD" | "APPROVED" | "REJECTED";
export type HitlAction = "APPROVE" | "REJECT" | "HOLD";
export type ActorType = "AI_ENGINE" | "DETERMINISTIC_ENGINE" | "HUMAN_REVIEWER";
export type AuditStatus = "SUCCESS" | "ESCALATED" | "BLOCKED" | "ERROR";

export interface HealthResponse {
  status: string;
  version: string;
  llm_mode: string;
  gemini_model: string;
  seed_files_count: number;
  cached_extractions_count: number;
  processed_lines_count: number;
  pending_hitl_count: number;
}

export interface GlobalRules {
  max_auto_shrinkage_pct: number;
  min_ai_confidence: number;
  default_auto_approval_limit_eur: string;
}

export interface GlobalRulesUpdate {
  max_auto_shrinkage_pct?: number;
  min_ai_confidence?: number;
  default_auto_approval_limit_eur?: string;
}

export interface ClientRule {
  client_id: string;
  client_name: string;
  shrinkage_tolerance_pct: number;
  max_claim_days: number;
  accepts_credit_note: boolean;
  auto_approval_limit_eur: string;
  country: string;
}

export interface ClientRuleUpdate {
  shrinkage_tolerance_pct?: number;
  max_claim_days?: number;
  accepts_credit_note?: boolean;
  auto_approval_limit_eur?: string;
}

export interface RulesResponse {
  global_rules: GlobalRules;
  clients: ClientRule[];
}

export interface RulesUpdateResponse extends RulesResponse {
  updated: boolean;
  audit_event_id: string | null;
}

export interface ClaimFileRecord {
  file_name: string;
  source_type: string;
  extension: string;
  size_bytes: number;
  sha256: string;
  is_cached: boolean;
  status: string;
  first_correlation_id: string | null;
  processed_at: string | null;
  claim_lines_count: number;
}

export interface UploadResultItem {
  file_name: string;
  sha256: string;
  status: string;
  duplicate: boolean;
  is_cached?: boolean;
  original_file_name?: string;
  original_correlation_id?: string | null;
}

export interface ClaimLine {
  line_id: string;
  correlation_id: string;
  file_name: string;
  file_sha256: string;
  line_index: number;
  received_date: string;
  client_id: string;
  delivery_note_id: string;
  candidate_delivery_note_id: string | null;
  confirmed_delivery_note_id: string | null;
  product_id: string;
  claim_type: string;
  claimed_kg: string;
  shrinkage_pct: string;
  calculated_eur: string;
  decision: Decision;
  action_type: ActionType | string;
  rule_code: string;
  reason: string;
  confidence: number;
  literal_evidence: string;
  carrier: string | null;
  origin_hub: string | null;
  extraction_source: string;
  cache_status: string;
  hitl_status: HitlStatus | null;
  queue_position: number;
  hold_count: number;
  reviewer_id: string | null;
  resolution_note: string | null;
  resolved_at: string | null;
  created_at: string;
}

export interface ProcessBatchResponse {
  status: string;
  correlation_id: string;
  force_re_evaluate: boolean;
  files_processed: number;
  lines_evaluated: number;
  cache_hits: number;
  llm_calls: number;
  skipped_duplicates: Array<{
    file_name: string;
    sha256: string;
    status: string;
    original_correlation_id: string | null;
  }>;
  errors: Array<{ file_name: string; error: string }>;
  lines: ClaimLine[];
}

export interface AuditLogEvent {
  event_id: string;
  timestamp: string;
  correlation_id: string;
  event_type: string;
  actor_type: ActorType;
  actor_id: string;
  status: AuditStatus;
  cache_status: string | null;
  file_name: string | null;
  file_sha256: string | null;
  line_id: string | null;
  rule_code: string | null;
  summary: string;
  details: Record<string, unknown>;
}

export interface HitlResolvePayload {
  action: HitlAction;
  reviewer_id: string;
  note?: string;
  confirmed_delivery_note_id?: string;
}

export interface HitlResolveResponse {
  line: ClaimLine;
  audit_event: AuditLogEvent;
}

export interface OverviewMetrics {
  currency: string;
  total_files_processed: number;
  total_claim_lines: number;
  autonomous_lines: number;
  auto_approved_lines: number;
  auto_rejected_lines: number;
  human_review_lines: number;
  pending_hitl_count: number;
  on_hold_hitl_count: number;
  autonomous_rate_pct: number;
  human_review_rate_pct: number;
  auto_approved_eur: string;
  hitl_approved_eur: string;
  total_approved_eur: string;
  hitl_pending_eur: string;
  negative_balance_detected_eur: string;
  cache_hit_rate_pct: number;
  audit_events_count: number;
  blocked_duplicate_uploads: number;
  breakdown_by_decision: Array<{ label: string; count: number }>;
  breakdown_by_rule: Array<{ rule_code: string; count: number }>;
}

export interface RiskPattern {
  pattern_id: string;
  type: string;
  severity: "HIGH" | "MEDIUM" | "LOW" | string;
  entity: string;
  metrics: Record<string, unknown>;
  linked_line_ids: string[];
  linked_delivery_notes: string[];
  description: string;
  recommended_action: string;
}

export type DrawerPayload =
  | { kind: "audit"; event: AuditLogEvent; linkedLine?: ClaimLine }
  | { kind: "line"; line: ClaimLine; rawText?: string };

export type ViewId = "overview" | "audit" | "risk" | "claims" | "hitl" | "rules";

export interface ToastMessage {
  id: string;
  tone: "success" | "warning" | "error" | "info";
  title: string;
  description?: string;
}
