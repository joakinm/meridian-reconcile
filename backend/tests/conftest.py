from __future__ import annotations

from pathlib import Path

import pytest

import app.main as main_mod


@pytest.fixture(autouse=True)
def _isolate_default_fastapi_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """BUG-27: Ensure any test using global `app.main.app` uses an isolated tmp_path
    and never creates or mutates `backend/runtime/meridian.db`.
    """
    isolated_rt = tmp_path / "default_app_runtime"
    isolated_uploads = isolated_rt / "uploads"
    isolated_db = isolated_rt / "isolated_meridian.db"

    monkeypatch.setenv("RUNTIME_DIR", str(isolated_rt))
    monkeypatch.setenv("UPLOADS_DIR", str(isolated_uploads))
    monkeypatch.setenv("SQLITE_DB_PATH", str(isolated_db))
    monkeypatch.setenv("GEMINI_API_KEY", "")

    main_mod.app.state.settings = None
    main_mod.app.state.service = None
    yield
    main_mod.app.state.settings = None
    main_mod.app.state.service = None
