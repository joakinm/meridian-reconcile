# Meridian Reconcile — Deterministic Post-Delivery Claims & Audit Console

An enterprise-style B2B claims reconciliation platform built with **Spec-Driven Development (SDD)**, **FastAPI + Python `Decimal`**, a **SHA-256 AI extraction cache**, and a **Microsoft Entra ID-inspired React + TypeScript governance console**.

Runs end-to-end out of the box in **zero-key replay mode** (no API key or Docker required), with optional live **Gemini API** extraction for new uploads.

```text
  PDF / XLSX / EML / TXT
            │
            ▼
  ┌─────────────────────────┐     SHA-256 Guard (INV-02)
  │   Ingest & File Hash    ├──── Duplicate? ──► BLOCKED audit event
  └───────────┬─────────────┘
              ▼
  ┌─────────────────────────┐     Replay: .cache_ia/<sha256>.json (0 tokens)
  │   AI Extraction Layer   ├──── Miss + GEMINI_API_KEY ──► Live Gemini
  └───────────┬─────────────┘     (Typed JSON + literal evidence only)
              ▼
  ┌─────────────────────────┐     Pure Python Decimal (ROUND_HALF_UP)
  │  Deterministic Engine   ├──── Window, tolerance, tariffs, packaged cases,
  └───────────┬─────────────┘     cross-channel dedup, fuzzy DN, negative balance
              │
     ┌────────┴─────────┬──────────────────┐
     ▼                  ▼                  ▼
AUTO_APPROVED     AUTO_REJECTED       HUMAN_REVIEW (HITL Queue)
  (3 lines)         (5 lines)         APPROVE / REJECT / HOLD (tail)
     │                  │                  │
     └──────────────────┴──────────────────┘
                        ▼
        SQLite (WAL) · Immutable Audit Logs · Risk Patterns (PAT-01 / PAT-02)
```

---

## Key Highlights

- **Strict AI / Math Separation (`INV-01`):** The LLM only reads unstructured claim documents and returns typed JSON with literal quotes. All monetary math, rounding (`Decimal`, `ROUND_HALF_UP`), tariff lookups, date windows, and escalation decisions run deterministically in Python.
- **Zero-Key Replay + Opt-In Live Mode:** All 11 seed files are pre-indexed by exact `SHA-256` inside `.cache_ia/` so recruiters, CI pipelines, and automated tests verify every rule at zero cost. Setting `GEMINI_API_KEY` enables live extraction for unseen uploads.
- **Backoffice Rule Governance (`INV-10`):** Edit global thresholds or per-client contracts (`shrinkage_tolerance_pct`, `max_claim_days`, `accepts_credit_note`, `auto_approval_limit_eur`) from the UI. Every mutation logs a `RULE_UPDATED` audit diff (`before`/`after`) and allows instant **0-token re-evaluation** over cached extractions.
- **HITL Exception Queue (`INV-11`):** Supports `APPROVE` (with fuzzy delivery-note override for typos like `DN-900170 -> DN-900107`), `REJECT` (note required), and `HOLD` (note required, rotates ticket to queue tail).
- **Microsoft Entra ID-Style Telemetry:**
  - **Audit Logs** filterable by `actor_type`, `status`, and `correlation_id` with a 3-tab right-side flyout drawer (**Financial Summary**, **Literal Evidence**, **Raw JSON**, `Escape` to close).
  - **Risk & Pattern Detections** (`INV-12`) computed dynamically from SQLite records.

---

## Benchmark Dataset (`data/`)

Fictional cold-chain distributor **Meridian Fresh Supply** — 4 ERP CSV masters (`data/erp/`), 11 heterogeneous claim documents (`data/claims/`: 4 `.xlsx`, 3 `.eml`, 2 `.pdf`, 2 `.txt`), and 13 evaluable lines verified against `data/expected_ground_truth.json`:

| Metric | Value |
| --- | --- |
| Claim documents / Evaluable lines | 11 files / 13 lines |
| Autonomous resolution rate | **61.54%** (3 `AUTO_APPROVED`, 5 `AUTO_REJECTED`) |
| Human review (`HUMAN_REVIEW`) | **38.46%** (5 lines) |
| Auto-approved exposure | **249.60 EUR** |
| Pending HITL exposure | **1,564.50 EUR** |
| Underbilled negative balance detected | **-120.00 EUR** (escalated to Commercial) |
| Cache hit rate (replay mode) | **100.0%** (0 LLM calls) |

**Embedded risk patterns surfaced automatically:**
- **`PAT-01` (`HIGH` — `CARRIER_HUB_ANOMALY`):** `COLDEXPRESS + VALENCIA` concentrates **5 of 11** claimed deliveries (**45.45%**), including 1 severe shortage (`33.33%`, `1,400.00 EUR` on `DN-900101`) and `1,514.00 EUR` total positive exposure.
- **`PAT-02` (`MEDIUM` — `THRESHOLD_PROBING`):** `CLI-104 (Atlantic Retail Group)` submits repeated shrinkage claims clustering at `0.95%` / `0.947%`, systematically just under its `1.0%` contractual tolerance.

---

## Quickstart (Zero API Key Required)

