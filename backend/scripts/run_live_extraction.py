"""Optional CLI to refresh .cache_ia/ with live Gemini API extractions (~EUR 0.03).

Usage:
    GEMINI_API_KEY=your_key python backend/scripts/run_live_extraction.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import get_settings
from app.extractor import extract_claim_document


def main() -> None:
    settings = get_settings()
    if not settings.gemini_api_key:
        raise SystemExit("ERROR: GEMINI_API_KEY is required in environment or .env")

    files = sorted(
        p for p in settings.claims_dir.iterdir()
        if p.is_file() and p.suffix.lower() in settings.allowed_extensions
    )
    print(f"Running live extraction using model '{settings.gemini_model}' on {len(files)} files...")
    for path in files:
        extraction, _ = extract_claim_document(settings, path, force_live=True)
        print(f"  [CACHED] {path.name} -> {len(extraction.lines)} line(s) ({extraction.file_sha256[:12]}...)")
    print("Done. Commit .cache_ia/ (never commit .env).")


if __name__ == "__main__":
    main()
