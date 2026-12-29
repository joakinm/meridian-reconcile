# SHA-256 Extraction Cache

Each JSON file in this folder is keyed by the exact `SHA-256` digest of a source claim document in `data/claims/`.

- **Zero-key replay mode:** Allows reviewers and automated tests to execute the full deterministic reconciliation engine, HITL queue, rule mutations, and Entra ID-style audit logs at zero LLM cost and with zero API key setup.
- **Provenance:** Initial seed entries carry `"extraction_source": "seeded_replay_benchmark"`. Running `python backend/scripts/run_live_extraction.py` with a valid `GEMINI_API_KEY` replaces them with live Gemini responses (`"extraction_source": "live_gemini"`).
- **Never commit `.env` or API keys.**
