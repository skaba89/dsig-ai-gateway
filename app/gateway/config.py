"""Runtime configuration, read once from the environment.

Every limit that protects the CPU-only VPS lives here so that it can be
tuned without a code change. Defaults are the qualified "Ultra-Lite" profile.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _int(name: str, default: int) -> int:
    raw = os.getenv(name)
    return default if raw in (None, "") else int(raw)


def _float(name: str, default: float) -> float:
    raw = os.getenv(name)
    return default if raw in (None, "") else float(raw)


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw in (None, ""):
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _secret(name: str) -> str | None:
    """Read NAME, or the file named by NAME_FILE (Docker secrets style)."""
    path = os.getenv(f"{name}_FILE")
    if path:
        return Path(path).read_text("utf-8").strip() or None
    return os.getenv(name) or None


@dataclass(frozen=True)
class Settings:
    ollama_url: str = "http://ollama:11434"
    model: str = "qwen3:0.6b"
    allowed_models: tuple[str, ...] = ("qwen3:0.6b",)
    keys_file: Path = Path("/run/dsig/keys.json")
    num_ctx: int = 2048
    max_tokens_cap: int = 256
    request_timeout_s: float = 180.0
    # Minimum seconds between two inference calls from the same credential.
    min_interval_s: float = 5.0
    # One inference at a time on the CPU VPS; at most this many callers wait.
    max_waiters: int = 4
    max_wait_s: float = 30.0
    body_limit_bytes: int = 32_768
    expose_openapi: bool = False
    database_url: str | None = None
    redis_url: str | None = None
    # V06 : modele d'embedding local (vide = RAG desactive).
    embed_model: str | None = None
    embed_dimensions: int = 1024
    embed_ollama_name: str | None = None
    # V12 : quotas stricts (exigent Valkey). Désactivés = comportement antérieur.
    quotas_enabled: bool = False
    plans_file: Path | None = None
    # V11 : registre des modèles (défaut : fichier embarqué) et réserve hôte
    # conservée pour les SaaS DSIG avant de charger un modèle.
    models_file: Path | None = None
    host_reserve_mib: int = 1024

    @classmethod
    def from_env(cls) -> Settings:
        model = os.getenv("AI_MODEL", cls.model)
        allowed = tuple(
            m.strip() for m in os.getenv("AI_ALLOWED_MODELS", model).split(",") if m.strip()
        )
        if model not in allowed:
            raise ValueError(f"AI_MODEL {model!r} is not in AI_ALLOWED_MODELS")
        return cls(
            ollama_url=os.getenv("OLLAMA_URL", cls.ollama_url).rstrip("/"),
            model=model,
            allowed_models=allowed,
            keys_file=Path(os.getenv("DSIG_KEYS_FILE", str(cls.keys_file))),
            num_ctx=_int("AI_NUM_CTX", cls.num_ctx),
            max_tokens_cap=_int("AI_MAX_TOKENS_CAP", cls.max_tokens_cap),
            request_timeout_s=_float("AI_TIMEOUT_S", cls.request_timeout_s),
            min_interval_s=_float("RATE_MIN_INTERVAL_S", cls.min_interval_s),
            max_waiters=_int("INFERENCE_MAX_WAITERS", cls.max_waiters),
            max_wait_s=_float("INFERENCE_MAX_WAIT_S", cls.max_wait_s),
            body_limit_bytes=_int("BODY_LIMIT_BYTES", cls.body_limit_bytes),
            expose_openapi=_bool("EXPOSE_OPENAPI", cls.expose_openapi),
            database_url=_secret("DATABASE_URL"),
            redis_url=os.getenv("REDIS_URL") or None,
            embed_model=os.getenv("EMBED_MODEL") or None,
            embed_dimensions=_int("EMBED_DIMENSIONS", cls.embed_dimensions),
            embed_ollama_name=os.getenv("EMBED_OLLAMA_NAME") or None,
            quotas_enabled=_bool("QUOTAS_ENABLED", cls.quotas_enabled),
            plans_file=Path(os.environ["PLANS_FILE"]) if os.getenv("PLANS_FILE") else None,
            models_file=Path(os.environ["MODELS_FILE"]) if os.getenv("MODELS_FILE") else None,
            host_reserve_mib=_int("HOST_RESERVE_MIB", cls.host_reserve_mib),
        )
