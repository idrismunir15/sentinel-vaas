"""Runtime configuration for Sentinel VAAS."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass(slots=True)
class Settings:
    """Service settings loaded from environment variables."""

    app_name: str = "Sentinel VAAS"
    app_version: str = "0.1.0"
    api_prefix: str = "/api/v1"
    database_path: str = field(
        default_factory=lambda: os.getenv("SENTINEL_DB_PATH", "sentinel_vaas.db")
    )
    host: str = field(default_factory=lambda: os.getenv("SENTINEL_HOST", "0.0.0.0"))
    port: int = field(default_factory=lambda: int(os.getenv("SENTINEL_PORT", "8000")))

    # Predictive & tracking tuning defaults
    prediction_horizons_s: tuple[float, ...] = (3.0, 5.0, 8.0)
    track_ttl_seconds: float = field(
        default_factory=lambda: float(os.getenv("SENTINEL_TRACK_TTL_S", "4.0"))
    )
    alert_cooldown_seconds: float = field(
        default_factory=lambda: float(os.getenv("SENTINEL_ALERT_COOLDOWN_S", "8.0"))
    )
    loiter_threshold_seconds: float = field(
        default_factory=lambda: float(os.getenv("SENTINEL_LOITER_THRESHOLD_S", "10.0"))
    )
    high_speed_threshold: float = field(
        default_factory=lambda: float(os.getenv("SENTINEL_HIGH_SPEED_THRESHOLD", "0.18"))
    )
    convergence_distance: float = field(
        default_factory=lambda: float(os.getenv("SENTINEL_CONVERGENCE_DISTANCE", "0.14"))
    )
    convergence_min_tracks: int = field(
        default_factory=lambda: int(os.getenv("SENTINEL_CONVERGENCE_MIN_TRACKS", "3"))
    )
    webhook_timeout_seconds: float = field(
        default_factory=lambda: float(os.getenv("SENTINEL_WEBHOOK_TIMEOUT_S", "5.0"))
    )
    auto_seed_demo: bool = field(
        default_factory=lambda: os.getenv("SENTINEL_AUTO_SEED_DEMO", "true").lower()
        in {"1", "true", "yes"}
    )


settings = Settings()
