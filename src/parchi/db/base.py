"""SQLAlchemy declarative base, engine and org-scoped session helpers."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    """Declarative base for all parchi tables."""


def create_db_engine(url: str, *, echo: bool = False) -> Engine:
    """Create a PostgreSQL engine (psycopg 3 driver)."""
    if not url.startswith("postgresql"):
        raise ValueError("parchi requires a real PostgreSQL database URL")
    return create_engine(url, echo=echo, pool_pre_ping=True, future=True)


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


@contextmanager
def admin_session(engine: Engine) -> Iterator[Session]:
    """Privileged setup session (migrations/seeding/tests); bypasses RLS."""
    factory = make_session_factory(engine)
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@contextmanager
def org_session(engine: Engine, organization_id: str) -> Iterator[Session]:
    """Transaction-local org context enforced by PostgreSQL RLS.

    The tenant id must come from verified server-side membership, never from
    model arguments or other untrusted input.
    """
    if not organization_id:
        raise ValueError("organization_id is required for org-scoped sessions")
    factory = make_session_factory(engine)
    session = factory()
    try:
        session.begin()
        session.execute(
            text("SELECT set_config('app.organization_id', :org_id, true)"),
            {"org_id": organization_id},
        )
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def set_org_context(session: Session, organization_id: str) -> None:
    """Set transaction-local org context on an existing transaction."""
    if not session.in_transaction():
        session.begin()
    session.execute(
        text("SELECT set_config('app.organization_id', :org_id, true)"),
        {"org_id": organization_id},
    )


def healthcheck(engine: Engine) -> dict[str, Any]:
    """Return a minimal database health payload (internal health endpoint)."""
    with engine.connect() as connection:
        value: Any = connection.execute(text("SELECT 1")).scalar_one()
        current_setting: Any = connection.execute(
            text("SELECT current_setting('server_version')")
        ).scalar_one()
    return {"ok": value == 1, "postgres_version": str(current_setting)}
