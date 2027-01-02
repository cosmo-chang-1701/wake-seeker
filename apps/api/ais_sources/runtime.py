"""AIS 執行期設定、路由器組裝與唯讀狀態／覆蓋網格快照產生函式。"""

from __future__ import annotations

import os
import threading
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any, Literal, cast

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
from api.db import Database
from api.pipeline.events import EventType
from api.pipeline.messages import is_storable_text
from api.pipeline.timeutil import now_text
from api.workflow.rbac import parse_actor_role, sanitize_role_label

AisMode = Literal["synthetic", "live"]
MODE_SWITCH_ROLES: frozenset[str] = frozenset({"operator", "approver", "admin"})
DEFAULT_SETTINGS_ID = "default"
DEFAULT_MODE_REASON = "執行期切換 AIS 資料模式"
MAX_ACTOR_LEN = 128
MAX_REASON_LEN = 500

# 真實 AIS-only 模式缺少 RF 偵測與站台心跳來源，此三類事件暫不可評估
UNAVAILABLE_LIVE_EVENT_TYPES: tuple[EventType, ...] = (
    "dark_target",
    "ais_gap",
    "station_degraded",
)
AVAILABLE_LIVE_EVENT_TYPES: tuple[EventType, ...] = ("implausible_jump",)
LIVE_UNAVAILABLE_NOTICE = (
    "真實 AIS 模式不含 RF 偵測與站台心跳來源，dark_target、ais_gap、station_degraded 暫不可用。"
)

_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off", ""})


@dataclass(frozen=True)
class AisRuntimeSettings:
    """執行期 AIS 來源模式與具名海域設定（預設為離線 synthetic 模式，mode 由資料庫持久化控制）。"""

    mode: AisMode = "synthetic"
    region_id: str = "taiwan_strait"
    merge_mode: bool = False
    digitraffic_user: str = DEFAULT_USER_AGENT
    open_waters_user_agent: str = DEFAULT_USER_AGENT
    grid_step_deg: float = DEFAULT_GRID_STEP_DEG


@dataclass(frozen=True)
class PersistedAisMode:
    """儲存在資料庫 ais_runtime_settings 的現行模式與更新資訊。"""

    mode: AisMode
    previous_mode: AisMode | None
    updated_by: str
    updated_role: str
    reason: str
    updated_at: str


@dataclass(frozen=True)
class AisModeAuditRecord:
    """儲存在資料庫 ais_mode_audit_log 的不可變模式切換／權限拒絕稽核紀錄。"""

    audit_id: str
    action: Literal["mode_changed", "permission_denied"]
    actor: str
    actor_role: str
    previous_mode: AisMode | None
    new_mode: AisMode
    reason: str
    created_at: str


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
    """自環境變數載入並嚴格驗證非模式 AIS 設定（模式由 DB 持久化與前端按鈕控制，預設 synthetic）。"""
    source_env = os.environ if env is None else env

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
        mode="synthetic",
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
    """依執行期設定組裝 AIS 來源路由器，嚴格遵守合成／真實資料總開關。"""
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
    mode: AisMode = "synthetic",
) -> AisRuntimeContext:
    """建立包含設定、覆蓋表、網格、路由器與憑證設定狀態的完整上下文。"""
    settings = replace(load_runtime_settings(env), mode=mode)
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


def _new_mode_audit_id() -> str:
    return f"amd-{uuid.uuid4().hex[:16]}"


def _clean_text(raw: str, *, field_name: str, max_len: int, default: str = "") -> str:
    cleaned = raw.strip()
    if not cleaned:
        if default:
            return default
        raise ValueError(f"{field_name} 不可為空白")
    if len(cleaned) > max_len:
        raise ValueError(f"{field_name} 長度不可超過 {max_len} 字元")
    if not is_storable_text(cleaned):
        raise ValueError(f"{field_name} 包含不允許的控制字元")
    return cleaned


def _parse_stored_mode(raw: object) -> AisMode:
    value = str(raw)
    if value not in ("synthetic", "live"):
        raise ValueError(f"Invalid persisted AIS mode: {value!r}")
    return cast(AisMode, value)


def get_persisted_ais_mode(database: Database) -> AisMode | None:
    """讀取資料庫持久化之 AIS 模式；若尚未寫入任何設定列則回傳 None。"""
    rows = database.fetch_all(
        "SELECT mode FROM ais_runtime_settings WHERE settings_id = ?",
        (DEFAULT_SETTINGS_ID,),
    )
    if not rows:
        return None
    return _parse_stored_mode(rows[0]["mode"])


