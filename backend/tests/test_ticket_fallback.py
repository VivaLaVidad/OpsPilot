from __future__ import annotations

from collections.abc import Iterator
from uuid import UUID, uuid4

import pytest
from app.db.base import Base
from app.db.models.enums import UserStatus
from app.db.models.identity import Department, User
from app.db.models.tickets import Ticket
from app.security.tenant import TenantContext
from app.services.exceptions import IdempotencyConflict
from app.services.service_desk_intake import ServiceDeskIntakeService
from app.services.ticket_fallback import (
    TicketDepartmentUnavailable,
    TicketFallbackService,
)
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker


@pytest.fixture
def session_factory() -> Iterator[sessionmaker[Session]]:
    engine = create_engine("sqlite+pysqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record) -> None:
        connection.execute("PRAGMA foreign_keys=ON")

    @event.listens_for(engine, "begin")
    def begin_sqlite_transaction(connection) -> None:
        connection.exec_driver_sql("BEGIN")

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    try:
        yield factory
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def _seed_request(
    session_factory: sessionmaker[Session], *, tenant_id: UUID | None = None
) -> tuple[TenantContext, UUID, UUID]:
    tenant_id = tenant_id or uuid4()
    actor_id, department_id = uuid4(), uuid4()
    context = TenantContext(tenant_id, actor_id, "development_config")
    with session_factory() as session:
        session.add_all(
            [
                Department(id=department_id, tenant_id=tenant_id, name="IT Support"),
                User(
                    id=actor_id,
                    tenant_id=tenant_id,
                    email=f"{actor_id}@example.test",
                    display_name="Requester",
                    status=UserStatus.ACTIVE,
                ),
            ]
        )
        session.commit()
    with session_factory() as session:
        receipt = ServiceDeskIntakeService(session).accept_request(
            context=context,
            idempotency_key=f"intake-{uuid4()}",
            submitted_text="CRM 登录提示权限不足",
        )
    return context, receipt.request.id, department_id


def test_ticket_fallback_creates_tenant_scoped_ticket_and_replays_same_request(
    session_factory: sessionmaker[Session],
) -> None:
    context, request_id, department_id = _seed_request(session_factory)
    service = TicketFallbackService(session_factory=session_factory, department_id=department_id)

    first = service.create_or_get(
        context=context,
        service_desk_request_id=request_id,
        category="software_access",
        summary="CRM 访问需要人工处理",
    )
    replay = service.create_or_get(
        context=context,
        service_desk_request_id=request_id,
        category="software_access",
        summary="CRM 访问需要人工处理",
    )

    assert first.created is True
    assert replay.created is False
    assert replay.id == first.id
    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(Ticket)) == 1
        ticket = session.get(Ticket, first.id)
        assert ticket is not None
        assert ticket.tenant_id == context.tenant_id
        assert ticket.requester_id == context.actor_id
        assert ticket.department_id == department_id
        assert ticket.description == "CRM 登录提示权限不足"


def test_ticket_idempotency_key_with_different_business_parameters_conflicts(
    session_factory: sessionmaker[Session],
) -> None:
    context, request_id, department_id = _seed_request(session_factory)
    service = TicketFallbackService(session_factory=session_factory, department_id=department_id)
    service.create_or_get(
        context=context,
        service_desk_request_id=request_id,
        category="software_access",
        summary="Initial summary",
    )

    with pytest.raises(IdempotencyConflict):
        service.create_or_get(
            context=context,
            service_desk_request_id=request_id,
            category="software_access",
            summary="Changed summary",
        )


def test_ticket_fallback_fails_closed_without_or_with_foreign_department(
    session_factory: sessionmaker[Session],
) -> None:
    context, request_id, _department_id = _seed_request(session_factory)
    missing = TicketFallbackService(session_factory=session_factory, department_id=None)
    foreign = TicketFallbackService(session_factory=session_factory, department_id=uuid4())

    for service in (missing, foreign):
        with pytest.raises(TicketDepartmentUnavailable):
            service.create_or_get(
                context=context,
                service_desk_request_id=request_id,
                category="software_access",
                summary="CRM 访问需要人工处理",
            )

    with session_factory() as session:
        assert session.scalar(select(func.count()).select_from(Ticket)) == 0


def test_ticket_database_unique_conflict_is_not_misreported_as_replay(
    session_factory: sessionmaker[Session],
) -> None:
    context, request_id, department_id = _seed_request(session_factory)
    service = TicketFallbackService(session_factory=session_factory, department_id=department_id)
    service.create_or_get(
        context=context,
        service_desk_request_id=request_id,
        category="software_access",
        summary="CRM 访问需要人工处理",
    )

    with session_factory() as session:
        duplicate = Ticket(
            tenant_id=context.tenant_id,
            requester_id=context.actor_id,
            department_id=department_id,
            category="software_access",
            summary="unrelated conflicting row",
            description="test",
            idempotency_key=f"service-desk:{request_id}",
            request_hash="different",
        )
        session.add(duplicate)
        with pytest.raises(IntegrityError):
            session.flush()
