"""Configuración central. Todo se lee de variables de entorno; ninguna clave se escribe en el código."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass(frozen=True)
class Settings:
    database_url: str = _env("DATABASE_URL", f"sqlite:///{BASE_DIR / 'data' / 'nba_props.db'}")
    raw_cache_dir: Path = Path(_env("RAW_CACHE_DIR", str(BASE_DIR / "data" / "raw")))
    # Número de simulaciones Monte Carlo por jugador y partido (mínimo exigido: 50 000).
    n_sims: int = int(_env("N_SIMS", "50000"))
    min_probability: float = float(_env("MIN_PROBABILITY", "0.60"))
    # Tope de probabilidad publicada: nunca se muestra 100 %.
    max_probability: float = float(_env("MAX_PROBABILITY", "0.99"))
    min_games_sample: int = int(_env("MIN_GAMES_SAMPLE", "8"))
    min_projected_minutes: float = float(_env("MIN_PROJECTED_MINUTES", "14"))
    admin_token: str = _env("ADMIN_TOKEN", "")
    http_timeout: float = float(_env("HTTP_TIMEOUT", "20"))
    http_concurrency: int = int(_env("HTTP_CONCURRENCY", "6"))
    timezone: str = _env("APP_TIMEZONE", "America/New_York")
    cors_origins: list[str] = field(
        default_factory=lambda: _env("CORS_ORIGINS", "http://localhost:3000").split(",")
    )
    random_seed: int = int(_env("RANDOM_SEED", "20261216"))


settings = Settings()
settings.raw_cache_dir.mkdir(parents=True, exist_ok=True)
(BASE_DIR / "data").mkdir(parents=True, exist_ok=True)
