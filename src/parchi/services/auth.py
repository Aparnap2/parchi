"""Server-side authorization: Telegram user id -> active membership -> role."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from parchi.config import RolesRegistry, get_roles_registry
from parchi.errors import AuthorizationError


@dataclass(frozen=True)
class Actor:
    user_id: uuid.UUID
    organization_id: uuid.UUID
    role: str
    display_name: str
    telegram_user_id: int

    def has_permission(self, permission: str, registry: RolesRegistry | None = None) -> bool:
        roles = registry or get_roles_registry()
        return roles.has_permission(self.role, permission)


def resolve_actor(
    engine: Engine,
    telegram_user_id: int,
    *,
    organization_id: uuid.UUID | None = None,
) -> Actor:
    """Resolve an actor using the immutable Telegram user id (FR-23..FR-27).

    Usernames are never used for authorization. Multiple active memberships
    require an explicit organization selection by the server-side caller.
    """
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT user_id, organization_id, role, display_name "
                "FROM parchi_resolve_telegram_actor(:tg)"
            ),
            {"tg": telegram_user_id},
        ).all()
    memberships = [(row.user_id, row.organization_id, row.role, row.display_name) for row in rows]
    if organization_id is not None:
        memberships = [m for m in memberships if m[1] == organization_id]
    if not memberships:
        raise AuthorizationError("Telegram user is not an active member of this organization")
    if len(memberships) > 1:
        raise AuthorizationError(
            "Telegram user belongs to multiple organizations; select one explicitly"
        )
    user_id, org_id, role, display_name = memberships[0]
    return Actor(
        user_id=user_id,
        organization_id=org_id,
        role=str(role),
        display_name=str(display_name),
        telegram_user_id=telegram_user_id,
    )


def require_permission(actor: Actor, permission: str) -> None:
    if not actor.has_permission(permission):
        raise AuthorizationError(f"Role {actor.role!r} lacks permission {permission!r}")


def require_role(actor: Actor, role: str) -> None:
    if actor.role != role:
        raise AuthorizationError(f"Action requires role {role!r}, got {actor.role!r}")


def list_user_orgs(engine: Engine, telegram_user_id: int) -> list[uuid.UUID]:
    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT organization_id FROM parchi_resolve_telegram_actor(:tg)"),
            {"tg": telegram_user_id},
        ).all()
    return [row.organization_id for row in rows]


def assert_session_actor(session: Session, actor: Actor, permission: str) -> None:
    """Re-check an actor's active membership within the current transaction."""
    row = session.execute(
        text(
            "SELECT role, is_active FROM organization_memberships "
            "WHERE user_id = :uid AND organization_id = :org"
        ),
        {"uid": actor.user_id, "org": actor.organization_id},
    ).one_or_none()
    if row is None or not row.is_active:
        raise AuthorizationError("Membership is no longer active")
    if not actor.has_permission(permission):
        raise AuthorizationError(f"Role {actor.role!r} lacks permission {permission!r}")
