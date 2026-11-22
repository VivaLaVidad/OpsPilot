"""Request-scoped composition of the configured service-desk Agent workflow."""

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.orm import Session, sessionmaker

from app.agent.factory import build_service_desk_agent
from app.agent.workflow import ServiceDeskAgentWorkflow


async def get_service_desk_agent(request: Request) -> AsyncIterator[ServiceDeskAgentWorkflow]:
    session_factory: sessionmaker[Session] = request.app.state.session_factory
    shared_adapter = getattr(request.app.state, "llm_adapter", None)
    if shared_adapter is not None:
        agent = build_service_desk_agent(
            settings=request.app.state.settings,
            session_factory=session_factory,
            llm_adapter=shared_adapter,
        )
        yield agent
    else:
        agent = build_service_desk_agent(
            settings=request.app.state.settings,
            session_factory=session_factory,
        )
        try:
            yield agent
        finally:
            try:
                await agent.aclose()
            except Exception:
                pass
