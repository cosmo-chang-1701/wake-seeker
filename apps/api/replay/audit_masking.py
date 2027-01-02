"""M8 統一稽核查詢與 RBAC 敏感欄位遮罩。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from api.db import Database
from api.errors import ApiError
from api.pipeline.timeutil import parse_iso_ms
from api.workflow.rbac import RbacRole, parse_actor_role

MaskingLevel = Literal["strict", "partial", "operational", "full"]
AuditTableFilter = Literal[
    "all",
    "workflow_audit_log",
    "event_dispositions",
    "track_lineage_events",
    "fusion_inference_records",
    "ais_mode_audit_log",
]

MASKED_NOTE_PLACEHOLDER: Final = "[已依權限遮罩]"
SUMMARIZED_NOTE_SUFFIX: Final = "[內容已摘要遮罩]"
OPERATOR_NOTE_MAX_CHARS: Final[int] = 60

_ROLE_MASKING_LEVEL: Final[dict[RbacRole, MaskingLevel]] = {
    "viewer": "strict",
    "operator": "partial",
    "approver": "operational",
    "admin": "full",
}


@dataclass(frozen=True)
class UnifiedAuditEvent:
    """跨五張不可變／稽核資料表整合並已套用 RBAC 遮罩之稽核列。"""

    audit_key: str
    table_name: str
    record_id: str
    action: str
    actor: str
    actor_role: str | None
    note_or_reason: str
    reference_id: str | None
    timestamp: str
    masking_level: MaskingLevel


def masking_level_for_role(role: RbacRole) -> MaskingLevel:
    return _ROLE_MASKING_LEVEL[role]


def mask_identifier(value: str) -> str:
    """將操作者識別碼遮罩為僅保留首尾字元（例如 alice.chen -> a***n）。"""
    cleaned = value.strip()
    if not cleaned:
        return ""
    if len(cleaned) == 1:
        return "*"
    if len(cleaned) == 2:
        return f"{cleaned[0]}*"
    return f"{cleaned[0]}***{cleaned[-1]}"


def mask_note(text: str, role: RbacRole) -> str:
    """依 RBAC 角色決定備註／原因欄位遮罩層級。"""
    if role == "viewer":
        return MASKED_NOTE_PLACEHOLDER
    if role == "operator":
        if len(text) <= OPERATOR_NOTE_MAX_CHARS:
            return text
        return f"{text[:OPERATOR_NOTE_MAX_CHARS]}{SUMMARIZED_NOTE_SUFFIX}"
    return text


def mask_actor(actor: str, role: RbacRole) -> str:
    """依 RBAC 角色決定操作者欄位是否遮罩。"""
    if role in ("viewer", "operator"):
        return mask_identifier(actor)
    return actor


def resolve_audit_role(raw_header: str | None) -> RbacRole:
    """唯讀稽核查詢角色解析：缺漏標頭一律 fail-closed 退回最嚴格遮罩 viewer。"""
    if raw_header is None or not raw_header.strip():
        return "viewer"
    try:
        return parse_actor_role(raw_header)
    except ValueError as exc:
        raise ApiError(403, "permission_denied", str(exc)) from None


@dataclass(frozen=True)
class _RawAuditEntry:
    audit_key: str
    table_name: str
    record_id: str
    action: str
    actor: str
    actor_role: str | None
    note_or_reason: str
    reference_id: str | None
    timestamp: str
    timestamp_ms: int


def _ts_ms(timestamp: str) -> int:
    parsed = parse_iso_ms(timestamp)
    return parsed if parsed is not None else 0


def _load_workflow_audit(database: Database) -> list[_RawAuditEntry]:
    rows = database.fetch_all(
        "SELECT audit_id, case_id, plan_id, task_id, action, actor, actor_role, reason, created_at "
        "FROM workflow_audit_log"
    )
    entries: list[_RawAuditEntry] = []
    for row in rows:
        record_id = str(row["audit_id"])
        ref = row["case_id"] or row["plan_id"] or row["task_id"]
        ts = str(row["created_at"])
        entries.append(
            _RawAuditEntry(
                audit_key=f"workflow_audit_log:{record_id}",
                table_name="workflow_audit_log",
                record_id=record_id,
                action=str(row["action"]),
                actor=str(row["actor"]),
                actor_role=str(row["actor_role"]),
                note_or_reason=str(row["reason"]),
                reference_id=str(ref) if ref is not None else None,
                timestamp=ts,
                timestamp_ms=_ts_ms(ts),
            )
        )
    return entries


def _load_event_dispositions(database: Database) -> list[_RawAuditEntry]:
    rows = database.fetch_all(
        "SELECT disposition_id, event_id, previous_status, new_status, operator_role, note, disposed_at "
        "FROM event_dispositions"
    )
    entries: list[_RawAuditEntry] = []
    for row in rows:
        record_id = str(row["disposition_id"])
        ts = str(row["disposed_at"])
        op_role = str(row["operator_role"])
        entries.append(
            _RawAuditEntry(
                audit_key=f"event_dispositions:{record_id}",
                table_name="event_dispositions",
                record_id=record_id,
                action=f"{row['previous_status']}->{row['new_status']}",
                actor=op_role,
                actor_role=op_role,
                note_or_reason=str(row["note"]),
                reference_id=str(row["event_id"]),
                timestamp=ts,
                timestamp_ms=_ts_ms(ts),
            )
        )
    return entries


def _load_track_lineage(database: Database) -> list[_RawAuditEntry]:
    rows = database.fetch_all(
        "SELECT lineage_id, event_kind, primary_track_id, actor, reason, created_at "
        "FROM track_lineage_events"
    )
    entries: list[_RawAuditEntry] = []
    for row in rows:
        record_id = str(row["lineage_id"])
        ts = str(row["created_at"])
        entries.append(
            _RawAuditEntry(
                audit_key=f"track_lineage_events:{record_id}",
                table_name="track_lineage_events",
                record_id=record_id,
                action=str(row["event_kind"]),
                actor=str(row["actor"]),
                actor_role=None,
                note_or_reason=str(row["reason"]),
                reference_id=str(row["primary_track_id"]),
                timestamp=ts,
                timestamp_ms=_ts_ms(ts),
            )
        )
    return entries


def _load_fusion_inferences(database: Database) -> list[_RawAuditEntry]:
    rows = database.fetch_all(
        "SELECT inference_id, model_name, model_version, mode, risk_level, risk_score, input_hash, inferred_at "
        "FROM fusion_inference_records"
    )
    entries: list[_RawAuditEntry] = []
    for row in rows:
        record_id = str(row["inference_id"])
        ts = str(row["inferred_at"])
        entries.append(
            _RawAuditEntry(
                audit_key=f"fusion_inference_records:{record_id}",
                table_name="fusion_inference_records",
                record_id=record_id,
                action=f"inference:{row['risk_level']}",
                actor=str(row["model_name"]),
                actor_role=None,
                note_or_reason=(
                    f"{row['model_version']} mode={row['mode']} "
                    f"score={float(row['risk_score']):.4f}"
                ),
                reference_id=str(row["input_hash"]),
                timestamp=ts,
                timestamp_ms=_ts_ms(ts),
            )
        )
    return entries


def _load_ais_mode_audit(database: Database) -> list[_RawAuditEntry]:
    rows = database.fetch_all(
        "SELECT audit_id, action, actor, actor_role, previous_mode, new_mode, reason, created_at "
        "FROM ais_mode_audit_log"
    )
    entries: list[_RawAuditEntry] = []
    for row in rows:
        record_id = str(row["audit_id"])
        transition = f"{row['previous_mode'] or 'none'}->{row['new_mode']}"
        ts = str(row["created_at"])
        entries.append(
            _RawAuditEntry(
                audit_key=f"ais_mode_audit_log:{record_id}",
                table_name="ais_mode_audit_log",
                record_id=record_id,
                action=f"{row['action']}:{transition}",
                actor=str(row["actor"]),
                actor_role=str(row["actor_role"]),
                note_or_reason=str(row["reason"]),
                reference_id=transition,
                timestamp=ts,
                timestamp_ms=_ts_ms(ts),
            )
        )
    return entries


def query_unified_audit_events(
    database: Database,
    *,
    role: RbacRole,
    limit: int = 100,
    offset: int = 0,
    table_filter: AuditTableFilter = "all",
) -> tuple[tuple[UnifiedAuditEvent, ...], int]:
    """整合五張稽核表並依時間倒序排列後，套用指定角色之欄位遮罩。"""
    raw_entries: list[_RawAuditEntry] = []
    if table_filter in ("all", "workflow_audit_log"):
        raw_entries.extend(_load_workflow_audit(database))
    if table_filter in ("all", "event_dispositions"):
        raw_entries.extend(_load_event_dispositions(database))
    if table_filter in ("all", "track_lineage_events"):
        raw_entries.extend(_load_track_lineage(database))
    if table_filter in ("all", "fusion_inference_records"):
        raw_entries.extend(_load_fusion_inferences(database))
    if table_filter in ("all", "ais_mode_audit_log"):
        raw_entries.extend(_load_ais_mode_audit(database))

    raw_entries.sort(key=lambda item: (item.timestamp_ms, item.audit_key), reverse=True)
    total = len(raw_entries)
    sliced = raw_entries[offset : offset + limit]
    level = masking_level_for_role(role)

    masked_items = tuple(
        UnifiedAuditEvent(
            audit_key=item.audit_key,
            table_name=item.table_name,
            record_id=item.record_id,
            action=item.action,
            actor=mask_actor(item.actor, role),
            actor_role=item.actor_role,
            note_or_reason=mask_note(item.note_or_reason, role),
            reference_id=item.reference_id,
            timestamp=item.timestamp,
            masking_level=level,
        )
        for item in sliced
    )
    return masked_items, total
