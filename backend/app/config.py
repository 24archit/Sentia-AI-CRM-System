from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BACKEND_DIR / ".env")  # LiteLLM reads provider keys from the environment
DEV_SECRET = "dev-only-secret-change-me-dev-only-secret"  # noqa: S105  refused in production

# Open-weight models used when only OPENROUTER_API_KEY is set, with the most we agree to pay
# per million tokens (input, output) in USD. OpenRouter picks the cheapest host under the cap.
OPEN_MODELS = {
    "openrouter/deepseek/deepseek-v4.1-flash-1214": (0.15, 0.60),  # MIT
    "openrouter/qwen/qwen4-35b-a3b": (0.06, 0.36),  # Apache-2.0, also reads images
    "openrouter/z-ai/glm-5.3-flash": (0.15, 0.50),
}

# Used when only GOOGLE_API_KEY is set: Gemma 4, open weights (Apache-2.0), reads images. Google
# serves it free of charge with daily limits, and may use what is sent to improve its products.
FREE_MODELS = ("gemma-4-31b-it", "gemma-4-26b-a4b-it")
GOOGLE_NAMES = ("gemini", "gemma-4")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    env: str = "development"  # development | test | production
    database_url: str = f"sqlite+aiosqlite:///{(BACKEND_DIR / 'data' / 'sentia.db').as_posix()}"
    db_pool_size: int = 10
    db_max_overflow: int = 10  # small hosted databases allow few connections
    jwt_secret: str = DEV_SECRET
    access_token_minutes: int = 30
    refresh_token_days: int = 30
    allowed_origins: str = "http://localhost:5173,https://localhost,capacitor://localhost"
    app_url: str = "http://localhost:5173"
    # Only turn on when a proxy you control sets X-Forwarded-For.
    trust_proxy: bool = False

    # Run the job worker inside the API process. Convenient for one small server;
    # turn off and run `python -m app.worker` separately when scaling out.
    embedded_worker: bool = True
    worker_concurrency: int = 4

    # Setting only this key selects OPEN_MODELS above for every job.
    openrouter_api_key: str = ""
    # Or name any model ADK can drive: "gemini-..." natively, or a LiteLLM name such as
    # "ollama_chat/qwen3:4b" or "hosted_vllm/..." for models on your own machine.
    llm_model: str = ""
    llm_fast_model: str = ""  # triage and short messages; defaults to llm_model
    llm_fallback_model: str = ""  # used when the provider above is down or out of quota
    google_api_key: str = ""  # on its own, selects FREE_MODELS above
    # USD per 1M tokens as {"model": [input, output]}; unlisted models count as 0.
    llm_prices: dict[str, tuple[float, float]] = {}
    llm_timeout_seconds: int = 120
    llm_max_calls_per_turn: int = 12
    llm_max_output_tokens: int = 6000
    # Ollama silently cuts prompts longer than its default of 4096 tokens.
    ollama_context: int = 16384
    default_monthly_token_limit: int = 2_000_000

    qdrant_url: str = ""
    qdrant_api_key: str = ""
    qdrant_path: str = str(BACKEND_DIR / "data" / "qdrant")
    qdrant_collection: str = "sentia_v2"
    embedder: str = "e5"  # e5 | hash (hash is for tests only)
    model_cache_dir: str = str(BACKEND_DIR / "data" / "models")
    # Reads the best candidates again, much more carefully (BAAI/bge-reranker-v2-m3, open
    # weights, CPU). Off saves about 1 GB of memory and a second per search.
    reranker: bool = True
    rerank_candidates: int = 15
    # Run the reranker on an NVIDIA GPU. Needs requirements-gpu.txt instead of onnxruntime.
    gpu: bool = False
    # Scores under these mean "our documents do not cover this". The first is a reranker
    # score; the second is a cosine, used when the reranker is off or busy.
    # Measured with `python -m evals.retrieval`.
    rerank_threshold: float = -8.0
    weak_match_threshold: float = 0.815

    max_upload_mb: int = Field(default=25, ge=1, le=200)
    max_pdf_pages: int = 500
    ocr_languages: str = "en,devanagari"
    # Pages the free local OCR is unsure about go to this vision model, up to a limit.
    ocr_model: str = ""
    ocr_min_confidence: float = 0.88
    ocr_max_model_pages: int = 30

    @field_validator("database_url")
    @classmethod
    def _hosted_address(cls, url: str) -> str:
        """Accept the address exactly as hosts such as Supabase show it."""
        for start in ("postgres://", "postgresql://"):
            if url.startswith(start):
                url = "postgresql+asyncpg://" + url.removeprefix(start)
        return url.replace("sslmode=", "ssl=")

    @model_validator(mode="after")
    def _open_model_defaults(self):
        if self.openrouter_api_key and not self.llm_model:
            main, fast, fallback = OPEN_MODELS
            self.llm_model = main
            self.llm_fast_model = self.llm_fast_model or fast
            self.llm_fallback_model = self.llm_fallback_model or fallback
            self.ocr_model = self.ocr_model or fast
        elif self.google_api_key and not self.llm_model:
            # Limits are counted per model, so the second also takes over when the first runs out.
            self.llm_model, second = FREE_MODELS
            self.llm_fast_model = self.llm_fast_model or second
            self.llm_fallback_model = self.llm_fallback_model or second
            self.ocr_model = self.ocr_model or second
        return self

    @model_validator(mode="after")
    def _refuse_unsafe_production(self):
        if self.env == "production":
            if self.jwt_secret == DEV_SECRET or len(self.jwt_secret) < 32:
                raise ValueError("JWT_SECRET must be set to 32+ random characters in production")
            if self.database_url.startswith("sqlite"):
                raise ValueError("Use PostgreSQL (postgresql+asyncpg://...) in production")
            if not self.qdrant_url:
                raise ValueError("QDRANT_URL is required in production")
            if self.embedder == "hash":
                raise ValueError("EMBEDDER=hash is for tests only")
        return self

    @property
    def origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    def price(self, model: str) -> tuple[float, float]:
        return self.llm_prices.get(model) or OPEN_MODELS.get(model, (0.0, 0.0))

    @property
    def ai_enabled(self) -> bool:
        if not self.llm_model:
            return False
        names = (self.llm_model, self.llm_fast_model, self.llm_fallback_model)
        return bool(self.google_api_key) or not any(n.startswith(GOOGLE_NAMES) for n in names)


@lru_cache
def get_settings() -> Settings:
    return Settings()
