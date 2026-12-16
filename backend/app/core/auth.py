"""Lightweight demo role-based access dependencies enforced on the backend.

Demo headers:
- `X-Actor-Id`: caller username / identifier (e.g. `alice.sales`, `bob.approver`).
- `X-Actor-Role`: `sales` or `approver`.

Security defaults:
- Sales endpoints default to `sales.demo` / `sales` when omitted for convenience.
- Approval endpoints **never** default to `approver` and require an explicit
  `X-Actor-Id` distinct from the quote creator.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from fastapi import Header, HTTPException, status

ActorRole = Literal["sales", "approver"]


@dataclass(frozen=True)
class Actor:
    id: str
    role: ActorRole


def _parse_role(raw: str | None) -> ActorRole | None:
    if raw is None or not raw.strip():
        return None
    cleaned = raw.strip().lower()
    if cleaned not in {"sales", "approver"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Unsupported X-Actor-Role {raw!r}; expected 'sales' or 'approver'.",
        )
    return cleaned  # type: ignore[return-value]


def require_sales_actor(
    x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
    x_actor_role: str | None = Header(default=None, alias="X-Actor-Role"),
) -> Actor:
    role = _parse_role(x_actor_role) or "sales"
    if role != "sales":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the 'sales' role may perform reviews, consents, or quote creation.",
        )
    actor_id = (x_actor_id or "").strip() or "sales.demo"
    return Actor(id=actor_id, role=role)


def require_approver_actor(
    x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
    x_actor_role: str | None = Header(default=None, alias="X-Actor-Role"),
) -> Actor:
    role = _parse_role(x_actor_role)
    if role != "approver":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Approving a quote requires header X-Actor-Role: approver.",
        )
    actor_id = (x_actor_id or "").strip()
    if not actor_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Approving a quote requires a non-empty X-Actor-Id header.",
        )
    return Actor(id=actor_id, role=role)


def require_viewer_actor(
    x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
    x_actor_role: str | None = Header(default=None, alias="X-Actor-Role"),
) -> Actor:
    role = _parse_role(x_actor_role) or "sales"
    actor_id = (x_actor_id or "").strip() or f"{role}.demo"
    return Actor(id=actor_id, role=role)
