"""Runtime configuration. Only app-specific environment variables are read.

Deliberately NOT read: OPENROUTER_API_KEY, OPENAI_API_KEY, ANTHROPIC_AUTH_TOKEN, launcher settings.
Admin-screen values (provider, models, DPAPI-encrypted keys) override these at runtime — see runtime.py.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent

PROVIDERS = ("openai", "openrouter")
DEFAULT_PROVIDER = "openai"
# OpenAI direct (Responses API). Models confirmed in developers.openai.com model pages (2026-12).
DEFAULT_OPENAI_MEMO_MODEL = "gpt-5.4-mini"
DEFAULT_OPENAI_RECOMMEND_MODEL = "gpt-6.1-terra"
OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"
OPENAI_MODELS_URL = "https://api.openai.com/v1/models"
# OpenRouter (kept). Env names KKUDEOK_AI_MODEL / KKUDEOK_RECOMMEND_MODEL keep their old OpenRouter meaning.
DEFAULT_MEMO_MODEL = "anthropic/claude-haiku-5.5"
DEFAULT_RECOMMEND_MODEL = "anthropic/claude-sonnet-5.5"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"


def _load_dotenv(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


ALLOWED_KEYS = {
    "KKUDEOK_OPENROUTER_API_KEY", "KKUDEOK_AI_MODEL", "KKUDEOK_RECOMMEND_MODEL", "PUBLIC_DATA_API_KEY",
    "KKUDEOK_DEMO_MODE", "KKUDEOK_AI_ENABLED", "KKUDEOK_DATA_DIR", "KKUDEOK_HOST", "KKUDEOK_PORT",
}


@dataclass
class Settings:
    openrouter_key: str = ""
    # Active models (derived from provider + per-provider models unless given explicitly)
    memo_model: str = ""
    recommend_model: str = ""
    public_data_key: str = ""
    ai_provider: str = DEFAULT_PROVIDER
    openai_key: str = ""  # only ever set from the DPAPI secret store (admin screen); no env var
    openai_memo_model: str = DEFAULT_OPENAI_MEMO_MODEL
    openai_recommend_model: str = DEFAULT_OPENAI_RECOMMEND_MODEL
    openrouter_memo_model: str = DEFAULT_MEMO_MODEL
    openrouter_recommend_model: str = DEFAULT_RECOMMEND_MODEL
    public_daily_limit: int = 10000  # per API per KST day (data.go.kr development account default)
    demo_mode: bool = True
    ai_enabled: bool = True
    data_dir: Path = field(default_factory=lambda: BACKEND_DIR / "data")
    db_path: Path | None = None
    evidence_ttl_seconds: int = 30 * 60
    rec_cache_seconds: int = 15 * 60
    public_cache_seconds: int = 15 * 60
    batch_size: int = 60
    session_hours: int = 12
    session_idle_minutes: int = 180
    login_max_failures: int = 5
    login_lock_minutes: int = 5
    max_concurrent_uploads: int = 4
    ai_timeout_seconds: float = 60.0

    def __post_init__(self):
        if self.ai_provider not in PROVIDERS:
            self.ai_provider = DEFAULT_PROVIDER
        if self.memo_model:
            setattr(self, f"{self.ai_provider}_memo_model", self.memo_model)
        if self.recommend_model:
            setattr(self, f"{self.ai_provider}_recommend_model", self.recommend_model)
        self.apply_provider()

    def apply_provider(self) -> None:
        """Refresh the active model fields from the selected provider (used after runtime setting changes)."""
        self.memo_model = getattr(self, f"{self.ai_provider}_memo_model")
        self.recommend_model = getattr(self, f"{self.ai_provider}_recommend_model")

    @property
    def database(self) -> Path:
        return self.db_path or (self.data_dir / "kkudeok.db")

    @classmethod
    def from_env(cls) -> "Settings":
        file_vals = {k: v for k, v in _load_dotenv(BACKEND_DIR / ".env").items() if k in ALLOWED_KEYS}

        def get(k: str, default: str = "") -> str:
            v = os.environ.get(k)
            if v is None or v == "":
                v = file_vals.get(k, default)
            return v

        data_dir = get("KKUDEOK_DATA_DIR")
        return cls(
            openrouter_key=get("KKUDEOK_OPENROUTER_API_KEY"),
            openrouter_memo_model=get("KKUDEOK_AI_MODEL", DEFAULT_MEMO_MODEL) or DEFAULT_MEMO_MODEL,
            openrouter_recommend_model=get("KKUDEOK_RECOMMEND_MODEL", DEFAULT_RECOMMEND_MODEL) or DEFAULT_RECOMMEND_MODEL,
            public_data_key=get("PUBLIC_DATA_API_KEY"),
            demo_mode=get("KKUDEOK_DEMO_MODE", "1") != "0",
            ai_enabled=get("KKUDEOK_AI_ENABLED", "1") != "0",
            data_dir=Path(data_dir) if data_dir else BACKEND_DIR / "data",
        )
