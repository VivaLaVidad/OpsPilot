"""Select the configured adapter without silently falling back between modes."""

from collections.abc import Callable

from sqlalchemy.orm import Session, sessionmaker

from app.agent.llm import FakeLLMAdapter, LLMAdapter, OpenAICompatibleLLMAdapter
from app.agent.service import AccessIssueUnderstandingService
from app.agent.tools.service_status import ServiceStatusTool
from app.agent.workflow import ServiceDeskAgentWorkflow
from app.core.config import Settings


def build_llm_adapter(settings: Settings) -> LLMAdapter:
    if settings.llm_provider == "fake":
        return FakeLLMAdapter()
    if settings.llm_api_key is None or settings.llm_model is None:
        raise ValueError("OpenAI-compatible mode requires an API key and model")
    return OpenAICompatibleLLMAdapter(
        api_key=settings.llm_api_key,
        base_url=str(settings.llm_base_url),
        model=settings.llm_model,
        timeout_seconds=settings.llm_timeout_seconds,
        response_mode=settings.llm_response_mode,
        temperature=settings.llm_temperature,
        max_output_tokens=settings.llm_max_output_tokens,
    )


def build_service_desk_agent(
    *,
    settings: Settings,
    session_factory: sessionmaker[Session] | Callable[[], Session],
    service_status_tool: ServiceStatusTool | None = None,
    llm_adapter: LLMAdapter | None = None,
) -> ServiceDeskAgentWorkflow:
    """Compose configured LLM understanding and the bounded service desk graph."""
    adapter = llm_adapter if llm_adapter is not None else build_llm_adapter(settings)
    return ServiceDeskAgentWorkflow(
        session_factory=session_factory,
        understanding_service=AccessIssueUnderstandingService(
            adapter, timeout_seconds=settings.llm_timeout_seconds
        ),
        service_status_tool=service_status_tool,
    )
