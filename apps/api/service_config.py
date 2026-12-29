"""API 服務設定載入：門檻一律由設定檔提供。"""

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent / "config" / "service.toml"


@dataclass(frozen=True)
class IngestConfig:
    max_upload_bytes: int
    upload_timeout_s: float


@dataclass(frozen=True)
class DatabaseConfig:
    max_connections: int
    statement_timeout_s: int
    lock_timeout_s: int


@dataclass(frozen=True)
class StationsConfig:
    heartbeat_stale_after_s: int


@dataclass(frozen=True)
class DashboardConfig:
    trend_window_h: int


@dataclass(frozen=True)
class ServiceConfig:
    ingest: IngestConfig
    stations: StationsConfig
    dashboard: DashboardConfig
    database: DatabaseConfig


def load_service_config(path: Path = DEFAULT_CONFIG_PATH) -> ServiceConfig:
    with path.open("rb") as handle:
        document = tomllib.load(handle)
    # 缺少或多出區段、鍵值都會由函式簽章與 dataclass 建構子報錯
    return _service_config(**document)


def _service_config(
    ingest: dict[str, Any],
    stations: dict[str, Any],
    dashboard: dict[str, Any],
    database: dict[str, Any],
) -> ServiceConfig:
    return ServiceConfig(
        ingest=IngestConfig(**ingest),
        stations=StationsConfig(**stations),
        dashboard=DashboardConfig(**dashboard),
        database=DatabaseConfig(**database),
    )
