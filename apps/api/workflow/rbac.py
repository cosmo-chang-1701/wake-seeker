"""M7 輕量 RBAC 權限矩陣與角色驗證（僅限民用決策工作流）。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final, Literal, cast

RbacRole = Literal["viewer", "operator", "approver", "admin"]
ApprovalLevel = Literal["low", "medium", "high"]
Permission = Literal[
    "workflow:read",
    "workflow:triage",
    "workflow:assign",
    "workflow:monitor",
    "workflow:resolve",
    "workflow:dismiss",
    "workflow:escalate",
    "coa:propose",
    "coa:approve_low",
    "coa:approve_medium",
    "coa:approve_high",
    "task:execute",
    "audit:read",
]

ALL_ROLES: Final[tuple[RbacRole, ...]] = ("viewer", "operator", "approver", "admin")

ALL_PERMISSIONS: Final[tuple[Permission, ...]] = (
    "workflow:read",
    "workflow:triage",
    "workflow:assign",
    "workflow:monitor",
    "workflow:resolve",
    "workflow:dismiss",
    "workflow:escalate",
    "coa:propose",
    "coa:approve_low",
    "coa:approve_medium",
    "coa:approve_high",
    "task:execute",
    "audit:read",
)

ROLE_PERMISSIONS: Final[Mapping[RbacRole, frozenset[Permission]]] = {
    "viewer": frozenset({"workflow:read", "audit:read"}),
    "operator": frozenset(
        {
            "workflow:read",
            "workflow:triage",
            "workflow:assign",
            "workflow:monitor",
            "workflow:resolve",
            "workflow:dismiss",
            "coa:propose",
            "coa:approve_low",
            "task:execute",
            "audit:read",
        }
    ),
    "approver": frozenset(
        {
            "workflow:read",
            "workflow:triage",
            "workflow:assign",
            "workflow:monitor",
            "workflow:resolve",
            "workflow:dismiss",
            "workflow:escalate",
            "coa:propose",
            "coa:approve_low",
            "coa:approve_medium",
            "coa:approve_high",
            "audit:read",
        }
    ),
    "admin": frozenset(ALL_PERMISSIONS),
}

_APPROVAL_PERMISSION: Final[Mapping[ApprovalLevel, Permission]] = {
    "low": "coa:approve_low",
    "medium": "coa:approve_medium",
    "high": "coa:approve_high",
}

_TRANSITION_PERMISSION: Final[Mapping[str, Permission]] = {
    "triaged": "workflow:triage",
    "assigned": "workflow:assign",
    "monitoring": "workflow:monitor",
    "resolved": "workflow:resolve",
    "dismissed": "workflow:dismiss",
}


def sanitize_role_label(raw: str | None) -> str:
    """將未驗證的角色標頭字串轉為可安全寫入稽核紀錄的短標籤。"""
    if raw is None:
        return "missing"
    cleaned = "".join(ch if ch.isprintable() else "?" for ch in raw.strip())
    return cleaned[:64] if cleaned else "missing"


def parse_actor_role(raw: str | None) -> RbacRole:
    """解析 X-Actor-Role 標頭；缺漏或未知角色立即拋出 ValueError。"""
    if raw is None:
        raise ValueError("缺少 X-Actor-Role 標頭")
    normalized = raw.strip().lower()
    if normalized not in ROLE_PERMISSIONS:
        raise ValueError(f"無效的 X-Actor-Role：{sanitize_role_label(raw)}")
    return cast(RbacRole, normalized)


def has_permission(role: RbacRole, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS[role]


def required_approval_permission(approval_level: ApprovalLevel) -> Permission:
    return _APPROVAL_PERMISSION[approval_level]


def required_transition_permission(target_status: str) -> Permission:
    perm = _TRANSITION_PERMISSION.get(target_status)
    if perm is None:
        raise ValueError(f"未知的工作流目標狀態：{target_status}")
    return perm


def list_role_permissions(role: RbacRole) -> tuple[Permission, ...]:
    perms = ROLE_PERMISSIONS[role]
    return tuple(perm for perm in ALL_PERMISSIONS if perm in perms)
