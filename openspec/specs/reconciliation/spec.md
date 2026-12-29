# Capability: Post-Delivery Claims Reconciliation & Backoffice Governance

## Domain Invariants

- **INV-01 (Strict Separation of Concerns):** The LLM extracts and normalizes unstructured documents into a typed JSON contract with literal evidence only. All monetary math (`Decimal`, `ROUND_HALF_UP`), tolerance checks, date windows, and decisions execute deterministically in Python.
- **INV-02 (File Idempotency & Cache Accountability):** Every ingested file is fingerprinted with `SHA-256`. Re-uploading an already processed file (`file_sha256` match) MUST NOT re-invoke the LLM or duplicate claim lines; it returns a `DUPLICATE_FILE_DETECTED` audit event referencing the original `correlation_id`.
- **INV-03 (Cross-Channel Claim Deduplication):** Claims are evaluated chronologically by `received_date`. A composite key `(delivery_note_id, product_id)` already registered by a valid claim MUST auto-reject subsequent submissions (`REJECT_DUPLICATE_CLAIM_KEY`), even across different file formats (e.g., `.eml` followed by `.txt`). Low-confidence unreadable claims (`HITL_LOW_CONFIDENCE_EXTRACTION`) MUST NOT lock the composite key.
- **INV-04 (Low-Confidence Safety Gate):** If extraction confidence is `< min_ai_confidence` (default `0.90`) or critical identifiers (`client_id`, `delivery_note_id`, `product_id`) are missing, the line MUST route immediately to `HUMAN_REVIEW` (`HITL_LOW_CONFIDENCE_EXTRACTION`) before applying auto-rejection rules.
- **INV-05 (Temporal Tariff Resolution):** Price discrepancy claims MUST validate against the tariff active on `delivery_notes.delivery_date`, never the claim receipt date.
- **INV-06 (Packaged Unit Integrity):** For products with `packaging_type == "PACKAGED"`, claimed weight shortage MUST be an exact integer multiple of `kg_per_case`. Non-integer case counts MUST route to `HUMAN_REVIEW` (`HITL_PACKAGED_NON_INTEGER_CASES`) regardless of monetary amount.
- **INV-07 (Negative Balance Protection):** If `calculated_eur < 0` (client was underbilled vs. active tariff), the engine MUST route to `HUMAN_REVIEW` (`HITL_NEGATIVE_BALANCE_UNDERBILLED`) with `action_type: "COMMERCIAL_REBILL_DECISION"`.
- **INV-08 (Fuzzy Delivery Note Matching):** If `delivery_note_id` does not exist in ERP, deterministic proximity matching (edit distance + client + delivery date + billed kg) may propose a unique candidate, but MUST route to `HUMAN_REVIEW` (`HITL_FUZZY_DELIVERY_NOTE_TYPO`).
- **INV-09 (Risk Thresholds & Client Policy):** Auto-approval requires: within `max_claim_days`, `shrinkage_pct > shrinkage_tolerance_pct`, `shrinkage_pct <= max_auto_shrinkage_pct` (default `10.0%`), `0 < calculated_eur <= auto_approval_limit_eur` (default `300.00`), and `accepts_credit_note == true`. Breaching any cap or policy routes to `HUMAN_REVIEW`.
- **INV-10 (Backoffice Rule Mutation & Zero-Token Re-evaluation):** Updating global or client rules via the React Backoffice persists to SQLite, logs an immutable `RULE_UPDATED` audit event (`before`/`after` diff), and allows re-running deterministic reconciliation over cached extractions at 0 LLM token cost.
- **INV-11 (HITL State Machine):** Every `HUMAN_REVIEW` item exposes exactly three actions: `APPROVE`, `REJECT`, and `HOLD` (which requires a non-empty note and moves the item to the tail of the HITL queue). Every human action appends an immutable `HUMAN_REVIEWER` event to the Audit Log.
- **INV-12 (Deterministic Pattern Detection):** The analytics engine computes reproducible risk patterns over persisted lines:
  - `CARRIER_HUB_ANOMALY`: flags `(carrier, origin_hub)` pairs concentrating `>= 35%` of total claimed deliveries or `>= 1` severe shrinkage (`> 10%`).
  - `THRESHOLD_PROBING`: flags any `client_id` with `>= 2` claims falling within `[shrinkage_tolerance_pct - 0.10, shrinkage_tolerance_pct]`.

## Core BDD Scenarios

### Scenario 1: Duplicate File Upload Blocked by SHA-256 (INV-02)
- **GIVEN** `CLM-01_southpeak_missing_pallet.pdf` has already been processed
- **WHEN** the user uploads the exact same file again from the React uploader
- **THEN** the API returns HTTP `200` with `status: "SKIPPED_ALREADY_PROCESSED"`
- **AND** no LLM call is made and no duplicate claim line is inserted
- **AND** an audit entry with `cache_status: "HIT"` and `status: "BLOCKED"` is recorded.

### Scenario 2: Backoffice Rule Edit Triggers Zero-Token Re-evaluation (INV-10)
- **GIVEN** the 11 Meridian dummy files are processed (`CLM-03` auto-approved for `150.00 EUR`)
- **WHEN** the operator lowers `CLI-101.auto_approval_limit_eur` from `300.00` to `100.00` via Backoffice and triggers re-evaluation
- **THEN** `CLM-03` transitions from `AUTO_APPROVED` to `HUMAN_REVIEW`
- **AND** LLM invocations remain `0` (100% cache hit)
- **AND** the Audit Log records both `RULE_UPDATED` and the new evaluation trace.

### Scenario 3: HITL Hold Moves Ticket to Queue Tail (INV-11)
- **GIVEN** `CLM-01` is at position 1 in the HITL notification queue
- **WHEN** the reviewer clicks `HOLD` with note `"Waiting for signed POD from COLDEXPRESS"`
- **THEN** `CLM-01` remains open with `hitl_status: "ON_HOLD"`, moves to the end of the queue
- **AND** an immutable audit event with `actor_type: "HUMAN_REVIEWER"` and the note is persisted.

### Scenario 4: Embedded Risk Patterns Surface in Entra-Style Analytics (INV-12)
- **GIVEN** all 11 Meridian dataset files are processed
- **WHEN** the user opens the Risk & Pattern Detections view
- **THEN** `PAT-01` (`COLDEXPRESS + VALENCIA`, severity `HIGH`) and `PAT-02` (`CLI-104`, severity `MEDIUM`) are listed with affected claim IDs and evidence metrics.