### Prerequisites
- Python 3.11+
- Node.js 20+ and npm

### Windows PowerShell

```powershell
# 1. Backend setup & verification
python -m venv backend\.venv
.\backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\backend\.venv\Scripts\python.exe -m pytest backend\tests\test_reconciliation.py

# 2. Start FastAPI (Terminal 1) — Swagger at http://127.0.0.1:8000/docs
.\backend\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --reload --port 8000

# 3. Start React + Vite (Terminal 2) — App at http://localhost:5173
Set-Location frontend
npm install
npm run typecheck
npm run build
npm run dev
```

### macOS / Linux

```bash
python3 -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements.txt
backend/.venv/bin/pytest backend/tests/test_reconciliation.py

# Terminal 1
backend/.venv/bin/uvicorn app.main:app --app-dir backend --reload --port 8000

# Terminal 2
cd frontend && npm install && npm run typecheck && npm run build && npm run dev
```

### Guided 2-Minute Demo Walkthrough
1. **Overview:** Click **Process 11 Seed Files (0 Tokens)** to verify `61.54%` autonomy, `€249.60` auto-approved, `€1,564.50` pending HITL, and `-€120.00` underbilled.
2. **Risk Detections:** Inspect `PAT-01` and `PAT-02` and jump directly into linked delivery notes.
3. **Claims & Ingest:** Re-upload `data/claims/CLM-01_southpeak_missing_pallet.pdf` to trigger the red `SHA-256` duplicate block (`INV-02`).
4. **HITL Queue:** Enter a note on `CLM-01` and click **Hold (Move to Tail)** to confirm queue rotation and `HITL_HOLD` auditing.
5. **Client Rules:** Lower `CLI-101` auto-approval limit from `300.00` to `100.00`, click **Save**, then **Re-evaluate Batch (0 LLM Tokens)** to watch `CLM-03` (`150.00 EUR`) flip from `AUTO_APPROVED` to `HUMAN_REVIEW`.

---

## Automated Verification & CI

- **Backend unit & BDD suite (`pytest`):** Validates all 13 golden cases, KPIs, upload guardrails, rule mutation diffing, HITL state transitions, and risk pattern detection.
  ```bash
  pytest backend/tests/test_reconciliation.py
  ```
- **End-to-End browser suite (`Playwright`):** Spawns an isolated temporary SQLite DB (`e2e/.tmp/`) and runs the real FastAPI + Vite stack against BDD scenarios and keyboard `Escape` drawer UX. *(Stop any local server using ports `8000` or `5173` first.)*
  ```bash
  cd e2e
  npm install
  npx playwright install chromium
  npm run test:e2e
  ```
- **GitHub Actions CI (`.github/workflows/ci.yml`):** Runs `pytest` on backend, strict `tsc --noEmit` + `vite build` on frontend, and headless Chromium Playwright E2E on every push and PR to `main`.

---

## Optional: Live Gemini Extraction Mode

1. Copy `.env.example` to `.env` and add your `GEMINI_API_KEY` (and set `GEMINI_MODEL` to any active model enabled on your account).
2. Restart FastAPI — the top bar badge switches from `REPLAY ONLY (0€)` to `LIVE + CACHE`.
3. Uploading any new uncached `.pdf`, `.xlsx`, `.eml`, or `.txt` invokes Gemini once and persists the result in `.cache_ia/` by `SHA-256`.
4. To refresh the 11 seed cache files with live API responses instead of `"seeded_replay_benchmark"`, run:
   ```bash
   python backend/scripts/run_live_extraction.py
   ```
   *(Never commit `.env` or API keys.)*

---

## Repository Structure

```text
meridian-reconcile/
├── .github/workflows/ci.yml        # Backend pytest + FE build + Playwright E2E
├── .cache_ia/                      # SHA-256 keyed extraction cache (zero-key replay)
├── data/
│   ├── erp/                        # 4 ERP master CSV tables
│   ├── claims/                     # 11 heterogeneous B2B claim files
│   └── expected_ground_truth.json  # Verified benchmark & hashes
├── docs/
│   ├── openapi.yaml                # OpenAPI 3.1 contract
│   └── RATIONALE.md                # Architectural trade-offs & scope cuts
├── openspec/specs/reconciliation/
│   └── spec.md                     # Domain invariants INV-01..INV-12 & BDD scenarios
├── backend/                        # FastAPI, SQLite (WAL), Decimal engine, pytest
├── frontend/                       # React 18, strict TS, Vite, Tailwind, Entra-style UI
├── e2e/                            # Playwright E2E tests & isolated launcher
└── .env.example                    # Optional Gemini API configuration
```

## Documentation & Governance

- [Domain Specification & Invariants (`openspec/specs/reconciliation/spec.md`)](openspec/specs/reconciliation/spec.md)
- [OpenAPI 3.1 Contract (`docs/openapi.yaml`)](docs/openapi.yaml)
- [Engineering Rationale & Scope Cuts (`docs/RATIONALE.md`)](docs/RATIONALE.md)

*Disclaimer: Meridian Fresh Supply and all client names, invoices, and delivery notes in this repository are synthetic benchmark data created strictly for portfolio demonstration.*
