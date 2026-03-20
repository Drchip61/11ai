from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]


@dataclass(slots=True)
class Settings:
    port: int = 3000
    database_path: str = "apps/server/.data/mio.sqlite"
    host: str = "0.0.0.0"
    default_persona: str = "mio"
    prompt_version: str = "mio-v1"
    speaker_provider: str = "stub"
    speaker_model: str = "mio-speaker-stub"
    small_model_provider: str = "stub"
    small_model: str = "mio-small-stub"
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    openai_base_url: str | None = None
    embedding_provider: str = "hashing"
    embedding_model: str = "BAAI/bge-small-zh-v1.5"
    vector_store_backend: str = "chroma"
    chroma_persist_directory: str = "apps/server/.data/chroma"
    prompts_directory: str = "apps/server/mio_server/assets/prompts"
    personas_directory: str = "apps/server/mio_server/assets/personas"
    memory_retrieval_mode: str = "weighted"
    retrieval_limit: int = 8
    retrieval_quota_summary: int = 2
    retrieval_quota_episodic: int = 2
    retrieval_quota_relationship: int = 2
    retrieval_quota_viewer: int = 2
    retrieval_quota_stance: int = 2
    style_bank_top_k: int = 2
    use_live_models: bool = False
    translator_enabled: bool = False
    translator_model: str = "Qwen/Qwen3-8B"
    translator_base_url: str = "http://localhost:8000/v1"
    translator_target_language: str = "Japanese"


def get_settings() -> Settings:
    return Settings(
        port=int(os.getenv("PORT", "3000")),
        database_path=os.getenv("MIO_DATABASE_PATH", "apps/server/.data/mio.sqlite"),
        host=os.getenv("HOST", "0.0.0.0"),
        default_persona=os.getenv("MIO_DEFAULT_PERSONA", "mio"),
        prompt_version=os.getenv("MIO_PROMPT_VERSION", "mio-v1"),
        speaker_provider=os.getenv("MIO_SPEAKER_PROVIDER", "stub"),
        speaker_model=os.getenv("MIO_SPEAKER_MODEL", "mio-speaker-stub"),
        small_model_provider=os.getenv("MIO_SMALL_MODEL_PROVIDER", "stub"),
        small_model=os.getenv("MIO_SMALL_MODEL", "mio-small-stub"),
        openai_api_key=os.getenv("OPENAI_API_KEY"),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY"),
        openai_base_url=os.getenv("OPENAI_BASE_URL"),
        embedding_provider=os.getenv("MIO_EMBEDDING_PROVIDER", "hashing"),
        embedding_model=os.getenv("MIO_EMBEDDING_MODEL", "BAAI/bge-small-zh-v1.5"),
        vector_store_backend=os.getenv("MIO_VECTOR_BACKEND", "chroma"),
        chroma_persist_directory=os.getenv("MIO_CHROMA_PATH", "apps/server/.data/chroma"),
        prompts_directory=os.getenv("MIO_PROMPTS_PATH", "apps/server/mio_server/assets/prompts"),
        personas_directory=os.getenv("MIO_PERSONAS_PATH", "apps/server/mio_server/assets/personas"),
        memory_retrieval_mode=os.getenv("MIO_MEMORY_RETRIEVAL_MODE", "weighted"),
        retrieval_limit=int(os.getenv("MIO_RETRIEVAL_LIMIT", "8")),
        retrieval_quota_summary=int(os.getenv("MIO_RETRIEVAL_QUOTA_SUMMARY", "2")),
        retrieval_quota_episodic=int(os.getenv("MIO_RETRIEVAL_QUOTA_EPISODIC", "2")),
        retrieval_quota_relationship=int(os.getenv("MIO_RETRIEVAL_QUOTA_RELATIONSHIP", "2")),
        retrieval_quota_viewer=int(os.getenv("MIO_RETRIEVAL_QUOTA_VIEWER", "2")),
        retrieval_quota_stance=int(os.getenv("MIO_RETRIEVAL_QUOTA_STANCE", "2")),
        style_bank_top_k=int(os.getenv("MIO_STYLE_BANK_TOP_K", "2")),
        use_live_models=os.getenv("MIO_USE_LIVE_MODELS", "0") in {"1", "true", "TRUE"},
        translator_enabled=os.getenv("MIO_TRANSLATOR_ENABLED", "0") in {"1", "true", "TRUE"},
        translator_model=os.getenv("MIO_TRANSLATOR_MODEL", "Qwen/Qwen3-8B"),
        translator_base_url=os.getenv("MIO_TRANSLATOR_BASE_URL", "http://localhost:8000/v1"),
        translator_target_language=os.getenv("MIO_TRANSLATOR_TARGET_LANGUAGE", "Japanese"),
    )


def resolve_database_path(path_value: str) -> Path:
    if path_value == ":memory:":
        return Path(":memory:")
    path = Path(path_value)
    if path.is_absolute():
        return path
    return REPO_ROOT / path


def resolve_runtime_path(path_value: str) -> Path:
    path = Path(path_value)
    if path.is_absolute():
        return path
    return REPO_ROOT / path


def is_memory_database_path(path_value: str) -> bool:
    return str(path_value) == ":memory:"
