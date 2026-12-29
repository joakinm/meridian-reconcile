# Engineering Rationale & Architectural Trade-Offs

## 1. Problem Statement

B2B fresh-produce wholesalers receive post-delivery claims across heterogeneous channels: PDF discrepancy notices, multi-sheet Excel workbooks, RFC-822 emails (`.eml`), and informal dock text exports (`.txt`). Manually reconciling each line against ERP delivery notes, time-bound contract tariffs, packaging rules, and duplicate history introduces financial leakage, inconsistent approvals, and weak audit trails.

**Meridian Reconcile** models an auditable backoffice and governance console for a fictional cold-chain distributor (*Meridian Fresh Supply*) designed to be run and verified locally at zero LLM cost.

## 2. Core Design Principle: AI vs. Deterministic Boundary

The single most important architectural decision is **INV-01**:

| Concern | Owner | Rationale |
| --- | --- | --- |
| Document reading & field normalization | LLM (`gemini-2.5-flash` optional) or SHA-256 replay cache | Absorbs layout drift across PDF/XLSX/EML/TXT without brittle regex parsers. Returns structured JSON + literal quote evidence only. |
| Monetary math, rounding, tolerances, date windows, dedup, risk routing | Python engine (`Decimal`, `ROUND_HALF_UP`) | Eliminates floating-point drift and LLM arithmetic hallucinations. Every cent and `rule_code` is reproducible and unit-tested. |
| Parameter editing & operational audit UI | React 18 + strict TypeScript | Acts purely as a governance cockpit: mutates SQLite rules via `PATCH` endpoints, triggers zero-token re-evaluation, and renders immutable logs. |

**Data minimization:** Contract tariffs, margins, and ERP master tables are never sent inside the LLM extraction prompt—only incoming claim document text.

## 3. Why Spec-Driven Development (SDD)?

Before application code was written, domain contracts were pinned in:
- `openspec/specs/reconciliation/spec.md` — 12 numbered invariants (`INV-01`..`INV-12`) and core BDD scenarios.
- `docs/openapi.yaml` — OpenAPI 3.1 REST contract shared between FastAPI and React.
- `data/expected_ground_truth.json` — Golden benchmark covering all 11 claim documents (13 evaluable lines).

Both `backend/tests/test_reconciliation.py` and `e2e/tests/reconciliation.spec.ts` assert directly against these invariants so regressions surface before merging.

## 4. Technology Choices & Alternatives Rejected

| Choice | Rejected Alternative | Why Chosen |
| --- | --- | --- |
| **FastAPI + Pydantic v2** | Node/Express or Flask | Native schema validation, automatic OpenAPI 3.1 Swagger docs, clean `Decimal` typing via Python standard library. |
| **SQLite (WAL mode)** | Dockerized SQL Server / PostgreSQL | Zero infrastructure friction for reviewers cloning the repo. Normalized schema ports cleanly to PostgreSQL/SQL Server in production. |
| **SHA-256 replay cache (`.cache_ia/`)** | Live-only Gemini API calls | Enables deterministic CI and zero-key recruiter demos (~EUR 0.00). Live mode remains opt-in via `GEMINI_API_KEY`. |
| **React 18 + TS strict + Tailwind** | Heavy chart/BI SDKs or SSR framework | Backoffice SPA needs dense tables, keyboard-accessible flyout drawers, and fast builds without extra runtime weight. |
| **Entra ID-style Audit & Risk UX** | Generic pie-chart dashboard | Operations and finance teams need correlation tracing, immutable actor logs, and actionable risk detections (`PAT-01`/`PAT-02`). |

## 5. Deliberate Scope Cuts (v1.0)

To keep the repository sharp, testable, and fast to evaluate, the following were intentionally excluded from v1.0:

1. **No authentication / RBAC server:** Reviewers enter directly into the console as `backoffice.ops@meridianfresh.com`. In production, integrate Microsoft Entra ID OAuth 2.0 / OIDC with separate approver vs. poster roles (*Segregation of Duties*).
2. **No live Outlook / Microsoft Graph or Teams webhooks:** Replaced by the seed inbox (`data/claims/`), drag-and-drop uploader, and in-app HITL cards with `APPROVE` / `REJECT` / `HOLD` (move-to-tail).
3. **No background message broker:** Batch execution runs synchronously in FastAPI for the 11-file dataset. At production scale (>200 claims/day), place a durable queue (Azure Service Bus / RabbitMQ) between Graph webhooks and extraction workers.
4. **No credit-note PDF generation or ERP write-back:** The engine emits typed `action_type` proposals (`CREDIT_NOTE`, `VOID_AND_REISSUE_INVOICE`, `COMMERCIAL_REBILL_DECISION`) for downstream ERP connectors.

## 6. Provenance of `.cache_ia/`

The 11 JSON files committed under `.cache_ia/` carry `"extraction_source": "seeded_replay_benchmark"` so the full pipeline runs deterministically without external credentials or costs. Running `python backend/scripts/run_live_extraction.py` with a valid `GEMINI_API_KEY` replaces them with live Gemini extractions (`"extraction_source": "live_gemini"`).

## 7. Production Evolution Path

1. **Ingest:** Microsoft Graph webhook -> durable queue -> `message_id` + attachment `SHA-256` deduplication -> intent triage (claim vs. inquiry vs. spam).
2. **Human Review:** Adaptive Cards in Microsoft Teams exposing client, reference, exact EUR amount, literal evidence, recommendation rationale, and `Approve` / `Reject` / `Hold` actions.
3. **Persistence & BI:** Migrate SQLite tables to SQL Server / PostgreSQL, expose a fact table at claim-line grain to Power BI, and connect approved actions to the ERP via idempotent keys.
