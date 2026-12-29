from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Settings:
    app_name: str = "Meridian Reconcile — Backoffice & Audit API"
    app_version: str = "1.0.0"
    repo_root: Path = REPO_ROOT
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("DATA_DIR", REPO_ROOT / "data")))
    erp_dir: Path = field(default_factory=lambda: Path(os.getenv("ERP_DIR", REPO_ROOT / "data" / "erp")))
    claims_dir: Path = field(default_factory=lambda: Path(os.getenv("CLAIMS_DIR", REPO_ROOT / "data" / "claims")))
    cache_dir: Path = field(default_factory=lambda: Path(os.getenv("CACHE_DIR", REPO_ROOT / ".cache_ia")))
    runtime_dir: Path = field(default_factory=lambda: Path(os.getenv("RUNTIME_DIR", BACKEND_ROOT / "runtime")))
    uploads_dir: Path = field(default_factory=lambda: Path(os.getenv("UPLOADS_DIR", BACKEND_ROOT / "runtime" / "uploads")))
    db_path: Path = field(default_factory=lambda: Path(os.getenv("SQLITE_DB_PATH", BACKEND_ROOT / "runtime" / "meridian.db")))
    gemini_api_key: str = field(default_factory=lambda: os.getenv("GEMINI_API_KEY", "").strip())
    gemini_model: str = field(default_factory=lambda: os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip())
    max_upload_bytes: int = 10 * 1024 * 1024  # 10 MB
    allowed_extensions: tuple[str, ...] = (".pdf", ".xlsx", ".eml", ".txt")
    cors_origins: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            origin.strip()
            for origin in os.getenv(
                "CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"
            ).split(",")
            if origin.strip()
        )
    )

    @property
    def llm_mode(self) -> str:
        return "live_with_cache" if self.gemini_api_key else "replay_only"

    def ensure_directories(self) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)


def get_settings() -> Settings:
    return Settings()