def set_persisted_ais_mode(
    database: Database,
    *,
    new_mode: AisMode,
    actor: str,
    raw_role: str | None,
    reason: str = "",
) -> PersistedAisMode:
    """檢查 RBAC 並於單一交易內持久化 AIS 模式與不可變稽核紀錄。

    - viewer、缺漏或無效 X-Actor-Role：寫入 permission_denied 稽核紀錄後拋出 PermissionError。
    - operator／approver／admin：更新 ais_runtime_settings 並寫入 mode_changed 稽核紀錄。
    """
    if new_mode not in ("synthetic", "live"):
        raise ValueError(f"Invalid AIS mode: {new_mode!r}")

    clean_actor = _clean_text(
        actor, field_name="actor", max_len=MAX_ACTOR_LEN, default="web-user"
    )
    clean_reason = _clean_text(
        reason,
        field_name="reason",
        max_len=MAX_REASON_LEN,
        default=DEFAULT_MODE_REASON,
    )
    now = now_text()

    role_error: str | None = None
    role_label = sanitize_role_label(raw_role)
    try:
        role = parse_actor_role(raw_role)
    except ValueError as error:
        role = None
        role_error = str(error)

    if role is None or role not in MODE_SWITCH_ROLES:
        deny_reason = (
            role_error
            if role_error is not None
            else f"角色 {role} 無權切換 AIS 資料模式（僅限 operator／approver／admin）"
        )
        with database.transaction():
            existing = database.fetch_all(
                "SELECT mode FROM ais_runtime_settings WHERE settings_id = ?",
                (DEFAULT_SETTINGS_ID,),
            )
            previous_mode: AisMode | None = (
                _parse_stored_mode(existing[0]["mode"]) if existing else "synthetic"
            )
            database.execute(
                "INSERT INTO ais_mode_audit_log "
                "(audit_id, action, actor, actor_role, previous_mode, new_mode, reason, created_at) "
                "VALUES (?, 'permission_denied', ?, ?, ?, ?, ?, ?)",
                (
                    _new_mode_audit_id(),
                    clean_actor,
                    role if role is not None else role_label,
                    previous_mode,
                    new_mode,
                    deny_reason,
                    now,
                ),
            )
        raise PermissionError(deny_reason)

    with database.transaction():
        existing = database.fetch_all(
            "SELECT mode FROM ais_runtime_settings WHERE settings_id = ?",
            (DEFAULT_SETTINGS_ID,),
        )
        previous_mode = (
            _parse_stored_mode(existing[0]["mode"]) if existing else "synthetic"
        )
        database.execute(
            "INSERT INTO ais_runtime_settings "
            "(settings_id, mode, updated_by, updated_role, reason, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (settings_id) DO UPDATE SET "
            "mode = excluded.mode, "
            "updated_by = excluded.updated_by, "
            "updated_role = excluded.updated_role, "
            "reason = excluded.reason, "
            "updated_at = excluded.updated_at",
            (
                DEFAULT_SETTINGS_ID,
                new_mode,
                clean_actor,
                role,
                clean_reason,
                now,
            ),
        )
        database.execute(
            "INSERT INTO ais_mode_audit_log "
            "(audit_id, action, actor, actor_role, previous_mode, new_mode, reason, created_at) "
            "VALUES (?, 'mode_changed', ?, ?, ?, ?, ?, ?)",
            (
                _new_mode_audit_id(),
                clean_actor,
                role,
                previous_mode,
                new_mode,
                clean_reason,
                now,
            ),
        )

    return PersistedAisMode(
        mode=new_mode,
        previous_mode=previous_mode,
        updated_by=clean_actor,
        updated_role=role,
        reason=clean_reason,
        updated_at=now,
    )


def list_ais_mode_audit(
    database: Database,
    *,
    limit: int = 100,
) -> tuple[AisModeAuditRecord, ...]:
    """由新到舊讀取持久化的 AIS 模式切換與權限拒絕稽核紀錄。"""
    rows = database.fetch_all(
        "SELECT audit_id, action, actor, actor_role, previous_mode, new_mode, reason, created_at "
        "FROM ais_mode_audit_log ORDER BY created_at DESC, audit_id DESC LIMIT ?",
        (limit,),
    )
    return tuple(
        AisModeAuditRecord(
            audit_id=str(row["audit_id"]),
            action=cast(Literal["mode_changed", "permission_denied"], str(row["action"])),
            actor=str(row["actor"]),
            actor_role=str(row["actor_role"]),
            previous_mode=(
                _parse_stored_mode(row["previous_mode"])
                if row["previous_mode"] is not None
                else None
            ),
            new_mode=_parse_stored_mode(row["new_mode"]),
            reason=str(row["reason"]),
            created_at=str(row["created_at"]),
        )
        for row in rows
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
    mode_override: AisMode | None = None,
) -> dict[str, Any]:
    """組裝唯讀來源狀態快照；絕不回傳任何憑證內容或觸發外部請求。"""
    del router  # 保留簽章供後續需要讀取路由器狀態時使用
    region = get_region(settings.region_id)
    effective_mode: AisMode = mode_override if mode_override is not None else settings.mode
    is_synthetic = effective_mode == "synthetic"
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
        "mode": effective_mode,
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


_RUNTIME_CONTEXT_LOCK = threading.Lock()
_RUNTIME_CONTEXT_CACHE: AisRuntimeContext | None = None


def get_runtime_context() -> AisRuntimeContext:
    """FastAPI DI 執行緒安全快取實例；測試可透過 dependency_overrides 替換。"""
    global _RUNTIME_CONTEXT_CACHE
    with _RUNTIME_CONTEXT_LOCK:
        if _RUNTIME_CONTEXT_CACHE is None:
            _RUNTIME_CONTEXT_CACHE = build_runtime_context()
        return _RUNTIME_CONTEXT_CACHE


def set_runtime_mode(mode: AisMode) -> AisRuntimeContext:
    """原子更新記憶體中的 AIS 模式與路由器總開關（維持嚴格隔離）。"""
    global _RUNTIME_CONTEXT_CACHE
    with _RUNTIME_CONTEXT_LOCK:
        current = _RUNTIME_CONTEXT_CACHE
        if current is None:
            updated = build_runtime_context(mode=mode)
        else:
            next_settings = replace(current.settings, mode=mode)
            next_router = build_runtime_router(next_settings)
            updated = AisRuntimeContext(
                settings=next_settings,
                registry=current.registry,
                grid=current.grid,
                router=next_router,
                configured_sources=current.configured_sources,
            )
        _RUNTIME_CONTEXT_CACHE = updated
        return updated
