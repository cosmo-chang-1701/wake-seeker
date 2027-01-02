"""AIS 執行期設定、路由器組裝與唯讀狀態／覆蓋網格快照產生函式。"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from types import MappingProxyType
from typing import Any, Literal

from api.ais_sources.barentswatch import BarentsWatchAdapter
from api.ais_sources.catalog import SOURCE_CATALOG, build_default_registry
from api.ais_sources.coverage import CoverageRegistry
from api.ais_sources.digitraffic import DigitrafficAdapter
from api.ais_sources.grid import DEFAULT_GRID_STEP_DEG, GlobalGrid
from api.ais_sources.http_client import DEFAULT_USER_AGENT, HttpTransport
from api.ais_sources.models import SourceAdapter
from api.ais_sources.open_waters import OpenWatersAdapter
from api.ais_sources.regions import NAMED_REGIONS, get_region
from api.ais_sources.router import AisSourceRouter, RouterConfig
from api.ais_sources.synthetic import SyntheticAdapter

# 真實 AIS-only 模式缺少 RF 偵測與站台心跳來源，此三類事件暫不可評估
UNAVAILABLE_LIVE_EVENT_TYPES: tuple[str, ...] = (
    "dark_target",
    "ais_gap",
    "station_degraded",
)
AVAILABLE_LIVE_EVENT_TYPES: tuple[str, ...] = ("implausible_jump",)
LIVE_UNAVAILABLE_NOTICE = (
    "真實 AIS 模式不含 RF 偵測與站台心跳來源，dark_target、ais_gap、station_degraded 暫不可用。"
)

_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off", ""})


@dataclass(frozen=True)
class AisRuntimeSettings:
    """執行期 AIS 來源模式與具名海域設定（預設為離線 synthetic 模式）。"""

    mode: Literal["synthetic", "live"] = "synthetic"
    region_id: str = "taiwan_strait"
    merge_mode: bool = False
    digitraffic_user: str = DEFAULT_USER_AGENT
    open_waters_user_agent: str = DEFAULT_USER_AGENT
    grid_step_deg: float = DEFAULT_GRID_STEP_DEG


@dataclass(frozen=True)
class AisRuntimeContext:
    """供 API 唯讀查詢端點共用的執行期上下文，啟動與 GET 皆不發出外部網路請求。"""

    settings: AisRuntimeSettings
    registry: CoverageRegistry
    grid: GlobalGrid
    router: AisSourceRouter
    configured_sources: Mapping[str, bool]


def _parse_bool(raw: str | None, field_name: str) -> bool:
    if raw is None:
        return False
    normalized = raw.strip().lower()
    if normalized in _TRUE_VALUES:
        return True
    if normalized in _FALSE_VALUES:
        return False
    raise ValueError(f"Invalid boolean value for {field_name}: {raw!r}")


def _parse_non_empty_or_default(raw: str | None, default: str) -> str:
    if raw is None:
        return default
    cleaned = raw.strip()
    return cleaned if cleaned else default


def load_runtime_settings(
    env: Mapping[str, str] | None = None,
) -> AisRuntimeSettings:
    """自環境變數載入並嚴格驗證 AIS 執行期設定。"""
    source_env = os.environ if env is None else env

    raw_mode = source_env.get("AIS_MODE", "synthetic").strip().lower()
    if raw_mode not in ("synthetic", "live"):
        raise ValueError(
            f"Invalid AIS_MODE: {raw_mode!r} (expected 'synthetic' or 'live')"
        )
    mode: Literal["synthetic", "live"] = "synthetic" if raw_mode == "synthetic" else "live"

    region_id = source_env.get("AIS_REGION", "taiwan_strait").strip()
    if region_id not in NAMED_REGIONS:
        raise ValueError(f"Unknown AIS_REGION: {region_id!r}")

    merge_mode = _parse_bool(source_env.get("AIS_MERGE_MODE"), "AIS_MERGE_MODE")
    digitraffic_user = _parse_non_empty_or_default(
        source_env.get("DIGITRAFFIC_USER"), DEFAULT_USER_AGENT
    )
    open_waters_user_agent = _parse_non_empty_or_default(
        source_env.get("OPEN_WATERS_USER_AGENT"), DEFAULT_USER_AGENT
    )

    raw_step = source_env.get("AIS_GRID_STEP_DEG")
    if raw_step is None or not raw_step.strip():
        grid_step_deg = DEFAULT_GRID_STEP_DEG
    else:
        try:
            grid_step_deg = float(raw_step.strip())
        except ValueError as error:
            raise ValueError(f"Invalid AIS_GRID_STEP_DEG: {raw_step!r}") from error
        # 提前驗證步長可整除 180 / 360，避免延後到查詢時才失敗
        GlobalGrid(grid_step_deg)

    return AisRuntimeSettings(
        mode=mode,
        region_id=region_id,
        merge_mode=merge_mode,
        digitraffic_user=digitraffic_user,
        open_waters_user_agent=open_waters_user_agent,
        grid_step_deg=grid_step_deg,
    )


def _build_adapters(
    settings: AisRuntimeSettings,
    *,
    env: Mapping[str, str] | None = None,
    transport: HttpTransport | None = None,
) -> tuple[dict[str, SourceAdapter], dict[str, bool]]:
    barentswatch = BarentsWatchAdapter.from_env(env=env, transport=transport)
    adapters: dict[str, SourceAdapter] = {
        "synthetic": SyntheticAdapter(),
        "digitraffic": DigitrafficAdapter(
            transport=transport,
            user_agent=settings.digitraffic_user,
        ),
        "open_waters": OpenWatersAdapter(
            transport=transport,
            user_agent=settings.open_waters_user_agent,
        ),
        "barentswatch": barentswatch,
    }
    configured_sources = {
        "digitraffic": True,
        "open_waters": True,
        "barentswatch": barentswatch.is_configured,
        "aishub": False,
        "global_fishing_watch": False,
        "satellite_ais": False,
    }
    return adapters, configured_sources


def build_runtime_router(
    settings: AisRuntimeSettings,
    *,
    env: Mapping[str, str] | None = None,
    transport: HttpTransport | None = None,
) -> AisSourceRouter:
    """依執行期設定組裝 AIS 來源路由器，嚴格遵守 AIS_MODE 合成資料總開關。"""
    adapters, _ = _build_adapters(settings, env=env, transport=transport)
    registry = build_default_registry()
    grid = GlobalGrid(settings.grid_step_deg)
    config = RouterConfig(use_synthetic=(settings.mode == "synthetic"))
    return AisSourceRouter(
        adapters,
        registry,
        grid=grid,
        config=config,
    )


def build_runtime_context(
    env: Mapping[str, str] | None = None,
    *,
    transport: HttpTransport | None = None,
) -> AisRuntimeContext:
    """建立包含設定、覆蓋表、網格、路由器與憑證設定狀態的完整上下文。"""
    settings = load_runtime_settings(env)
    adapters, configured_sources = _build_adapters(
        settings, env=env, transport=transport
    )
    registry = build_default_registry()
    grid = GlobalGrid(settings.grid_step_deg)
    config = RouterConfig(use_synthetic=(settings.mode == "synthetic"))
    router = AisSourceRouter(
        adapters,
        registry,
        grid=grid,
        config=config,
    )
    return AisRuntimeContext(
        settings=settings,
        registry=registry,
        grid=grid,
        router=router,
        configured_sources=MappingProxyType(configured_sources),
    )


def _source_configured_status(
    source_name: str,
    *,
    configured_sources: Mapping[str, bool] | None,
    env: Mapping[str, str] | None,
) -> bool:
    if configured_sources is not None and source_name in configured_sources:
        return configured_sources[source_name]
    source_env = os.environ if env is None else env
    entry = next(
        (item for item in SOURCE_CATALOG if item.source_name == source_name), None
    )
    if entry is None or not entry.implemented:
        return False
    if not entry.requires_credentials:
        return True
    return all(bool(source_env.get(var, "").strip()) for var in entry.credential_env_vars)


def build_status_snapshot(
    settings: AisRuntimeSettings,
    router: AisSourceRouter,
    *,
    configured_sources: Mapping[str, bool] | None = None,
    env: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """組裝唯讀來源狀態快照；絕不回傳任何憑證內容或觸發外部請求。"""
    del router  # 保留簽章供後續需要讀取路由器狀態時使用
    region = get_region(settings.region_id)
    is_synthetic = settings.mode == "synthetic"
    sources = [
        {
            "source_name": entry.source_name,
            "coverage_type": entry.coverage_type,
            "implemented": entry.implemented,
            "configured": _source_configured_status(
                entry.source_name,
                configured_sources=configured_sources,
                env=env,
            ),
            "requires_credentials": entry.requires_credentials,
            "license_name": entry.license_name,
            "attribution": entry.attribution,
            "limitations": entry.limitations,
        }
        for entry in SOURCE_CATALOG
    ]
    return {
        "mode": settings.mode,
        "is_synthetic": is_synthetic,
        "region_id": region.region_id,
        "region_label": region.label,
        "merge_mode": settings.merge_mode,
        "rf_available": is_synthetic,
        "available_event_types": (
            ["dark_target", "ais_gap", "implausible_jump", "station_degraded"]
            if is_synthetic
            else list(AVAILABLE_LIVE_EVENT_TYPES)
        ),
        "unavailable_event_types": (
            [] if is_synthetic else list(UNAVAILABLE_LIVE_EVENT_TYPES)
        ),
        "unavailable_notice": None if is_synthetic else LIVE_UNAVAILABLE_NOTICE,
        "sources": sources,
    }


def build_coverage_cells(
    settings: AisRuntimeSettings,
    registry: CoverageRegistry,
    grid: GlobalGrid | None = None,
) -> dict[str, Any]:
    """列舉全球覆蓋網格全部單元，並明確標示無覆蓋區域（has_coverage=False）。"""
    active_grid = grid if grid is not None else GlobalGrid(settings.grid_step_deg)
    cells: list[dict[str, Any]] = []
    covered_cells = 0

    for cell in active_grid.all_cells():
        chain = registry.chain_for_cell(cell, fallback_source=None)
        has_coverage = bool(chain)
        best_source_type: str | None = None
        if has_coverage:
            covered_cells += 1
            best_decl = registry.get(chain[0])
            best_source_type = best_decl.coverage_type if best_decl is not None else None
        cells.append(
            {
                "cell_id": cell.cell_id,
                "min_lat": cell.min_lat,
                "max_lat": cell.max_lat,
                "min_lon": cell.min_lon,
                "max_lon": cell.max_lon,
                "has_coverage": has_coverage,
                "best_source_type": best_source_type,
                "candidate_sources": list(chain),
            }
        )

    total_cells = len(cells)
    return {
        "step_deg": active_grid.step_deg,
        "total_cells": total_cells,
        "covered_cells": covered_cells,
        "uncovered_cells": total_cells - covered_cells,
        "cells": cells,
    }


@lru_cache(maxsize=1)
def get_runtime_context() -> AisRuntimeContext:
    """FastAPI DI 快取實例；測試可透過 dependency_overrides 替換。"""
    return build_runtime_context()
